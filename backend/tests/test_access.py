"""access check tests against a real CampusLabAccess contract on a private local node."""

import json
import os
import shutil
import socket
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from sqlalchemy import select
from web3 import Web3

from app.access import chain_opener, get_recorder, utc_now
from app.audit import Recorder, audit_hash, audit_key, read_audit_hash
from app.chain import ChainUnavailable, ChainView, Deployment
from app.challenges import create_challenge
from app.credentials import DOOR_CHALLENGE_TYPES, FORMAT, TYPES, credential_hash, make_domain
from app.main import app
from app.models import AccessAttempt

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = REPO / "contracts"
HARDHAT_CLI = CONTRACTS / "node_modules" / "hardhat" / "dist" / "src" / "cli.js"
ARTIFACT = CONTRACTS / "artifacts" / "contracts" / "CampusLabAccess.sol" / "CampusLabAccess.json"
ISSUER_TOOL_PYTHON = REPO / "issuer-tool" / ".venv" / "Scripts" / "python.exe"
NODE = shutil.which("node")
# its own port, so it never touches the demo node or the issuer tool's test nodes
PORT = 8549
RPC = f"http://127.0.0.1:{PORT}"

pytestmark = pytest.mark.skipif(
    NODE is None or not HARDHAT_CLI.exists() or not ARTIFACT.exists(),
    reason="needs node on PATH, npm install and npm run build in contracts/",
)

# wednesday 2027-01-06 10:00 in chicago, inside the student hours below
NOW = datetime(2027, 1, 6, 16, 0, tzinfo=UTC)
DAY = 24 * 60 * 60
LAB = "lab-101"
STUDENT_ID = "TEST-0001"
WEEKDAYS = 0b0011111


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def send(w3, fn, sender):
    receipt = w3.eth.wait_for_transaction_receipt(fn.transact({"from": sender}))
    assert receipt.status == 1
    return receipt


@pytest.fixture(scope="module")
def chain():
    if any(src.stat().st_mtime > ARTIFACT.stat().st_mtime for src in (CONTRACTS / "contracts").glob("*.sol")):
        pytest.fail("the compiled contract is older than its source, run npm run build in contracts/")
    if port_in_use(PORT):
        pytest.fail(f"port {PORT} is already in use")
    proc = subprocess.Popen(
        [NODE, str(HARDHAT_CLI), "node", "--hostname", "127.0.0.1", "--port", str(PORT)],
        cwd=CONTRACTS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        w3 = Web3(Web3.HTTPProvider(RPC, request_kwargs={"timeout": 5}))
        for _ in range(120):
            if w3.is_connected():
                break
            time.sleep(0.5)
        else:
            pytest.fail("local hardhat node did not start")

        a = w3.eth.accounts
        # throwaway issuer keys that live only in this test run
        issuers = {name: Account.create() for name in ("enrollment", "safety", "permission")}
        # the backend's recorder key, funded for gas on the local chain
        recorder = Account.create()
        w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction({"from": a[0], "to": recorder.address, "value": 10**18}))
        artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
        tx = factory.constructor(
            [a[0], a[1]],
            [issuers["enrollment"].address, issuers["safety"].address, issuers["permission"].address],
            recorder.address,
            "0x" + os.urandom(32).hex(),
        ).transact({"from": a[0]})
        contract = w3.eth.contract(address=w3.eth.wait_for_transaction_receipt(tx).contractAddress, abi=artifact["abi"])

        def hours(lab, role, days, open_minute, close_minute):
            for admin in (a[0], a[1]):
                send(w3, contract.functions.setSchedule(Web3.keccak(text=lab), Web3.keccak(text=role), days, open_minute, close_minute), admin)

        hours(LAB, "student", WEEKDAYS, 8 * 60, 18 * 60)
        hours(LAB, "assistant", 0x7F, 0, 1440)
        # for the daylight saving checks: sunday 01:00 to 02:00 and 02:00 to 03:00
        hours("lab-dst", "night", 1 << 6, 60, 120)
        hours("lab-dst", "early", 1 << 6, 120, 180)

        salt = "0x" + bytes(contract.functions.deploymentSalt().call()).hex()
        deployment = Deployment(address=contract.address, chain_id=w3.eth.chain_id, salt=salt)
        yield {"w3": w3, "contract": contract, "issuers": issuers, "deployment": deployment, "recorder": recorder,
               "domain": make_domain(deployment.chain_id, deployment.address, salt)}
    finally:
        proc.terminate()
        proc.wait(timeout=15)


PRIMARY = {"enrollment": "EnrollmentCredential", "safety": "SafetyTrainingCredential", "permission": "LabPermissionCredential"}
FIELDS = {
    "enrollment": {"department": "Computer Science"},
    "safety": {"trainingId": "general-lab-safety"},
    "permission": {"labId": LAB, "accessRole": "student"},
}


def credential(chain, kind, holder, *, signer=None, issuer=None, domain=None, student_id=STUDENT_ID,
               valid_from=None, valid_until=None, **fields):
    """a signed credential, by default from the registered issuer of that kind."""
    signer = signer or chain["issuers"][kind]
    domain = domain or chain["domain"]
    primary = PRIMARY[kind]
    message = {
        "credentialId": "0x" + os.urandom(32).hex(),
        "credentialType": {"enrollment": 0, "safety": 1, "permission": 2}[kind],
        "issuer": issuer or signer.address,
        "holder": holder,
        "studentId": student_id,
        "validFrom": valid_from if valid_from is not None else int(NOW.timestamp()) - DAY,
        "validUntil": valid_until if valid_until is not None else int(NOW.timestamp()) + 30 * DAY,
    }
    message.update({**FIELDS[kind], **fields})
    signature = signer.sign_message(encode_typed_data(domain, {primary: TYPES[primary]}, message)).signature
    return {
        "format": FORMAT,
        "domain": domain,
        "primaryType": primary,
        "types": {primary: TYPES[primary]},
        "message": message,
        "signature": "0x" + bytes(signature).hex(),
        "credentialHash": credential_hash(domain, primary, message),
    }


def door_signature(chain, wallet, nonce, lab=LAB, student_id=STUDENT_ID, holder=None, domain=None):
    message = {"nonce": nonce, "labId": lab, "studentId": student_id, "holder": holder or wallet.address}
    signed = wallet.sign_message(encode_typed_data(domain or chain["domain"], DOOR_CHALLENGE_TYPES, message))
    return "0x" + bytes(signed.signature).hex()


@pytest.fixture
def student():
    return Account.create()


@pytest.fixture
def wallet_credentials(chain, student):
    return [credential(chain, kind, student.address) for kind in ("enrollment", "safety", "permission")]


@pytest.fixture
def door(client, chain):
    app.dependency_overrides[utc_now] = lambda: NOW
    app.dependency_overrides[chain_opener] = lambda: (lambda: ChainView(RPC, chain["deployment"]))
    app.dependency_overrides[get_recorder] = lambda: Recorder(RPC, chain["deployment"], chain["recorder"])
    return client


def tap(door, db_session, chain, wallet, credentials, *, lab=LAB, student_id=STUDENT_ID, sign=True, nonce=None, **overrides):
    """one simulated bearcard tap: a fresh challenge, a wallet signature and the credentials."""
    if nonce is None:
        nonce = create_challenge(db_session, lab).nonce
    body = {
        "lab_id": lab,
        "student_id": student_id,
        "holder": wallet.address,
        "nonce": nonce,
        "signature": door_signature(chain, wallet, nonce, lab=lab, student_id=student_id) if sign else None,
        "credentials": credentials,
    }
    body.update(overrides)
    response = door.post("/access/check", json=body)
    return response, body


def latest_attempt(db_session):
    return db_session.scalars(select(AccessAttempt).order_by(AccessAttempt.id.desc())).first()


def assert_denied(response, reason):
    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "deny"
    assert reason in response.json()["reason"]


# allow


