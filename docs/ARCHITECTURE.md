# Architecture

Clipzzz is a Windows desktop app backed by a local web server. A source checkout can use the same interface in a browser.

## Processes and storage

- `installer/Clipzzz.pyw` selects the installed runtime and storage locations. `launch.ps1` and `start.ps1` launch the local API and desktop window. `native_app.py` hosts the WebView interface. The separate C# host under `desktop/` is optional.
- `backend/app/main.py` assembles FastAPI routes and starts application services. `frontend.py` serves the compiled React interface, caching previous asset generations so an already-open window can finish loading a build. The Vite development server proxies `/api` to the selected loopback backend.
- `config.py` reads per-installation settings. `db.py` applies numbered migrations, uses SQLite WAL mode and manages connections per thread. `services/operations.py` coordinates requests. The database holds user-created profiles, transcripts, clip metadata, revisions, jobs, preferences and asset references.
- The startup service retires unused synthetic demo rows on a normal first run. It derives shows from episode folders or the welcome wizard. Profile IDs distinguish shows even when display names are similar.

## From source to export

1. **Prepare media.** Import records the selected source, probes its media streams and queues work. Transcripts, proxies and tracking evidence are stored separately from the original. A regular import and AI Auto Clip are different requests.
2. **Find a moment.** Users can choose a range in the transcript or use a connected model. Clip candidates reference the source and show. A request ID can group clips from a single turn; it is not the chat text.
3. **Edit.** The selected template becomes a validated timeline snapshot. Changes create revisions. The player, scene tools, caption editor and version history share that timeline. Server-side validation and revision checks also apply to agent edits.
4. **Review.** `frontend/src/components/StudioReview.tsx` and `frontend/src/lib/clipReview.ts` handle review batches, recent clips and playback. `VersionHistory.tsx` presents earlier revisions. User-edited titles and rationale can be retained when a cut is updated.
5. **Render.** `services/exports.py` builds the FFmpeg graph and ASS captions. Draft previews and final exports are separate operations. The final export is a human UI action. Template verification uses synthetic media without creating project clips.

## Keeping the interfaces aligned

- Update the backend request model, service validation, TypeScript types, API normalisation and editor controls together. Include round-trip tests for old timelines. See [template contract](EDITOR_TEMPLATE_CONTRACT.md).
- Keep the MCP server a client of the running app. It should not start a second worker pool or edit the SQLite file directly. See [MCP setup](MCP_SETUP.md).
- Check migrations against an empty database and an existing one. Preserve previous migration numbers. Add new application modules, models or migrations to `installer/app-files.txt` explicitly.
- Run the test suites, production frontend build and [isolated smoke test](../scripts/README.md) before packaging. Keep developer fixtures and live libraries out of release builds.
