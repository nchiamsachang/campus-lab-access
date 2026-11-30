"""issuer permission checks against a real CampusLabAccess contract on a private local node."""

import json
import os
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from hexbytes import HexBytes
from web3.eth import Eth
from web3 import Web3
from eth_account import Account
from web3.logs import DISCARD

from issuer_tool.chain import ChainCheckError, Deployment, confirm_credential_status, confirm_issuer_authorized, load_deployment
from issuer_tool.credentials import CredentialError, build_message, make_domain, sign_credential, verify_signature
from issuer_tool.verify import verify_credential
from issuer_tool.keystore import unlock
from issuer_tool import __main__ as cli
from issuer_tool.issue import issue
from tests.conftest import DAY, FIELDS, PASSWORDS

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
HARDHAT_CLI = CONTRACTS / "node_modules" / "hardhat" / "dist" / "src" / "cli.js"
ARTIFACT = CONTRACTS / "artifacts" / "contracts" / "CampusLabAccess.sol" / "CampusLabAccess.json"
NODE = shutil.which("node")
# a separate port so the test node never touches a demo node on 8545
PORT = 8546
RPC = f"http://127.0.0.1:{PORT}"

pytestmark = [
    pytest.mark.chain,
    pytest.mark.skipif(
        NODE is None or not HARDHAT_CLI.exists() or not ARTIFACT.exists(),
        reason="needs node on PATH, npm install and npm run build in contracts/",
    ),
]


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def private_node(port: int):
    """a fresh hardhat node on 127.0.0.1, stopped and checked closed afterwards."""
    if port_in_use(port):
        pytest.fail(f"port {port} is already in use, stop whatever is listening there")
    proc = subprocess.Popen(
        [NODE, str(HARDHAT_CLI), "node", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=CONTRACTS,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        w3 = Web3(Web3.HTTPProvider(f"http://127.0.0.1:{port}", request_kwargs={"timeout": 5}))
        for _ in range(120):
            if w3.is_connected():
                break
            time.sleep(0.5)
        else:
            pytest.fail("local hardhat node did not start")
        yield w3
    finally:
        proc.terminate()
        proc.wait(timeout=15)
    for _ in range(20):
        if not port_in_use(port):
            break
        time.sleep(0.25)
    assert not port_in_use(port)


def deploy(w3):
    # a stale build would test old contract code without anyone noticing
    sources = (CONTRACTS / "contracts").glob("*.sol")
    if any(src.stat().st_mtime > ARTIFACT.stat().st_mtime for src in sources):
        pytest.fail("the compiled contract is older than its source, run npm run build in contracts/")
    a = w3.eth.accounts
    artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    # hardhat's public test accounts: two admins, three placeholder issuers, a recorder
    # a fresh random salt per deployment, as the deploy script does
    salt = "0x" + os.urandom(32).hex()
    tx = factory.constructor([a[0], a[1]], [a[2], a[3], a[4]], a[5], salt).transact({"from": a[0]})
    address = w3.eth.wait_for_transaction_receipt(tx).contractAddress
    return w3.eth.contract(address=address, abi=artifact["abi"])


def deployment_of(w3, contract) -> Deployment:
    salt = "0x" + bytes(contract.functions.deploymentSalt().call()).hex()
    return Deployment(address=contract.address, chain_id=w3.eth.chain_id, salt=salt)


@pytest.fixture(scope="module")
def node():
    with private_node(PORT) as w3:
        yield w3


@pytest.fixture(scope="module")
def contract(node):
    return deploy(node)


def two_admins(w3, contract, function: str, *args) -> None:
    a = w3.eth.accounts
    first = w3.eth.wait_for_transaction_receipt(getattr(contract.functions, function)(*args).transact({"from": a[0]}))
    second = w3.eth.wait_for_transaction_receipt(getattr(contract.functions, function)(*args).transact({"from": a[1]}))
    assert first.status == 1 and second.status == 1
    # other events in the receipt are skipped on purpose
    assert len(contract.events.ChangeExecuted().process_receipt(second, errors=DISCARD)) == 1


@pytest.fixture
def deployment(node, contract):
    return deployment_of(node, contract)


def issue_with(keys_dir, issuer_name, credential_type, deployment, out_dir, holder, rpc=RPC):
    asked = []
    now = int(time.time())

    def get_password():
        asked.append(True)
        return PASSWORDS[issuer_name]

    try:
        return issue(
            keys_dir=keys_dir,
            issuer_name=issuer_name,
            get_password=get_password,
            holder=holder,
            student_id="TEST-0101",
            valid_from=now,
            valid_until=now + 30 * DAY,
            fields=FIELDS[credential_type],
            deployment=deployment,
            rpc_url=rpc,
            out_dir=out_dir,
            now=now,
        )
    finally:
        issue_with.asked = asked


def test_registered_issuer_can_issue_its_own_type(node, contract, deployment, keys_dir, issuer_keys, holder, tmp_path):
    two_admins(node, contract, "addIssuer", issuer_keys["department"], 0)
    path, document = issue_with(keys_dir, "department", "enrollment", deployment, tmp_path / "out", holder)
    assert path.exists()
    assert document["domain"]["chainId"] == node.eth.chain_id
    assert document["domain"]["verifyingContract"] == contract.address


def test_issuer_cannot_issue_another_type(node, contract, deployment, keys_dir, issuer_keys):
    two_admins(node, contract, "addIssuer", issuer_keys["department"], 0)
    for other_type in (1, 2):
        with pytest.raises(ChainCheckError, match="not an active issuer"):
            confirm_issuer_authorized(RPC, deployment, issuer_keys["department"], other_type)


def test_unregistered_issuer_is_refused_before_any_password(deployment, keys_dir, issuer_keys, holder, tmp_path):
    with pytest.raises(ChainCheckError, match="not an active issuer"):
        issue_with(keys_dir, "safety_office", "safety_training", deployment, tmp_path / "out", holder)
    assert issue_with.asked == []
    assert not (tmp_path / "out").exists()


def test_removed_issuer_is_refused(node, contract, deployment, keys_dir, issuer_keys, holder, tmp_path):
    sponsor = issuer_keys["faculty_sponsor"]
    two_admins(node, contract, "addIssuer", sponsor, 2)
    path, _ = issue_with(keys_dir, "faculty_sponsor", "lab_permission", deployment, tmp_path / "ok", holder)
    assert path.exists()
    two_admins(node, contract, "removeIssuer", sponsor)
    with pytest.raises(ChainCheckError, match="not an active issuer"):
        issue_with(keys_dir, "faculty_sponsor", "lab_permission", deployment, tmp_path / "after", holder)
    assert not (tmp_path / "after").exists()


def test_unreachable_chain_fails_closed(deployment, keys_dir, issuer_keys, holder, tmp_path):
    with pytest.raises(ChainCheckError, match="could not confirm"):
        issue_with(keys_dir, "department", "enrollment", deployment, tmp_path / "out", holder, rpc="http://127.0.0.1:8599")
    assert issue_with.asked == []


def test_a_non_local_chain_id_is_refused(deployment, issuer_keys):
    wrong = Deployment(address=deployment.address, chain_id=1, salt=deployment.salt)
    with pytest.raises(ChainCheckError, match="only works with the local chain 31337"):
        confirm_issuer_authorized(RPC, wrong, issuer_keys["department"], 0)


def test_missing_contract_is_refused(deployment, issuer_keys):
    empty = Deployment(address="0x" + "12" * 20, chain_id=deployment.chain_id, salt=deployment.salt)
    with pytest.raises(ChainCheckError, match="no CampusLabAccess contract"):
        confirm_issuer_authorized(RPC, empty, issuer_keys["department"], 0)


def test_only_a_local_rpc_is_accepted(deployment, issuer_keys):
    for url in ("http://192.168.1.10:8545", "https://127.0.0.1:8545", "http://example.com:8545", "http://localhost:8545"):
        with pytest.raises(ChainCheckError, match="only talks to a local chain"):
            confirm_issuer_authorized(url, deployment, issuer_keys["department"], 0)


def test_missing_deployment_file_fails_clearly(tmp_path):
    with pytest.raises(ChainCheckError, match="deploy the contracts first"):
        load_deployment(tmp_path / "localhost.json")


def test_a_contract_that_is_not_campus_lab_access_is_refused(node, deployment, issuer_keys):
    a = node.eth.accounts
    # tiny contract that returns 42 for any call
    tx = node.eth.send_transaction({"from": a[0], "data": "0x600a600c600039600a6000f3602a60005260206000f3"})
    other = node.eth.wait_for_transaction_receipt(tx).contractAddress
    assert node.eth.get_code(other)
    impostor = Deployment(address=other, chain_id=deployment.chain_id, salt=deployment.salt)
    with pytest.raises(ChainCheckError, match="not CampusLabAccess"):
        confirm_issuer_authorized(RPC, impostor, issuer_keys["department"], 0)


def test_status_check_refuses_a_credential_its_issuer_revoked(node, contract, deployment, keys_dir, issuer_keys, holder, tmp_path):
    safety = issuer_keys["safety_office"]
    two_admins(node, contract, "addIssuer", safety, 1)
    _, document = issue_with(keys_dir, "safety_office", "safety_training", deployment, tmp_path / "out", holder)
    credential = document["credentialHash"]
    confirm_credential_status(RPC, deployment, safety, 1, credential)

    # fund the issuer key for gas, then revoke from that key
    a = node.eth.accounts
    node.eth.wait_for_transaction_receipt(node.eth.send_transaction({"from": a[0], "to": safety, "value": 10**18}))
    account = unlock(keys_dir, "safety_office", PASSWORDS["safety_office"])
    tx = contract.functions.revoke(credential).build_transaction(
        {"from": safety, "nonce": node.eth.get_transaction_count(safety), "chainId": node.eth.chain_id}
    )
    signed_tx = account.sign_transaction(tx)
    assert node.eth.wait_for_transaction_receipt(node.eth.send_raw_transaction(signed_tx.raw_transaction)).status == 1

    with pytest.raises(ChainCheckError, match="revoked"):
        confirm_credential_status(RPC, deployment, safety, 1, credential)


def test_status_check_refuses_a_self_signed_issuer(deployment):
    stranger = Account.create().address
    with pytest.raises(ChainCheckError, match="not an active issuer"):
        confirm_credential_status(RPC, deployment, stranger, 2, "0x" + "11" * 32)


def revoke_as(w3, contract, keys_dir, issuer_name, credential_hash):
    """fund an issuer key for gas and send revoke from it."""
    account = unlock(keys_dir, issuer_name, PASSWORDS[issuer_name])
    w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction({"from": w3.eth.accounts[0], "to": account.address, "value": 10**18}))
    tx = contract.functions.revoke(credential_hash).build_transaction(
        {"from": account.address, "nonce": w3.eth.get_transaction_count(account.address), "chainId": w3.eth.chain_id}
    )
    receipt = w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(account.sign_transaction(tx).raw_transaction))
    assert receipt.status == 1