def test_valid_tap_is_allowed_and_logged(door, db_session, chain, student, wallet_credentials):
    response, body = tap(door, db_session, chain, student, wallet_credentials)
    assert response.json()["decision"] == "allow", response.json()
    row = latest_attempt(db_session)
    assert (row.decision, row.lab_id, row.student_id, row.wallet_address) == ("allow", LAB, STUDENT_ID, student.address)
    assert row.challenge_id is not None


def test_credentials_signed_by_the_issuer_tool_are_accepted(door, db_session, chain, student):
    if not ISSUER_TOOL_PYTHON.exists():
        pytest.skip("issuer-tool/.venv is missing")
    script = (
        "import json, sys\n"
        "from eth_account import Account\n"
        "from issuer_tool.credentials import build_message, sign_credential\n"
        "data = json.load(sys.stdin)\n"
        "out = []\n"
        "for c in data['creds']:\n"
        "    signer = Account.from_key(c['key'])\n"
        "    primary, message = build_message(c['type'], issuer=signer.address, holder=data['holder'],\n"
        "        student_id=data['student'], valid_from=data['now'] - 86400, valid_until=data['now'] + 86400 * 30,\n"
        "        fields=c['fields'], now=data['now'])\n"
        "    out.append(sign_credential(signer, data['domain'], primary, message))\n"
        "print(json.dumps(out))\n"
    )
    issuer_types = {"enrollment": "enrollment", "safety": "safety_training", "permission": "lab_permission"}
    payload = {
        "holder": student.address, "student": STUDENT_ID, "now": int(NOW.timestamp()), "domain": chain["domain"],
        # throwaway test keys, passed on stdin and never printed
        "creds": [{"key": "0x" + bytes(chain["issuers"][k].key).hex(), "type": issuer_types[k], "fields": FIELDS[k]} for k in PRIMARY],
    }
    result = subprocess.run([str(ISSUER_TOOL_PYTHON), "-c", script], input=json.dumps(payload), capture_output=True,
                            text=True, cwd=REPO / "issuer-tool")
    assert result.returncode == 0, result.stderr
    response, _ = tap(door, db_session, chain, student, json.loads(result.stdout))
    assert response.json()["decision"] == "allow", response.json()


def test_a_time_sent_by_the_client_is_ignored(door, db_session, chain, student, wallet_credentials):
    # saturday night would be outside hours, but the backend uses its own clock
    response, _ = tap(door, db_session, chain, student, wallet_credentials, now="2027-01-09T23:00:00Z", time=0)
    assert response.json()["decision"] == "allow"


# identity and challenge


def test_a_test_id_without_a_signature_is_denied_and_logged(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials, sign=False)
    assert_denied(response, "no challenge signature")
    assert latest_attempt(db_session).decision == "deny"


@pytest.mark.parametrize(
    "overrides, reason",
    [({"student_id": "12345678"}, "invalid test id"), ({"student_id": None}, "invalid test id"),
     ({"holder": "0x123"}, "invalid wallet"), ({"nonce": "nope"}, "invalid challenge")],
    ids=["real-looking-id", "missing-id", "bad-wallet", "bad-nonce"],
)
def test_malformed_taps_are_denied(door, db_session, chain, student, wallet_credentials, overrides, reason):
    response, _ = tap(door, db_session, chain, student, wallet_credentials, **overrides)
    assert_denied(response, reason)


def test_a_signature_from_another_wallet_is_denied(door, db_session, chain, student, wallet_credentials):
    nonce = create_challenge(db_session, LAB).nonce
    other = Account.create()
    forged = door_signature(chain, other, nonce, holder=student.address)
    response, _ = tap(door, db_session, chain, student, wallet_credentials, nonce=nonce, signature=forged)
    assert_denied(response, "not signed by this wallet")


def test_another_students_wallet_with_their_own_signature_is_denied(door, db_session, chain, student, wallet_credentials):
    # someone else taps this student's test id and credentials with their own wallet
    imposter = Account.create()
    response, _ = tap(door, db_session, chain, imposter, wallet_credentials)
    assert_denied(response, "belongs to another wallet")


@pytest.mark.parametrize("field", ["nonce", "lab", "student_id"])
def test_a_signature_over_other_values_is_denied(door, db_session, chain, student, wallet_credentials, field):
    nonce = create_challenge(db_session, LAB).nonce
    other = {"nonce": "0x" + "ab" * 32, "lab": "lab-202", "student_id": "TEST-9999"}
    kwargs = {"nonce": nonce, "lab": LAB, "student_id": STUDENT_ID}
    kwargs[field] = other[field]
    signature = door_signature(chain, student, kwargs["nonce"], lab=kwargs["lab"], student_id=kwargs["student_id"])
    response, _ = tap(door, db_session, chain, student, wallet_credentials, nonce=nonce, signature=signature)
    assert_denied(response, "not signed by this wallet")


def test_a_signature_for_another_deployment_is_denied(door, db_session, chain, student, wallet_credentials):
    nonce = create_challenge(db_session, LAB).nonce
    old_domain = dict(chain["domain"], salt="0x" + "a5" * 32)
    signature = door_signature(chain, student, nonce, domain=old_domain)
    response, _ = tap(door, db_session, chain, student, wallet_credentials, nonce=nonce, signature=signature)
    assert_denied(response, "not signed by this wallet")


def test_a_replayed_tap_is_denied(door, db_session, chain, student, wallet_credentials):
    first, body = tap(door, db_session, chain, student, wallet_credentials)
    assert first.json()["decision"] == "allow"
    replay = door.post("/access/check", json=body)
    assert_denied(replay, "challenge already used")


def test_a_challenge_for_another_lab_is_denied(door, db_session, chain, student, wallet_credentials):
    nonce = create_challenge(db_session, "lab-202").nonce
    response, _ = tap(door, db_session, chain, student, wallet_credentials, nonce=nonce)
    assert_denied(response, "challenge is for another lab")


def test_an_unknown_challenge_is_denied(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials, nonce="0x" + "cd" * 32)
    assert_denied(response, "unknown challenge")


# credentials


def test_a_missing_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2])
    assert_denied(response, "all three credentials are required")


def test_a_duplicated_credential_type_is_denied(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2] + [wallet_credentials[0]])
    assert_denied(response, "more than one enrollment")


def test_a_forged_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    # signed by an unknown key while claiming to come from the real safety issuer
    forged = credential(chain, "safety", student.address, signer=Account.create(), issuer=chain["issuers"]["safety"].address)
    response, _ = tap(door, db_session, chain, student, [wallet_credentials[0], forged, wallet_credentials[2]])
    assert_denied(response, "safety training credential is not valid")


def test_a_tampered_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    wallet_credentials[2]["message"]["accessRole"] = "assistant"
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "lab permission credential is not valid")


def test_a_self_signed_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    stranger = Account.create()
    own = credential(chain, "permission", student.address, signer=stranger)
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2] + [own])
    assert_denied(response, "not an active lab permission issuer")


def test_an_issuer_signing_another_type_is_denied(door, db_session, chain, student, wallet_credentials):
    wrong = credential(chain, "safety", student.address, signer=chain["issuers"]["enrollment"])
    response, _ = tap(door, db_session, chain, student, [wallet_credentials[0], wrong, wallet_credentials[2]])
    assert_denied(response, "not an active safety training issuer")


def test_a_credential_for_another_test_id_is_denied(door, db_session, chain, student, wallet_credentials):
    other = credential(chain, "enrollment", student.address, student_id="TEST-0002")
    response, _ = tap(door, db_session, chain, student, [other] + wallet_credentials[1:])
    assert_denied(response, "for another test id")


@pytest.mark.parametrize(
    "valid_from, valid_until",
    [(int(NOW.timestamp()) - 40 * DAY, int(NOW.timestamp()) - 1), (int(NOW.timestamp()) + 1, int(NOW.timestamp()) + DAY)],
    ids=["expired", "not-yet-valid"],
)
def test_a_credential_outside_its_dates_is_denied(door, db_session, chain, student, wallet_credentials, valid_from, valid_until):
    dated = credential(chain, "safety", student.address, valid_from=valid_from, valid_until=valid_until)
    response, _ = tap(door, db_session, chain, student, [wallet_credentials[0], dated, wallet_credentials[2]])
    assert_denied(response, "expired or not yet valid")


