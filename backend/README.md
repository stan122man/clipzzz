# Clipzzz backend

FastAPI, SQLite and background services power the desktop editor. From the repository root run `.\setup.ps1` and `.\start.ps1 -NoBrowser`. The normal launcher binds to loopback; the default port is 8765. Use the address printed by the launcher if it chose another port.

## Useful entry points

| Area | Location |
| --- | --- |
| Application lifecycle, HTTP models and routes | `app/main.py` |
| Defaults and paths | `app/config.py` |
| SQLite connection pool, numbered migrations | `app/db.py`, `app/migrations/` |
| Coordinating requests and long jobs | `app/services/operations.py`, `app/services/jobs.py` |
| Timeline validation, history and rendering | `app/domain.py`, `app/services/timelines.py`, `app/services/exports.py` |
| First run and brand presets | `app/services/setup_assistant.py`, `app/services/show_seed.py`, `app/services/templates.py` |
| Agent integration | `app/mcp_server.py`, `app/services/codex_agent.py` |
| Compiled frontend | `app/frontend.py` |

`GET /api/health` reports the running version, selected database and FFmpeg location. `GET /api/bootstrap` returns the current editor state. Both may contain local paths or personal context: do not post raw responses.

There is no universal default show ID. Create a show in the wizard or use `POST /api/profiles` with a name and a `preset_id` from `GET /api/profile-presets`. Send the returned `profile_id` value (the profile's `id`) when importing or processing media.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
.\scripts\verify_seeded_template_renders.ps1
.\scripts\run_isolated_smoke.ps1
```

Use temporary databases and synthetic media in new tests. Verify old libraries migrate without replacing user-authored edits. Register additional runtime modules, migrations and camera models in [the installer file list](../installer/app-files.txt). See [architecture](../docs/ARCHITECTURE.md) and [release builds](../docs/RELEASE.md).
