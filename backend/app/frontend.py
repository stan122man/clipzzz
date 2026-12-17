"""Serve the local Vite app without invalidating editors in open windows."""

from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response


_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_REVALIDATE = {"Cache-Control": "no-cache"}
_CODE_TYPES = {".js": "application/javascript", ".css": "text/css"}


class Frontend:
    def __init__(self, dist: Path):
        self.root = dist.resolve()
        self._assets_root = (self.root / "assets").resolve()
        self._lock = Lock()
        self._html = b""
        self._builds: tuple[dict[str, bytes], ...] = ()
        try:
            self._snapshot_locked()
        except HTTPException:
            pass

    def _snapshot_locked(self) -> None:
        try:
            index = (self.root / "index.html").resolve()
            if self.root not in index.parents:
                raise HTTPException(404, "file not found")
            html = index.read_bytes()
            if html and html != self._html:
                code = {
                    f"assets/{path.name}": path.read_bytes()
                    for path in (self.root / "assets").glob("*")
                    if path.suffix in _CODE_TYPES and path.is_file() and self.root in path.resolve().parents
                }
                self._builds = (code, *self._builds[:1])
                self._html = html
        except FileNotFoundError:
            # The old page and its matching modules still work during a build.
            pass

    def _page(self) -> Response:
        # A Studio window can sit open for hours before the browser first asks
        # for EditorPanels. Vite replaces dist on build, so retain the JS/CSS
        # for the last two pages actually served, not every intermediate build.
        # Never copy the media library or accumulate old builds on disk.
        with self._lock:
            self._snapshot_locked()
            if not self._html:
                raise HTTPException(404, "frontend/dist has not been built")
            return Response(self._html, media_type="text/html", headers=_REVALIDATE)

    def serve(self, spa_path: str) -> Response:
        if spa_path.startswith("api/"):
            raise HTTPException(404, "API route not found")
        requested = (self.root / spa_path).resolve()
        if requested != self.root and self.root not in requested.parents:
            raise HTTPException(404, "file not found")
        if self._assets_root in requested.parents:
            asset_key = f"assets/{requested.relative_to(self._assets_root).as_posix()}"
            for build in self._builds:
                if asset_key in build:
                    return Response(build[asset_key], media_type=_CODE_TYPES[requested.suffix], headers=_IMMUTABLE)
            if requested.is_file():
                return FileResponse(requested, headers=_IMMUTABLE)
            # HTML with status 200 is never a valid response for a missing module.
            raise HTTPException(404, "Asset not found", headers={"Cache-Control": "no-store"})
        if requested != self.root / "index.html" and requested.is_file():
            return FileResponse(requested, headers=_REVALIDATE)
        return self._page()