def test_a_credential_for_an_earlier_deployment_is_denied(door, db_session, chain, student, wallet_credentials):
    old = credential(chain, "enrollment", student.address, domain=dict(chain["domain"], salt="0x" + "a5" * 32))
    response, _ = tap(door, db_session, chain, student, [old] + wallet_credentials[1:])
    assert_denied(response, "enrollment credential is not valid for this deployment")


def test_a_revoked_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    w3, safety = chain["w3"], chain["issuers"]["safety"]
    # fund the issuer key for gas, then revoke from that key
    w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction({"from": w3.eth.accounts[0], "to": safety.address, "value": 10**17}))
    tx = chain["contract"].functions.revoke(wallet_credentials[1]["credentialHash"]).build_transaction(
        {"from": safety.address, "nonce": w3.eth.get_transaction_count(safety.address), "chainId": w3.eth.chain_id}
    )
    assert w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(safety.sign_transaction(tx).raw_transaction)).status == 1
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "safety training credential has been revoked")


# lab and hours


def test_a_permission_for_another_lab_is_denied(door, db_session, chain, student, wallet_credentials):
    other_lab = credential(chain, "permission", student.address, labId="lab-202")
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2] + [other_lab])
    assert_denied(response, "lab permission is for another lab")


def at(local_hour, local_minute=0, day=6):
    # 2027-01-0x in chicago winter time is utc-6
    return datetime(2027, 1, day, tzinfo=UTC) + timedelta(hours=local_hour + 6, minutes=local_minute)


@pytest.mark.parametrize(
    "moment, decision",
    [(at(8, 0), "allow"), (at(7, 59), "deny"), (at(17, 59), "allow"), (at(18, 0), "deny"), (at(10, 0, day=9), "deny")],
    ids=["opening-minute", "minute-before-opening", "last-minute", "closing-minute", "saturday"],
)
def test_student_hours_boundaries(door, db_session, chain, student, wallet_credentials, moment, decision):
    app.dependency_overrides[utc_now] = lambda: moment
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert response.json()["decision"] == decision, response.json()
    if decision == "deny":
        assert "outside lab hours for the student role" in response.json()["reason"]


def test_a_role_without_hours_is_denied(door, db_session, chain, student, wallet_credentials):
    visitor = credential(chain, "permission", student.address, accessRole="visitor")
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2] + [visitor])
    assert_denied(response, "outside lab hours for the visitor role")


def test_another_role_keeps_its_own_hours(door, db_session, chain, student, wallet_credentials):
    app.dependency_overrides[utc_now] = lambda: at(23, 0, day=9)
    assistant = credential(chain, "permission", student.address, accessRole="assistant")
    response, _ = tap(door, db_session, chain, student, wallet_credentials[:2] + [assistant])
    assert response.json()["decision"] == "allow"


def test_daylight_saving_days_against_lab_hours(chain):
    view = ChainView(RPC, chain["deployment"])
    from app.hours import lab_weekday_minute

    def allowed(role, moment):
        return view.is_within_hours("lab-dst", role, *lab_weekday_minute(moment))

    # fall back: 01:30 happens twice and both are inside 01:00 to 02:00
    assert allowed("night", datetime(2027, 11, 7, 6, 30, tzinfo=UTC))
    assert allowed("night", datetime(2027, 11, 7, 7, 30, tzinfo=UTC))
    # spring forward: 02:00 to 02:59 never happens, so the 02:00 to 03:00 window never opens that day
    day = datetime(2027, 3, 14, 5, 0, tzinfo=UTC)
    assert not any(allowed("early", day + timedelta(minutes=m)) for m in range(0, 6 * 60, 15))
    # a normal sunday does open it
    assert allowed("early", datetime(2027, 3, 21, 7, 30, tzinfo=UTC))


# fail closed


def test_an_unreachable_chain_denies_and_logs(door, db_session, chain, student, wallet_credentials):
    def down():
        raise ChainUnavailable("node stopped")

    app.dependency_overrides[chain_opener] = lambda: down
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "chain unavailable")
    assert latest_attempt(db_session).reason == "chain unavailable"


def test_a_chain_failure_in_the_middle_denies(door, db_session, chain, student, wallet_credentials):
    class FailingView(ChainView):
        def is_revoked(self, issuer, credential_hash):
            raise ChainUnavailable("lost connection")

    app.dependency_overrides[chain_opener] = lambda: (lambda: FailingView(RPC, chain["deployment"]))
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "chain unavailable")


def test_a_wrong_deployment_file_denies(door, db_session, chain, student, wallet_credentials):
    stale = Deployment(address=chain["deployment"].address, chain_id=chain["deployment"].chain_id, salt="0x" + "a5" * 32)
    app.dependency_overrides[chain_opener] = lambda: (lambda: ChainView(RPC, stale))
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "chain unavailable")


def test_an_unreachable_database_denies_with_503(broken_db_client, chain, student, wallet_credentials):
    app.dependency_overrides[utc_now] = lambda: NOW
    app.dependency_overrides[chain_opener] = lambda: (lambda: ChainView(RPC, chain["deployment"]))
    nonce = "0x" + "ef" * 32
    body = {"lab_id": LAB, "student_id": STUDENT_ID, "holder": student.address, "nonce": nonce,
            "signature": door_signature(chain, student, nonce), "credentials": wallet_credentials}
    response = broken_db_client.post("/access/check", json=body)
    assert response.status_code == 503
    assert response.json() == {"decision": "deny", "reason": "attempt could not be logged"}


# review follow-ups: malformed input, identity flag, deadlines, races


def post_raw(door, raw: bytes):
    return door.post("/access/check", content=raw, headers={"content-type": "application/json"})


@pytest.mark.parametrize(
    "raw, reason",
    [
        (b"this is not json", "malformed request"),
        (b"[1, 2, 3]", "malformed request"),
        (b'{"student_id": "TEST-0001"}', "missing or invalid lab id"),
        (b'{"lab_id": 101}', "missing or invalid lab id"),
        (b'{"pad": "' + b"x" * (70 * 1024) + b'"}', "request too large"),
    ],
    ids=["not-json", "json-list", "no-lab", "lab-not-text", "too-large"],
)
def test_unreadable_taps_are_logged_without_a_lab(door, db_session, raw, reason):
    response = post_raw(door, raw)
    assert_denied(response, reason)
    row = latest_attempt(db_session)
    assert (row.decision, row.lab_id, row.identity_verified) == ("deny", None, False)
    # nothing from the request is echoed back
    assert set(response.json()) == {"decision", "reason", "attempt_id", "audit"}


def test_credentials_of_the_wrong_shape_are_logged(door, db_session, chain, student):
    response, _ = tap(door, db_session, chain, student, {"not": "a list"})
    assert_denied(response, "all three credentials are required")
    assert latest_attempt(db_session).lab_id == LAB


def test_a_fourth_credential_is_denied(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials + [{"junk": True}])
    assert_denied(response, "all three credentials are required")


def test_the_log_marks_whether_the_wallet_was_verified(door, db_session, chain, student, wallet_credentials):
    tap(door, db_session, chain, student, wallet_credentials)
    assert latest_attempt(db_session).identity_verified is True
    tap(door, db_session, chain, student, wallet_credentials, sign=False)
    assert latest_attempt(db_session).identity_verified is False
    nonce = create_challenge(db_session, LAB).nonce
    tap(door, db_session, chain, student, wallet_credentials, nonce=nonce,
        signature=door_signature(chain, Account.create(), nonce, holder=student.address))
    row = latest_attempt(db_session)
    assert (row.identity_verified, row.wallet_address) == (False, student.address)


def test_an_unexpected_error_denies_and_logs(door, db_session, chain, student, wallet_credentials):
    class BrokenView(ChainView):
        def is_authorized_issuer(self, issuer, type_id):
            raise RuntimeError("bug")

    app.dependency_overrides[chain_opener] = lambda: (lambda: BrokenView(RPC, chain["deployment"]))
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "the check could not complete")
    assert latest_attempt(db_session).reason == "the check could not complete"


