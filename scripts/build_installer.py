"""Build Clipzzz for someone else's PC: a full installer, or a small update.

    .venv\\Scripts\\python.exe scripts\\build_installer.py          # small update (or the first full build)
    .venv\\Scripts\\python.exe scripts\\build_installer.py --full   # full installer + new base for updates

Each build is a numbered release (1.0.0, 1.0.1, ...). The first build, or --full,
makes "Clipzzz Setup.exe" (~0.6 GB). Later builds make "Clipzzz Update 1.0.x.exe"
holding only the files that changed since the last full release (usually a few MB);
it installs over the full release, any number of updates later.
Use --full --with-update for a public follow-up release: both files install
the same new baseline. See docs/RELEASE.md before signing them.

What goes in (nothing else):
  * the files explicitly listed in installer/app-files.txt (no live config,
    user media, account folders, test fixtures, or developer documents);
  * a freshly built frontend;
  * a private copy of Python 3.10 (core files only) with the app's packages;
  * FFmpeg / FFprobe from this PC;
  * installer\\friend.env as the installed copy's settings, and its launcher.

Then Inno Setup (ISCC.exe) compiles installer\\StanleyClipStudio.iss into one Setup.exe.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from importlib.metadata import distributions
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MARKER = ".stanley-installer-stage"

# NVIDIA libraries the speech model needs to run on a graphics card (CTranslate2 brings
# its own cuDNN). Without them it still works, on the processor, several times slower.
CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll")
PYTHON_ROOT_FILES = ("python.exe", "pythonw.exe", "python3.dll", "python310.dll", "vcruntime140.dll",
                     "vcruntime140_1.dll", "LICENSE.txt")
# Microsoft's C++ library. The speech packages need it, and not every PC has it. The copy
# beside python.exe wins over the PC's own, so it must be as new as the packages expect.
VC_DLLS = ("msvcp140.dll", "msvcp140_1.dll")
VC_MINIMUM = (14, 44)
STDLIB_SKIP = {"site-packages", "test", "idlelib", "tkinter/test", "turtledemo", "unittest/test", "lib2to3/tests"}
# Tcl/Tk, which draws the file and folder pickers. Python keeps it outside Lib.
TCL_FOLDERS = ("tcl8", "tcl8.6", "tk8.6")
TCL_SKIP = {"demos", "tzdata"}
IMPORT_CHECK = ("import tkinter, tkinter.filedialog; tkinter.Tk().destroy(); "
                "import fastapi, uvicorn, mcp, webview, anthropic, openai_codex, codex_cli_bin, faster_whisper, "
                "ctranslate2, onnxruntime, cv2, av, sherpa_onnx, yt_dlp, PIL, numpy; "
                # A file found on the build PC would hide that the package lacks it.
                "import re, sys, win32api, win32process; from pathlib import Path; "
                "loaded = map(win32api.GetModuleFileName, win32process.EnumProcessModules(win32api.GetCurrentProcess())); "
                "outside = [p for p in loaded if re.match(r'(msvcp|vcruntime|concrt|vcomp)[0-9]', Path(p).name, re.I) "
                "and not Path(p).is_relative_to(sys.prefix)]; "
                "assert not outside, f'Not bundled, found on this PC: {outside}'; "
                "from backend.app.services.desktop_updates import DesktopUpdates; "
                "from backend.app.config import AppConfig; c = AppConfig.from_env(); "
                "print('imports ok;', c.show_set, c.setup_wizard, c.episode_library_dir)")


def log(message: str) -> None:
    print(f"[installer] {message}", flush=True)


def run(command: list[str], **options) -> subprocess.CompletedProcess:
    log(" ".join(str(part) for part in command))
    return subprocess.run(command, check=True, **options)


def fresh_dir(path: Path) -> None:
    """Empty a stage folder, but only one this script created."""
    if path.exists():
        if not (path / MARKER).is_file():
            raise SystemExit(f"Refusing to clear {path}: it was not made by this script.")
        shutil.rmtree(path)
    path.mkdir(parents=True)
    (path / MARKER).write_text("Built by scripts/build_installer.py; safe to delete.\n", encoding="utf-8")


def app_files(root: Path = REPO) -> list[str]:
    """Reviewable, positive inclusion list. Also works from a source ZIP without Git."""
    files = (root / "installer" / "app-files.txt").read_text(encoding="utf-8").splitlines()
    if len(files) != len(set(files)):
        raise SystemExit("Duplicate entry in installer/app-files.txt")
    for name in files:
        path = root / name
        if (not name or "\\" in name or ":" in name or ".." in Path(name).parts
                or not path.is_file() or not path.resolve().is_relative_to(root.resolve())
                or path.is_symlink() or path.name.startswith(".env")
                or (path.suffix.lower() not in {".md", ".yaml", ".py", ".sql", ".onnx", ".ico", ".txt", ".ps1"}
                    and name != "LICENSE")):
            raise SystemExit(f"Invalid or missing installer file: {name}")
    # Do not silently omit a new module or migration. Never auto-include it, either.
    missing = {path.relative_to(root).as_posix() for path in (root / "backend/app").rglob("*")
               if path.suffix in {".py", ".onnx", ".sql"} and path.is_file()} - set(files)
    if missing:
        raise SystemExit(f"Review new app files for installer/app-files.txt: {sorted(missing)}")
    return files


def copy_runtime_packages(site: Path, target: Path, constraints: Path) -> int:
    """Copy only files from the reviewed runtime wheels, never arbitrary venv files."""
    def normalized(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).lower()

    installed = {normalized(dist.name): dist for dist in distributions(path=[str(site)])}
    count = 0
    for line in constraints.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, version = line.partition("==")
        dist = installed.get(normalized(name))
        if not version or dist is None or dist.version != version:
            raise SystemExit(f"Expected {line}; use a clean release environment (docs/RELEASE.md).")
        record = dist.read_text("RECORD")
        if not record:
            raise SystemExit(f"No wheel RECORD for {name}")
        for row in csv.reader(record.splitlines()):
            rel = Path(row[0])
            # Console scripts live outside site-packages and point at the build PC.
            if rel.is_absolute() or rel.drive or ".." in rel.parts:
                continue
            if ("__pycache__" in rel.parts or rel.suffix.lower() in {".pyc", ".pyo", ".whl"}
                    or rel.name in {"direct_url.json", "uv_cache.json", "uv_build.json", "uv-build.json"}):
                continue
            path = site / rel
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(site.resolve()):
                raise SystemExit(f"Invalid or missing runtime file in {name}: {rel}")
            destination = target / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            count += 1
    return count


def copy_tree(
    source: Path,
    target: Path,
    skip_rel: set[str] = frozenset(),
) -> int:
    count = 0
    for path in source.rglob("*"):
        rel = path.relative_to(source)
        rel_posix = rel.as_posix()
        # Bytecode and installer provenance can contain absolute developer paths.
        if ("__pycache__" in rel.parts or path.suffix.lower() in {".pyc", ".pyo"}
                or path.name in {"direct_url.json", "uv_cache.json", "uv_build.json", "uv-build.json"}):
            continue
        if any(rel_posix == item or rel_posix.startswith(item + "/") for item in skip_rel):
            continue
        destination = target / rel
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            count += 1
    return count


def copy_python(home: Path, runtime: Path) -> int:
    """Copy the base Python's own files: no tests, demos or installed packages."""
    for name in PYTHON_ROOT_FILES:
        if (home / name).is_file():
            shutil.copy2(home / name, runtime / name)
    count = copy_tree(home / "DLLs", runtime / "DLLs")
    count += copy_tree(home / "Lib", runtime / "Lib", skip_rel=STDLIB_SKIP)
    for name in TCL_FOLDERS:
        count += copy_tree(home / "tcl" / name, runtime / "tcl" / name, skip_rel=TCL_SKIP)
    return count


