"""helpers for run.ps1, the live check. everything is fictional and throwaway, kept in the run's temp folder.

each subcommand runs in the venv that has what it needs:
  backend venv:      db-mark, db-clean, make-recorder, make-staff, serve
  issuer-tool venv:  issue, revoke
"""

import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ISSUERS = ("department", "safety_office", "faculty_sponsor")


def backend_path():
    sys.path.insert(0, str(REPO / "backend"))


def db_mark(_work: Path) -> None:
    """print the highest attempt and challenge ids, so cleanup only removes this run's rows."""
    backend_path()
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from app.db import get_engine
    from app.models import AccessAttempt, Challenge

    with Session(get_engine()) as s:
        attempts = s.scalar(select(func.coalesce(func.max(AccessAttempt.id), 0)))
        challenges = s.scalar(select(func.coalesce(func.max(Challenge.id), 0)))
    print(f"{attempts} {challenges}")


def db_clean(_work: Path, attempts: str, challenges: str) -> None:
    backend_path()
    from sqlalchemy import delete, select
    from sqlalchemy.orm import Session

    from app.db import get_engine
    from app.models import AccessAttempt, Challenge, StaffAccount, StaffSession

    staff_file = _work / "staff.json"
    usernames = [entry["username"] for entry in json.loads(staff_file.read_text(encoding="utf-8")).values()] if staff_file.exists() else []
    with Session(get_engine()) as s:
        a = s.execute(delete(AccessAttempt).where(AccessAttempt.id > int(attempts))).rowcount
        c = s.execute(delete(Challenge).where(Challenge.id > int(challenges))).rowcount
        ids = select(StaffAccount.id).where(StaffAccount.username.in_(usernames))
        s.execute(delete(StaffSession).where(StaffSession.staff_id.in_(ids)))
        st = s.execute(delete(StaffAccount).where(StaffAccount.username.in_(usernames))).rowcount
        s.commit()
    print(f"removed {a} attempts, {c} challenges and {st} staff accounts added by this run")


def make_staff(work: Path) -> None:
    """a throwaway admin and issuer with random names and passwords, kept in the run's temp folder."""
    backend_path()
    from sqlalchemy.orm import Session

    from app.db import get_engine
    from app.models import StaffAccount
    from app.passwords import hash_password

    tag = secrets.token_hex(4)
    staff = {
        "admin": {"username": f"live_admin_{tag}", "password": secrets.token_urlsafe(18), "role": "admin", "issuer_type": None},
        "issuer": {"username": f"live_issuer_{tag}", "password": secrets.token_urlsafe(18), "role": "issuer", "issuer_type": "safety_training"},
    }
    # written first, so cleanup finds the names even if the insert fails part way
    (work / "staff.json").write_text(json.dumps(staff), encoding="utf-8")
    with Session(get_engine()) as s:
        for entry in staff.values():
            s.add(StaffAccount(username=entry["username"], password_hash=hash_password(entry["password"]), role=entry["role"], issuer_type=entry["issuer_type"]))
        s.commit()