def test_a_chain_reset_during_the_check_denies(door, db_session, chain, student, wallet_credentials):
    class ResetView(ChainView):
        def confirm_unchanged(self):
            raise ChainUnavailable("the chain changed during the check")

    app.dependency_overrides[chain_opener] = lambda: (lambda: ResetView(RPC, chain["deployment"]))
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "chain unavailable")


def test_a_removed_issuer_is_denied(door, db_session, chain, student, wallet_credentials):
    w3, contract = chain["w3"], chain["contract"]
    a = w3.eth.accounts
    extra = Account.create()
    for admin in (a[0], a[1]):
        send(w3, contract.functions.addIssuer(extra.address, 0), admin)
    from_extra = credential(chain, "enrollment", student.address, signer=extra)
    assert tap(door, db_session, chain, student, [from_extra] + wallet_credentials[1:])[0].json()["decision"] == "allow"
    for admin in (a[0], a[1]):
        send(w3, contract.functions.removeIssuer(extra.address), admin)
    response, _ = tap(door, db_session, chain, student, [from_extra] + wallet_credentials[1:])
    assert_denied(response, "not an active enrollment issuer")


def test_a_hanging_chain_denies_within_the_deadline(door, db_session, chain, student, wallet_credentials):
    import threading

    # a server that accepts connections and never answers
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    held = []
    stop = threading.Event()

    def accept():
        server.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(server.accept()[0])
            except OSError:
                pass

    worker = threading.Thread(target=accept, daemon=True)
    worker.start()
    hanging = f"http://127.0.0.1:{server.getsockname()[1]}"
    app.dependency_overrides[chain_opener] = lambda: (lambda: ChainView(hanging, chain["deployment"], timeout=0.5, budget=2))
    try:
        started = time.monotonic()
        response, _ = tap(door, db_session, chain, student, wallet_credentials)
        elapsed = time.monotonic() - started
    finally:
        stop.set()
        worker.join()
        for conn in held:
            conn.close()
        server.close()
    assert_denied(response, "chain unavailable")
    assert elapsed < 5


def test_a_challenge_that_expires_during_the_check_denies(door, db_session, chain, student, wallet_credentials, monkeypatch):
    import app.access as access_module

    monkeypatch.setattr(access_module, "challenge_still_valid", lambda db, challenge_id: False)
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(response, "challenge expired during the check")


def test_challenge_still_valid_uses_the_real_clock(db_session):
    from sqlalchemy import text

    from app.challenges import challenge_still_valid

    fresh = create_challenge(db_session, LAB)
    assert challenge_still_valid(db_session, fresh.id) is True
    old_id = db_session.execute(text(
        "INSERT INTO challenges (nonce, lab_id, created_at, expires_at) "
        "VALUES (:n, 'lab-101', now() - interval '40 seconds', now() - interval '10 seconds') RETURNING id"
    ), {"n": "0x" + "9" * 64}).scalar_one()
    assert challenge_still_valid(db_session, old_id) is False
    assert challenge_still_valid(db_session, 10**12) is False


def test_two_simultaneous_taps_on_one_challenge_let_only_one_through(engine, chain, student, wallet_credentials):
    import threading

    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from app.access import handle_tap
    from app.models import Challenge

    # real commits on separate connections, cleaned up afterwards
    with Session(engine) as setup:
        nonce = create_challenge(setup, LAB).nonce
    raw = json.dumps({
        "lab_id": LAB, "student_id": STUDENT_ID, "holder": student.address, "nonce": nonce,
        "signature": door_signature(chain, student, nonce), "credentials": wallet_credentials,
    }).encode()
    barrier = threading.Barrier(2)
    results = []

    def run():
        with Session(engine) as session:
            barrier.wait()
            recorder = Recorder(RPC, chain["deployment"], chain["recorder"])
            results.append(json.loads(handle_tap(raw, session, NOW, lambda: ChainView(RPC, chain["deployment"]), recorder).body))

    threads = [threading.Thread(target=run) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        decisions = sorted(r["decision"] for r in results)
        assert decisions == ["allow", "deny"], results
        assert [r["reason"] for r in results if r["decision"] == "deny"] == ["challenge already used"]
        # the losing tap is audited on chain too
        assert [r["audit"] for r in results] == ["confirmed", "confirmed"]
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(AccessAttempt).where(AccessAttempt.id.in_([r["attempt_id"] for r in results])))
            cleanup.execute(delete(Challenge).where(Challenge.nonce == nonce))
            cleanup.commit()



# step 8b: audit hashes on chain


def test_an_allowed_tap_is_confirmed_on_chain(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    body = response.json()
    assert (body["decision"], body["audit"]) == ("allow", "confirmed")
    row = latest_attempt(db_session)
    assert row.audit_status == "confirmed" and row.audit_tx_hash.startswith("0x")
    assert row.audit_hash == audit_hash(row)
    assert read_audit_hash(RPC, chain["deployment"], audit_key(row.audit_salt)) == row.audit_hash


def test_a_denied_tap_is_also_audited(door, db_session, chain, student, wallet_credentials):
    response, _ = tap(door, db_session, chain, student, wallet_credentials, sign=False)
    assert (response.json()["decision"], response.json()["audit"]) == ("deny", "confirmed")
    row = latest_attempt(db_session)
    assert read_audit_hash(RPC, chain["deployment"], audit_key(row.audit_salt)) == row.audit_hash


def test_every_attempt_gets_its_own_salt(door, db_session, chain, student, wallet_credentials):
    tap(door, db_session, chain, student, wallet_credentials, sign=False)
    first = latest_attempt(db_session).audit_salt
    tap(door, db_session, chain, student, wallet_credentials, sign=False)
    assert latest_attempt(db_session).audit_salt != first


def test_no_unlocked_recorder_turns_an_allow_into_a_deny(door, db_session, chain, student, wallet_credentials):
    app.dependency_overrides[get_recorder] = lambda: None
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    body = response.json()
    assert (body["decision"], body["audit"]) == ("deny", "failed")
    assert "door stays locked" in body["reason"]
    row = latest_attempt(db_session)
    # the row keeps what the checks found, and shows the audit failed
    assert (row.decision, row.audit_status) == ("allow", "failed")


def test_a_key_that_is_not_the_registered_recorder_denies(door, db_session, chain, student, wallet_credentials):
    w3 = chain["w3"]
    stranger = Account.create()
    w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction({"from": w3.eth.accounts[0], "to": stranger.address, "value": 10**17}))
    app.dependency_overrides[get_recorder] = lambda: Recorder(RPC, chain["deployment"], stranger)
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert (response.json()["decision"], response.json()["audit"]) == ("deny", "failed")


def test_an_unreachable_chain_at_audit_time_denies(door, db_session, chain, student, wallet_credentials):
    app.dependency_overrides[get_recorder] = lambda: Recorder("http://127.0.0.1:8599", chain["deployment"], chain["recorder"])
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert (response.json()["decision"], response.json()["audit"]) == ("deny", "failed")


def test_an_attempt_id_cannot_be_recorded_twice(chain):
    recorder = Recorder(RPC, chain["deployment"], chain["recorder"])
    recorder.record(10**9, "0x" + "11" * 32)
    from app.audit import AuditUnavailable

    with pytest.raises(AuditUnavailable):
        recorder.record(10**9, "0x" + "22" * 32)
    assert read_audit_hash(RPC, chain["deployment"], 10**9) == "0x" + "11" * 32


@pytest.fixture
def admin_client(door, db_session):
    from app.models import StaffAccount
    from app.passwords import hash_password

    db_session.add(StaffAccount(username="audit_ada", role="admin", password_hash=hash_password("audit-admin-password")))
    db_session.commit()
    assert door.post("/auth/login", json={"username": "audit_ada", "password": "audit-admin-password"}).status_code == 200
    return door


