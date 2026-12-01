import getpass
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from app import main as app_main
from app import private_files
from app.audit import RecorderKeyError, unlock_recorder

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "create_recorder_key.py"
# fictional test password only
PASSWORD = "recorder-test-password-1"


@pytest.fixture
def script(monkeypatch, tmp_path):
    keystore = tmp_path / "keys" / "recorder.json"
    monkeypatch.setenv("RECORDER_KEYSTORE", str(keystore))
    spec = importlib.util.spec_from_file_location("create_recorder_key", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ADDRESS_FILE", tmp_path / "recorder-address.json")
    monkeypatch.setattr(sys, "argv", ["create_recorder_key.py"])
    return module, keystore


def answers(monkeypatch, *values):
    replies = iter(values)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(replies))


def test_creates_an_encrypted_key_and_a_public_address_file(script, monkeypatch, capsys, tmp_path):
    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    assert module.main() == 0
    account = unlock_recorder(keystore, PASSWORD)
    address = json.loads((tmp_path / "recorder-address.json").read_text())["address"]
    assert address == account.address
    text = keystore.read_text()
    assert PASSWORD not in text and account.key.hex().removeprefix("0x") not in text
    assert "crypto" not in (tmp_path / "recorder-address.json").read_text()
    assert PASSWORD not in capsys.readouterr().out


def test_refuses_to_overwrite_an_existing_key(script, monkeypatch):
    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    before = keystore.read_bytes()
    assert module.main() == 1
    assert keystore.read_bytes() == before


@pytest.mark.parametrize("values", [("short", "short"), (PASSWORD, "different-password-2")], ids=["short", "mismatch"])
def test_refuses_a_bad_password(script, monkeypatch, values):
    module, keystore = script
    answers(monkeypatch, *values)
    assert module.main() == 1
    assert not keystore.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_the_key_is_limited_to_the_current_account(script, monkeypatch):
    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    me, _ = private_files.current_windows_user()
    assert private_files.access_principals(keystore) == {me}
    assert private_files.access_principals(keystore.parent) == {me}


def test_a_wrong_password_does_not_unlock(script, monkeypatch):
    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    with pytest.raises(RecorderKeyError, match="wrong recorder password"):
        unlock_recorder(keystore, "not-the-password")


def test_startup_without_a_key_runs_but_has_no_recorder(monkeypatch, tmp_path):
    monkeypatch.setenv("RECORDER_KEYSTORE", str(tmp_path / "missing.json"))
    assert app_main.load_recorder_key() is None


def test_startup_unlocks_the_key_once(script, monkeypatch, capsys):
    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    monkeypatch.setattr(app_main, "read_recorder_password", lambda: PASSWORD)
    account = app_main.load_recorder_key()
    assert account.address == unlock_recorder(keystore, PASSWORD).address
    # the public address is shown so it can be compared with the registered recorder
    assert account.address in capsys.readouterr().out


def test_startup_stops_on_a_wrong_password(script, monkeypatch):
    module, _ = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    monkeypatch.setattr(app_main, "read_recorder_password", lambda: "not-the-password")
    with pytest.raises(SystemExit, match="backend not started"):
        app_main.load_recorder_key()



def test_startup_without_a_terminal_stops_instead_of_waiting(script, monkeypatch):
    module, _ = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive terminal"):
        app_main.load_recorder_key()


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_startup_refuses_a_key_other_accounts_can_read(script, monkeypatch):
    import subprocess

    module, keystore = script
    answers(monkeypatch, PASSWORD, PASSWORD)
    module.main()
    subprocess.run([private_files._system_tool("icacls"), str(keystore), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)
    monkeypatch.setattr(app_main, "read_recorder_password", lambda: PASSWORD)
    with pytest.raises(SystemExit, match="readable by other accounts"):
        app_main.load_recorder_key()


def test_a_time_without_a_zone_cannot_be_hashed():
    from datetime import datetime
    from types import SimpleNamespace

    from app.audit import canonical_record

    row = SimpleNamespace(attempted_at=datetime(2027, 1, 6, 10, 0), id=1, lab_id="lab-101", student_id=None,
                          wallet_address=None, identity_verified=False, challenge_id=None, decision="deny",
                          reason="x", audit_salt="0x" + "11" * 32)
    with pytest.raises(ValueError, match="time zone"):
        canonical_record(row)
