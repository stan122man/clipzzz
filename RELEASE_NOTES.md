# Clipzzz 2.0.16

**Turn long videos into captioned shorts on Windows.** Let Clipzzz cut a full episode, ask for a specific moment or bring your own finished clip. Edit the result on the timeline, in chat, or both.

## [Download Clipzzz for Windows (x64)](https://github.com/stan122man/clipzzz/releases/download/v2.0.16/Clipzzz.Setup.exe)

**Most people only need `Clipzzz.Setup.exe`** (598 MB). The source ZIPs are for developers. Python and FFmpeg are included.

- **PC:** Windows 10 or 11, 64-bit. An NVIDIA GPU is optional.
- **Storage:** About 3.4 GB with AI subtitles, plus space for your videos. The subtitle model downloads on first use.
- **First launch:** Create a show and pick a look. Choose **Import video → Clip full show** for an episode, or **Caption a clip** to try subtitles on a short video.
- **AI:** No per-clip fees from Clipzzz. Manual editing and local exports don't need a subscription. Connect a local model or your own provider for AI editing. Cloud services can receive selected content and may charge for usage.

[Step-by-step guide](https://github.com/stan122man/clipzzz/blob/v2.0.16/docs/FIRST_CLIP.md) · [Verify the installer](https://github.com/stan122man/clipzzz/blob/v2.0.16/docs/FIRST_CLIP.md#check-the-download) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml&version=2.0.16)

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
