import copy
import sys

import pytest
from eth_account import Account

from issuer_tool import files
from issuer_tool.credentials import (
    CredentialError,
    build_message,
    credential_hash,
    export_credential,
    load_credential,
    make_domain,
    sign_credential,
    verify_signature,
)
from tests.conftest import DAY, DEPLOYMENT, FIELDS, NOW, OTHER_SALT

DOMAIN = make_domain(DEPLOYMENT.chain_id, DEPLOYMENT.address, DEPLOYMENT.salt)


def signed(credential_type="lab_permission", issuer=None, holder=None, **overrides):
    issuer = issuer or Account.create()
    holder = holder or Account.create().address
    args = dict(
        issuer=issuer.address,
        holder=holder,
        student_id="TEST-0001",
        valid_from=NOW,
        valid_until=NOW + 120 * DAY,
        fields=FIELDS[credential_type],
        now=NOW,
    )
    args.update(overrides)
    primary_type, message = build_message(credential_type, **args)
    return issuer, sign_credential(issuer, DOMAIN, primary_type, message)


@pytest.mark.parametrize("credential_type", ["enrollment", "safety_training", "lab_permission"])
def test_signature_recovers_the_issuer(credential_type):
    issuer, document = signed(credential_type)
    assert verify_signature(document, expected_domain=DOMAIN) == issuer.address
    assert document["credentialHash"] == credential_hash(DOMAIN, document["primaryType"], document["message"])
    assert document["message"]["credentialType"] == {"enrollment": 0, "safety_training": 1, "lab_permission": 2}[
        credential_type
    ]


def test_each_credential_gets_a_unique_id():
    ids = {signed()[1]["message"]["credentialId"] for _ in range(5)}
    assert len(ids) == 5


@pytest.mark.parametrize(
    "field, value",
    [
        ("studentId", "TEST-0002"),
        ("holder", Account.create().address),
        ("validUntil", NOW + 121 * DAY),
        ("validFrom", NOW - DAY),
        ("credentialId", "0x" + "ab" * 32),
        ("labId", "lab-202"),
        ("accessRole", "assistant"),
    ],
)
def test_any_edit_breaks_the_signature(field, value):
    _, document = signed()
    document["message"][field] = value
    with pytest.raises(CredentialError, match="signature does not match"):
        verify_signature(document, expected_domain=DOMAIN)


def test_swapping_the_issuer_field_breaks_the_signature():
    _, document = signed()
    document["message"]["issuer"] = Account.create().address
    with pytest.raises(CredentialError, match="signature does not match"):
        verify_signature(document, expected_domain=DOMAIN)


@pytest.mark.parametrize(
    "domain",
    [
        make_domain(1, DEPLOYMENT.address, DEPLOYMENT.salt),
        make_domain(DEPLOYMENT.chain_id, "0x" + "12" * 20, DEPLOYMENT.salt),
        make_domain(DEPLOYMENT.chain_id, DEPLOYMENT.address, OTHER_SALT),
    ],
    ids=["other-chain", "other-contract", "other-deployment-salt"],
)
def test_a_different_chain_or_contract_is_refused(domain):
    _, document = signed()
    with pytest.raises(CredentialError, match="different chain or contract"):
        verify_signature(document, expected_domain=domain)


@pytest.mark.parametrize(
    "key, value",
    [("chainId", 1), ("verifyingContract", "0x" + "12" * 20), ("salt", OTHER_SALT)],
)
def test_editing_the_domain_in_the_file_breaks_the_signature(key, value):
    _, document = signed()
    document["domain"][key] = value
    with pytest.raises(CredentialError, match="signature does not match"):
        verify_signature(document, expected_domain=document["domain"])


def test_a_different_application_domain_is_refused():
    _, document = signed()
    document["domain"]["name"] = "SomeOtherApp"
    with pytest.raises(CredentialError, match="different application"):
        verify_signature(document, expected_domain=DOMAIN)


