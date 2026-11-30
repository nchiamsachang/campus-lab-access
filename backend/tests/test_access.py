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

from app.access import chain_opener, utc_now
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
        artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
        tx = factory.constructor(
            [a[0], a[1]],
            [issuers["enrollment"].address, issuers["safety"].address, issuers["permission"].address],
            a[5],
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
        yield {"w3": w3, "contract": contract, "issuers": issuers, "deployment": deployment,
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
    assert set(response.json()) == {"decision", "reason", "attempt_id"}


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
            results.append(json.loads(handle_tap(raw, session, NOW, lambda: ChainView(RPC, chain["deployment"])).body))

    threads = [threading.Thread(target=run) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        decisions = sorted(r["decision"] for r in results)
        assert decisions == ["allow", "deny"], results
        assert [r["reason"] for r in results if r["decision"] == "deny"] == ["challenge already used"]
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(AccessAttempt).where(AccessAttempt.id.in_([r["attempt_id"] for r in results])))
            cleanup.execute(delete(Challenge).where(Challenge.nonce == nonce))
            cleanup.commit()
