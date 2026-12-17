"""Opens Clipzzz from an installed copy, with no console windows.

The desktop and Start menu shortcuts run this with the bundled pythonw.exe.
It keeps this copy's window and server records in its own folder, then hands
over to launch.ps1 (the same launcher the developer copy uses).
"""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Clipzzz"

env = dict(os.environ)
# Only Clipzzz's own Python packages: never a separately installed Python's.
for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
    env.pop(name, None)
env["PYTHONNOUSERSITE"] = "1"
env["PYTHONDONTWRITEBYTECODE"] = "1"
env["PYTHONUTF8"] = "1"
env.setdefault("STANLEY_RUNTIME_DIR", str(HOME / "desktop"))
# Installed copy's own Windows identity and file names (isolated from dev installs).
env.setdefault("STANLEY_APP_ID", "Clipzzz.Desktop")
env.setdefault("STANLEY_FILE_LABEL", "clipzzz")
env.setdefault("STANLEY_DESKTOP_STORAGE_DIR", str(HOME / "window"))
subprocess.Popen(
    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
     "-File", str(ROOT / "launch.ps1")],
    cwd=str(ROOT), env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
)
