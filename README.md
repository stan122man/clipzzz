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
  <strong>Free and open source</strong><br>
  Windows 10/11 x64 (Intel or AMD)<br>
  Linux and macOS coming soon.<br>
  <a href="docs/FIRST_CLIP.md">Quick start</a> &nbsp;·&nbsp;
  <a href="#which-ai-should-i-use">AI options</a> &nbsp;·&nbsp;
  <a href="#help-and-feedback">Feedback</a>
</p>

## Watch the trailer

https://github.com/user-attachments/assets/5f93dd81-89f7-49e1-b2ac-8840bde65775

**1:25 · English captions** · [Transcript and credits](docs/TRAILER.md)

## What do you want to clip?

**A YouTube link (2.0.17 and later).** In Studio, click **Paste a link** or press **Ctrl+V** outside a text field. Choose what you want to make, pick a show and confirm. Clipzzz saves the video on your PC. There’s no separate downloader to install. Use a public video you have permission to download and edit. [How link imports work](docs/FIRST_CLIP.md#i-have-a-youtube-link)

**A full episode.** Choose **Import video → Clip full show**. Clipzzz finds moments that make sense on their own, cuts them, reframes the shot and adds timed captions. Let the episode decide the number of clips, or ask for a specific number in Studio.

> “Find every story that works on its own. Keep the setup and the payoff. Skip the ads.”

> “Give me the five funniest moments. Keep each under 30 seconds.”

![One episode turned into five vertical shorts, each with a different caption style](docs/images/episode-to-shorts.jpg)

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
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. The subtitle model downloads on first use.
- **No NVIDIA card required.** You can transcribe and export using your CPU. [PC requirements](docs/REQUIREMENTS.md)
- **Upgrading?** [Back up your library](docs/OPERATIONS.md#back-up-before-upgrading) and close Clipzzz first. From 2.0.16, look for the arrow beside **Alerts** or use **Settings → Check for updates**.

## Is Clipzzz free?

**Yes. Clipzzz is free and open source.** Use it for your own channel or for client work. You can change the code and share your version under the [MIT licence](LICENSE).

You can add subtitles, edit by hand and export on your PC without signing in or buying a subscription.

## Which AI should I use?

- **For the best clip selection and AI edits,** I recommend a frontier model through a ChatGPT or Claude subscription. Clipzzz also supports Gemini and Grok.
- **Prefer to run AI locally?** Connect a model through Ollama or LM Studio. You don’t need a cloud subscription.

Transcription, tracking and rendering run on your PC. If you connect a cloud provider, its fees and limits apply. It may receive prompts, transcript excerpts or selected frames. [How Clipzzz handles your data](SECURITY.md)

## Help and feedback

**I’d love your feedback, good or bad.** Did Clipzzz find the moment you would have picked? What did you have to fix by hand? Even a sentence about your first clip helps.

[Share feedback](https://github.com/stan122man/clipzzz/discussions/new?category=general) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml) · [Suggest a feature](https://github.com/stan122man/clipzzz/discussions/new?category=ideas) · [Message me on X](https://x.com/messages/compose?recipient_id=1965523664884977664) ([@thestandard122](https://x.com/thestandard122))

Waiting for **macOS or Linux**? [Tell me which one you use](https://github.com/stan122man/clipzzz/discussions/new?category=general) and what you’d like to edit with it.

In the app, choose **Report a problem**. The links open in your browser without sending your draft or files. A local diagnostic ZIP is for your own review. **Don’t post logs, private media, keys or diagnostic ZIPs publicly.**

[First clip guide](docs/FIRST_CLIP.md) · [Storage, backups and troubleshooting](docs/OPERATIONS.md) · [Latest release notes](https://github.com/stan122man/clipzzz/releases/latest)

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

## Building on Clipzzz?

If you use Clipzzz’s code in your own project, I’d appreciate a shoutout and a link back to [Clipzzz](https://github.com/stan122man/clipzzz). I’d also love to [see what you’ve built](https://github.com/stan122man/clipzzz/discussions)!

A public shoutout is optional. If you distribute copies or substantial portions of the software, keep the copyright and permission notices from the licence.

The application code is available under the [MIT License](LICENSE). [Third-party notices](THIRD_PARTY_NOTICES.txt) and [demo image credits](docs/FIRST_CLIP.md#demo-image-credits) apply separately.
