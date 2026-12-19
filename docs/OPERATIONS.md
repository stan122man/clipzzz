# Storage, backups and troubleshooting

## Your library

The installed app and a checkout use different databases and window profiles. They can still point at the same user-owned video folders. An empty episode directory produces an empty library until you create a show.

| Item | Default location |
| --- | --- |
| Installed program | `%LOCALAPPDATA%\Programs\Clipzzz` |
| Installed library | `%LOCALAPPDATA%\Clipzzz\data\clipzzz.db` |
| Installed runtime and browser state | `%LOCALAPPDATA%\Clipzzz\desktop` and `window` |
| Source library | `%LOCALAPPDATA%\Clipzzz\source-data\stanley.db` |
| Source runtime and browser state | `%LOCALAPPDATA%\Clipzzz\source-desktop` and `source-window` |
| Episodes | `%USERPROFILE%\Videos\Clipzzz Episodes\<show>` |
| Video link originals | `%USERPROFILE%\Videos\Clipzzz Imports` (beside the episode library) |
| Finished clips | `%USERPROFILE%\Videos\Clipzzz Clips` |
| Generated images | `%USERPROFILE%\Pictures\Clipzzz Images` |

On first launch, create a show and choose its look. Alternatively put each show's episodes in a separate folder under the episode library. Use **Import video → Clip full show** for automatic clipping, or **Show folder** and a specific request in Studio. Placing a file in a folder does not, by itself, ask the AI to make clips. [First clip guide](FIRST_CLIP.md)

## Video links

Use **Paste a link** in Studio for a single public video you have the right to use. The video host receives a request after you confirm. Clipzzz does not use your browser cookies. A downloaded original is saved in **Clipzzz Imports** beside the episode library, not in the temporary cache. Include these videos in your backups.

The Windows app downloads its YouTube tool from the official yt-dlp releases on GitHub, and Deno if needed. It verifies the downloads and checks for newer versions on subsequent use. It can fall back to a verified copy or reinstall a damaged tool. If setup fails, check internet access to GitHub and free space, then retry. Unavailable videos are a separate issue: check the URL, try it signed out, or import your own local file.

## Back up before upgrading

1. Finish any pending exports and save open edits. Create a library backup in the app. Snapshots are stored in `library-backups` under the data directory.
2. Copy that backup and your originals, exports, images and other linked media to separate storage. The database contains references and editing data, **not copies of the source files**. Treat it as private.
3. Close Clipzzz before running the new installer. Keep the previous backup until the upgraded library has been checked. Do not run a previous build against an upgraded database.

New backups exclude the stored Gemini, Grok and local endpoint API key preferences. Older backups are not changed. After a restore you may need to re-enter these keys. Snapshots can include transcripts, file paths and show settings; do not upload them as release files.

The default automatic backup interval is 24 hours. The app retains five automatic backups; the manual action remains available. Use timeline version history for an earlier cut, and template history for an earlier look. Neither recovers missing source files.

## Configuration

Source setup creates `.env` once. The [example](../.env.example) documents common overrides. The installed copy uses its own defaults. Existing process environment variables take precedence. The `STANLEY_` prefix, some saved layout identifiers and backup schemas are compatibility names, not preconfigured user accounts.

- To move storage, close the app and keep a backup. Set the data and database paths together when both are defined. Keep input, cache and export folders separate.
- For lower-memory English transcription, try `STANLEY_WHISPER_MODEL=small.en`. Choose `STANLEY_WHISPER_DEVICE=cpu` to diagnose GPU-specific issues.
- For software export set `STANLEY_EXPORT_ENCODER=libx264`. Check available disk space and the destination's write permissions.
- Set `STANLEY_AUTOMATIC_BACKUP_HOURS=0` only if you intend to manage snapshots yourself.
- If connecting Ollama or LM Studio, start the provider, load a model and verify the endpoint in Settings. A custom URL is not necessarily local.

## If something goes wrong

- **No shows:** run setup from Settings and check the episode directory. Ensure the selected show owns the intended folder.
- **No transcription:** check the initial model download, the source audio and free space. In a source checkout run `.\setup.ps1` without `-SkipWhisper`.
- **Old or missing interface:** in a checkout, stop the app and run `npm --prefix frontend run build`. For an installed app, reinstall the matching full build rather than mixing source files with the installed runtime.
- **Port in use:** for a checkout use `.\start.ps1 -AutoPort`. Check the printed loopback URL or the launcher's `runtime.json` instead of assuming a port.
- **Sharing an issue:** read [privacy and reporting](../SECURITY.md). Review the contents of any diagnostic ZIP, screenshot or recording before sharing it.
