from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


import pytest


@pytest.fixture(autouse=True)
def offline_model_catalog(monkeypatch):
    """Tests never ask OpenAI or Anthropic for their live model lists."""
    from backend.app.services import model_catalog

    def configure(cache_file, *_listers):
        model_catalog.CATALOG = model_catalog.ModelCatalog(cache_file)
        return model_catalog.CATALOG

    monkeypatch.setattr(model_catalog, "configure", configure)
    monkeypatch.setattr(model_catalog, "CATALOG", model_catalog.ModelCatalog())
