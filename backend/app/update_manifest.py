"""Shared contract for official Windows releases. No network, paths or keys from the page."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .project import REPOSITORY

# Raw Ed25519 *public* key only. Forks must use their own repository and public key.
PUBLIC_KEY = "LZRK7d40+guIZp1qerqUP1Fy/ngK+M/AP6lmGMVJXdM="
MANIFEST = "Clipzzz-update.json"
MAX_MANIFEST = 16 * 1024
MAX_INSTALLER = 2 * 1024**3
DOMAIN = b"Clipzzz Windows update manifest v1\n"


class InvalidRelease(ValueError):
    """Missing, untrusted or incompatible release metadata."""


def version_tuple(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", value):
        raise InvalidRelease("Expected a stable X.Y.Z version.")
    parts = tuple(int(part) for part in value.split("."))
    if max(parts) > 65535:
        raise InvalidRelease("Not a Windows release version.")
    return parts


def canonical(payload: dict) -> bytes:
    return DOMAIN + json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Package:
    size: int
    digest: str
    previous: str = ""

    def filename(self, version: str) -> str:
        return f"Clipzzz Update {version}.exe" if self.previous else "Clipzzz Setup.exe"

    def matches(self, path: Path) -> bool:
        return (path.is_file() and not path.is_symlink() and path.stat().st_size == self.size
                and sha256(path) == self.digest)


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    setup: Package
    update: Package | None


def _package(entry: dict, version: str, *, patch: bool = False) -> Package:
    fields = {"size", "sha256", "from"} if patch else {"size", "sha256"}
    if not isinstance(entry, dict) or set(entry) != fields:
        raise InvalidRelease("Incomplete package.")
    size, digest = entry["size"], entry["sha256"]
    if type(size) is not int or not 0 < size <= MAX_INSTALLER:
        raise InvalidRelease("Invalid installer size.")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise InvalidRelease("Invalid SHA-256.")
    previous = entry.get("from", "")
    if patch and version_tuple(previous) >= version_tuple(version):
        raise InvalidRelease("Invalid previous version.")
    return Package(size, digest, previous)


def verify_manifest(document: bytes) -> Release:
    """Reject unknown schemas, wrong projects, malformed payloads and invalid signatures."""
    try:
        if not 0 < len(document) <= MAX_MANIFEST:
            raise InvalidRelease("Invalid manifest size.")
        envelope = json.loads(document.decode("utf-8"))
        if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
            raise InvalidRelease("Invalid manifest format.")
        data = envelope["payload"]
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY, validate=True))
        public.verify(base64.b64decode(envelope["signature"], validate=True), canonical(data))
        fields = {"schema", "repo", "version", "notes", "setup"}
        if not isinstance(data, dict) or set(data) not in (fields, fields | {"update"}):
            raise InvalidRelease("Unexpected fields.")
        if type(data["schema"]) is not int or data["schema"] != 1 or data["repo"] != REPOSITORY:
            raise InvalidRelease("Wrong project or schema.")
        version, notes = data["version"], data["notes"]
        version_tuple(version)
        if not isinstance(notes, str) or len(notes) > 640 or any(not c.isprintable() and c != "\n" for c in notes):
            raise InvalidRelease("Invalid release notes.")
        return Release(version, notes, _package(data["setup"], version),
                       _package(data["update"], version, patch=True) if "update" in data else None)
    except InvalidRelease:
        raise
    except (InvalidSignature, ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        raise InvalidRelease("Update signature or format could not be verified.") from exc
