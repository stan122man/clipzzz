# Requirements

## Windows installer

- Windows 10 (build 17763 or newer) or Windows 11, 64-bit x64. The Windows installer is per user. The desktop window uses WebView2; a current browser can also display the local interface.
- Allow at least 30 GB free, plus storage for originals, rendered clips and intermediate files. A long project may require much more.
- The full installer supplies a Python 3.10 runtime, speech libraries, local camera models, FFmpeg and FFprobe. It does **not** contain your speech model cache. First transcription downloads the selected model (about 1.5 GB for `large-v3-turbo`). Some optional features require additional downloads.
- An NVIDIA GPU with a compatible driver can accelerate transcription and H.264 encoding. CPU transcription and software H.264 are supported. Some features may be slow on CPU.
- An AI account is optional. AI-assisted workflows require your own configured cloud or local model. Model size, memory and account requirements depend on the provider.

## Source checkout

| Tool | Version / purpose |
| --- | --- |
| Python | CPython 3.10 x64, discoverable through `py -3.10`, `python` or `uv` |
| Node.js and npm | Node 24 recommended. Setup also accepts 20.19+ in the 20.x line or 22.13+ in the 22.x line. |
| FFmpeg and FFprobe | 8.x on PATH, including libass and libx264. The Windows release uses 8.0.1. |
| PowerShell | Windows PowerShell 5.1 or PowerShell 7 for setup and launch; fixture generation uses Windows PowerShell and System.Speech. |
| Inno Setup | 6.7+ for building the Windows installer only |

Run `.\setup.ps1` once in a clean checkout. Use `-SkipWhisper` only for development that does not use real speech recognition. It skips the transcription and speaker packages. Install them before using those paths or running the complete tests.

Optional forced word alignment uses a separate interpreter in `.venv-alignment\Scripts\python.exe` or the path in `STANLEY_ALIGNMENT_PYTHON`. It needs a compatible WhisperX environment and model files. It is not bundled with the standard installer. Normal caption editing and transcription do not depend on this optional environment.
