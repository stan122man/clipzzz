"""The publisher tool must be usable without distributing any signing material."""
import json
from pathlib import Path
import sys

import pytest

from backend.app import update_manifest as manifest
from scripts import sign_update as signer
from scripts.build_installer import app_files


def test_only_public_verification_code_is_installed():
    installed = set(app_files())
    assert {"backend/app/project.py", "backend/app/update_manifest.py",
            "backend/app/services/desktop_updates.py"} <= installed
    assert not any(path.startswith("scripts/") or path.endswith((".dpapi", ".pem", ".key")) for path in installed)
    assert not any(path.name.endswith(".dpapi") for path in (Path(__file__).parents[2] / "backend").rglob("*"))


@pytest.mark.skipif(sys.platform != "win32", reason="Uses the Windows user data protection API")
def test_protected_signing_key_round_trip_and_paired_release(tmp_path, monkeypatch):
    # Never touch a maintainer key, even on a developer's PC.
    monkeypatch.setattr(signer, "key_path", lambda: tmp_path / "test-only.dpapi")
    key = signer.Ed25519PrivateKey.generate()
    signer.store(key)
    with pytest.raises(FileExistsError):
        signer.store(key)
    assert signer.public_text(signer.load_key()) == signer.public_text(key)
    assert signer.key_path().read_bytes() != key.private_bytes_raw()
    folder = tmp_path / "artifacts"
    folder.mkdir()
    (folder / "Clipzzz Setup.exe").write_bytes(b"synthetic full setup")
    (folder / "Clipzzz Update 2.1.0.exe").write_bytes(b"test patch")
    with pytest.raises(ValueError, match="does not match"):
        signer.sign(folder, "2.1.0", "Public notes", "2.0.9")
    assert not (folder / manifest.MANIFEST).exists()
    monkeypatch.setattr(manifest, "PUBLIC_KEY", signer.public_text(key))
    monkeypatch.setattr(signer, "setup_version", lambda path: "2.1.0")
    with pytest.raises(ValueError, match="built for"):
        signer.sign(folder, "2.1.1", "Wrong binary", None)
    signer.sign(folder, "2.1.0", "Public notes", "2.0.9")
    signer.verify(folder)
    record = json.loads((folder / manifest.MANIFEST).read_bytes())
    assert set(record) == {"payload", "signature"}
    assert set(record["payload"]) == {"repo", "schema", "version", "notes", "setup", "update"}
    assert record["payload"]["update"]["from"] == "2.0.9"
    (folder / "Clipzzz Setup.exe").write_bytes(b"changed")
    with pytest.raises(ValueError, match="altered"):
        signer.verify(folder)


def test_public_issue_form_matches_in_app_links():
    from urllib.parse import parse_qs, urlparse
    from backend.app.project import support_links
    import yaml

    root = Path(__file__).parents[2] / ".github" / "ISSUE_TEMPLATE"
    links = support_links("2.0.16")
    params = parse_qs(urlparse(links["issue"]).query)
    form = yaml.safe_load((root / params["template"][0]).read_text("utf-8"))
    assert any(field.get("id") == "version" for field in form["body"])
    config = yaml.safe_load((root / "config.yml").read_text("utf-8"))
    assert config["blank_issues_enabled"] is False
    assert [entry["url"] for entry in config["contact_links"]] == [links["feature"], links["profile"]]

