import getpass
import json

import pytest

from issuer_tool import __main__ as cli
from issuer_tool import chain, issue as issue_module
from issuer_tool.chain import ChainCheckError
from issuer_tool.credentials import CredentialError, make_domain, verify_signature
from issuer_tool.keystore import KeystoreError
from tests.conftest import DAY, DEPLOYMENT, FIELDS, NOW, PASSWORDS


def allow(rpc_url, deployment, issuer, type_id):
    return deployment.salt


def same_deployment(rpc_url, deployment):
    return deployment.salt


def deny(rpc_url, deployment, issuer, type_id):
    raise ChainCheckError("not an active issuer")


def run_issue(keys_dir, out_dir, holder, *, password=PASSWORDS["safety_office"], confirm=allow, **overrides):
    asked = []

    def get_password():
        asked.append(True)
        return password

    args = dict(
        keys_dir=keys_dir,
        issuer_name="safety_office",
        get_password=get_password,
        holder=holder,
        student_id="TEST-0042",
        valid_from=NOW,
        valid_until=NOW + 90 * DAY,
        fields=FIELDS["safety_training"],
        deployment=DEPLOYMENT,
        rpc_url="http://127.0.0.1:8545",
        out_dir=out_dir,
        now=NOW,
        confirm=confirm,
    )
    args.update(overrides)
    return asked, args


def test_issue_signs_after_the_chain_confirms(keys_dir, issuer_keys, holder, tmp_path):
    asked, args = run_issue(keys_dir, tmp_path / "out", holder)
    path, document = issue_module.issue(**args)
    assert asked == [True]
    assert verify_signature(document, expected_domain=make_domain(DEPLOYMENT.chain_id, DEPLOYMENT.address, DEPLOYMENT.salt)) == issuer_keys["safety_office"]
    assert path.exists()


def test_chain_refusal_signs_nothing_and_never_asks_for_the_password(keys_dir, issuer_keys, holder, tmp_path):
    asked, args = run_issue(keys_dir, tmp_path / "out", holder, confirm=deny)
    with pytest.raises(ChainCheckError):
        issue_module.issue(**args)
    assert asked == []
    assert not (tmp_path / "out").exists()


def test_invalid_input_signs_nothing_and_never_asks_for_the_password(keys_dir, issuer_keys, holder, tmp_path):
    asked, args = run_issue(keys_dir, tmp_path / "out", holder, student_id="4041234")
    with pytest.raises(CredentialError):
        issue_module.issue(**args)
    assert asked == []


def test_wrong_password_signs_nothing(keys_dir, issuer_keys, holder, tmp_path):
    _, args = run_issue(keys_dir, tmp_path / "out", holder, password=PASSWORDS["department"])
    with pytest.raises(KeystoreError, match="wrong password"):
        issue_module.issue(**args)
    assert not (tmp_path / "out").exists()


@pytest.fixture
def tool_dirs(monkeypatch, tmp_path, keys_dir):
    monkeypatch.setattr(cli, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(cli, "CREDENTIALS_DIR", tmp_path / "credentials")
    monkeypatch.setattr(cli, "ADDRESSES_FILE", tmp_path / "addresses.json")
    monkeypatch.setattr(cli, "TOOL_DIR", tmp_path)
    deployment_file = tmp_path / "localhost.json"
    deployment_file.write_text(json.dumps({"address": DEPLOYMENT.address, "chainId": DEPLOYMENT.chain_id, "deploymentSalt": DEPLOYMENT.salt}))
    # verify reads the salt from the contract, the stand-in says the file matches the chain
    monkeypatch.setattr(chain, "confirm_deployment", same_deployment)
    return deployment_file


def answers(monkeypatch, values):
    replies = iter(values)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(replies))


def test_cli_init_keys_creates_three_keys_and_never_prints_passwords(monkeypatch, capsys, tool_dirs, keys_dir):
    pw = list(PASSWORDS.values())
    answers(monkeypatch, [pw[0], pw[0], pw[1], pw[1], pw[2], pw[2]])
    assert cli.main(["init-keys"]) == 0
    out = capsys.readouterr()
    assert sorted(p.name for p in keys_dir.iterdir()) == ["department.json", "faculty_sponsor.json", "safety_office.json"]
    for password in pw:
        assert password not in out.out + out.err


