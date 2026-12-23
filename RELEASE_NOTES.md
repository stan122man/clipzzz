# Clipzzz 2.0.18

**Choosing videos and folders from your PC now works.** In 2.0.16 and 2.0.17, the installed app couldn’t open the Windows file and folder pickers. This update fixes that and two other problems that could stop you from getting started.

## [Download Clipzzz for Windows (x64)](https://github.com/stan122man/clipzzz/releases/download/v2.0.18/Clipzzz.Setup.exe)

**Already on 2.0.17?** Open **Settings → Check for updates**. Finish your work, then choose **Update & restart**. It’s a small download. **On 2.0.16,** the same button downloads the full installer. On an earlier version, [back up your library and originals](https://github.com/stan122man/clipzzz/blob/v2.0.18/docs/OPERATIONS.md#back-up-before-upgrading), close Clipzzz and run the full installer.

## What’s fixed

- **File and folder pickers.** Buttons that ask you to choose a video, an editor file or a folder now open the normal Windows picker. File names with accents and unusual characters work too.
- **Subtitles on more PCs.** Transcription needs two Microsoft files that some PCs don’t have. Clipzzz now includes them, so you don’t need to install anything else.
- **Reopening after you close it.** If the old window was slow to shut down, Clipzzz could refuse to open and say its window was still closing. You can now open it again straight away.

Your shows, clips and settings stay as they are.

## Getting started

**Most people only need `Clipzzz.Setup.exe`**. The source ZIPs are for developers. Python and FFmpeg are included.

- **Available now:** Windows 10/11 x64 (Intel or AMD). An NVIDIA GPU is optional. **Linux and macOS coming soon.**
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. The subtitle model downloads on first use.
- **First launch:** Create a show and pick a look. Choose **Paste a link** in Studio for a YouTube video or **Import video** for a file on your PC.
- **AI:** For the best clip selection and AI edits, I recommend a frontier model through a ChatGPT or Claude subscription. Local models work with Ollama or LM Studio. Subtitles, manual edits and exports don’t require a subscription. [Cloud costs and privacy](https://github.com/stan122man/clipzzz#which-ai-should-i-use)

[First clip guide](https://github.com/stan122man/clipzzz/blob/main/docs/FIRST_CLIP.md) · [Verify the installer](https://github.com/stan122man/clipzzz/blob/v2.0.18/docs/FIRST_CLIP.md#check-the-download) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml&version=2.0.18)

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
| `Clipzzz.Update.2.0.18.exe` | Smaller update for a matching 2.0.17 installation. Use Settings to install it. |
| `Clipzzz-update.json` | Signed update information for both Windows downloads |
| `How.to.install.Clipzzz.txt` | Offline installation guide |
| `SHA256SUMS.txt` | SHA-256 checksums for the seven other files |
| `Clipzzz-2.0.18-source.zip` | Reviewed [open-source](https://github.com/stan122man/clipzzz/blob/v2.0.18/LICENSE) application code |
| `Clipzzz-2.0.18-FFmpeg-sources.zip` | Corresponding third-party media sources |
| `RELEASE_NOTES.md` | Offline release notes |

GitHub also creates source archives automatically. None of the ZIPs is needed to use the Windows app.

</details>
