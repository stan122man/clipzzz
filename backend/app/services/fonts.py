from __future__ import annotations

import hashlib
import os
import re
import struct
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any


DEFAULT_FONT_FAMILIES = (
    "Arial",
    "Arial Black",
    "Calibri",
    "Cambria",
    "Consolas",
    "Georgia",
    "Impact",
    "Segoe UI",
    "Tahoma",
    "Times New Roman",
    "Trebuchet MS",
    "Verdana",
)

CUSTOM_FONT_EXTENSIONS = {".ttf", ".otf"}
MAX_CUSTOM_FONT_BYTES = 25 * 1024 * 1024


class FontError(RuntimeError):
    pass


def normalize_registry_font_name(value: str) -> str:
    name = " ".join(str(value).split()).strip()
    name = re.sub(r"\s+\((?:TrueType|OpenType|All Res)\)$", "", name, flags=re.IGNORECASE)
    return name[1:] if name.startswith("@") else name


def _font_family_names(data: bytes) -> tuple[str, str]:
    """Read the UI and renderer family names from a TTF/OTF font.

    Browsers let Clipzzz assign an uploaded face to the typographic family
    (name ID 16).  Windows libass/DirectWrite, however, commonly indexes the
    same file by its legacy family (name ID 1).  Keeping both names prevents a
    saved custom face from silently falling back to Arial during export.
    """

    if len(data) < 12 or data[:4] not in {b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"}:
        raise FontError("Choose a valid TTF or OTF font file")
    table_count = struct.unpack_from(">H", data, 4)[0]
    name_offset = name_length = None
    for index in range(table_count):
        offset = 12 + index * 16
        if offset + 16 > len(data):
            break
        tag, _checksum, table_offset, table_length = struct.unpack_from(">4sIII", data, offset)
        if tag == b"name":
            name_offset, name_length = table_offset, table_length
            break
    if name_offset is None or name_length is None or name_offset + name_length > len(data) or name_length < 6:
        raise FontError("This font does not contain a readable family name")
    _format, record_count, strings_offset = struct.unpack_from(">HHH", data, name_offset)
    string_base = name_offset + strings_offset
    candidates: list[tuple[int, int, str]] = []
    for index in range(record_count):
        record_offset = name_offset + 6 + index * 12
        if record_offset + 12 > name_offset + name_length:
            break
        platform, _encoding, language, name_id, length, offset = struct.unpack_from(">HHHHHH", data, record_offset)
        if name_id not in {1, 16} or string_base + offset + length > len(data):
            continue
        raw = data[string_base + offset:string_base + offset + length]
        try:
            value = raw.decode("utf-16-be" if platform in {0, 3} else "mac_roman", errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
        value = " ".join(value.replace("\x00", "").split()).strip()
        if value:
            candidates.append((0 if name_id == 16 else 1, 0 if language in {0, 0x409} else 1, value))
    if not candidates:
        raise FontError("This font does not contain a readable family name")
    family = sorted(candidates, key=lambda item: (item[0], item[1], len(item[2])))[0][2][:100]
    legacy = sorted(
        (item for item in candidates if item[0] == 1),
        key=lambda item: (item[1], len(item[2])),
    )
    render_family = (legacy[0][2] if legacy else family)[:100]
    return family, render_family


def _font_family(data: bytes) -> str:
    """Read the user-facing family name from a single-face font."""

    return _font_family_names(data)[0]


_CUSTOM_FONT_META_CACHE: dict[tuple[str, int, int], tuple[str, str, float]] = {}


def _custom_font_metadata(path: Path) -> tuple[str, str, float]:
    st = path.stat()
    key = (str(path.resolve()), int(st.st_size), int(st.st_mtime_ns))
    cached = _CUSTOM_FONT_META_CACHE.get(key)
    if cached is not None:
        return cached
    data = path.read_bytes()
    family, render_family = _font_family_names(data)
    scale = 1.0
    try:
        tables = {}
        for index in range(struct.unpack_from(">H", data, 4)[0]):
            tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + index * 16)
            if offset + length <= len(data):
                tables[tag] = data[offset:offset + length]
        units = struct.unpack_from(">H", tables[b"head"], 18)[0]
        ascent, descent = struct.unpack_from(">hh", tables[b"hhea"], 4)
        candidate = (ascent - descent) / units
        if .5 <= candidate <= 3:
            scale = candidate
    except (struct.error, KeyError, ZeroDivisionError):
        scale = 1.0
    if len(_CUSTOM_FONT_META_CACHE) >= 256:
        _CUSTOM_FONT_META_CACHE.clear()
    _CUSTOM_FONT_META_CACHE[key] = (family, render_family, scale)
    return family, render_family, scale


def resolve_custom_font_family(custom_dir: Path | None, requested_family: str) -> str:
    """Return the name libass can use for a Clipzzz-managed custom face."""

    requested = " ".join(str(requested_family).split()).strip()
    if not requested or custom_dir is None or not custom_dir.is_dir():
        return requested_family
    for path in custom_dir.iterdir():
        if not path.is_file() or path.suffix.lower() not in CUSTOM_FONT_EXTENSIONS:
            continue
        try:
            family, render_family, _scale = _custom_font_metadata(path)
        except (OSError, FontError):
            continue
        if requested.casefold() in {family.casefold(), render_family.casefold()}:
            return render_family
    return requested_family


def custom_font_ass_scale(custom_dir: Path | None, requested_family: str) -> float:
    """Convert CSS em-sized type to libass's ascender/descender-sized type.

    Only managed faces are adjusted: their exact bytes are shared by the browser
    and libass. Unknown/system substitutes retain their existing behaviour.
    """
    if custom_dir is None or not custom_dir.is_dir():
        return 1.0
    requested = requested_family.strip().casefold()
    for path in custom_dir.iterdir():
        if not path.is_file() or path.suffix.lower() not in CUSTOM_FONT_EXTENSIONS:
            continue
        try:
            family, render_family, scale = _custom_font_metadata(path)
            if requested in {family.casefold(), render_family.casefold()}:
                return scale
        except (OSError, FontError):
            continue
    return 1.0


@lru_cache(maxsize=1)
def _installed_font_faces() -> tuple[tuple[tuple[str, str], int, bool, float], ...]:
    """Index exact Windows font faces once, without guessing a substitute font.

    The browser and Windows libass both use installed fonts. Uploaded fonts keep
    their existing, separate resolution path. Unsupported collections/invalid
    files are deliberately left unadjusted rather than applying another face's
    metrics. Restarting the app refreshes this index after a font installation.
    """
    if sys.platform != "win32":
        return ()
    import winreg

    paths: set[Path] = set()
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    roots: list[tuple[Any, Path]] = [
        (winreg.HKEY_LOCAL_MACHINE, Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"),
    ]
    if local_appdata:
        roots.append((winreg.HKEY_CURRENT_USER, Path(local_appdata) / "Microsoft/Windows/Fonts"))
    for hive, directory in roots:
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    _, filename, _ = winreg.EnumValue(key, index)
                    if not isinstance(filename, str):
                        continue
                    path = Path(os.path.expandvars(filename))
                    paths.add(path if path.is_absolute() else directory / path)
        except OSError:
            continue
    faces = []
    for path in sorted(paths):
        if path.suffix.lower() not in CUSTOM_FONT_EXTENSIONS:
            continue
        try:
            data = path.read_bytes()
            names = _font_family_names(data)
            tables = {}
            for index in range(struct.unpack_from(">H", data, 4)[0]):
                tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + index * 16)
                if offset + length <= len(data):
                    tables[tag] = data[offset:offset + length]
            units = struct.unpack_from(">H", tables[b"head"], 18)[0]
            ascent, descent = struct.unpack_from(">hh", tables[b"hhea"], 4)
            os2 = tables[b"OS/2"]
            weight = struct.unpack_from(">H", os2, 4)[0]
            selection = struct.unpack_from(">H", os2, 62)[0]
            # FreeType honours USE_TYPO_METRICS when present.
            if selection & (1 << 7):
                ascent, descent = struct.unpack_from(">hh", os2, 68)
            scale = (ascent - descent) / units
            if .5 <= scale <= 3:
                faces.append((names, weight, bool(selection & 1), scale))
        except (OSError, FontError, struct.error, KeyError, ZeroDivisionError):
            continue
    return tuple(faces)


def caption_font_ass_scale(
    custom_dir: Path | None, requested_family: str, *, bold: bool = True, italic: bool = False,
) -> float:
    """Match CSS em sizes for managed AND exactly resolved installed faces."""
    requested = " ".join(requested_family.split()).casefold()
    if custom_dir is not None and custom_dir.is_dir():
        for path in custom_dir.iterdir():
            if path.suffix.lower() not in CUSTOM_FONT_EXTENSIONS or not path.is_file():
                continue
            try:
                family, render_family, scale = _custom_font_metadata(path)
                if requested in {family.casefold(), render_family.casefold()}:
                    # Even an unusable custom metric must not use a system substitute.
                    return scale
            except (OSError, FontError):
                continue
    matches = [face for face in _installed_font_faces() if requested in {name.casefold() for name in face[0]}]
    if not matches:
        return 1.0
    # ASS supports normal/bold, not arbitrary CSS weights. Select the same face
    # as its renderer; style mismatches rank after matching italic/upright.
    return min(matches, key=lambda face: (face[2] != italic, abs(face[1] - (700 if bold else 400))))[3]


class FontService:
    """Read Windows fonts and manage Clipzzz-owned custom caption fonts."""

    def __init__(self, custom_dir: Path | None = None) -> None:
        self.custom_dir = custom_dir
        if self.custom_dir is not None:
            self.custom_dir.mkdir(parents=True, exist_ok=True)
        self._system_cache: dict[str, Any] | None = None

    def _system_fonts(self) -> tuple[list[str], int]:
        if self._system_cache is not None:
            return list(self._system_cache["fonts"]), int(self._system_cache["sources"])
        names = set(DEFAULT_FONT_FAMILIES)
        registry_sources = 0
        if sys.platform == "win32":
            try:
                import winreg

                locations = (
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                )
                for hive, path in locations:
                    try:
                        with winreg.OpenKey(hive, path) as key:
                            registry_sources += 1
                            value_count = winreg.QueryInfoKey(key)[1]
                            for index in range(value_count):
                                display_name = normalize_registry_font_name(winreg.EnumValue(key, index)[0])
                                if display_name and "," not in display_name:
                                    names.add(display_name)
                    except OSError:
                        continue
            except (ImportError, OSError):
                pass
        fonts = sorted(names, key=str.casefold)
        self._system_cache = {"fonts": fonts, "sources": registry_sources}
        return list(fonts), registry_sources

    def _custom_fonts(self) -> list[dict[str, Any]]:
        if self.custom_dir is None or not self.custom_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in self.custom_dir.iterdir():
            if not path.is_file() or path.suffix.lower() not in CUSTOM_FONT_EXTENSIONS:
                continue
            try:
                family, _render_family, _scale = _custom_font_metadata(path)
            except (OSError, FontError):
                continue
            font_id = path.stem.split("-", 1)[0]
            items.append({
                "id": font_id, "family": family, "file_name": path.name,
                "size_bytes": path.stat().st_size, "url": f"/api/fonts/custom/{font_id}",
            })
        return sorted(items, key=lambda item: str(item["family"]).casefold())

    def list(self) -> dict[str, Any]:
        system_fonts, registry_sources = self._system_fonts()
        custom_fonts = self._custom_fonts()
        fonts = sorted(set(system_fonts) | {str(item["family"]) for item in custom_fonts}, key=str.casefold)
        return {
            "fonts": fonts, "custom_fonts": custom_fonts, "count": len(fonts),
            "source": "windows_registry" if registry_sources else "safe_fallback", "local_only": True,
        }

    def import_bytes(self, filename: str, data: bytes) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower()
        if suffix not in CUSTOM_FONT_EXTENSIONS:
            raise FontError("Choose a TTF or OTF font file")
        if not data:
            raise FontError("The selected font file was empty")
        if len(data) > MAX_CUSTOM_FONT_BYTES:
            raise FontError("Custom fonts must be smaller than 25 MB")
        family = _font_family(data)
        if self.custom_dir is None:
            raise FontError("Custom font storage is unavailable")
        digest = hashlib.sha256(data).hexdigest()[:16]
        slug = re.sub(r"[^a-z0-9]+", "-", family.casefold()).strip("-")[:48] or "font"
        target = self.custom_dir / f"{digest}-{slug}{suffix}"
        if not target.exists():
            from uuid import uuid4
            partial = target.with_name(f".{target.stem}-{uuid4().hex}.partial{suffix}")
            try:
                partial.write_bytes(data)
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        return {
            "id": digest, "family": family, "file_name": target.name,
            "size_bytes": target.stat().st_size, "url": f"/api/fonts/custom/{digest}",
        }

    def path(self, font_id: str) -> Path:
        if self.custom_dir is None or not re.fullmatch(r"[a-f0-9]{16}", font_id):
            raise FontError("Custom font not found")
        matches = [path for path in self.custom_dir.glob(f"{font_id}-*") if path.is_file() and path.suffix.lower() in CUSTOM_FONT_EXTENSIONS]
        if len(matches) != 1:
            raise FontError("Custom font not found")
        return matches[0]
