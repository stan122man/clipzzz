"""Privacy and completeness checks for the redistributable build."""
import json
import re
from pathlib import Path

import pytest

from backend.app.db import Database
from backend.app.services.show_seed import ensure_starter_shows
from backend.app.services.templates import TemplateService
from scripts.build_installer import IMPORT_CHECK, VC_DLLS, app_files, copy_python, copy_runtime_packages, copy_vc_runtime

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_includes_migrations_and_editor_but_no_workspace_data():
    files = set(app_files(ROOT))
    assert "backend/app/frontend.py" in files
    assert ".agents/skills/stanley-clip-editor/SKILL.md" in files
    assert {"LICENSE", "LICENSES/GPL-3.0.txt", "THIRD_PARTY_NOTICES.txt"} <= files
    assert {path.relative_to(ROOT).as_posix() for path in (ROOT / "LICENSES").glob("*.txt")} <= files
    assert not any("references/" in path or "/tests/" in path or Path(path).name.startswith(".env")
                   or path.startswith(("scripts/", "artifacts/", "fixtures/", "output/")) for path in files)
    for pattern in ("*.py", "*.onnx", "*.sql"):
        for path in (ROOT / "backend/app").rglob(pattern):
            assert path.relative_to(ROOT).as_posix() in files


def test_installer_never_picks_up_local_files_and_rejects_unknown_modules(tmp_path):
    (tmp_path / "installer").mkdir()
    listing = tmp_path / "installer/app-files.txt"
    (tmp_path / "backend/app").mkdir(parents=True)
    app = tmp_path / "backend/app/main.py"
    app.write_text("pass")
    listing.write_text("backend/app/main.py\n")
    for private in (".env", "notes.txt", "library.db", "backend/app/episode.mp4"):
        (tmp_path / private).write_text("not a release file")
    assert app_files(tmp_path) == ["backend/app/main.py"]
    (tmp_path / "backend/app/new.py").write_text("pass")
    with pytest.raises(SystemExit, match="Review new app files"):
        app_files(tmp_path)
    listing.write_text(".env\n")
    with pytest.raises(SystemExit, match="Invalid or missing"):
        app_files(tmp_path)


def test_public_installer_and_source_use_the_first_run_wizard():
    for path in (ROOT / ".env.example", ROOT / "installer/friend.env"):
        settings = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
                        if line and not line.lstrip().startswith("#"))
        assert settings["STANLEY_SHOW_SET"] == "starter"
        assert settings["STANLEY_SETUP_WIZARD"] == "1"
        assert settings["STANLEY_WHISPER_DEVICE"] == "auto"
        assert not any(key.endswith(("_KEY", "_TOKEN", "_WEBHOOK", "_ACCOUNT")) for key in settings)
        assert all(not Path(value).is_absolute() for value in settings.values())


def test_installer_copies_only_reviewed_wheel_files(tmp_path):
    site = tmp_path / "packages"
    target = tmp_path / "target"
    info = site / "sample-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Name: sample\nVersion: 1.0\n")
    (info / "RECORD").write_text("sample.py,,\nsample.pyc,,\nsample-1.0.dist-info/direct_url.json,,\n../../Scripts/foo.exe,,\n")
    (site / "sample.py").write_text("allowed")
    (site / "notes.txt").write_text("personal notes")
    pins = tmp_path / "constraints.txt"
    pins.write_text("sample==1.0\n")
    assert copy_runtime_packages(site, target, pins) == 1
    assert list(target.iterdir()) == [target / "sample.py"]
    pins.write_text("sample==2.0\n")
    with pytest.raises(SystemExit, match="Expected sample==2.0"):
        copy_runtime_packages(site, target, pins)