def make_recorder(work: Path) -> None:
    """a throwaway recorder key, made with the real script and a random password."""
    backend_path()
    password = secrets.token_urlsafe(18)
    (work / "recorder-pass.txt").write_text(password, encoding="utf-8")
    os.environ["RECORDER_KEYSTORE"] = str(work / "recorder.json")
    getpass.getpass = lambda prompt="": password
    import importlib.util

    spec = importlib.util.spec_from_file_location("create_recorder_key", REPO / "backend" / "scripts" / "create_recorder_key.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ADDRESS_FILE = work / "recorder-address.json"
    sys.argv = ["create_recorder_key.py"]
    if module.main() != 0:
        raise SystemExit("could not create the throwaway recorder key")


def serve(work: Path) -> None:
    """the real backend with the throwaway recorder; only the password prompt is answered here."""
    backend_path()
    os.environ["RECORDER_KEYSTORE"] = str(work / "recorder.json")
    os.chdir(REPO / "backend")
    password = (work / "recorder-pass.txt").read_text(encoding="utf-8")
    import uvicorn

    import app.main

    app.main.read_recorder_password = lambda: password
    uvicorn.run(app.main.app, host="127.0.0.1", port=8000, log_level="warning")


def _issuer_cli(work: Path):
    sys.path.insert(0, str(REPO / "issuer-tool"))
    from issuer_tool import __main__ as cli

    cli.KEYS_DIR, cli.CREDENTIALS_DIR = work / "keys", work / "credentials"
    cli.ADDRESSES_FILE, cli.TOOL_DIR = work / "addresses.json", work
    return cli


def issue(work: Path) -> None:
    """throwaway issuer keys, registered on chain, and three credentials for a throwaway student wallet."""
    from eth_account import Account

    cli = _issuer_cli(work)
    passwords = {name: secrets.token_urlsafe(18) for name in ISSUERS}
    (work / "issuer-passwords.json").write_text(json.dumps(passwords), encoding="utf-8")
    answers = iter([p for name in ISSUERS for p in (passwords[name], passwords[name])])
    getpass.getpass = lambda prompt="": next(answers)
    if cli.main(["init-keys"]) != 0:
        raise SystemExit("could not create throwaway issuer keys")
    npm = shutil.which("npm") or "npm"
    env = dict(os.environ, ISSUER_ADDRESSES=str(work / "addresses.json"))
    if subprocess.run([npm, "run", "register-issuers:local"], cwd=REPO / "contracts", env=env, capture_output=True, shell=sys.platform == "win32").returncode:
        raise SystemExit("register-issuers:local failed")

    student = Account.create()
    (work / "student-key.txt").write_text("0x" + bytes(student.key).hex(), encoding="utf-8")
    # an assistant permission works at any hour, so the check does not depend on the time of day
    for args, name in [
        (["issue", "enrollment", "--department", "Computer Science"], "department"),
        (["issue", "safety-training", "--training", "general-lab-safety"], "safety_office"),
        (["issue", "lab-permission", "--lab", "lab-101", "--role", "assistant"], "faculty_sponsor"),
        # a second permission for the fictional lab that closed-lab.ts keeps closed today
        (["issue", "lab-permission", "--lab", "lab-closed-demo", "--role", "assistant"], "faculty_sponsor"),
        # and one for the fictional lab that open-lab.ts keeps open every minute
        (["issue", "lab-permission", "--lab", "lab-open-demo", "--role", "assistant"], "faculty_sponsor"),
    ]:
        getpass.getpass = lambda prompt="", n=name: passwords[n]
        if cli.main(args[:2] + ["--holder", student.address, "--student-id", "TEST-0001", "--days", "30"] + args[2:]) != 0:
            raise SystemExit(f"could not issue {args[1]}")
    for f in (work / "credentials").iterdir():
        name = f.name.split("-")[0]
        if name == "lab_permission":
            lab = json.loads(f.read_text(encoding="utf-8"))["message"]["labId"]
            name = {"lab-closed-demo": "closed_permission", "lab-open-demo": "open_permission"}.get(lab, name)
        shutil.copy(f, work / (name + ".json"))


def revoke(work: Path) -> None:
    cli = _issuer_cli(work)
    password = json.loads((work / "issuer-passwords.json").read_text(encoding="utf-8"))["safety_office"]
    getpass.getpass = lambda prompt="": password
    if cli.main(["revoke", str(work / "safety_training.json")]) != 0:
        raise SystemExit("the revocation was not confirmed")


COMMANDS = {"db-mark": db_mark, "db-clean": db_clean, "make-recorder": make_recorder, "make-staff": make_staff, "serve": serve, "issue": issue, "revoke": revoke}

if __name__ == "__main__":
    COMMANDS[sys.argv[1]](Path(sys.argv[2]), *sys.argv[3:])
