import json
import shutil
import subprocess
from pathlib import Path

import pytest
from eth_account import Account

from issuer_tool.credentials import FORMAT, TYPES, build_message, credential_hash, verify_signature
from tests.conftest import DAY, FIELDS, NOW
from tests.test_credentials import DOMAIN, signed

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
SCRIPT = Path(__file__).resolve().parent / "ethers_check.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None or not (CONTRACTS / "node_modules" / "ethers").exists(),
    reason="needs node on PATH and npm install in contracts/",
)


def run_ethers(mode: str, payload: dict, tmp_path: Path) -> dict:
    data = tmp_path / f"{mode}.json"
    data.write_text(json.dumps(payload), encoding="utf-8")
    result = subprocess.run([NODE, str(SCRIPT), str(CONTRACTS), mode, str(data)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("credential_type", ["enrollment", "safety_training", "lab_permission"])
def test_ethers_recovers_the_python_signer_and_digest(credential_type, tmp_path):
    issuer, document = signed(credential_type)
    out = run_ethers("verify", document, tmp_path)
    assert out["recovered"] == issuer.address
    assert out["hash"] == document["credentialHash"]


def test_python_verifies_an_ethers_signature(tmp_path):
    primary_type, message = build_message(
        "lab_permission",
        issuer=Account.create().address,
        holder=Account.create().address,
        student_id="TEST-0005",
        valid_from=NOW,
        valid_until=NOW + 60 * DAY,
        fields=FIELDS["lab_permission"],
        now=NOW,
    )
    out = run_ethers("sign", {"domain": DOMAIN, "types": {primary_type: TYPES[primary_type]}, "message": message}, tmp_path)
    document = {
        "format": FORMAT,
        "domain": DOMAIN,
        "primaryType": primary_type,
        "types": {primary_type: TYPES[primary_type]},
        "message": out["message"],
        "signature": out["signature"],
        "credentialHash": credential_hash(DOMAIN, primary_type, out["message"]),
    }
    assert verify_signature(document, expected_domain=DOMAIN) == out["address"]


def test_ethers_rejects_a_tampered_credential(tmp_path):
    issuer, document = signed()
    document["message"]["studentId"] = "TEST-0999"
    out = run_ethers("verify", document, tmp_path)
    assert out["recovered"] != issuer.address
