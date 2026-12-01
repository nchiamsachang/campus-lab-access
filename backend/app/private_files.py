"""copy of issuer-tool/issuer_tool/files.py, the backend never imports the issuer tool."""

import os
import subprocess
import sys
from pathlib import Path


class FileProtectionError(Exception):
    pass


def _system_tool(name: str) -> str:
    # full path, so a program with the same name elsewhere on PATH is never run
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / f"{name}.exe")


def _run(args: list[str]) -> subprocess.CompletedProcess:
    # console tools print in the oem code page, which differs from the ansi default
    return subprocess.run(args, capture_output=True, text=True, encoding="oem", errors="replace")


def current_windows_user() -> tuple[str, str]:
    """the current account as (domain\\name in lower case, sid)."""
    result = _run([_system_tool("whoami"), "/user", "/fo", "csv", "/nh"])
    try:
        name, sid = [part.strip().strip('"') for part in result.stdout.strip().split('","')]
    except ValueError:
        raise FileProtectionError("could not identify the current Windows account") from None
    if result.returncode != 0 or not sid.startswith("S-1-"):
        raise FileProtectionError("could not identify the current Windows account")
    return name.lower(), sid


def access_principals(path: Path) -> set[str]:
    """lower-case names with an access entry on a file or folder, read from icacls."""
    result = _run([_system_tool("icacls"), str(path)])
    if result.returncode != 0:
        raise FileProtectionError(f"could not read permissions on {path.name}")
    principals = set()
    for i, line in enumerate(result.stdout.splitlines()):
        if not line.strip():
            break
        # the first line starts with the path itself, later lines are indented entries
        entry = line[len(str(path)):] if i == 0 else line
        if ":(" not in entry:
            continue
        principal = entry.strip().split(":(")[0].lower()
        # integrity labels describe elevation, they do not grant access
        if not principal.startswith("mandatory label\\"):
            principals.add(principal)
    return principals


def restrict_to_current_user(path: Path) -> None:
    """remove inherited access so only the current Windows account can open the path."""
    if sys.platform != "win32":
        os.chmod(path, 0o700 if path.is_dir() else 0o600)
        return
    name, sid = current_windows_user()
    grant = f"*{sid}:(OI)(CI)F" if path.is_dir() else f"*{sid}:F"
    result = _run([_system_tool("icacls"), str(path), "/inheritance:r", "/grant:r", grant])
    if result.returncode != 0:
        raise FileProtectionError(f"could not restrict permissions on {path.name}")
    if access_principals(path) != {name}:
        raise FileProtectionError(f"{path.name} is still readable by other accounts")


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    restrict_to_current_user(path)


def write_new_private_file(path: Path, text: str) -> None:
    """create a file that must not exist yet, then limit it to the current account."""
    # o_excl makes the create fail instead of replacing an existing file
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    try:
        restrict_to_current_user(path)
    except Exception:
        # never leave a key or credential behind that others could read
        path.unlink(missing_ok=True)
        raise
