from __future__ import annotations

import struct

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.fonts import FontService, custom_font_ass_scale, normalize_registry_font_name, resolve_custom_font_family


def fake_font(family: str = "Clipzzz Custom") -> bytes:
    encoded = family.encode("utf-16-be")
    name_table = struct.pack(">HHH", 0, 1, 18) + struct.pack(">HHHHHH", 3, 1, 0x409, 1, len(encoded), 0) + encoded
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 0, 0, 0)
    record = struct.pack(">4sIII", b"name", 0, 28, len(name_table))
    return header + record + name_table


def fake_typographic_font(family: str = "Clipzzz PT", legacy_family: str = "Clipzzz Extra Bold") -> bytes:
    records = [(1, legacy_family.encode("utf-16-be")), (16, family.encode("utf-16-be"))]
    strings = b""
    name_records = []
    for name_id, encoded in records:
        name_records.append(struct.pack(">HHHHHH", 3, 1, 0x409, name_id, len(encoded), len(strings)))
        strings += encoded
    table_offset = 6 + 12 * len(records)
    name_table = struct.pack(">HHH", 0, len(records), table_offset) + b"".join(name_records) + strings
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 0, 0, 0)
    record = struct.pack(">4sIII", b"name", 0, 28, len(name_table))
    return header + record + name_table


def fake_metric_font() -> bytes:
    # Futura-like metrics: CSS 66px needs ASS 84.612 to retain the same glyphs.
    head = bytearray(54)
    struct.pack_into(">H", head, 18, 1000)
    hhea = bytearray(36)
    struct.pack_into(">hh", hhea, 4, 982, -300)
    tables = {b"name": fake_typographic_font()[28:], b"head": head, b"hhea": hhea}
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", len(tables), 0, 0, 0)
    directory, payload = b"", b""
    for tag, data in tables.items():
        directory += struct.pack(">4sIII", tag, 0, 12 + 16 * len(tables) + len(payload), len(data))
        payload += data
    return header + directory + payload


def test_managed_font_ass_scale_uses_em_and_vertical_metrics(tmp_path):
    FontService(tmp_path).import_bytes("metrics.ttf", fake_metric_font())
    assert custom_font_ass_scale(tmp_path, "Clipzzz PT") == 1.282
    assert custom_font_ass_scale(tmp_path, "Clipzzz Extra Bold") == 1.282
    assert custom_font_ass_scale(tmp_path, "Arial") == 1
    assert custom_font_ass_scale(None, "Clipzzz PT") == 1


def test_font_scale_safely_ignores_missing_or_truncated_tables(tmp_path):
    (tmp_path / "broken.ttf").write_bytes(b"broken")
    FontService(tmp_path).import_bytes("names-only.ttf", fake_typographic_font())
    assert custom_font_ass_scale(tmp_path, "Clipzzz PT") == 1


def test_registry_font_names_are_normalized_for_template_use():
    assert normalize_registry_font_name("Arial Black (TrueType)") == "Arial Black"
    assert normalize_registry_font_name("  Segoe   UI (OpenType) ") == "Segoe UI"
    assert normalize_registry_font_name("@Vertical Font (TrueType)") == "Vertical Font"


def test_font_catalogue_is_local_sorted_and_copy_safe():
    service = FontService()
    first = service.list()
    assert first["local_only"] is True
    assert first["count"] == len(first["fonts"])
    assert "Arial" in first["fonts"]
    assert "Arial Black" in first["fonts"]
    assert first["fonts"] == sorted(first["fonts"], key=str.casefold)
    first["fonts"].clear()
    assert service.list()["fonts"]


def test_font_catalogue_api_is_read_only_and_available_without_optional_models(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "fonts.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        before = client.app.state.operations.db.query_one("SELECT COUNT(*) AS count FROM clip_templates")["count"]
        response = client.get("/api/fonts")
        assert response.status_code == 200
        payload = response.json()
        assert payload["local_only"] is True
        assert payload["count"] == len(payload["fonts"])
        assert client.app.state.operations.db.query_one("SELECT COUNT(*) AS count FROM clip_templates")["count"] == before


def test_custom_font_upload_is_listed_and_served_from_managed_storage(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "fonts.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        uploaded = client.post(
            "/api/fonts/upload?filename=stanley-custom.ttf",
            content=fake_font(),
            headers={"content-type": "font/ttf"},
        )
        assert uploaded.status_code == 200
        font = uploaded.json()["font"]
        assert font["family"] == "Clipzzz Custom"
        catalogue = client.get("/api/fonts").json()
        assert "Clipzzz Custom" in catalogue["fonts"]
        assert catalogue["custom_fonts"] == [font]
        served = client.get(font["url"])
        assert served.status_code == 200
        assert served.content == fake_font()


def test_custom_font_upload_rejects_non_font_content(tmp_path):
    service = FontService(tmp_path / "custom-fonts")
    try:
        service.import_bytes("not-a-font.ttf", b"not a font")
    except Exception as exc:
        assert "valid TTF or OTF" in str(exc)
    else:
        raise AssertionError("invalid custom font was accepted")


def test_custom_font_resolves_typographic_family_to_libass_legacy_family(tmp_path):
    service = FontService(tmp_path / "custom-fonts")
    imported = service.import_bytes("stanley.ttf", fake_typographic_font())

    assert imported["family"] == "Clipzzz PT"
    assert resolve_custom_font_family(tmp_path / "custom-fonts", "Clipzzz PT") == "Clipzzz Extra Bold"
    assert resolve_custom_font_family(tmp_path / "custom-fonts", "Arial Black") == "Arial Black"
