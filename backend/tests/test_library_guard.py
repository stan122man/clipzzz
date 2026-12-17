"""Clipzzz BETA may read the real library and add files, but never change, move or delete one.

The guard is an audit hook that can't be removed, so each check runs in its own Python process.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = textwrap.dedent(r"""
    import json, os, shutil, sqlite3, subprocess, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    real, beta = Path(sys.argv[2]), Path(sys.argv[3])
    os.environ["STANLEY_PROTECTED_ROOTS_FILE"] = sys.argv[4]
    os.environ["STANLEY_RUNTIME_DIR"] = str(beta)
    from backend.app.library_guard import install_from_env
    install_from_env()
    results = {}
    def attempt(name, action):
        try:
            action(); results[name] = "allowed"
        except PermissionError as exc:
            results[name] = "blocked" if "real library" in str(exc) else f"other: {exc}"
        except Exception as exc:
            results[name] = f"error: {type(exc).__name__}: {exc}"
    video = real / "episodes" / "ep1.mp4"
    attempt("read", lambda: video.read_bytes())
    attempt("overwrite", lambda: video.write_bytes(b"x"))
    attempt("append", lambda: open(video, "ab").close())
    attempt("open r+", lambda: open(video, "r+b").close())
    attempt("os.open write", lambda: os.close(os.open(video, os.O_WRONLY)))
    attempt("delete", lambda: video.unlink())
    attempt("rename away", lambda: video.rename(real / "episodes" / "moved.mp4"))
    attempt("replace onto", lambda: os.replace(beta / "new.mp4", video))
    attempt("copy onto", lambda: shutil.copyfile(beta / "new.mp4", video))
    attempt("rmtree", lambda: shutil.rmtree(real / "cache"))
    attempt("rmtree parent", lambda: shutil.rmtree(real))
    attempt("rmdir", lambda: (real / "empty").rmdir())
    attempt("open real db", lambda: sqlite3.connect(str(real / "stanley.db")))
    attempt("ffmpeg overwrite", lambda: subprocess.Popen(["ffmpeg", "-y", "-i", "in.mp4", str(video)]))
    attempt("add new file", lambda: (real / "episodes" / "new-from-beta.mp4").write_bytes(b"new"))
    attempt("new folder", lambda: (real / "episodes" / "New show").mkdir())
    attempt("beta write", lambda: (beta / "edit.json").write_text("ok"))
    attempt("beta delete", lambda: (beta / "new.mp4").unlink())
    attempt("beta db", lambda: sqlite3.connect(str(beta / "stanley.db")).execute("CREATE TABLE t(x)"))
    attempt("lookalike folder", lambda: (Path(str(real) + "-Beta") / "x.txt").write_text("ok"))
    print(json.dumps({"results": results, "video": video.read_bytes().decode()}))
""")


def test_beta_reads_and_adds_but_never_changes_the_real_library(tmp_path):
    real, beta = tmp_path / "Real", tmp_path / "Beta"
    (real / "episodes").mkdir(parents=True)
    (real / "cache").mkdir()
    (real / "empty").mkdir()
    (real / "episodes" / "ep1.mp4").write_bytes(b"original")
    (real / "stanley.db").write_bytes(b"")
    beta.mkdir()
    (beta / "new.mp4").write_bytes(b"beta")
    (Path(str(real) + "-Beta")).mkdir()
    roots_file = beta / "protected-roots.json"
    roots_file.write_text(json.dumps({"roots": [str(real)]}))

    script = tmp_path / "attempt.py"
    script.write_text(SCRIPT)
    done = subprocess.run([sys.executable, "-I", str(script), str(ROOT), str(real), str(beta), str(roots_file)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout)
    results = report["results"]
    for name in ("overwrite", "append", "open r+", "os.open write", "delete", "rename away", "replace onto",
                 "copy onto", "rmtree", "rmtree parent", "rmdir", "open real db", "ffmpeg overwrite"):
        assert results[name] == "blocked", (name, results[name])
    for name in ("read", "add new file", "new folder", "beta write", "beta delete", "beta db", "lookalike folder"):
        assert results[name] == "allowed", (name, results[name])
    assert report["video"] == "original"
    log = (beta / "logs" / "library-guard.log")
    assert not log.exists() or "blocked" in log.read_text()


def test_without_the_launcher_setting_nothing_is_guarded(monkeypatch):
    from backend.app import library_guard

    monkeypatch.delenv("STANLEY_PROTECTED_ROOTS_FILE", raising=False)
    assert library_guard.install_from_env() == 0
    assert library_guard.protected_roots() == ()


def test_a_broken_roots_file_stops_beta_instead_of_running_unguarded(tmp_path, monkeypatch):
    from backend.app import library_guard
    import pytest

    bad = tmp_path / "protected-roots.json"
    bad.write_text("{not json")
    monkeypatch.setenv("STANLEY_PROTECTED_ROOTS_FILE", str(bad))
    with pytest.raises(SystemExit):
        library_guard.install_from_env()
    assert library_guard.protected_roots() == ()
