# Clipzzz 2.0.16

**Turn long videos into captioned shorts.** Find one moment or let AI cut a full episode. Edit by hand or in chat. Clipzzz is [free and open source](https://github.com/stan122man/clipzzz/blob/main/LICENSE). Use it, change it and share it.

## [Download Clipzzz for Windows (x64)](https://github.com/stan122man/clipzzz/releases/download/v2.0.16/Clipzzz.Setup.exe)

**Most people only need `Clipzzz.Setup.exe`** (598 MB). The source ZIPs are for developers. Python and FFmpeg are included.

- **Available now:** Windows 10/11 x64 (Intel or AMD). An NVIDIA GPU is optional. **Linux and macOS coming soon.**
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. The subtitle model downloads on first use.
- **First launch:** Create a show and pick a look. Choose **Import video → Clip full show** for an episode, or **Caption a clip** to try subtitles on a short video.
- **AI:** For the best clip selection and AI edits, I recommend a frontier model through a ChatGPT or Claude subscription. Local models work with Ollama or LM Studio. Subtitles, manual edits and exports don’t require a subscription. [Cloud costs and privacy](https://github.com/stan122man/clipzzz#which-ai-should-i-use)

[First clip guide](https://github.com/stan122man/clipzzz/blob/main/docs/FIRST_CLIP.md) · [Verify the installer](https://github.com/stan122man/clipzzz/blob/v2.0.16/docs/FIRST_CLIP.md#check-the-download) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml&version=2.0.16)

## Watch the trailer

https://github.com/user-attachments/assets/5f93dd81-89f7-49e1-b2ac-8840bde65775

**1:25 · English captions** · [Transcript and credits](https://github.com/stan122man/clipzzz/blob/main/docs/TRAILER.md)

**I’d love your feedback, good or bad.** What worked? What did you have to fix by hand? If you’re waiting for macOS or Linux, tell me which one. [Share feedback on GitHub](https://github.com/stan122man/clipzzz/discussions/new?category=general) or [message me on X](https://x.com/thestandard122).

## What's new

- **Updates inside Clipzzz.** A small arrow beside **Alerts** lets you download a verified update and restart when you're ready. Clipzzz checks for active work before restarting. You can also use **Settings → Check for updates**.
- **Help without automatic attachments.** Open a GitHub bug report, suggest a feature or message [@thestandard122](https://x.com/thestandard122) on X. Opening Help no longer takes a screenshot. Local reports stay on your PC unless you choose to share them or configure another destination.
- **Smoother editing and exports.** Fixes for undo during a drag, overlapping camera scenes, zoom previews, export size selection, stacked layouts, frame rates, silent footage and Windows filenames.
- **Library and AI fixes.** Improved long-library searches, provider handling, migration and backup behaviour. New backups omit saved Gemini, Grok and local endpoint API key preferences. Your backup can still contain private project data.

## Installing or upgrading

This is the first version with the in-app updater. If you're on an older build, [back up the library and your originals](https://github.com/stan122man/clipzzz/blob/v2.0.16/docs/OPERATIONS.md#back-up-before-upgrading), finish any jobs, close Clipzzz and run the full installer once.

**Windows may show “Unknown publisher”.** This EXE has no Windows publisher certificate. The signature on `Clipzzz-update.json` is separate and is used by the in-app updater. Compare the EXE with a trusted checksum before running it.

<details>
<summary>Installer SHA-256 and the other downloads</summary>

```text
0a161696da5cbb78b023a20d82c940bb1b51dd5807ace56ed560ee5dd435e8bf  Clipzzz.Setup.exe
```

| File | What it is |
| --- | --- |
| `How.to.install.Clipzzz.txt` | Offline installation guide |
| `SHA256SUMS.txt` | SHA-256 checksums for the six other files |
| `Clipzzz-update.json` | Signed update information for the app |
| `Clipzzz-2.0.16-source.zip` | Reviewed Clipzzz source for developers |
| `Clipzzz-2.0.16-FFmpeg-sources.zip` | Corresponding third-party media sources |
| `RELEASE_NOTES.md` | Original offline release notes |

GitHub also creates source archives automatically. None of the ZIPs is needed to use the Windows app.

</details>