def test_an_untouched_attempt_checks_out_as_intact(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    report = admin_client.get(f"/admin/audit/{response.json()['attempt_id']}").json()
    assert report["verdict"] == "intact"
    assert report["recomputed_hash"] == report["stored_hash"] == report["on_chain_hash"]


@pytest.mark.parametrize(
    "column, value",
    [("reason", "all checks passed, nothing to see"), ("decision", "deny"), ("student_id", "TEST-0002"),
     ("wallet_address", "0x" + "ab" * 20), ("attempted_at", "2027-01-06T17:00:00Z"), ("lab_id", "lab-202"),
     ("identity_verified", False), ("challenge_id", None), ("audit_salt", "0x" + "cd" * 32)],
)
def test_an_edited_row_is_detected(admin_client, db_session, chain, student, wallet_credentials, monkeypatch, column, value):
    from sqlalchemy import text

    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    attempt_id = response.json()["attempt_id"]
    db_session.execute(text(f"UPDATE access_attempts SET {column} = :v WHERE id = :id"), {"v": value, "id": attempt_id})
    db_session.expire_all()
    assert admin_client.get(f"/admin/audit/{attempt_id}").json()["verdict"] == "tampered"


def test_an_edited_row_with_a_rewritten_hash_is_detected(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    attempt_id = response.json()["attempt_id"]
    row = db_session.get(AccessAttempt, attempt_id)
    # the attacker changes the row and also recomputes the stored hash, but cannot change the chain
    row.reason = "rewritten"
    row.audit_hash = audit_hash(row)
    db_session.commit()
    report = admin_client.get(f"/admin/audit/{attempt_id}").json()
    assert report["verdict"] == "tampered"
    assert report["recomputed_hash"] == report["stored_hash"] != report["on_chain_hash"]


def test_an_attempt_that_never_reached_the_chain_is_reported(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    app.dependency_overrides[get_recorder] = lambda: None
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    assert admin_client.get(f"/admin/audit/{response.json()['attempt_id']}").json()["verdict"] == "not on chain"


def test_the_audit_check_is_for_admins_only(door, db_session):
    assert door.get("/admin/audit/1").status_code == 401


def use_test_chain(monkeypatch, chain):
    # the admin endpoint reads the deployment from settings, so point it at the test chain
    import app.audit_admin as audit_admin

    monkeypatch.setattr(audit_admin, "load_deployment", lambda path: chain["deployment"])
    monkeypatch.setenv("CHAIN_RPC_URL", RPC)



def test_the_report_says_whether_the_door_opened(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    allowed, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    denied, _ = tap(admin_client, db_session, chain, student, wallet_credentials, sign=False)
    assert admin_client.get(f"/admin/audit/{allowed.json()['attempt_id']}").json()["door_opened"] is True
    assert admin_client.get(f"/admin/audit/{denied.json()['attempt_id']}").json()["door_opened"] is False


def test_a_row_claiming_a_confirmed_audit_that_is_not_on_chain_is_tampered(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    app.dependency_overrides[get_recorder] = lambda: None
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    row = db_session.get(AccessAttempt, response.json()["attempt_id"])
    row.audit_status = "confirmed"
    db_session.commit()
    report = admin_client.get(f"/admin/audit/{row.id}").json()
    assert (report["verdict"], report["door_opened"]) == ("tampered", False)


def test_the_chain_being_down_is_reported_as_such(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    monkeypatch.setenv("CHAIN_RPC_URL", "http://127.0.0.1:8599")
    assert admin_client.get(f"/admin/audit/{response.json()['attempt_id']}").json()["verdict"] == "chain unavailable"


def test_the_sweep_finds_a_deleted_row(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    kept, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    gone, _ = tap(admin_client, db_session, chain, student, wallet_credentials, sign=False)
    gone_row = db_session.get(AccessAttempt, gone.json()["attempt_id"])
    gone_key = hex(audit_key(gone_row.audit_salt))
    report = admin_client.get("/admin/audit").json()
    assert kept.json()["attempt_id"] in report["intact"] and gone_key not in report["chain_entries_without_a_row"]
    db_session.delete(gone_row)
    db_session.commit()
    report = admin_client.get("/admin/audit").json()
    assert gone_key in report["chain_entries_without_a_row"]
    assert report["clean"] is False


def test_the_sweep_lists_tampered_rows(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    row = db_session.get(AccessAttempt, response.json()["attempt_id"])
    row.reason = "edited"
    db_session.commit()
    assert row.id in admin_client.get("/admin/audit").json()["tampered"]


def test_a_failed_final_save_denies_and_reports_the_outcome_as_unknown(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    real_commit = db_session.commit
    calls = []

    def commit_then_fail():
        calls.append(True)
        # the first commit logs the attempt, the second would save the final result
        if len(calls) == 2:
            raise RuntimeError("database dropped")
        return real_commit()

    # the challenge is made first, so only the endpoint's own commits are counted
    nonce = create_challenge(db_session, LAB).nonce
    monkeypatch.setattr(db_session, "commit", commit_then_fail)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials, nonce=nonce)
    monkeypatch.setattr(db_session, "commit", real_commit)
    body = response.json()
    assert body["decision"] == "deny" and "could not be saved" in body["reason"]
    row = latest_attempt(db_session)
    assert (row.audit_status, row.door_result) == ("pending", None)
    # the hash did reach the chain, yet no final result was saved, so nothing is claimed
    report = admin_client.get(f"/admin/audit/{row.id}").json()
    assert (report["verdict"], report["outcome"], report["door_opened"]) == ("intact", "unknown", None)

    # reconciling or editing the audit status afterwards never turns this into an unlock
    row.audit_status = "confirmed"
    db_session.commit()
    report = admin_client.get(f"/admin/audit/{row.id}").json()
    assert (report["outcome"], report["door_opened"]) == ("unknown", None)
    assert row.id in admin_client.get("/admin/audit").json()["outcome_unknown"]


def test_a_challenge_that_expires_during_the_audit_keeps_the_door_locked(door, db_session, chain, student, wallet_credentials, monkeypatch):
    import app.access as access_module

    answers = iter([True, False])
    monkeypatch.setattr(access_module, "challenge_still_valid", lambda db, challenge_id: next(answers))
    response, _ = tap(door, db_session, chain, student, wallet_credentials)
    body = response.json()
    assert (body["decision"], body["audit"]) == ("deny", "confirmed")
    assert "expired while the audit was recorded" in body["reason"]
    # checks passed and the audit is confirmed and intact, yet the saved result is denied
    row = latest_attempt(db_session)
    assert (row.decision, row.audit_status, row.door_result) == ("allow", "confirmed", "denied")


def test_a_hash_that_does_not_read_back_is_refused(chain, monkeypatch):
    import app.audit as audit_module
    from app.audit import AuditUnavailable

    real_contract = audit_module._contract

    def contract_with_wrong_readback(*args, **kwargs):
        w3, contract = real_contract(*args, **kwargs)

        class Functions:
            def __getattr__(self, name):
                if name == "auditHashOf":
                    return lambda key: type("Call", (), {"call": lambda self: bytes(32)})()
                return getattr(contract.functions, name)

        class Proxy:
            functions = Functions()

        return w3, Proxy()

    monkeypatch.setattr(audit_module, "_contract", contract_with_wrong_readback)
    with pytest.raises(AuditUnavailable, match="does not match"):
        Recorder(RPC, chain["deployment"], chain["recorder"]).record(10**10, "0x" + "33" * 32)


def test_database_ids_restarting_do_not_collide_on_chain(door, db_session, chain, student, wallet_credentials):
    from sqlalchemy import text

    first, _ = tap(door, db_session, chain, student, wallet_credentials, sign=False)
    reused_id = first.json()["attempt_id"]
    # as after a database reset: the row is gone and its id comes round again
    db_session.execute(text("DELETE FROM access_attempts WHERE id = :id"), {"id": reused_id})
    db_session.execute(text(f"ALTER TABLE access_attempts ALTER COLUMN id RESTART WITH {reused_id}"))
    second, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert second.json()["attempt_id"] == reused_id
    assert (second.json()["decision"], second.json()["audit"]) == ("allow", "confirmed")



def test_an_audit_confirmed_after_expiry_is_reported_as_denied(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    import app.access as access_module

    use_test_chain(monkeypatch, chain)
    answers = iter([True, False])
    monkeypatch.setattr(access_module, "challenge_still_valid", lambda db, challenge_id: next(answers))
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    report = admin_client.get(f"/admin/audit/{response.json()['attempt_id']}").json()
    assert (report["verdict"], report["audit_status"], report["outcome"], report["door_opened"]) == ("intact", "confirmed", "denied", False)


def test_the_saved_result_matches_every_answer(door, db_session, chain, student, wallet_credentials):
    allowed, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert (allowed.json()["decision"], latest_attempt(db_session).door_result) == ("allow", "unlocked")
    denied, _ = tap(door, db_session, chain, student, wallet_credentials, sign=False)
    assert (denied.json()["decision"], latest_attempt(db_session).door_result) == ("deny", "denied")
    app.dependency_overrides[get_recorder] = lambda: None
    no_audit, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert (no_audit.json()["decision"], latest_attempt(db_session).door_result) == ("deny", "denied")


@pytest.mark.parametrize("case", ["checks-denied", "audit-failed"])
def test_editing_the_saved_result_to_unlocked_is_reported_inconsistent(admin_client, db_session, chain, student, wallet_credentials, monkeypatch, case):
    use_test_chain(monkeypatch, chain)
    if case == "audit-failed":
        app.dependency_overrides[get_recorder] = lambda: None
        response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    else:
        response, _ = tap(admin_client, db_session, chain, student, wallet_credentials, sign=False)
    row = db_session.get(AccessAttempt, response.json()["attempt_id"])
    row.door_result = "unlocked"
    db_session.commit()
    report = admin_client.get(f"/admin/audit/{row.id}").json()
    assert (report["outcome"], report["door_opened"]) == ("inconsistent", False)
    sweep = admin_client.get("/admin/audit").json()
    assert row.id in sweep["outcome_inconsistent"] and sweep["clean"] is False


def test_an_unlock_cannot_be_confirmed_while_the_chain_is_down(admin_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    monkeypatch.setenv("CHAIN_RPC_URL", "http://127.0.0.1:8599")
    report = admin_client.get(f"/admin/audit/{response.json()['attempt_id']}").json()
    assert (report["verdict"], report["outcome"], report["door_opened"]) == ("chain unavailable", "unverified", None)


# step 9: revocation takes effect only once confirmed


def fund_issuer(chain, issuer_name):
    w3, issuer = chain["w3"], chain["issuers"][issuer_name]
    w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction({"from": w3.eth.accounts[0], "to": issuer.address, "value": 10**17}))


def send_revoke(chain, issuer_name, credential_hash, wait=True):
    w3, issuer = chain["w3"], chain["issuers"][issuer_name]
    if wait:
        fund_issuer(chain, issuer_name)
    tx = chain["contract"].functions.revoke(credential_hash).build_transaction(
        {"from": issuer.address, "nonce": w3.eth.get_transaction_count(issuer.address, "pending"), "chainId": w3.eth.chain_id, "gas": 200_000}
    )
    tx_hash = w3.eth.send_raw_transaction(issuer.sign_transaction(tx).raw_transaction)
    if wait:
        assert w3.eth.wait_for_transaction_receipt(tx_hash).status == 1
    return tx_hash


def status_of(client, document):
    return client.post("/credentials/status", json=document)


def test_a_revocation_counts_only_once_it_is_mined(admin_client, db_session, chain, student, wallet_credentials):
    w3 = chain["w3"]
    safety_credential = wallet_credentials[1]
    assert status_of(admin_client, safety_credential).json()["status"] == "valid"
    # gas first, while blocks are still mined straight away
    fund_issuer(chain, "safety")
    w3.provider.make_request("evm_setAutomine", [False])
    try:
        send_revoke(chain, "safety", safety_credential["credentialHash"], wait=False)
        # sent but not in any block: the portal and the door still see it as not revoked
        assert status_of(admin_client, safety_credential).json()["status"] == "valid"
        view = ChainView(RPC, chain["deployment"])
        assert view.is_revoked(chain["issuers"]["safety"].address, safety_credential["credentialHash"]) is False
        w3.provider.make_request("evm_mine", [])
    finally:
        w3.provider.make_request("evm_setAutomine", [True])
    # once mined, both report it
    body = status_of(admin_client, safety_credential).json()
    assert (body["status"], body["revoked"]) == ("revoked", True)
    response, _ = tap(admin_client, db_session, chain, student, wallet_credentials)
    assert_denied(response, "safety training credential has been revoked")


def test_the_next_tap_after_a_confirmed_revocation_is_denied(door, db_session, chain, student, wallet_credentials):
    first, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert first.json()["decision"] == "allow"
    send_revoke(chain, "permission", wallet_credentials[2]["credentialHash"])
    second, _ = tap(door, db_session, chain, student, wallet_credentials)
    assert_denied(second, "lab permission credential has been revoked")
    assert latest_attempt(db_session).door_result == "denied"


def test_status_reports_an_inactive_issuer_and_dates(admin_client, chain, student):
    expired = credential(chain, "enrollment", student.address, valid_from=int(NOW.timestamp()) - 40 * DAY, valid_until=int(NOW.timestamp()) - 1)
    assert status_of(admin_client, expired).json()["status"] == "expired"
    later = credential(chain, "enrollment", student.address, valid_from=int(NOW.timestamp()) + DAY, valid_until=int(NOW.timestamp()) + 2 * DAY)
    assert status_of(admin_client, later).json()["status"] == "not yet valid"
    stranger = credential(chain, "enrollment", student.address, signer=Account.create())
    assert status_of(admin_client, stranger).json()["status"] == "issuer inactive"


def test_status_refuses_a_credential_for_another_deployment(admin_client, chain, student):
    old = credential(chain, "enrollment", student.address, domain=dict(chain["domain"], salt="0x" + "a5" * 32))
    assert status_of(admin_client, old).json()["status"] == "invalid"


def test_status_is_unknown_when_the_chain_is_down(admin_client, chain, wallet_credentials):
    def down():
        raise ChainUnavailable("node stopped")

    app.dependency_overrides[chain_opener] = lambda: down
    response = status_of(admin_client, wallet_credentials[0])
    assert response.status_code == 503
    assert response.json()["status"] == "unknown"


def test_status_is_for_signed_in_staff_only(door, wallet_credentials):
    assert status_of(door, wallet_credentials[0]).status_code == 401


def test_status_refuses_a_body_that_is_not_a_credential(admin_client):
    assert admin_client.post("/credentials/status", json=[1, 2]).status_code == 422
    assert admin_client.post("/credentials/status", json={"format": "something"}).json()["status"] == "invalid"


# step 10a: the domain the browser wallet signs on


def test_the_deployment_domain_is_public_and_matches_the_contract(door, chain):
    from app.credentials import DOOR_CHALLENGE_TYPES, TYPE_IDS

    response = door.get("/deployment")
    assert response.status_code == 200
    body = response.json()
    assert body["domain"] == chain["domain"]
    # the browser gets the backend's own definitions, so there is no third copy to drift
    assert body["credential_types"] == TYPES
    assert body["type_ids"] == TYPE_IDS
    assert body["door_challenge_types"] == DOOR_CHALLENGE_TYPES


def test_the_deployment_domain_is_unavailable_when_the_chain_is_down(door):
    def down():
        raise ChainUnavailable("node stopped")

    app.dependency_overrides[chain_opener] = lambda: down
    assert door.get("/deployment").status_code == 503


def test_the_deployment_domain_is_refused_for_a_stale_deployment_file(door, chain):
    stale = Deployment(address=chain["deployment"].address, chain_id=chain["deployment"].chain_id, salt="0x" + "a5" * 32)
    app.dependency_overrides[chain_opener] = lambda: (lambda: ChainView(RPC, stale))
    assert door.get("/deployment").status_code == 503


# step 10b: the staff activity log


@pytest.fixture
def issuer_client(door, db_session):
    from app.models import StaffAccount
    from app.passwords import hash_password

    db_session.add(StaffAccount(username="log_ivy", role="issuer", issuer_type="safety_training", password_hash=hash_password("log-issuer-password")))
    db_session.commit()
    assert door.post("/auth/login", json={"username": "log_ivy", "password": "log-issuer-password"}).status_code == 200
    return door


def test_the_activity_log_needs_a_staff_session(door):
    assert door.get("/staff/attempts").status_code == 401


def test_the_activity_log_shows_outcomes_checked_against_the_chain(issuer_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    allowed, _ = tap(issuer_client, db_session, chain, student, wallet_credentials)
    denied, _ = tap(issuer_client, db_session, chain, student, wallet_credentials, sign=False)
    body = issuer_client.get("/staff/attempts").json()
    assert body["chain_checked"] is True
    rows = {r["id"]: r for r in body["attempts"]}
    a, d = rows[allowed.json()["attempt_id"]], rows[denied.json()["attempt_id"]]
    assert (a["outcome"], a["door_opened"], a["audit_status"], a["verdict"]) == ("unlocked", True, "confirmed", "intact")
    assert (d["outcome"], d["door_opened"], d["reason"]) == ("denied", False, "no challenge signature, a test id alone never opens the door")
    # newest first
    assert body["attempts"][0]["id"] == denied.json()["attempt_id"]


def test_the_activity_log_never_shows_an_unverified_unlock(issuer_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    allowed, _ = tap(issuer_client, db_session, chain, student, wallet_credentials)
    monkeypatch.setenv("CHAIN_RPC_URL", "http://127.0.0.1:8599")
    body = issuer_client.get("/staff/attempts").json()
    row = next(r for r in body["attempts"] if r["id"] == allowed.json()["attempt_id"])
    assert body["chain_checked"] is False
    assert (row["outcome"], row["door_opened"]) == ("unverified", None)


def test_the_activity_log_flags_an_edited_unlock(issuer_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    denied, _ = tap(issuer_client, db_session, chain, student, wallet_credentials, sign=False)
    row = db_session.get(AccessAttempt, denied.json()["attempt_id"])
    row.door_result = "unlocked"
    db_session.commit()
    shown = next(r for r in issuer_client.get("/staff/attempts").json()["attempts"] if r["id"] == row.id)
    assert (shown["outcome"], shown["door_opened"]) == ("inconsistent", False)


def test_the_activity_log_limit_is_bounded(issuer_client):
    assert issuer_client.get("/staff/attempts?limit=0").status_code == 422
    assert issuer_client.get("/staff/attempts?limit=201").status_code == 422


def test_an_issuer_cannot_use_the_admin_audit_endpoints(issuer_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    response, _ = tap(issuer_client, db_session, chain, student, wallet_credentials)
    single = issuer_client.get(f"/admin/audit/{response.json()['attempt_id']}")
    assert (single.status_code, single.json()["detail"]) == (403, "admins only")
    assert issuer_client.get("/admin/audit").status_code == 403


def test_the_activity_log_is_refused_after_logout(issuer_client):
    assert issuer_client.get("/staff/attempts").status_code == 200
    assert issuer_client.post("/auth/logout").status_code == 204
    assert issuer_client.get("/staff/attempts").status_code == 401


def test_the_activity_log_shows_a_row_with_no_saved_result_as_unknown(issuer_client, db_session, chain, student, wallet_credentials, monkeypatch):
    use_test_chain(monkeypatch, chain)
    allowed, _ = tap(issuer_client, db_session, chain, student, wallet_credentials)
    row = db_session.get(AccessAttempt, allowed.json()["attempt_id"])
    row.door_result = None
    db_session.commit()
    shown = next(r for r in issuer_client.get("/staff/attempts").json()["attempts"] if r["id"] == row.id)
    # the raw decision stays allow, the door state does not
    assert (shown["decision"], shown["outcome"], shown["door_opened"]) == ("allow", "unknown", None)


# door status: live indicators for the demo page, read-only and public


@pytest.fixture
def door_status(door):
    from app.door_status import RateLimiter, get_limiter

    # a fresh limit per test, so earlier tests never use it up
    limiter = RateLimiter(1000, 10.0)
    app.dependency_overrides[get_limiter] = lambda: limiter
    return door


def ask_status(client, credentials, lab=LAB):
    return client.post("/door/status", json={"lab_id": lab, "credentials": credentials})


def set_hours(chain, lab, role, days, open_minute, close_minute):
    w3, contract = chain["w3"], chain["contract"]
    for admin in w3.eth.accounts[:2]:
        send(w3, contract.functions.setSchedule(Web3.keccak(text=lab), Web3.keccak(text=role), days, open_minute, close_minute), admin)


def count_rows(db_session):
    from app.models import Challenge

    return len(db_session.scalars(select(AccessAttempt)).all()), len(db_session.scalars(select(Challenge)).all())


def test_door_status_reports_valid_credentials_the_lab_clock_and_todays_hours(door_status, chain, wallet_credentials):
    response = ask_status(door_status, wallet_credentials)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [c["status"] for c in body["credentials"]] == ["valid", "valid", "valid"]
    assert [c["credential_type"] for c in body["credentials"]] == ["enrollment", "safety_training", "lab_permission"]
    # the backend's clock in chicago, wednesday 10:00 in winter
    assert (body["now"], body["timezone"], body["weekday"]) == ("2027-01-06T10:00:00-06:00", "America/Chicago", "Wednesday")
    assert body["permission"] == {"lab_id": LAB, "role": "student", "matches_lab": True}
    assert body["hours"] == {"status": "within", "schedule": {
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"], "open": "08:00", "close": "18:00", "open_today": True}}


def test_door_status_answers_only_what_the_indicators_need(door_status, wallet_credentials):
    body = ask_status(door_status, wallet_credentials).json()
    assert set(body) == {"now", "timezone", "weekday", "lab_id", "as_of_block", "credentials", "permission", "hours"}
    # no issuer, holder or student details come back
    assert all(set(c) == {"credential_type", "status"} for c in body["credentials"])
    assert "TEST-0001" not in json.dumps(body)


def test_door_status_shows_a_confirmed_revocation_without_a_tap_and_writes_nothing(door_status, db_session, chain, wallet_credentials):
    before = count_rows(db_session)
    assert ask_status(door_status, wallet_credentials).json()["credentials"][1]["status"] == "valid"
    send_revoke(chain, "safety", wallet_credentials[1]["credentialHash"])
    body = ask_status(door_status, wallet_credentials).json()
    assert [c["status"] for c in body["credentials"]] == ["valid", "revoked", "valid"]
    # polling never makes challenges or attempt rows
    assert count_rows(db_session) == before


def test_door_status_labels_expired_not_yet_valid_inactive_and_invalid(door_status, chain, student):
    now = int(NOW.timestamp())
    documents = [
        credential(chain, "enrollment", student.address, valid_from=now - 40 * DAY, valid_until=now - 1),
        credential(chain, "safety", student.address, valid_from=now + DAY, valid_until=now + 2 * DAY),
        credential(chain, "permission", student.address, signer=Account.create()),
    ]
    statuses = [c["status"] for c in ask_status(door_status, documents).json()["credentials"]]
    assert statuses == ["expired", "not yet valid", "issuer inactive"]
    old = credential(chain, "enrollment", student.address, domain=dict(chain["domain"], salt="0x" + "a5" * 32))
    body = ask_status(door_status, [old]).json()
    assert body["credentials"] == [{"credential_type": None, "status": "invalid"}]
    assert body["permission"] is None and body["hours"]["status"] == "no permission"


def test_door_status_is_outside_hours_after_closing_time(door_status, wallet_credentials):
    # wednesday 20:00 in chicago, after the student hours end at 18:00
    app.dependency_overrides[utc_now] = lambda: datetime(2027, 1, 7, 2, 0, tzinfo=UTC)
    hours = ask_status(door_status, wallet_credentials).json()["hours"]
    assert hours["status"] == "outside"
    assert hours["schedule"]["open_today"] is True


def test_door_status_reports_no_schedule_for_a_role_without_hours(door_status, chain, student):
    documents = [credential(chain, "permission", student.address, accessRole="visitor")]
    assert ask_status(door_status, documents).json()["hours"] == {"status": "no schedule", "schedule": None}


def test_door_status_flags_a_permission_for_another_lab(door_status, wallet_credentials):
    body = ask_status(door_status, wallet_credentials, lab="lab-202").json()
    assert body["permission"] == {"lab_id": LAB, "role": "student", "matches_lab": False}


def test_door_status_is_unavailable_when_the_chain_is_down(door_status, wallet_credentials):
    def down():
        raise ChainUnavailable("node stopped")

    app.dependency_overrides[chain_opener] = lambda: down
    response = ask_status(door_status, wallet_credentials)
    assert response.status_code == 503
    body = response.json()
    # the clock still shows, but no credential or hours state is given
    assert body["timezone"] == "America/Chicago" and "credentials" not in body and "hours" not in body


def test_door_status_needs_no_staff_session_while_credential_status_does(door_status, wallet_credentials):
    assert ask_status(door_status, wallet_credentials).status_code == 200
    assert door_status.post("/credentials/status", json=wallet_credentials[0]).status_code == 401


@pytest.mark.parametrize("body, reason", [
    ({"lab_id": "Lab 101", "credentials": []}, "missing or invalid lab id"),
    ({"credentials": []}, "missing or invalid lab id"),
    ({"lab_id": LAB, "credentials": [{}, {}, {}, {}]}, "send at most three credentials"),
    ({"lab_id": LAB, "credentials": "nope"}, "send at most three credentials"),
    ([1, 2], "malformed request"),
])
def test_door_status_refuses_malformed_requests(door_status, body, reason):
    response = door_status.post("/door/status", json=body)
    assert (response.status_code, response.json()["detail"]) == (422, reason)


def test_door_status_refuses_two_credentials_of_one_type(door_status, chain, student):
    documents = [credential(chain, "enrollment", student.address), credential(chain, "enrollment", student.address)]
    assert ask_status(door_status, documents).json()["detail"] == "at most one credential of each type"


def test_door_status_refuses_an_oversized_body(door_status):
    response = door_status.post("/door/status", content=b"{" + b" " * (64 * 1024) + b"}", headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_door_status_limits_how_often_one_client_can_ask(door, wallet_credentials):
    from app.door_status import RateLimiter, get_limiter

    limiter = RateLimiter(2, 60.0)
    app.dependency_overrides[get_limiter] = lambda: limiter
    assert ask_status(door, wallet_credentials).status_code == 200
    assert ask_status(door, wallet_credentials).status_code == 200
    assert ask_status(door, wallet_credentials).status_code == 429


def test_the_closed_demo_lab_denies_for_the_hours_reason(door_status, db_session, chain, student):
    # like contracts/scripts/closed-lab.ts: open every day except today (wednesday) and tomorrow
    set_hours(chain, "lab-closed-demo", "assistant", 0x7F & ~(1 << 2) & ~(1 << 3), 0, 1440)
    documents = [
        credential(chain, "enrollment", student.address),
        credential(chain, "safety", student.address),
        credential(chain, "permission", student.address, labId="lab-closed-demo", accessRole="assistant"),
    ]
    hours = ask_status(door_status, documents, lab="lab-closed-demo").json()["hours"]
    assert (hours["status"], hours["schedule"]["open_today"]) == ("outside", False)
    response, _ = tap(door_status, db_session, chain, student, documents, lab="lab-closed-demo")
    assert_denied(response, "outside lab hours for the assistant role")
    # the same credentials at an open time are allowed, so the denial is only the hours
    app.dependency_overrides[utc_now] = lambda: datetime(2027, 1, 8, 16, 0, tzinfo=UTC)
    allowed, _ = tap(door_status, db_session, chain, student, documents, lab="lab-closed-demo")
    assert allowed.json()["decision"] == "allow", allowed.text


# the always-open demo lab: the real chicago clock and the full checks, only the schedule is wide


def open_lab_credentials(chain, student, lab="lab-open-demo"):
    return [
        credential(chain, "enrollment", student.address),
        credential(chain, "safety", student.address),
        credential(chain, "permission", student.address, labId=lab, accessRole="assistant"),
    ]


@pytest.mark.parametrize("moment, label", [
    # sunday 2027-01-10 in chicago (utc minus 6 in winter)
    (datetime(2027, 1, 10, 6, 0, tzinfo=UTC), "sunday 00:00, midnight"),
    (datetime(2027, 1, 10, 9, 30, tzinfo=UTC), "sunday 03:30, at night"),
    (datetime(2027, 1, 11, 5, 59, tzinfo=UTC), "sunday 23:59, the last minute"),
    (datetime(2027, 1, 6, 6, 0, tzinfo=UTC), "wednesday 00:00"),
])
def test_the_open_demo_lab_allows_at_any_minute(door_status, db_session, chain, student, moment, label):
    # the same schedule start.ps1 sets: every day, 0 to 1440 with the closing minute exclusive
    set_hours(chain, "lab-open-demo", "assistant", 0x7F, 0, 1440)
    app.dependency_overrides[utc_now] = lambda: moment
    documents = open_lab_credentials(chain, student)
    hours = ask_status(door_status, documents, lab="lab-open-demo").json()["hours"]
    assert hours["status"] == "within", label
    assert (hours["schedule"]["open"], hours["schedule"]["close"], len(hours["schedule"]["days"])) == ("00:00", "24:00", 7)
    response, _ = tap(door_status, db_session, chain, student, documents, lab="lab-open-demo")
    assert response.json()["decision"] == "allow", (label, response.text)


def test_the_open_demo_lab_still_denies_revoked_training(door_status, db_session, chain, student):
    set_hours(chain, "lab-open-demo", "assistant", 0x7F, 0, 1440)
    app.dependency_overrides[utc_now] = lambda: datetime(2027, 1, 10, 9, 30, tzinfo=UTC)
    documents = open_lab_credentials(chain, student)
    send_revoke(chain, "safety", documents[1]["credentialHash"])
    response, _ = tap(door_status, db_session, chain, student, documents, lab="lab-open-demo")
    assert_denied(response, "safety training credential has been revoked")


def test_the_open_demo_lab_refuses_a_permission_for_another_lab(door_status, db_session, chain, student):
    set_hours(chain, "lab-open-demo", "assistant", 0x7F, 0, 1440)
    documents = open_lab_credentials(chain, student, lab=LAB)
    response, _ = tap(door_status, db_session, chain, student, documents, lab="lab-open-demo")
    assert_denied(response, "lab permission is for another lab")


def test_the_contract_refuses_hours_past_the_end_of_the_day(chain):
    from web3.exceptions import ContractLogicError

    w3, contract = chain["w3"], chain["contract"]
    with pytest.raises(ContractLogicError):
        contract.functions.setSchedule(Web3.keccak(text="lab-open-demo"), Web3.keccak(text="assistant"), 0x7F, 0, 1441).call({"from": w3.eth.accounts[0]})

def test_closing_at_1439_would_leave_the_last_minute_closed(chain):
    # why the open lab closes at 1440: the closing minute is exclusive
    set_hours(chain, "lab-boundary", "assistant", 0x7F, 0, 1439)
    set_hours(chain, "lab-open-demo", "assistant", 0x7F, 0, 1440)
    view = ChainView(RPC, chain["deployment"])
    assert view.is_within_hours("lab-boundary", "assistant", 6, 1438) is True
    assert view.is_within_hours("lab-boundary", "assistant", 6, 1439) is False
    assert view.is_within_hours("lab-open-demo", "assistant", 6, 1439) is True
    assert view.is_within_hours("lab-open-demo", "assistant", 0, 0) is True