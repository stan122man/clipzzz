"""Read-only protection for a beta copy that shares another installation's library.

Clipzzz BETA works on a copy of the library database, but that copy points at
the real videos, previews, transcripts and exports (nothing big is duplicated).
This guard makes sure beta can read those files and add new ones, but never
changes, overwrites, moves or deletes an existing file inside them, and never
opens the real database.

It is a Python audit hook (sys.addaudithook), so it covers every file operation
in the server process, including code paths nobody thought of, and it cannot be
switched off once installed. It is only installed when STANLEY_PROTECTED_ROOTS_FILE
names a JSON file with {"roots": [...]}, which scripts/beta_library.py writes
for the beta launcher. The normal app and installed copies never set it.
"""
from __future__ import annotations

import json
import logging
import os
import shlex
import sys
import threading
from pathlib import Path
from typing import Iterable, Optional

_ROOTS: tuple[str, ...] = ()
_LOG: Optional[Path] = None
_state = threading.local()
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC


class ProtectedLibraryError(PermissionError):
    pass


def _norm(path) -> Optional[str]:
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    elif not isinstance(path, str):
        if not hasattr(path, "__fspath__"):
            return None  # file descriptors and the like
        path = os.fspath(path)
        if isinstance(path, bytes):
            path = os.fsdecode(path)
    if not path or path == ":memory:":
        return None
    if path.startswith("file:"):  # SQLite URI
        path = path[5:].split("?", 1)[0]
        if path.startswith("///"):
            path = path[3:]
    return os.path.normcase(os.path.abspath(path))


def _inside(path) -> bool:
    norm = _norm(path)
    return norm is not None and any(norm.startswith(root) or norm + os.sep == root for root in _ROOTS)


def _contains_root(path) -> bool:
    norm = _norm(path)
    return norm is not None and any(root.startswith(norm.rstrip(os.sep) + os.sep) for root in _ROOTS)


def _exists(path) -> bool:
    try:
        return os.path.lexists(path)
    except (OSError, ValueError, TypeError):
        return False


def _split(command) -> list[str]:
    """A command as a list (on Windows, Popen has already joined it into one line)."""
    if isinstance(command, (list, tuple)):
        return [os.fsdecode(part) if isinstance(part, bytes) else str(part) for part in command]
    if isinstance(command, bytes):
        command = os.fsdecode(command)
    if isinstance(command, str):
        try:
            return [part.strip('"') for part in shlex.split(command, posix=False)]
        except ValueError:
            return command.split()
    return []


def _block(action: str, path) -> None:
    message = f"Clipzzz BETA can't {action} files that belong to your real library: {path}"
    if _LOG is not None and not getattr(_state, "logging", False):
        _state.logging = True
        try:
            with open(_LOG, "a", encoding="utf-8") as log:
                log.write(f"blocked {action}: {path}\n")
        except OSError:
            pass
        finally:
            _state.logging = False
    raise ProtectedLibraryError(message)


def _hook(event: str, args: tuple) -> None:
    if not _ROOTS or getattr(_state, "logging", False):
        return
    if event == "open":
        path, mode, flags = args
        writes = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & _WRITE_FLAGS)
        if writes and _inside(path) and _exists(path):
            _block("change", path)
    elif event in ("os.remove", "os.rmdir"):
        if _inside(args[0]):
            _block("delete", args[0])
    elif event == "os.rename":  # also os.replace and Path.rename/replace
        source, target = args[0], args[1]
        if _inside(source):
            _block("move", source)
        if _inside(target) and _exists(target):
            _block("replace", target)
    elif event == "shutil.rmtree":
        if _inside(args[0]) or _contains_root(args[0]):
            _block("delete", args[0])
    elif event == "shutil.copyfile":
        if _inside(args[1]) and _exists(args[1]):
            _block("overwrite", args[1])
    elif event == "os.truncate":
        if _inside(args[0]):
            _block("change", args[0])
    elif event == "sqlite3.connect":
        if _inside(args[0]):
            _block("open the database of", args[0])
    elif event == "subprocess.Popen":
        command = _split(args[1])
        if command:
            program = os.path.basename(command[0]).lower()
            # FFmpeg writes to its last argument; a new file there is fine.
            if program.startswith("ffmpeg") and _inside(command[-1]) and _exists(command[-1]):
                _block("overwrite", command[-1])


def install(roots: Iterable[str], log_path: Optional[Path] = None) -> int:
    """Protect these folders for the rest of this process. Returns how many are protected."""
    global _ROOTS, _LOG
    cleaned = []
    for root in roots:
        norm = _norm(root)
        if norm and len(norm.rstrip(os.sep)) > 3:  # never a whole drive
            cleaned.append(norm.rstrip(os.sep) + os.sep)
    already = bool(_ROOTS)
    _ROOTS = tuple(sorted(set(_ROOTS) | set(cleaned)))
    _LOG = log_path or _LOG
    if not already and _ROOTS:
        sys.addaudithook(_hook)
    return len(_ROOTS)


def install_from_env() -> int:
    """Install when the beta launcher asked for it; otherwise do nothing."""
    file = os.environ.get("STANLEY_PROTECTED_ROOTS_FILE", "").strip()
    if not file:
        return 0
    try:
        roots = json.loads(Path(file).read_text(encoding="utf-8"))["roots"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Fail closed: a beta copy without its guard must not touch the real library.
        raise SystemExit(f"Clipzzz BETA's library guard couldn't load {file}: {exc}")
    log_dir = os.environ.get("STANLEY_RUNTIME_DIR")
    count = install(roots, Path(log_dir) / "logs" / "library-guard.log" if log_dir else None)
    logging.getLogger(__name__).info("Library guard on: %d real-library folders are read-only", count)
    return count


def protected_roots() -> tuple[str, ...]:
    return _ROOTS