def test_a_valid_signature_from_an_issuer_of_another_type_is_refused(node, contract, deployment, keys_dir, issuer_keys, holder):
    # the department is an active issuer, but only for enrollment
    department = issuer_keys["department"]
    two_admins(node, contract, "addIssuer", department, 0)
    now = int(time.time())
    primary_type, message = build_message(
        "safety_training", issuer=department, holder=holder, student_id="TEST-0101",
        valid_from=now, valid_until=now + DAY, fields=FIELDS["safety_training"], now=now,
    )
    domain = make_domain(deployment.chain_id, deployment.address, deployment.salt)
    document = sign_credential(unlock(keys_dir, "department", PASSWORDS["department"]), domain, primary_type, message)
    # the signature itself is genuine
    assert verify_signature(document, expected_domain=domain) == department
    # but the chain refuses it for this credential type, which is what verify relies on
    with pytest.raises(ChainCheckError, match="not an active issuer"):
        confirm_credential_status(RPC, deployment, department, 1, document["credentialHash"])


RESET_PORT = 8547


def test_a_chain_reset_retires_every_earlier_credential(keys_dir, issuer_keys, holder, tmp_path):
    """after a reset, credentials from the earlier deployment are refused even with the same keys."""
    rpc = f"http://127.0.0.1:{RESET_PORT}"
    safety = issuer_keys["safety_office"]

    # 1. issue valid credentials on the first deployment and revoke one of them
    with private_node(RESET_PORT) as w3:
        first = deploy(w3)
        two_admins(w3, first, "addIssuer", safety, 1)
        before = deployment_of(w3, first)
        _, kept = issue_with(keys_dir, "safety_office", "safety_training", before, tmp_path / "a", holder, rpc=rpc)
        _, revoked = issue_with(keys_dir, "safety_office", "safety_training", before, tmp_path / "b", holder, rpc=rpc)
        assert verify_credential(kept, before, rpc) == safety
        revoke_as(w3, first, keys_dir, "safety_office", revoked["credentialHash"])
        with pytest.raises(ChainCheckError, match="revoked"):
            verify_credential(revoked, before, rpc)

    # 2. reset: a fresh node, same chain id and contract address, new random salt
    with private_node(RESET_PORT) as w3:
        second = deploy(w3)
        after = deployment_of(w3, second)
        assert (after.chain_id, after.address) == (before.chain_id, before.address)
        assert after.salt != before.salt

        # the old deployment file no longer matches the contract on chain
        with pytest.raises(ChainCheckError, match="does not match the contract on chain"):
            verify_credential(kept, before, rpc)

        # 3. the same issuer key is registered again
        two_admins(w3, second, "addIssuer", safety, 1)

        # 4. old unrevoked and old revoked credentials are both refused
        for old in (kept, revoked):
            with pytest.raises(CredentialError, match="different chain or contract"):
                verify_credential(old, after, rpc)

        # 5. a credential issued after the reset passes
        _, fresh = issue_with(keys_dir, "safety_office", "safety_training", after, tmp_path / "c", holder, rpc=rpc)
        assert fresh["domain"]["salt"] == after.salt
        assert verify_credential(fresh, after, rpc) == safety

        # 6. copying the new salt into an old credential breaks its signature
        for old in (kept, revoked):
            edited = json.loads(json.dumps(old))
            edited["domain"]["salt"] = after.salt
            with pytest.raises(CredentialError, match="signature does not match"):
                verify_credential(edited, after, rpc)


