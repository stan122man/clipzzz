# Clipzzz 2.0.17

**Paste a YouTube link straight into Clipzzz.** Start with a public video you own or have permission to use. Clipzzz saves a local copy and sends it straight to your chosen workflow. No separate downloader to install.

## [Download Clipzzz for Windows (x64)](https://github.com/stan122man/clipzzz/releases/download/v2.0.17/Clipzzz.Setup.exe)

**Already on 2.0.16?** Open **Settings → Check for updates**. Finish your work, then choose **Update & restart**. The app can use the smaller patch. On an earlier version, [back up your library and originals](https://github.com/stan122man/clipzzz/blob/v2.0.17/docs/OPERATIONS.md#back-up-before-upgrading), close Clipzzz and run the full installer.

## Try a video link

1. In Studio, click **Paste a link** or press **Ctrl+V** outside a text field. You can also choose **Import video → Paste a link**. Pasting alone does not start a download.
2. Choose **Clip full show** to find and edit standout moments across the whole video, **Find a moment** to ask Studio for a specific scene, **Auto reframe** for vertical clips, or **Caption a clip** to subtitle an existing cut.
3. Check the show and any template or model, then confirm the import. Follow progress, run it in the background or cancel while downloading.

Clipzzz sets up its YouTube tools on the first import, checks for updates and repairs a damaged downloader automatically. It recognises duplicates and gives clearer errors for unavailable videos. One public video at a time; no account cookies, private videos or playlist downloads. If the host restricts access, use your original local file.

## A cleaner Studio chat

Auto Clip now shows **Finding moments…** and then the results. Its internal instructions no longer appear as messages from you or as chat titles. This also works for past conversations, with no need to reimport anything. You can type your next request while you wait without losing your draft.

## Getting started

**Most people only need `Clipzzz.Setup.exe`**. The source ZIPs are for developers. Python and FFmpeg are included.

- **Available now:** Windows 10/11 x64 (Intel or AMD). An NVIDIA GPU is optional. **Linux and macOS coming soon.**
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. The subtitle model downloads on first use.
- **First launch:** Create a show and pick a look. Choose **Paste a link** in Studio for a YouTube video or **Import video** for a file on your PC.
- **AI:** For the best clip selection and AI edits, I recommend a frontier model through a ChatGPT or Claude subscription. Local models work with Ollama or LM Studio. Subtitles, manual edits and exports don’t require a subscription. [Cloud costs and privacy](https://github.com/stan122man/clipzzz#which-ai-should-i-use)

[First clip guide](https://github.com/stan122man/clipzzz/blob/main/docs/FIRST_CLIP.md) · [Verify the installer](https://github.com/stan122man/clipzzz/blob/v2.0.17/docs/FIRST_CLIP.md#check-the-download) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml&version=2.0.17)

## Watch the trailer

https://github.com/user-attachments/assets/5f93dd81-89f7-49e1-b2ac-8840bde65775

**1:25 · English captions** · [Transcript and credits](https://github.com/stan122man/clipzzz/blob/main/docs/TRAILER.md)

**I’d love your feedback, good or bad.** What worked? What did you have to fix by hand? If you’re waiting for macOS or Linux, tell me which one. [Share feedback on GitHub](https://github.com/stan122man/clipzzz/discussions/new?category=general) or [message me on X](https://x.com/thestandard122).

## Check the download

**Windows may show “Unknown publisher”.** The installer has no Windows publisher certificate. Compare the file with a trusted copy of `SHA256SUMS.txt` before opening it. The in-app updater separately verifies signed metadata and the download hash.

<details>
<summary>What are the other files?</summary>

| File | What it is |
| --- | --- |
| `Clipzzz.Update.2.0.17.exe` | Smaller update for a matching 2.0.16 installation. Use Settings to install it. |
| `Clipzzz-update.json` | Signed update information for both Windows downloads |
| `How.to.install.Clipzzz.txt` | Offline installation guide |
| `SHA256SUMS.txt` | SHA-256 checksums for the seven other files |
| `Clipzzz-2.0.17-source.zip` | Reviewed [open-source](https://github.com/stan122man/clipzzz/blob/v2.0.17/LICENSE) application code |
| `Clipzzz-2.0.17-FFmpeg-sources.zip` | Corresponding third-party media sources |
| `RELEASE_NOTES.md` | Offline release notes |

GitHub also creates source archives automatically. None of the ZIPs is needed to use the Windows app.

</details>
