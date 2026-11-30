import pytest
from eth_account import Account

from issuer_tool import keystore
from issuer_tool.chain import Deployment

# fictional test values only
NOW = 1_800_000_000
DAY = 24 * 60 * 60
DEPLOYMENT = Deployment(address="0x5FbDB2315678afecb367f032d93F642f64180aa3", chain_id=31337, salt="0x" + "5a" * 32)
OTHER_SALT = "0x" + "a5" * 32
PASSWORDS = {
    "department": "dept-test-password-1",
    "safety_office": "safety-test-password-2",
    "faculty_sponsor": "sponsor-test-password-3",
}
FIELDS = {
    "enrollment": {"department": "Computer Science"},
    "safety_training": {"trainingId": "general-lab-safety"},
    "lab_permission": {"labId": "lab-101", "accessRole": "student"},
}


@pytest.fixture(autouse=True)
def fast_kdf(monkeypatch):
    # real keystores use eth-account's slow scrypt default, tests only need a valid file
    monkeypatch.setattr(keystore, "KDF_ITERATIONS", 2**4)


@pytest.fixture
def keys_dir(tmp_path):
    return tmp_path / "keys"


@pytest.fixture
def issuer_keys(keys_dir):
    """all three issuer keystores, returned as name to address."""
    return {name: keystore.create_keystore(keys_dir, name, pw) for name, pw in PASSWORDS.items()}


@pytest.fixture
def holder():
    return Account.create().address
