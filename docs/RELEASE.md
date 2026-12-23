# Building a Windows release

Build the **installer** and **source archive** from the same reviewed revision. A release build is not a copy of a working desktop installation. Use a fresh checkout or a freshly extracted source archive, in a short local path separate from any user library. The installer builder also works without a `.git` folder.

## 1. Verify the source

Use the [developer requirements](REQUIREMENTS.md) and [test commands](../README.md#development). Make sure the backend version, frontend package and lockfile, installer fallback version, installation instructions and release notes agree. Verify an empty library, migration of an older disposable library and a synthetic export. The tests in `backend/tests/test_release_package.py` check package boundaries and first-run data.

Review the file list **and file contents**. Exclude local configuration, account folders, videos, recordings, logs, database files, real timelines, learned profile instructions and support captures. Check image metadata, test data, commit authors and history as well as the current tree. A clean latest commit alone does not remove old snapshots.

## 2. Assemble the installer

Use a separate clean build folder. Required tools: Windows x64, Python 3.10, Node.js 24 with npm, FFmpeg and FFprobe 8.0.1 on PATH, the latest Microsoft Visual C++ v14 Redistributable (x64), and Inno Setup 6.7 or later. The full build expects 64-bit CUDA 12 runtime and cuBLAS DLLs in a supported installation or `CUDA_PATH\bin`. To omit those optional DLLs, add `--no-cuda`.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r installer\windows-constraints.txt -r backend\requirements.txt -r backend\requirements-whisper.txt
.\.venv\Scripts\python.exe -m pip check
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\python.exe scripts\build_installer.py --full --version 2.0.18
```

Use `--iscc "C:\path\to\ISCC.exe"` if automatic detection fails. The default output is `build\installer`. Use `--out` for a separate destination. A release number already present under that destination is not reused. `--stage-only` prepares the runtime without compiling the installer or recording a release.

The builder:

- Copies only the files listed in `installer/app-files.txt` plus the installer launcher, stop script, icon, explicitly reviewed defaults and generated metadata. New application modules, migrations and models must be registered.
- Rebuilds the UI with the project's Vite installation. Arbitrary files from `frontend/public` are not included.
- Packages the core Python runtime and files recorded by the pinned runtime wheels. It omits local bytecode, installation provenance and workstation-specific console scripts.
- Includes FFmpeg, FFprobe, Microsoft's C++ runtime files, selected CUDA libraries when enabled, and notices. Check [third-party notices](../THIRD_PARTY_NOTICES.txt) against the exact binaries you redistribute.
- Runs isolated imports, opens the window toolkit used by the file pickers, checks that Microsoft's runtime files load from the package and not from the build PC, fingerprints the payload and writes release metadata. A full build creates `Clipzzz Setup.exe` and a new baseline. Incremental builds require the matching full baseline and its local manifest.

## 3. Check the deliverables

1. Compare the release manifest with the files in `stage`. The stage marker is not installed. Confirm that `.env` contains only the reviewed defaults and no report destination. Check the packaged runtime and compiled interface for local paths and private content.
2. Run the packaged app in a disposable Windows profile. Verify the welcome flow with AI skipped, an empty project list, show creation, a template verification render and a restart. Also check that the intended installer version appears.
3. From a reviewed Git revision, create a ZIP without history, ignored files or local workspace state. If starting from a source snapshot, use the original verified ZIP rather than archiving a working directory.

```powershell
git archive --format=zip --prefix=Clipzzz-2.0.18/ -o Clipzzz-2.0.18-source.zip v2.0.18
Get-FileHash -Algorithm SHA256 '.\Clipzzz-2.0.18-source.zip', '.\build\installer\Clipzzz Setup.exe'
```

4. Extract the source ZIP into an empty directory and check that it contains the same revision, including the hidden application instructions and dependency lists. Test setup there. Generate SHA-256 checksums **after** the last change or signing operation.
5. For this release, include the FFmpeg sources ZIP next to the installer, application source ZIP, guide, release notes and checksums. The companion contains the upstream FFmpeg archives and signatures listed in the notices, exact build information and upstream PyAV/OpenCV recipes. Check the versions, vendor build flags and upstream signatures again before reusing it with new binaries. Keep `stage`, `releases`, private backups, old repositories and build logs off the download page. If publishing Git history, review every reachable commit, tag and branch you intend to push.

## 4. Sign the update metadata locally

The installed Windows app checks `stan122man/clipzzz` for a **stable latest release**. Tags must be `vX.Y.Z`. Only the installed app checks for updates. The API is anonymous: a private repository, draft or unpublished release cannot deliver updates to the public.

**Trust is set at build time.** The only key in the app is `PUBLIC_KEY` in `backend/app/update_manifest.py`. The release signer (`scripts/sign_update.py`) is a source tool, not part of an installation. Its private key is protected by Windows DPAPI for the current account, under `%LOCALAPPDATA%\Clipzzz Release Tools`. Do not copy this folder to the checkout, installer or release. Do not give a release key to a workflow that runs unreviewed contributions.

- **Original publisher:** use the Windows account that initialized the matching key. An ordinary release must not replace the public key. If you still have that account, make an offline encrypted backup with `.\.venv\Scripts\python.exe scripts\sign_update.py backup "E:\private\clipzzz-key.pem"` (choose private removable storage and enter the separate passphrase interactively). Use `restore` with that file on a replacement machine. Restore refuses to overwrite a key or import a different one. If the key is lost without a backup, existing installations cannot trust a newly generated key. Distribute a reviewed full installer manually.
- **Forks:** set your own destinations in `backend/app/project.py` and the issue templates, change the Windows app identity, and run `.\.venv\Scripts\python.exe scripts\sign_update.py init` before building your first release. Put **only** its printed public value in `PUBLIC_KEY`, update project-specific tests and review the result. Do not ship your fork pointed at the upstream updater.
- **Version changes:** keep the previous full build's `releases` folder in the local output directory. For the **next** version, update all the version references, rebuild, test and use `--full --with-update --version 2.0.19` in place of `--full --version 2.0.18` above. This creates a full installer plus a small patch for 2.0.18 from the very same stage. Both install 2.0.19 as the new baseline. Without the prior baseline, just build a full installer. Do not use a patch-only build as a GitHub release.

For 2.0.18, use `--full --with-update --version 2.0.18` with the 2.0.17 baseline, then sign the final installer and patch bytes, then verify the file you intend to upload. This is **not** Windows Authenticode signing. If you sign the EXE with a Windows certificate, do that **before** creating this manifest.

```powershell
$python = ".\.venv\Scripts\python.exe"
$folder = ".\build\installer"
& $python scripts\sign_update.py sign --dir $folder --version 2.0.18 --update-from 2.0.17 --notes "Choosing videos and folders from your PC now works. Subtitles no longer need extra Microsoft files, and Clipzzz can reopen right after closing."
& $python scripts\sign_update.py verify --dir $folder
```

For a paired 2.0.19 build, change the version and notes and use `--update-from 2.0.18` in the sign command. This signs both `Clipzzz Setup.exe` and `Clipzzz Update 2.0.19.exe`. Never edit the EXEs, manifest or version after signing.

## 5. Publish only the reviewed assets

1. Put the clean source on the default branch of [the public repository](https://github.com/stan122man/clipzzz). Enable Issues and Discussions with an **Ideas** category. Test the issue form, discussion and X profile from an account other than the maintainer's. X message permissions are separate from GitHub.
2. Draft a [GitHub Release](https://github.com/stan122man/clipzzz/releases/new) for the matching tag. Include the full installer, optional matching patch, **Clipzzz-update.json**, source ZIP, FFmpeg sources ZIP, installation guide, release notes and `SHA256SUMS.txt` covering the other files. Do **not** upload the whole build folder. Keep the manifest name unchanged. GitHub can replace spaces in the installers’ names with dots.
3. Verify the assets and choose **Set as latest release**. Publish as a normal release, not a prerelease. A Git push alone does not deliver an app update. Test **Settings → Check for updates** in a previous installed version. Test an upgrade from a version too old for the patch as well.
4. If an update is faulty, publish a fixed, higher version. The app will not downgrade itself. 2.0.16 is the first version with this updater; people on an older copy need the full installer once.
