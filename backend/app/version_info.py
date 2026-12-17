"""The app's version: an installed copy's release number, else the code version."""
from __future__ import annotations

import json
from pathlib import Path

from . import __version__

VERSION_FILE = Path(__file__).resolve().parents[2] / "version.json"


def app_version() -> str:
    try:
        return str(json.loads(VERSION_FILE.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return __version__