def test_a_signature_from_another_key_is_refused():
    issuer, document = signed()
    forger = Account.create()
    _, forged = signed(issuer=forger)
    document["signature"] = forged["signature"]
    with pytest.raises(CredentialError, match="signature does not match"):
        verify_signature(document, expected_domain=DOMAIN)


def test_only_the_named_issuer_can_sign():
    issuer = Account.create()
    primary_type, message = build_message(
        "enrollment",
        issuer=issuer.address,
        holder=Account.create().address,
        student_id="TEST-0001",
        valid_from=NOW,
        valid_until=NOW + DAY,
        fields=FIELDS["enrollment"],
        now=NOW,
    )
    with pytest.raises(CredentialError, match="does not belong"):
        sign_credential(Account.create(), DOMAIN, primary_type, message)


@pytest.mark.parametrize(
    "edit, error",
    [
        (lambda d: d["types"]["LabPermissionCredential"].pop(), "types do not match"),
        (lambda d: d.__setitem__("primaryType", "AdminCredential"), "unknown credential type"),
        (lambda d: d["message"].__setitem__("extra", "x"), "unexpected"),
        (lambda d: d["message"].pop("accessRole"), "missing"),
        (lambda d: d["message"].__setitem__("credentialType", 0), "does not match LabPermissionCredential"),
        (lambda d: d.__setitem__("credentialHash", "0x" + "00" * 32), "credentialHash"),
        (lambda d: d.__setitem__("signature", "0x1234"), "malformed"),
        (lambda d: d.__setitem__("format", "something-else"), "not a"),
        (lambda d: d.__setitem__("primaryType", []), "unknown credential type"),
        (lambda d: d["domain"].__setitem__("extra", "x"), "domain is malformed"),
        (lambda d: d["domain"].pop("verifyingContract"), "domain is malformed"),
        (lambda d: d["domain"].pop("salt"), "domain is malformed"),
        (lambda d: d["domain"].__setitem__("salt", "0x" + "00" * 32), "domain salt"),
        (lambda d: d["domain"].__setitem__("salt", d["domain"]["salt"].upper().replace("0X", "0x")), "domain salt"),
        (lambda d: d["domain"].__setitem__("version", "2"), "different application"),
        (lambda d: d["domain"].__setitem__("verifyingContract", d["domain"]["verifyingContract"].lower()), "domain is malformed"),
        (lambda d: d["domain"].__setitem__("chainId", "31337"), "chain id must be"),
        (lambda d: d.__setitem__("message", ["not", "a", "dict"]), "message is malformed"),
        (lambda d: d["message"].__setitem__("studentId", "TEST-0001\n"), "studentId"),
        (lambda d: d["message"].__setitem__("labId", "lab-101\n"), "labId"),
        (lambda d: d["message"].__setitem__("credentialId", d["message"]["credentialId"] + "\n"), "credentialId"),
    ],
    ids=["types", "primary-type", "extra-field", "missing-field", "type-id", "hash", "signature", "format",
         "list-primary-type", "extra-domain-key", "missing-domain-key", "missing-salt", "zero-salt", "uppercase-salt", "version", "lowercase-contract",
         "string-chain-id", "message-not-dict", "newline-student-id", "newline-lab", "newline-credential-id"],
)
def test_malformed_documents_are_refused(edit, error):
    _, document = signed()
    edit(document)
    with pytest.raises(CredentialError, match=error):
        verify_signature(document, expected_domain=DOMAIN)


def test_editing_one_document_never_changes_later_credentials():
    _, first = signed()
    first["types"]["LabPermissionCredential"].clear()
    first["domain"]["chainId"] = 1
    issuer, second = signed()
    assert verify_signature(second, expected_domain=DOMAIN) == issuer.address


HOLDER = Account.create().address


