"""Which clips an AI chat is still working on.

A chat makes a clip, then goes on editing it for minutes: captions, camera
scenes, a visual framing pass. The clip is already in the library by then, so
it could be opened in the editor half-finished. While a chat is working, every
clip it creates or saves is remembered here; the clip list reports those as
still processing and the window does not open them. Nothing is stored: the
list empties the moment the last chat stops (or the app restarts), so a clip
can never stay locked.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

_LOCK = threading.Lock()
_CHATS: dict[str, int] = {}          # library -> chats working right now
_CLIPS: dict[str, set[str]] = {}     # library -> clips those chats have touched


def _key(database_path: Path | str) -> str:
    return str(Path(database_path).resolve())


def chat_started(database_path: Path | str, candidate_id: Optional[str] = None) -> None:
    """A chat began working; `candidate_id` is the clip it was opened on, if any."""
    key = _key(database_path)
    with _LOCK:
        _CHATS[key] = _CHATS.get(key, 0) + 1
        if candidate_id:
            _CLIPS.setdefault(key, set()).add(str(candidate_id))


def chat_finished(database_path: Path | str) -> None:
    key = _key(database_path)
    with _LOCK:
        remaining = _CHATS.get(key, 0) - 1
        if remaining > 0:
            _CHATS[key] = remaining
        else:
            # Two chats at once share one list, so a clip is released when the
            # last of them stops: a little late is safe, a little early is not.
            _CHATS.pop(key, None)
            _CLIPS.pop(key, None)


def note(database_path: Path | str, candidate_id: str) -> None:
    """An AI call created or changed this clip. Ignored unless a chat is working."""
    key = _key(database_path)
    with _LOCK:
        if _CHATS.get(key) and candidate_id:
            _CLIPS.setdefault(key, set()).add(str(candidate_id))


def busy(database_path: Path | str) -> set[str]:
    """Clips a working chat has created or changed and may still change."""
    key = _key(database_path)
    with _LOCK:
        return set(_CLIPS.get(key, ())) if _CHATS.get(key) else set()
