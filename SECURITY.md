# Privacy and reporting

Clipzzz is a **single-user desktop app**. Its API is designed for a trusted local session on the loopback interface. Do not expose it to a network, publish the local port or attach clients you do not trust. A connected client can see library content and perform editing actions.

## Before sharing a report

- Use synthetic or non-sensitive media to reproduce the issue when possible. Include the app version, Windows version, action you took, what happened and what you expected.
- The bug and idea forms open in a browser. Only the bug form is prefilled, with the public Clipzzz version. The X link opens a blank conversation with [the maintainer](https://x.com/thestandard122), subject to X settings. Do not post private details. For sensitive problems, make initial contact privately and arrange a suitable channel before sharing specifics.
- No webhook, Discord destination or sign-in is bundled. **Save report** normally writes a ZIP on your Desktop, with a local copy in the application data folder. Screenshots and recordings require an explicit click; asking your connected AI for a summary shares your description and diagnostic text with that provider. A separately configured `STANLEY_REPORT_WEBHOOK` changes this to a remote submission when you request a report. Check the destination shown in Help.
- Inspect the ZIP and any screenshot, recording, diagnostic text or AI troubleshooting prompt before sharing. Redaction cannot replace review. Paths, titles, screen contents, captions, account names and logs can identify you.
- Never post your `.env`, window profile, provider configuration, API keys, database, backups, recordings or original video in a public issue. Report sensitive issues privately to the maintainers.

## Desktop updates

By default the installed Windows window makes an anonymous check of [the latest public release](https://github.com/stan122man/clipzzz/releases/latest) once a day while open. GitHub sees routine connection metadata (such as your IP address); no project, diagnostics, credentials or device identifier is included. Signed downloads of up to 64 MB may be fetched automatically. Turn automatic checks off in **Settings → Check for updates**. Manual checks and downloads remain available.

The updater verifies an Ed25519 signature with the public key shipped in the application, checks the project and version, and compares the installer size and SHA-256 before use. A native confirmation is required before restarting. The installer is **not** Windows Authenticode signed. For a first install, get the EXE from the official repository and verify it against an independently trusted checksum. Do not run files sent by other people.

## Network and local data

FFmpeg processing, camera tracking and local speech recognition run on your computer. Downloading models, importing URLs, checking provider availability, signing in and using remote AI features can contact external services. Connected models may receive prompts, transcript excerpts, frames, reference images and tool results. A custom OpenAI-compatible URL may point to a remote service even if listed with local models.

The database, cached media and backups are ordinary local files. Treat them as private and keep them outside the checkout. Backups of the project database are not copies of the original videos.

Release builders should follow the [clean build instructions](docs/RELEASE.md). Publish only reviewed release assets, never the installer staging directory, development environment, local support bundle or previous repository history.