def test_cli_verify_against_the_real_chain(node, contract, deployment, keys_dir, issuer_keys, holder, tmp_path, capsys):
    two_admins(node, contract, "addIssuer", issuer_keys["department"], 0)
    path, _ = issue_with(keys_dir, "department", "enrollment", deployment, tmp_path / "out", holder)
    current = tmp_path / "current.json"
    current.write_text(json.dumps({"address": deployment.address, "chainId": deployment.chain_id, "deploymentSalt": deployment.salt}))
    assert cli.main(["verify", str(path), "--rpc", RPC, "--deployment", str(current)]) == 0
    assert "valid: enrollment" in capsys.readouterr().out

    # a file from an earlier deployment of the same address is refused by the real contract
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({"address": deployment.address, "chainId": deployment.chain_id, "deploymentSalt": "0x" + "a5" * 32}))
    assert cli.main(["verify", str(path), "--rpc", RPC, "--deployment", str(stale)]) == 1
    assert "does not match the contract on chain" in capsys.readouterr().err


def test_a_chain_reset_between_reads_fails_closed(monkeypatch, node, contract, deployment, issuer_keys):
    two_admins(node, contract, "addIssuer", issuer_keys["department"], 0)
    real_get_block = Eth.get_block
    calls = []

    def get_block(self, identifier, *args, **kwargs):
        block = dict(real_get_block(self, identifier, *args, **kwargs))
        calls.append(identifier)
        # every lookup after the first sees a different hash for the same block, as after a reset
        if len(calls) > 1:
            block["hash"] = HexBytes(bytes([0x11]) * 32)
        return block

    monkeypatch.setattr(Eth, "get_block", get_block)
    with pytest.raises(ChainCheckError, match="chain changed during the check"):
        confirm_credential_status(RPC, deployment, issuer_keys["department"], 0, "0x" + "22" * 32)
    calls.clear()
    with pytest.raises(ChainCheckError, match="chain changed during the check"):
        confirm_issuer_authorized(RPC, deployment, issuer_keys["department"], 0)