def copy_vc_runtime(system: Path, runtime: Path) -> None:
    """Put Microsoft's C++ library beside python.exe, from the redistributable on this PC."""
    from win32api import GetFileVersionInfo, HIWORD, LOWORD

    for name in VC_DLLS:
        advice = "Install the latest Microsoft Visual C++ v14 Redistributable (x64) and build again."
        if not (system / name).is_file():
            raise SystemExit(f"{name} not found in {system}. {advice}")
        packed = GetFileVersionInfo(str(system / name), "\\")["FileVersionMS"]
        version = HIWORD(packed), LOWORD(packed)
        if version < VC_MINIMUM:
            raise SystemExit(f"{name} is version {version[0]}.{version[1]}; {VC_MINIMUM[0]}.{VC_MINIMUM[1]} or later is needed. {advice}")
        shutil.copy2(system / name, runtime / name)


def python_home(venv: Path) -> Path:
    for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "home":
            return Path(value.strip())
    raise SystemExit("Could not find the base Python for the .venv.")


def find_iscc(explicit: str | None) -> Path | None:
    candidates = [explicit] if explicit else []
    candidates += [shutil.which("iscc") or "", shutil.which("ISCC.exe") or ""]
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        if base:
            candidates.append(str(Path(base) / ("Programs/Inno Setup 6" if "Local" in base else "Inno Setup 6") / "ISCC.exe"))
    return next((Path(item) for item in candidates if item and Path(item).is_file()), None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    default_out = REPO / "build" / "installer"
    parser.add_argument("--out", type=Path, default=default_out)
    parser.add_argument("--version", help="Release number (default: the last one plus 0.0.1, or 1.0.0).")
    parser.add_argument("--full", action="store_true",
                        help="Make a full installer and start a new base for updates (automatic for the first build).")
    parser.add_argument("--with-update", action="store_true",
                        help="With --full, also build a small update from the previous full release.")
    parser.add_argument("--iscc", help="Path to Inno Setup's ISCC.exe (found automatically if installed).")
    parser.add_argument("--stage-only", action="store_true", help="Prepare the files but do not make Setup.exe.")
    parser.add_argument("--no-cuda", action="store_true", help="Leave out the NVIDIA libraries (smaller, processor only).")
    args = parser.parse_args()

    out: Path = args.out.resolve()
    stage = out / "stage"
    out.mkdir(parents=True, exist_ok=True)
    releases = out / "releases"
    latest = _read_json(releases / "latest.json") or {}
    base = latest.get("base")
    full = args.full or not base or not (releases / str(base) / "manifest.json").is_file()
    current = re.search(r'__version__ = "([0-9.]+)"', (REPO / "backend/app/__init__.py").read_text(encoding="utf-8"))
    version = args.version or (_next_version(latest["version"]) if latest.get("version") else current.group(1))
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version):
        raise SystemExit("Expected a three-part release version.")
    if args.with_update:
        if (not args.full or not base or base != latest.get("version")
                or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", base)
                or not (releases / base / "manifest.json").is_file()):
            raise SystemExit("--with-update needs --full and the previous full release in --out.")
        if tuple(map(int, version.split("."))) <= tuple(map(int, base.split("."))):
            raise SystemExit("Updates must increase the release version.")
    if (releases / version).exists():
        raise SystemExit(f"Release {version} already exists; pass a newer --version.")
    fresh_dir(stage)

    files = app_files()
    # Never package a local .env. The first-run template contains only these public keys.
    settings = (REPO / "installer" / "friend.env").read_text(encoding="utf-8")
    expected = {"STANLEY_DATA_DIR": "~/AppData/Local/Clipzzz/data",
                "STANLEY_DATABASE": "~/AppData/Local/Clipzzz/data/clipzzz.db",
                "STANLEY_EPISODE_LIBRARY_DIR": "~/Videos/Clipzzz Episodes",
                "STANLEY_OUTPUT_DIR": "~/Videos/Clipzzz Clips",
                "STANLEY_IMAGES_DIR": "~/Pictures/Clipzzz Images",
                "STANLEY_SHOW_SET": "starter", "STANLEY_SETUP_WIZARD": "1",
                "STANLEY_WHISPER_MODEL": "large-v3-turbo", "STANLEY_WHISPER_DEVICE": "auto",
                "STANLEY_WHISPER_COMPUTE_TYPE": "auto", "STANLEY_VOICE_WHISPER_MODEL": "large-v3-turbo",
                "STANLEY_EXPORT_ENCODER": "h264_nvenc"}
    entries = [line.strip() for line in settings.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if sorted(entries) != sorted(f"{k}={v}" for k, v in expected.items()):
        raise SystemExit("Unexpected settings in installer/friend.env. Only the reviewed defaults may ship.")
    for name in files:
        destination = stage / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, destination)
    (stage / ".env").write_text("\n".join(entries) + "\n", encoding="utf-8")
    log("problem reports: saved locally as a secret-scrubbed zip on Desktop (no remote webhook bundled)")
    for name in ("Clipzzz.pyw", "stop-clipzzz.ps1"):
        shutil.copy2(REPO / "installer" / name, stage / name)
    shutil.copy2(REPO / "assets" / "branding" / "stanley-clip-studio-crab.ico", stage / "clipzzz.ico")
    log(f"app: {len(files)} files")

    npx = shutil.which("npx.cmd") or shutil.which("npx")
    if not npx:
        raise SystemExit("Node.js (npx) is needed to build the frontend.")
    run([npx, "--no-install", "vite", "build", "--outDir", str(stage / "frontend" / "dist"), "--emptyOutDir"], cwd=REPO / "frontend")

    venv = REPO / ".venv"
    home = python_home(venv)
    runtime = stage / "runtime" / "python"
    runtime.mkdir(parents=True)
    count = copy_python(home, runtime)
    copy_vc_runtime(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32", runtime)
    count += copy_runtime_packages(
        venv / "Lib" / "site-packages",
        runtime / "Lib" / "site-packages",
        REPO / "installer" / "windows-constraints.txt",
    )
    log(f"python: {count} files from {home} and the app's packages")

    if not args.no_cuda:
        sources = [venv / "Lib" / "site-packages" / "torch" / "lib",
                   venv / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
                   venv / "Lib" / "site-packages" / "nvidia" / "cuda_runtime" / "bin",
                   home / "Lib" / "site-packages" / "torch" / "lib",
                   home / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
                   home / "Lib" / "site-packages" / "nvidia" / "cuda_runtime" / "bin"]
        if os.environ.get("CUDA_PATH"):
            sources.append(Path(os.environ["CUDA_PATH"]) / "bin")
        cuda = stage / "runtime" / "cuda"
        cuda.mkdir(parents=True)
        for name in CUDA_DLLS:
            found = next((folder / name for folder in sources if (folder / name).is_file()), None)
            if not found:
                raise SystemExit(f"{name} not found (looked in {', '.join(map(str, sources))}). Use --no-cuda to skip.")
            shutil.copy2(found, cuda / name)
        log(f"cuda: {', '.join(CUDA_DLLS)}")

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not (ffmpeg and ffprobe):
        raise SystemExit("FFmpeg and FFprobe must be on PATH to bundle them.")
    (stage / "runtime" / "ffmpeg").mkdir(parents=True)
    for tool in (ffmpeg, ffprobe):
        shutil.copy2(tool, stage / "runtime" / "ffmpeg" / Path(tool).name)
    gpl_license = REPO / "LICENSES" / "GPL-3.0.txt"
    if gpl_license.is_file():
        shutil.copy2(gpl_license, stage / "runtime" / "ffmpeg" / "LICENSE.txt")

    # Prove the private copy works on its own: no PATH, no user packages, no other Python.
    clean_env = {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"), "PATH": r"C:\Windows\System32",
                 "PYTHONNOUSERSITE": "1", "USERPROFILE": os.environ.get("USERPROFILE", ""),
                 "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""), "TEMP": os.environ.get("TEMP", "")}
    # -B: the check must not leave __pycache__ in the stage (it would look like a change in every update).
    run([str(runtime / "python.exe"), "-B", "-c", "import sys; print('sys.path:', sys.path)"], cwd=stage, env=clean_env)
    run([str(runtime / "python.exe"), "-B", "-c", IMPORT_CHECK], cwd=stage, env=clean_env)
    run([str(stage / "runtime" / "ffmpeg" / "ffmpeg.exe"), "-hide_banner", "-version"], env=clean_env,
        stdout=subprocess.DEVNULL)

    # Every file the installer's shortcuts and uninstaller run must really be in the stage.
    recipe = (REPO / "installer" / "StanleyClipStudio.iss").read_text(encoding="utf-8")
    for needed in sorted(set(re.findall(r"\{app\}\\([^\"']+?\.(?:pyw|ps1|exe|ico))", recipe))):
        if not (stage / needed).is_file():
            raise SystemExit(f"The installer recipe uses {needed}, which is not in the stage.")
    # Release bookkeeping: the version, and fingerprints of every file (to make small updates).
    base_version = version if full else str(base)
    write_json(stage / "version.json", {"version": version, "base": base_version,
                                        "built": datetime.now().isoformat(timespec="seconds")})
    manifest = fingerprints(stage)
    write_json(stage / "app-manifest.json", {"version": version, "files": {
        rel: digest for rel, digest in manifest.items() if not rel.startswith("runtime/") and rel != ".env" and rel not in VOLATILE}})
    manifest = fingerprints(stage)
    size_gb = sum(path.stat().st_size for path in stage.rglob("*") if path.is_file()) / 1e9
    log(f"stage ready: {stage} ({size_gb:.2f} GB), release {version} ({'full' if full else f'update from {base_version}'})")
    if args.stage_only:
        return
    iscc = find_iscc(args.iscc)
    if not iscc:
        raise SystemExit("Inno Setup 6 is not installed (ISCC.exe not found). The stage folder is ready; "
                         "install Inno Setup and run again.")
    recipe_path = str(REPO / "installer" / "StanleyClipStudio.iss")
    if full:
        run([str(iscc), f"/DSourceDir={stage}", f"/DOutputDir={out}", f"/DAppVersion={version}", recipe_path])
        result = out / "Clipzzz Setup.exe"
        shutil.copy2(REPO / "installer" / "How to install Clipzzz.txt", out)
    if not full or args.with_update:
        # Both packages from a paired build install the same new version.json.
        # Only the *input* baseline for this patch is the previous full release.
        patch_from = base if args.with_update else base_version
        base_manifest = _read_json(releases / patch_from / "manifest.json") or {}
        if not base_manifest:
            raise SystemExit("Cannot make an update without the baseline file hashes.")
        changed = sorted(rel for rel, digest in manifest.items() if base_manifest.get(rel) != digest)
        removed = sorted(rel for rel in base_manifest if rel not in manifest)
        for rel in removed:
            if (not rel or rel.startswith("/") or ".." in Path(rel).parts or Path(rel).name.startswith(".env")
                    or any(char in rel for char in '\\":*?{}<>|\r\n')):
                raise SystemExit("Invalid removal in baseline manifest.")
        update_stage = out / "update-stage"
        fresh_dir(update_stage)
        for rel in changed:
            destination = update_stage / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage / rel, destination)
        removed_list = out / "update-removed.iss"
        removed_list.write_text("".join(f'Type: files; Name: "{{app}}\\{rel.replace("/", chr(92))}"\n' for rel in removed),
                                encoding="utf-8")
        log(f"update: {len(changed)} changed file(s), {len(removed)} removed, since {patch_from}")
        run([str(iscc), "/DUpdate", f"/DSourceDir={update_stage}", f"/DOutputDir={out}", f"/DAppVersion={version}",
             f"/DBaseVersion={patch_from}", f"/DRemovedList={removed_list}", recipe_path])
        result = out / f"Clipzzz Update {version}.exe"
    release = releases / version
    release.mkdir(parents=True)
    write_json(release / "manifest.json", manifest)
    write_json(releases / "latest.json", {"version": version, "base": base_version})
    log(f"done: {result} ({result.stat().st_size / 1e6:.1f} MB)")


# Written fresh for every release, so never a reason on its own to ship a file.
VOLATILE = {"version.json", "app-manifest.json", MARKER}


def fingerprints(root: Path) -> dict[str, str]:
    """sha256 of every file under root, keyed by its forward-slash path."""
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != MARKER:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            result[path.relative_to(root).as_posix()] = digest.hexdigest()
    return result


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1), encoding="utf-8")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _next_version(version: str) -> str:
    parts = [int(part) for part in version.split(".")[:3]] + [0, 0, 0]
    return f"{parts[0]}.{parts[1]}.{parts[2] + 1}"


if __name__ == "__main__":
    sys.exit(main())