@pytest.mark.parametrize(
    "credential_type, overrides, error",
    [
        ("enrollment", {"student_id": "12345678"}, "studentId"),
        ("enrollment", {"student_id": "test-0001"}, "studentId"),
        ("enrollment", {"fields": {"department": ""}}, "department"),
        ("enrollment", {"fields": {}}, "department"),
        ("safety_training", {"fields": {"trainingId": "Has Spaces"}}, "trainingId"),
        ("lab_permission", {"fields": {"labId": "Lab 101", "accessRole": "student"}}, "labId"),
        ("lab_permission", {"fields": {"labId": "lab-101", "accessRole": "Student!"}}, "accessRole"),
        ("lab_permission", {"fields": {"labId": "lab-101", "accessRole": "student", "department": "x"}}, "do not take"),
        ("enrollment", {"holder": "0x123"}, "holder is not a valid address"),
        ("enrollment", {"holder": "0x" + "00" * 20}, "zero address"),
        ("enrollment", {"valid_until": NOW}, "after validFrom"),
        ("enrollment", {"valid_until": NOW + 367 * DAY}, "366 days"),
        ("enrollment", {"valid_from": NOW - 10 * DAY, "valid_until": NOW - DAY}, "in the past"),
        ("enrollment", {"valid_from": NOW + 31 * DAY, "valid_until": NOW + 40 * DAY}, "30 days ahead"),
        ("enrollment", {"valid_from": -1}, "whole number"),
        ("parking", {}, "unknown credential type"),
    ],
)
def test_invalid_issuance_inputs_are_refused(credential_type, overrides, error):
    args = dict(
        issuer=Account.create().address,
        holder=HOLDER,
        student_id="TEST-0001",
        valid_from=NOW,
        valid_until=NOW + 30 * DAY,
        fields=FIELDS.get(credential_type, {}),
        now=NOW,
    )
    args.update(overrides)
    with pytest.raises(CredentialError, match=error):
        build_message(credential_type, **args)


CURVE_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def test_a_high_s_twin_signature_is_refused():
    # the same signature mirrored to the upper half of s also recovers, ethers rejects it so python must too
    _, document = signed()
    raw = bytes.fromhex(document["signature"][2:])
    s = int.from_bytes(raw[32:64], "big")
    document["signature"] = "0x" + (raw[:32] + (CURVE_ORDER - s).to_bytes(32, "big") + bytes([55 - raw[64]])).hex()
    with pytest.raises(CredentialError, match="not in canonical form"):
        verify_signature(document, expected_domain=DOMAIN)


@pytest.mark.parametrize("value", ["TEST-0001\n", "TEST-0001 ", " TEST-0001"])
def test_student_id_must_match_exactly(value):
    with pytest.raises(CredentialError, match="studentId"):
        signed(student_id=value)


def test_holder_and_issuer_must_differ():
    issuer = Account.create()
    with pytest.raises(CredentialError, match="different wallets"):
        signed(issuer=issuer, holder=issuer.address)


def test_export_round_trips_and_refuses_overwrite(tmp_path):
    issuer, document = signed()
    path = export_credential(document, tmp_path / "credentials")
    assert "TEST-0001" not in path.name
    assert verify_signature(load_credential(path), expected_domain=DOMAIN) == issuer.address
    with pytest.raises(CredentialError, match="refusing to overwrite"):
        export_credential(copy.deepcopy(document), tmp_path / "credentials")


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_exported_credentials_are_limited_to_the_current_account(tmp_path):
    _, document = signed()
    path = export_credential(document, tmp_path / "credentials")
    me, _ = files.current_windows_user()
    assert files.access_principals(path) == {me}
    assert files.access_principals(path.parent) == {me}


def test_verification_needs_an_expected_domain_from_the_deployment():
    _, document = signed()
    with pytest.raises(TypeError):
        verify_signature(document)
    with pytest.raises(CredentialError, match="expected domain"):
        verify_signature(document, expected_domain=None)
