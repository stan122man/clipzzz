# Requirements

## Windows installer

- **Available now:** Windows 10 (build 17763 or newer) or Windows 11 on an x64 PC (Intel or AMD). Windows on Arm hasn’t been tested. The Windows installer is per user. The desktop window uses WebView2; a current browser can also display the local interface.
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. This includes the app and the default speech model (`large-v3-turbo`), which downloads the first time you transcribe a video.
- Windows N editions need Microsoft’s free Media Feature Pack for camera tracking and automatic framing.
- The full installer supplies a Python 3.10 runtime, speech libraries, local camera models, FFmpeg and FFprobe. Some optional features require additional downloads.
- An NVIDIA GPU with a compatible driver can accelerate transcription and H.264 encoding. CPU transcription and software H.264 are supported. Some features may be slow on CPU.
- **YouTube imports:** internet access to the video host and GitHub, plus space for the downloaded original and temporary media. Clipzzz sets up yt-dlp and, if necessary, Deno automatically. Local file imports do not need these extra downloads.
- An AI account is optional. AI-assisted workflows require your own configured cloud or local model. Model size, memory and account requirements depend on the provider.

**Linux and macOS coming soon.** [Tell me which platform you’re waiting for](https://github.com/stan122man/clipzzz/discussions/new?category=general).

## Source checkout

| Tool | Version / purpose |
| --- | --- |
| Python | CPython 3.10 x64, discoverable through `py -3.10`, `python` or `uv` |
| Node.js and npm | Node 24 recommended. Setup also accepts 20.19+ in the 20.x line or 22.13+ in the 22.x line. |
| FFmpeg and FFprobe | 8.x on PATH, including libass and libx264. The Windows release uses 8.0.1. |
| Microsoft Visual C++ Redistributable | Latest v14 (x64), for the speech packages. The Windows installer includes the files it needs. |
| PowerShell | Windows PowerShell 5.1 or PowerShell 7 for setup and launch; fixture generation uses Windows PowerShell and System.Speech. |
| Inno Setup | 6.7+ for building the Windows installer only |

Run `.\setup.ps1` once in a clean checkout. Use `-SkipWhisper` only for development that does not use real speech recognition. It skips the transcription and speaker packages. Install them before using those paths or running the complete tests.

Optional forced word alignment uses a separate interpreter in `.venv-alignment\Scripts\python.exe` or the path in `STANLEY_ALIGNMENT_PYTHON`. It needs a compatible WhisperX environment and model files. It is not bundled with the standard installer. Normal caption editing and transcription do not depend on this optional environment.
