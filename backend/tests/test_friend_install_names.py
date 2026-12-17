"""Installs for other people use their own app name in files Windows or they can see."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _suffixes(env_label=None):
    env = {**os.environ}
    env.pop("STANLEY_FILE_LABEL", None)
    if env_label:
        env["STANLEY_FILE_LABEL"] = env_label
    code = ("from backend.app.services import library_backups as l, template_backups as t; "
            "print(l.BACKUP_SUFFIX, t.BACKUP_SUFFIX)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    return out.stdout.split()


def test_backups_keep_stanley_names_by_default_and_follow_the_install_label():
    assert _suffixes() == [".stanley-library.sqlite", ".stanley-template.json"]
    assert _suffixes("clipzzz") == [".clipzzz-library.sqlite", ".clipzzz-template.json"]


def test_friend_install_launcher_and_settings_use_clipzzz_names():
    launcher = (ROOT / "installer" / "Clipzzz.pyw").read_text(encoding="utf-8")
    assert '"STANLEY_APP_ID", "Clipzzz.Desktop"' in launcher and '"STANLEY_FILE_LABEL", "clipzzz"' in launcher
    settings = (ROOT / "installer" / "friend.env").read_text(encoding="utf-8")
    assert "STANLEY_DATABASE=~/AppData/Local/Clipzzz/data/clipzzz.db" in settings
    recipe = (ROOT / "installer" / "StanleyClipStudio.iss").read_text(encoding="utf-8")
    assert r'{app}\Clipzzz.pyw' in recipe and 'AppUserModelID: "{#AppUserModel}"' in recipe
    assert "Stanley" not in recipe.split("[Setup]")[1].split("[Code]")[0].replace("StanleyClipStudio", "")
