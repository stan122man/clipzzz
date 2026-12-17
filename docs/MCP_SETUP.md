# Optional MCP integration

The desktop editor can be used without a separately configured MCP client. For an external client, Clipzzz offers a **stdio** server that calls the running editor's loopback API. It does not run a second queue or open the database directly.

## Connect to a source checkout

1. Run `.\setup.ps1`, then start Clipzzz and create a show.
2. In a trusted MCP client, configure the command below. Use the absolute interpreter and working directory for **your** checkout. No provider credentials belong in this example.
3. Start the client, list the available tools and confirm that the intended library is selected before requesting a draft.

Example for a client that accepts TOML:

```toml
[mcp_servers.clipzzz]
command = 'C:\Projects\Clipzzz\.venv\Scripts\python.exe'
args = ['-m', 'backend.app.mcp_server']
cwd = 'C:\Projects\Clipzzz'

[mcp_servers.clipzzz.env]
STANLEY_MCP_TOOLSET = 'editor'
```

For an installed copy use its program directory as the working directory and `runtime\python\python.exe` inside it as the interpreter. Keep this configuration local.

## Which app does it reach?

- The bridge checks the launcher's `runtime.json` under `%LOCALAPPDATA%\Clipzzz\source-desktop` or `%LOCALAPPDATA%\Clipzzz\desktop`. A recorded checkout root is used to distinguish installations.
- If the launcher did not write a runtime record, the fallback is `http://127.0.0.1:8765/api`. To select a known running instance explicitly, set `STANLEY_API_URL` to its loopback URL **including** `/api`. Use `STANLEY_RUNTIME_DIR` only if you deliberately changed the runtime folder.
- For a development server with automatic port selection, confirm its printed URL. Do not assume that a different instance on the default port holds the same project.

## Large shows

`list_episode_library` accepts `profile_id`, `query`, `limit` and `offset`. It returns at most 100 items by default (200 maximum). If `truncated` is true, request `next_offset` with the same profile and filter. `total_matching` counts all matches before paging. The library can include episodes that have not yet been imported.

## Scope

`STANLEY_MCP_TOOLSET` can select `editor`, `moment` or `portrait` tools. Without a selection, the standalone server lists its full tool set. A tool subset is not a substitute for trusting the client. Tools can read project information and save draft changes. Use the selected show's ID rather than a fixed example ID. Check the result in the editor before making a final export.

The desktop integration supplies its own editing instructions and tool selection. The bundled skill describes **editing clips**, not contributing code to this repository. A connected cloud client may transmit tool results or selected media outside your PC; see [privacy](../SECURITY.md).
