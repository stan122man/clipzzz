from __future__ import annotations

import os

import uvicorn


if __name__ == "__main__":
    host = os.getenv("STANLEY_HOST", "127.0.0.1").strip().lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("Clipzzz is local-only; STANLEY_HOST must be a loopback address")
    uvicorn.run(
        "backend.app.main:app",
        host=host,
        port=int(os.getenv("STANLEY_PORT", "8765")),
        reload=False,
    )