def test_bundled_python_can_open_the_file_pickers(tmp_path):
    home, runtime = tmp_path / "home", tmp_path / "runtime"
    wanted = {"python.exe", "DLLs/_tkinter.pyd", "DLLs/tk86t.dll", "Lib/tkinter/__init__.py", "Lib/tkinter/filedialog.py",
              "tcl/tcl8.6/init.tcl", "tcl/tcl8/8.5/msgcat-1.6.1.tm", "tcl/tk8.6/tk.tcl", "tcl/tk8.6/license.terms"}
    unwanted = {"Lib/tkinter/test/support.py", "Lib/site-packages/private.py", "Lib/test/regrtest.py",
                "tcl/tk8.6/demos/widget", "tcl/tcl8.6/tzdata/UTC", "tcl/tclConfig.sh"}
    for name in wanted | unwanted:
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("x")
    runtime.mkdir()
    copy_python(home, runtime)
    assert {path.relative_to(runtime).as_posix() for path in runtime.rglob("*") if path.is_file()} == wanted
    # The build itself must open the toolkit: 2.0.17 shipped without it and nothing noticed.
    assert "tkinter.Tk()" in IMPORT_CHECK


def test_bundled_python_carries_a_new_enough_microsoft_runtime(tmp_path, monkeypatch):
    import win32api

    system, runtime = tmp_path / "System32", tmp_path / "runtime"
    system.mkdir()
    runtime.mkdir()
    found = {"version": (14, 44)}
    monkeypatch.setattr(win32api, "GetFileVersionInfo",
                        lambda path, block: {"FileVersionMS": found["version"][0] << 16 | found["version"][1]})
    with pytest.raises(SystemExit, match="msvcp140.dll not found"):
        copy_vc_runtime(system, runtime)
    for name in VC_DLLS:
        (system / name).write_text(name)
    found["version"] = (14, 29)     # An old copy would replace a good one on the user's PC.
    with pytest.raises(SystemExit, match="14.44 or later"):
        copy_vc_runtime(system, runtime)
    assert not list(runtime.iterdir())
    found["version"] = (14, 51)
    copy_vc_runtime(system, runtime)
    assert {path.name for path in runtime.iterdir()} == {"msvcp140.dll", "msvcp140_1.dll"}


def test_empty_public_library_and_presets_have_no_learned_content(tmp_path):
    db = Database(tmp_path / "fresh.sqlite")
    try:
        db.migrate()
        episodes = tmp_path / "episodes"
        episodes.mkdir()
        ensure_starter_shows(db, episodes)
        for table in ("page_profiles", "clip_templates", "clip_template_revisions", "spelling_dictionary",
                      "sources", "clip_candidates", "transcripts", "processing_jobs", "exports"):
            assert db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"] == 0, table
        templates = TemplateService(db)
        presets = templates.list_profile_presets()
        assert presets
        for preset in presets:
            show = templates.create_profile_from_preset("Example " + preset["name"], preset["id"])
            config = json.loads(show["config_json"])
            for key in ("known_names", "known_faces", "known_voices", "performance_history", "vocabulary", "watch_folder"):
                assert not config.get(key), (preset["id"], key)
            assert templates.get(show["default_template_id"])["profile_id"] == show["id"]
    finally:
        db.close()


def test_installer_preserves_unowned_files_and_existing_settings():
    recipe = (ROOT / "installer/StanleyClipStudio.iss").read_text(encoding="utf-8")
    assert 'Type: filesandordirs; Name: "{app}"' not in recipe
    assert 'Excludes: ".stanley-installer-stage,.env"' in recipe
    assert any(r'{#SourceDir}\.env"' in line and 'onlyifdoesntexist' in line for line in recipe.splitlines())


def test_public_release_versions_agree():
    from backend.app import __version__

    assert re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", __version__)
    for filename in ("package.json", "package-lock.json"):
        package = json.loads((ROOT / "frontend" / filename).read_text(encoding="utf-8"))
        assert package["version"] == __version__
        if filename == "package-lock.json":
            assert package["packages"][""]["version"] == __version__
    for name, snippet in (
        ("installer/StanleyClipStudio.iss", f'#define AppVersion "{__version__}"'),
        ("installer/How to install Clipzzz.txt", f"CLIPZZZ {__version__} | WINDOWS"),
        ("RELEASE_NOTES.md", f"# Clipzzz {__version__}"),
        ("desktop/ClipzzzHost.cs", f'AssemblyFileVersion("{__version__}.0")'),
    ):
        assert snippet in (ROOT / name).read_text(encoding="utf-8")