def test_cli_init_keys_leaves_existing_keys_and_refuses_explicit_overwrite(monkeypatch, capsys, tool_dirs, keys_dir, issuer_keys):
    before = (keys_dir / "department.json").read_bytes()
    assert cli.main(["init-keys"]) == 0
    assert "left unchanged" in capsys.readouterr().out
    assert cli.main(["init-keys", "--issuer", "department"]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert (keys_dir / "department.json").read_bytes() == before


def test_cli_init_keys_stops_when_the_repeat_does_not_match(monkeypatch, capsys, tool_dirs, keys_dir):
    answers(monkeypatch, ["first-password-123", "second-password-456"])
    assert cli.main(["init-keys", "--issuer", "department"]) == 1
    assert "do not match" in capsys.readouterr().err
    assert not (keys_dir / "department.json").exists()


def test_cli_issue_and_verify_keep_contents_out_of_the_output(monkeypatch, capsys, tool_dirs, issuer_keys, holder, tmp_path):
    monkeypatch.setattr(chain, "confirm_issuer_authorized", allow)
    monkeypatch.setattr(chain, "confirm_credential_status", lambda *args: None)
    answers(monkeypatch, [PASSWORDS["faculty_sponsor"]])
    code = cli.main(
        ["issue", "lab-permission", "--holder", holder, "--student-id", "TEST-0077", "--days", "30",
         "--lab", "lab-101", "--role", "student", "--deployment", str(tool_dirs)]
    )
    out = capsys.readouterr()
    assert code == 0, out.err
    printed = out.out + out.err
    for secret in ("TEST-0077", PASSWORDS["faculty_sponsor"], holder):
        assert secret not in printed
    [saved] = list((tmp_path / "credentials").iterdir())

    assert cli.main(["verify", str(saved), "--deployment", str(tool_dirs)]) == 0
    out = capsys.readouterr().out
    assert "valid: lab_permission credential from active issuer" in out
    assert "TEST-0077" not in out


def test_cli_issue_reports_a_chain_failure_clearly(monkeypatch, capsys, tool_dirs, issuer_keys, holder):
    monkeypatch.setattr(chain, "confirm_issuer_authorized", deny)
    code = cli.main(
        ["issue", "enrollment", "--holder", holder, "--student-id", "TEST-0001", "--days", "30",
         "--department", "Computer Science", "--deployment", str(tool_dirs)]
    )
    assert code == 1
    assert "error: not an active issuer" in capsys.readouterr().err


def test_cli_verify_refuses_a_credential_for_another_deployment(monkeypatch, capsys, tool_dirs, issuer_keys, holder, tmp_path):
    monkeypatch.setattr(chain, "confirm_issuer_authorized", allow)
    answers(monkeypatch, [PASSWORDS["department"]])
    cli.main(["issue", "enrollment", "--holder", holder, "--student-id", "TEST-0001", "--days", "30",
              "--department", "Computer Science", "--deployment", str(tool_dirs)])
    [saved] = list((tmp_path / "credentials").iterdir())
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"address": DEPLOYMENT.address, "chainId": 31337, "deploymentSalt": "0x" + "a5" * 32}))
    capsys.readouterr()
    assert cli.main(["verify", str(saved), "--deployment", str(other)]) == 1
    assert "different chain or contract" in capsys.readouterr().err


def issue_one(monkeypatch, tool_dirs, holder, tmp_path, starts="0"):
    monkeypatch.setattr(chain, "confirm_issuer_authorized", allow)
    answers(monkeypatch, [PASSWORDS["department"]])
    assert cli.main(["issue", "enrollment", "--holder", holder, "--student-id", "TEST-0001", "--days", "30",
                     "--starts-in-days", starts, "--department", "Computer Science", "--deployment", str(tool_dirs)]) == 0
    [saved] = list((tmp_path / "credentials").iterdir())
    return saved


def test_cli_verify_fails_when_the_chain_does_not_vouch_for_the_issuer(monkeypatch, capsys, tool_dirs, issuer_keys, holder, tmp_path):
    saved = issue_one(monkeypatch, tool_dirs, holder, tmp_path)

    def not_active(*args):
        raise ChainCheckError("not an active issuer for this credential type on chain")

    monkeypatch.setattr(chain, "confirm_credential_status", not_active)
    capsys.readouterr()
    assert cli.main(["verify", str(saved), "--deployment", str(tool_dirs)]) == 1
    captured = capsys.readouterr()
    assert "not an active issuer" in captured.err
    assert "valid:" not in captured.out


def test_cli_verify_fails_for_a_credential_that_is_not_valid_yet(monkeypatch, capsys, tool_dirs, issuer_keys, holder, tmp_path):
    saved = issue_one(monkeypatch, tool_dirs, holder, tmp_path, starts="5")
    monkeypatch.setattr(chain, "confirm_credential_status", lambda *args: None)
    capsys.readouterr()
    assert cli.main(["verify", str(saved), "--deployment", str(tool_dirs)]) == 1
    assert "not valid now" in capsys.readouterr().err


def test_cli_verify_turns_a_broken_file_into_a_clean_error(capsys, tool_dirs, tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps({"format": "campus-lab-credential/1", "primaryType": []}))
    assert cli.main(["verify", str(broken), "--deployment", str(tool_dirs)]) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_verify_needs_a_deployment_file_with_a_salt(capsys, tool_dirs, tmp_path):
    old = tmp_path / "old-format.json"
    old.write_text(json.dumps({"address": DEPLOYMENT.address, "chainId": 31337}))
    target = tmp_path / "anything.json"
    target.write_text("{}")
    assert cli.main(["verify", str(target), "--deployment", str(old)]) == 1
    assert "deploymentSalt" in capsys.readouterr().err


@pytest.mark.parametrize("second_answer", ["0x" + "a5" * 32, "raise"], ids=["salt-changed", "issuer-removed"])
def test_a_change_during_the_password_prompt_saves_nothing(keys_dir, issuer_keys, holder, tmp_path, second_answer):
    calls = []

    def confirm(rpc_url, deployment, issuer, type_id):
        calls.append(True)
        if len(calls) == 1:
            return deployment.salt
        if second_answer == "raise":
            raise ChainCheckError("not an active issuer")
        return second_answer

    _, args = run_issue(keys_dir, tmp_path / "out", holder, confirm=confirm)
    with pytest.raises(ChainCheckError):
        issue_module.issue(**args)
    assert len(calls) == 2
    assert not any((tmp_path / "out").glob("*.json"))
