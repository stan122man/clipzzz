from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def studio(tmp_path: Path) -> TestClient:
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "test.db", cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "output", frontend_dist=tmp_path / "dist",
    )
    # Static routes don't need to start the media workers.
    return TestClient(create_app(config))


def install_build(tmp_path: Path, version: str) -> None:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for file in assets.iterdir():
        file.unlink()
    (assets / f"index-{version}.js").write_text(f"import('./EditorPanels-{version}.js')")
    (assets / f"EditorPanels-{version}.js").write_text(f"export default '{version}'")
    (assets / f"EditorPanels-{version}.css").write_text(f"/* {version} */")
    (dist / "index.html").write_text(f'<script type="module" src="/assets/index-{version}.js"></script>')


def test_open_studio_can_lazy_load_its_editor_after_rebuilds(tmp_path):
    install_build(tmp_path, "first")
    client = studio(tmp_path)
    page = client.get("/?view=studio")
    assert "index-first.js" in page.text
    assert page.headers["cache-control"] == "no-cache"

    # The browser has never requested EditorPanels. Only the page shell was open.
    install_build(tmp_path, "intermediate")
    install_build(tmp_path, "latest")
    assert "index-latest.js" in client.get("/?candidate=clip-ai").text
    for version in ("first", "latest"):
        script = client.get(f"/assets/EditorPanels-{version}.js")
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        assert "immutable" in script.headers["cache-control"]
        assert script.text == f"export default '{version}'"
        style = client.get(f"/assets/EditorPanels-{version}.css")
        assert style.headers["content-type"].startswith("text/css")
        assert style.text == f"/* {version} */"

    # Repeated navigation doesn't evict the previous shell, but a third one does.
    assert "index-latest.js" in client.get("/portrait").text
    assert client.get("/assets/EditorPanels-first.js").status_code == 200
    install_build(tmp_path, "third")
    assert "index-third.js" in client.get("/index.html").text
    assert client.get("/assets/EditorPanels-first.js").status_code == 404
    assert client.get("/assets/EditorPanels-latest.js").status_code == 200


@pytest.mark.parametrize("path", ["/assets/EditorPanels-missing.js", "/assets/missing.css", "/assets/missing.webp"])
def test_missing_assets_are_never_the_html_fallback(tmp_path, path):
    install_build(tmp_path, "current")
    client = studio(tmp_path)
    assert client.get("/assets/index-current.js").status_code == 200
    response = client.get(path)
    assert response.status_code == 404
    assert "html" not in response.headers.get("content-type", "")
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/api/no-such-clip-route").status_code == 404
    assert client.get("/portrait-lab").headers["content-type"].startswith("text/html")


def test_rebuild_gap_keeps_last_working_page_local_to_its_server(tmp_path):
    install_build(tmp_path, "old")
    client = studio(tmp_path)
    expected = client.get("/index.html").content
    (tmp_path / "dist" / "index.html").unlink()
    (tmp_path / "dist" / "assets" / "index-old.js").unlink()
    assert client.get("/").content == expected
    assert client.get("/assets/index-old.js").text == "import('./EditorPanels-old.js')"
    fresh = studio(tmp_path)
    assert fresh.get("/").status_code == 404
    assert fresh.get("/assets/index-old.js").status_code == 404
    install_build(tmp_path, "new")
    assert "index-new.js" in client.get("/").text
