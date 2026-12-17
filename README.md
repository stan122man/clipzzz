<h1 align="center">Clipzzz</h1>

<p align="center">
  <strong>Turn a full episode into captioned shorts.</strong><br>
  Ask AI for one moment or a whole batch.<br>
  Fine-tune every cut by hand or in chat.
</p>

<p align="center">
  <a href="https://github.com/stan122man/clipzzz/releases/latest/download/Clipzzz.Setup.exe"><img src="docs/images/download-windows.svg" alt="Download Clipzzz for Windows" width="274"></a>
</p>

<p align="center">
  Windows 10/11 x64 · Free &amp; open source<br>
  <a href="docs/FIRST_CLIP.md">First clip guide</a> &nbsp;·&nbsp;
  <a href="https://github.com/stan122man/clipzzz/releases/latest">Release notes</a> &nbsp;·&nbsp;
  <a href="#help-and-feedback">Get help</a>
</p>

![One episode turned into five vertical shorts, each with a different caption style](docs/images/episode-to-shorts.jpg)

## What do you want to clip?

**A full episode.** Choose **Import video → Clip full show**. Clipzzz finds moments that make sense on their own, cuts them, reframes the shot and adds timed captions. Let the episode decide the number of clips, or ask for a specific number in Studio.

> “Find every story that works on its own. Keep the setup and the payoff. Skip the ads.”

> “Give me the five funniest moments. Keep each under 30 seconds.”

**One moment you remember.** Open **Show folder**, copy in the episode and describe the exchange in Studio. You don’t need a timestamp.

> “Find the bit where the guest explains why they quit. Start with the interviewer’s question.”

**A clip you’ve already cut.** Choose **Import video → Auto reframe** to turn a wide shot into a vertical video, or **Caption a clip** to add subtitles without recutting it.

## Make the edit yours

Open a clip in **Edit**. Trim a pause, fix a subtitle or move the crop on the timeline. Or open the AI editor **over that same timeline** and ask it to make the change. You can keep editing by hand afterwards.

![The AI editor open over the timeline next to a vertical preview. The user asks for bigger black captions with a white outline.](docs/images/edit-in-place.jpg)

**One look per show.** Save fonts, colours, logos and layouts in **Brand templates**. Use a split screen for a two-person podcast and a full-frame shot for stand-up. Pick the show next time and reuse its style.

**Review before you export.** Compare cuts, revisit earlier edits and export an MP4 in portrait, square, landscape or the original dimensions. Your original files stay untouched.

## Before you install

- **Download the EXE, not the source ZIP.** The [Windows installer](https://github.com/stan122man/clipzzz/releases/latest/download/Clipzzz.Setup.exe) includes Python and FFmpeg. It has no Windows publisher signature. [Check the download](docs/FIRST_CLIP.md#check-the-download) before running it.
- **Allow 30 GB free**, plus room for your media. The first transcription downloads a speech model (about 1.5 GB by default). An NVIDIA GPU is optional. [PC requirements](docs/REQUIREMENTS.md)
- **Upgrading?** [Back up your library](docs/OPERATIONS.md#back-up-before-upgrading) and close Clipzzz first. From 2.0.16, look for the arrow beside **Alerts** or use **Settings → Check for updates**.

## Do I need an AI subscription?

**No.** Clipzzz doesn’t charge per clip. You can skip sign-in, add captions, edit by hand and export locally. For AI clip selection and chat edits, connect a model. Clipzzz supports local options such as Ollama and LM Studio, plus ChatGPT/Codex, Claude, Gemini and Grok. Cloud providers may charge for usage. No paid account is included.

Transcription, tracking and rendering run on your PC. Cloud AI can receive prompts, transcript excerpts, selected frames and other context for the job. Model downloads, sign-in and update checks also use the internet. [How Clipzzz handles your data](SECURITY.md)

## Help and feedback

[Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml) · [Suggest a feature](https://github.com/stan122man/clipzzz/discussions/new?category=ideas) · [Message on X](https://x.com/messages/compose?recipient_id=1965523664884977664) · [@thestandard122](https://x.com/thestandard122)

In the app, choose **Report a problem**. The links open in your browser without sending your draft or files. A local diagnostic ZIP is for your own review. **Don’t post logs, private media, keys or diagnostic ZIPs publicly.**

[First clip guide](docs/FIRST_CLIP.md) · [Storage, backups and troubleshooting](docs/OPERATIONS.md) · [What changed in 2.0.16](RELEASE_NOTES.md)

## Run from source

<details>
<summary><strong>Developer setup for Windows</strong></summary>

Use PowerShell with **Python 3.10 x64**, **Node.js 24** with npm, and **FFmpeg 8.x** with FFprobe on PATH. See [requirements](docs/REQUIREMENTS.md) for supported alternatives.

```powershell
git clone https://github.com/stan122man/clipzzz.git
Set-Location -LiteralPath .\clipzzz
.\setup.ps1
.\start.ps1 -App
```

Setup creates `.venv`, installs dependencies, builds the interface and creates `.env` from [the example](.env.example) if missing. Source and installed builds use separate databases by default. Use `.\start.ps1 -Dev` for Vite or `.\start.ps1` for the production interface in a browser. Stop the running server before switching modes.

</details>

## Development

<details>
<summary><strong>Tests, architecture and release builds</strong></summary>

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
npm --prefix frontend test
npm --prefix frontend run build
.\scripts\run_isolated_smoke.ps1
```

- [Architecture](docs/ARCHITECTURE.md) · [Backend](backend/README.md) · [Template contract](docs/EDITOR_TEMPLATE_CONTRACT.md)
- [MCP integration](docs/MCP_SETUP.md) · [Verification scripts](scripts/README.md) · [Build a Windows release](docs/RELEASE.md)

</details>

The application code is available under the [MIT License](LICENSE). [Third-party notices](THIRD_PARTY_NOTICES.txt) and [demo image credits](docs/FIRST_CLIP.md#demo-image-credits) apply separately.
