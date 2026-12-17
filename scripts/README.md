# Verification utilities

Run these commands in PowerShell from the project root after `.\setup.ps1`. Keep the generated evidence outside release assets.

## End-to-end local test

```powershell
.\scripts\run_isolated_smoke.ps1
```

The wrapper starts its own loopback server on a temporary port. It uses an isolated SQLite database, input folder, cache and export directory under `artifacts\isolated-smoke-…`. Windows PowerShell's System.Speech and FFmpeg generate a synthetic video and sidecar transcript. No personal episode or AI account is needed.

The test imports the video, waits for the transcript, explicitly generates local candidates, saves an edit, exercises the human review route, renders a clip and reopens the database. It probes the MP4 and checks that the source hash and modification time have not changed. Logs and media remain in the ignored run folder. Because the test uses a synthetic sidecar, it does not prove transcription quality or GPU acceleration.

`run_smoke.ps1` and `smoke_test.py` are lower-level tools. They write to the selected server's library. Use the isolated wrapper unless you deliberately created a disposable test server.

## Check caption animation and output

```powershell
.\scripts\verify_seeded_template_renders.ps1
```

Two synthetic looks exercise pop and fade captions. The check verifies the ASS events, then renders and probes 1080×1920 H.264/AAC clips. Output is in `artifacts\template-render-…`.

## Other scripts

- `generate_fixture.ps1` creates synthetic fixtures without starting an API.
- The optional `verify_local_*` and `verify_isolated_agent_*` scripts exercise specific integrations. Read their parameters first. They can access the selected provider, browser session or local files and are not required for the offline smoke checks.
- `build_native_host.ps1` builds the optional C# host. It is not needed to use the full installer.
- `build_installer.py` assembles the Windows distribution. Follow the [clean release process](../docs/RELEASE.md).
