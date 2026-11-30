import json
import subprocess
import sys

import pytest

from issuer_tool import files, keystore
from issuer_tool.keystore import KeystoreError
from tests.conftest import PASSWORDS


def test_creates_distinct_keys_that_unlock(keys_dir, issuer_keys):
    assert len(set(issuer_keys.values())) == 3
    for name, address in issuer_keys.items():
        assert keystore.keystore_address(keys_dir, name) == address
        assert keystore.unlock(keys_dir, name, PASSWORDS[name]).address == address


def test_keystore_file_holds_no_plain_key_or_password(keys_dir, issuer_keys):
    account = keystore.unlock(keys_dir, "department", PASSWORDS["department"])
    text = (keys_dir / "department.json").read_text(encoding="utf-8")
    assert account.key.hex().removeprefix("0x") not in text
    assert PASSWORDS["department"] not in text
    assert "ciphertext" in json.loads(text)["crypto"]


def test_wrong_password_is_refused(keys_dir, issuer_keys):
    with pytest.raises(KeystoreError, match="wrong password"):
        keystore.unlock(keys_dir, "safety_office", "not-the-right-password")
    with pytest.raises(KeystoreError, match="wrong password"):
        keystore.unlock(keys_dir, "safety_office", PASSWORDS["department"])


def test_existing_keystore_is_never_overwritten(keys_dir, issuer_keys):
    path = keys_dir / "department.json"
    before = path.read_bytes()
    with pytest.raises(KeystoreError, match="refusing to overwrite"):
        keystore.create_keystore(keys_dir, "department", "a-brand-new-password-9")
    assert path.read_bytes() == before


def test_write_refuses_a_file_that_appears_meanwhile(tmp_path):
    path = tmp_path / "already-there.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        files.write_new_private_file(path, "{}")


def test_short_password_is_refused(keys_dir):
    with pytest.raises(KeystoreError, match="at least 12"):
        keystore.create_keystore(keys_dir, "department", "short")
    assert not (keys_dir / "department.json").exists()


@pytest.mark.parametrize("first, second", [(a, b) for a in PASSWORDS for b in PASSWORDS if a != b])
def test_each_issuer_needs_its_own_password(keys_dir, first, second):
    keystore.create_keystore(keys_dir, first, PASSWORDS[first])
    with pytest.raises(KeystoreError, match=f"already unlocks the {first}"):
        keystore.create_keystore(keys_dir, second, PASSWORDS[first])
    assert not (keys_dir / f"{second}.json").exists()


def test_unknown_or_missing_issuer_fails_clearly(keys_dir):
    with pytest.raises(KeystoreError, match="unknown issuer"):
        keystore.create_keystore(keys_dir, "registrar", "long-enough-password")
    with pytest.raises(KeystoreError, match="run init-keys"):
        keystore.unlock(keys_dir, "department", PASSWORDS["department"])


def test_addresses_file_is_public_data_only(keys_dir, issuer_keys, tmp_path):
    out = tmp_path / "addresses.json"
    keystore.write_addresses_file(keys_dir, out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert {name: entry["address"] for name, entry in data.items()} == issuer_keys
    assert [data[n]["typeId"] for n in ("department", "safety_office", "faculty_sponsor")] == [0, 1, 2]
    assert "crypto" not in out.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_key_files_and_folder_are_limited_to_the_current_account(keys_dir, issuer_keys):
    me, _ = files.current_windows_user()
    assert files.access_principals(keys_dir) == {me}
    for name in PASSWORDS:
        assert files.access_principals(keys_dir / f"{name}.json") == {me}


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_extra_access_on_the_folder_is_detected(tmp_path):
    folder = tmp_path / "shared keys"
    folder.mkdir()
    # an explicit grant to everyone survives /inheritance:r, so the check must catch it
    subprocess.run([files._system_tool("icacls"), str(folder), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)
    with pytest.raises(files.FileProtectionError, match="still readable"):
        files.ensure_private_dir(folder)


@pytest.mark.skipif(sys.platform != "win32", reason="windows permissions only")
def test_paths_with_spaces_are_protected(tmp_path):
    folder = tmp_path / "issuer keys with spaces"
    keystore.create_keystore(folder, "department", PASSWORDS["department"])
    me, _ = files.current_windows_user()
    assert files.access_principals(folder / "department.json") == {me}


def test_a_file_that_cannot_be_protected_is_removed(tmp_path, monkeypatch):
    def refuse(path):
        raise files.FileProtectionError("simulated failure")

    monkeypatch.setattr(files, "restrict_to_current_user", refuse)
    target = tmp_path / "secret.json"
    with pytest.raises(files.FileProtectionError):
        files.write_new_private_file(target, "{}")
    assert not target.exists()
