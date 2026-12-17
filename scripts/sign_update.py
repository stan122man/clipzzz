"""Sign or verify a prepared release directory locally. This never publishes anything.

Only 'init', 'sign', 'backup' and 'restore' use the maintainer's Windows profile.
'verify' uses only the public key, and is also safe to run from a source checkout.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
from getpass import getpass
import json
import os
from pathlib import Path
import sys
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import update_manifest as manifest
from backend.app.project import REPOSITORY


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _protect(data: bytes, *, decrypt: bool = False) -> bytes:
    """Windows DPAPI, current user only, never use machine-wide protection."""
    if sys.platform != "win32":
        raise ValueError("Signing requires a Windows user profile.")
    buffer = ctypes.create_string_buffer(data)
    incoming = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    outgoing = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        ctypes.memset(outgoing.data, 0, outgoing.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(outgoing.data))


def key_path() -> Path:
    folder = Path(os.environ["LOCALAPPDATA"]).resolve() / "Clipzzz Release Tools"
    if folder.resolve().is_relative_to(ROOT):
        raise ValueError("Keep the release key outside the project.")
    return folder / (REPOSITORY.replace("/", "-") + "-ed25519.dpapi")


def public_text(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")


def store(key: Ed25519PrivateKey) -> None:
    protected = _protect(key.private_bytes_raw())
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(protected)


def load_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(_protect(key_path().read_bytes(), decrypt=True))


def require_match(key: Ed25519PrivateKey) -> None:
    if public_text(key) != manifest.PUBLIC_KEY:
        raise ValueError("This key does not match the public key in the application. Nothing signed.")


def setup_version(path: Path) -> str:
    """Read the Windows version resource without executing the installer."""
    api = ctypes.windll.version
    buffer_size = api.GetFileVersionInfoSizeW(str(path), None)
    if not buffer_size:
        raise ValueError(f"No Windows version in {path.name}.")
    buffer = ctypes.create_string_buffer(buffer_size)
    entry = ctypes.POINTER(wintypes.DWORD)()
    size = wintypes.UINT()
    if (not api.GetFileVersionInfoW(str(path), 0, buffer_size, buffer)
            or not api.VerQueryValueW(buffer, "\\", ctypes.byref(entry), ctypes.byref(size))
            or size.value < 16 or entry[0] != 0xFEEF04BD or entry[3] & 0xffff):
        raise ValueError(f"Unexpected Windows version resource in {path.name}.")
    return f"{entry[2] >> 16}.{entry[2] & 0xffff}.{entry[3] >> 16}"


def describe(path: Path, version: str) -> dict:
    if not path.is_file() or path.is_symlink() or setup_version(path) != version:
        raise ValueError(f"Expected {path.name} built for {version}.")
    return {"size": path.stat().st_size, "sha256": manifest.sha256(path)}


def sign(directory: Path, version: str, notes: str, previous: str | None) -> None:
    manifest.version_tuple(version)
    if previous is not None:
        manifest.version_tuple(previous)
    key = load_key()
    require_match(key)
    payload = {"schema": 1, "repo": REPOSITORY, "version": version, "notes": notes.strip(),
               "setup": describe(directory / "Clipzzz Setup.exe", version)}
    if previous is not None:
        payload["update"] = {"from": previous, **describe(directory / f"Clipzzz Update {version}.exe", version)}
    signature = base64.b64encode(key.sign(manifest.canonical(payload))).decode("ascii")
    data = (json.dumps({"payload": payload, "signature": signature}, indent=2) + "\n").encode("ascii")
    manifest.verify_manifest(data)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(data)
    Path(temp.name).replace(directory / manifest.MANIFEST)
    print(f"Signed {manifest.MANIFEST} for {REPOSITORY} v{version}. No files were uploaded.")


def verify(directory: Path) -> None:
    release = manifest.verify_manifest((directory / manifest.MANIFEST).read_bytes())
    for package in (release.setup, release.update):
        if not package:
            continue
        name = package.filename(release.version)
        paths = [directory / name.replace(" ", sep) for sep in (" ", ".", "-")]
        files = [path for path in paths if path.is_file()]
        if len(files) != 1 or not package.matches(files[0]):
            raise ValueError(f"Missing, duplicate or altered installer: {name}")
    print(f"Verified the signed metadata and installer bytes for {REPOSITORY} v{release.version}.")


def backup_path(path: Path) -> Path:
    path = path.resolve()
    if path.is_relative_to(ROOT) or path.suffix.lower() != ".pem":
        raise ValueError("Choose a new .pem file outside the project on private offline storage.")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("init", help="Initialize once or display only the existing public key.")
    signer = commands.add_parser("sign", help="Sign the finished Windows installers in --dir.")
    signer.add_argument("--version", required=True)
    signer.add_argument("--notes", required=True, help="Short, public plain-text release summary.")
    signer.add_argument("--update-from", help="Only with a matching optional incremental installer.")
    for command in (signer, commands.add_parser("verify")):
        command.add_argument("--dir", required=True, type=Path)
    for name in ("backup", "restore"):
        commands.add_parser(name).add_argument("file", type=Path)
    args = parser.parse_args()
    if args.action == "verify":
        verify(args.dir)
    elif args.action == "sign":
        sign(args.dir, args.version, args.notes, args.update_from)
    elif args.action == "init":
        if not key_path().exists():
            store(Ed25519PrivateKey.generate())
        print("Set PUBLIC_KEY in backend/app/update_manifest.py to:", public_text(load_key()))
    elif args.action == "backup":
        target = backup_path(args.file)
        key = load_key()
        require_match(key)
        password = getpass("New backup passphrase: ")
        if len(password) < 12 or password != getpass("Repeat passphrase: "):
            raise ValueError("Use matching passphrases of at least 12 characters.")
        encrypted = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.BestAvailableEncryption(password.encode()))
        with target.open("xb") as stream:
            stream.write(encrypted)
        print("Private encrypted backup created. Never distribute it.")
    elif args.action == "restore":
        data = backup_path(args.file).read_bytes()
        key = serialization.load_pem_private_key(data, password=getpass("Backup passphrase: ").encode())
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("Not a Clipzzz signing key.")
        require_match(key)
        store(key)
        print("Restored and protected the signing key for this Windows account.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SystemExit(f"Release operation failed: {exc}") from None

