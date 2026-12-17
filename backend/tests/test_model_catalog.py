from __future__ import annotations

import json

from backend.app.services.model_catalog import CODEX_REFRESH_S, ModelCatalog, REFRESH_S


CODEX = [
    {"id": "gpt-7-sol", "display_name": "GPT-7 Sol", "is_default": True},
    {"id": "gpt-6.1-sol", "display_name": "GPT-6.1 Sol"},
    {"id": "gpt-6.2-astra", "display_name": "GPT-6.2 Astra"},
    {"id": "gpt-6-nova", "display_name": "GPT-6 Nova"},
    {"id": "gpt-8-sol", "display_name": "Hidden preview", "hidden": True},
]
CLAUDE = [
    {"id": "claude-opus-6", "display_name": "Claude Opus 6"},
    {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5"},
    {"id": "claude-fable-5-2", "display_name": "Claude Fable 5.2"},
]


def _catalog(tmp_path, codex=CODEX, claude=CLAUDE, clock=None):
    times = clock or [1000.0]
    return ModelCatalog(tmp_path / "models.json", lambda: codex, lambda: claude, now=lambda: times[0])


def test_each_family_runs_its_newest_listed_model(tmp_path):
    catalog = _catalog(tmp_path)
    catalog.refresh()
    assert catalog.resolve("gpt-sol") == "gpt-7-sol"  # hidden gpt-8 is ignored
    assert catalog.resolve("gpt-astra") == "gpt-6.2-astra"
    # Claude runs the newest listed model by full name; the CLI alias is only the fallback.
    assert catalog.resolve("claude-opus") == "claude-opus-6"
    assert catalog.claude_alias("claude-opus-6") == "opus" and catalog.claude_alias("gpt-sol") is None
    labels = {entry["id"]: entry["label"] for entry in catalog.choices()}
    assert labels["gpt-sol"] == "GPT Sol 7 (balanced)"
    assert labels["claude-opus"] == "Claude Opus 6 (Anthropic)"
    assert catalog.default_codex() == "gpt-sol"
    # A concrete ID still runs exactly as asked (old conversations, explicit pins).
    assert catalog.resolve("gpt-6.1-sol") == "gpt-6.1-sol"


def test_a_family_that_appears_later_is_offered_automatically(tmp_path):
    catalog = _catalog(tmp_path)
    assert "gpt-nova" not in {entry["id"] for entry in catalog.choices()}
    catalog.refresh()
    nova = next(entry for entry in catalog.choices() if entry["id"] == "gpt-nova")
    assert nova["runs"] == "gpt-6-nova" and nova["label"] == "GPT Nova 6 (new)"
    assert catalog.is_supported("gpt-nova") and catalog.resolve("gpt-nova") == "gpt-6-nova"


def test_old_saved_choices_upgrade_to_their_family(tmp_path):
    catalog = _catalog(tmp_path)
    catalog.refresh()
    upgrades = catalog.upgrades()
    assert upgrades["gpt-5.6-sol"] == "gpt-sol"
    assert upgrades["gpt-6-astra"] == "gpt-astra"
    assert upgrades["claude-opus-5-5"] == "claude-opus"
    assert upgrades["claude-fable-5-1"] == "claude-fable"
    assert catalog.upgrade("claude-haiku-5-5") == "claude-haiku-5-5"  # no Haiku family offered
    assert catalog.upgrade("gpt-sol") == "gpt-sol"
    assert not catalog.is_supported("made-up") and not catalog.is_supported(None)


def test_offline_start_uses_the_built_in_newest_models(tmp_path):
    def offline():
        raise ConnectionError("no network")

    catalog = ModelCatalog(tmp_path / "models.json", offline, offline)
    catalog.refresh()
    assert not (tmp_path / "models.json").exists()
    assert catalog.resolve("gpt-sol") == "gpt-6.1-sol"
    assert catalog.resolve("claude-fable") == "fable"  # no live list: Claude Code's own alias
    assert catalog.newest("opus", "claude") == "claude-opus-5-5"
    assert [entry["id"] for entry in catalog.choices(claude=False)] == ["gpt-sol", "gpt-astra", "gpt-terra", "gpt-luna"]


def test_last_good_list_survives_failures_and_restarts(tmp_path):
    clock = [1000.0]
    catalog = _catalog(tmp_path, clock=clock)
    catalog.refresh()
    saved = json.loads((tmp_path / "models.json").read_text(encoding="utf-8"))
    assert saved["fetched_at"] == 1000.0 and saved["codex"][0]["id"] == "gpt-7-sol"

    def offline():
        raise ConnectionError("no network")

    restarted = ModelCatalog(tmp_path / "models.json", offline, offline, now=lambda: clock[0])
    assert not restarted.stale()
    restarted.refresh()
    assert restarted.resolve("gpt-sol") == "gpt-7-sol"
    clock[0] += REFRESH_S + 1
    assert restarted.stale()


def test_picker_rechecks_codex_independently_of_the_disk_cache_and_claude(tmp_path):
    clock = [1000.0]
    _catalog(tmp_path, codex=[{"id": "gpt-6.1-sol"}], clock=clock).refresh()
    offers = [{"id": "gpt-6.2-sol"}, {"id": "gpt-6.2-astra"}]
    catalog = _catalog(tmp_path, codex=offers, clock=clock)
    catalog.refresh_codex()
    assert catalog.resolve("gpt-sol") == "gpt-6.2-sol"
    assert catalog.resolve("gpt-astra") == "gpt-6.2-astra"
    offers[:] = [{"id": "gpt-6.1-sol"}]
    catalog.refresh_codex()
    assert catalog.resolve("gpt-sol") == "gpt-6.2-sol"
    clock[0] += CODEX_REFRESH_S + 1
    catalog.refresh_codex()
    assert catalog.resolve("gpt-sol") == "gpt-6.1-sol"
    assert catalog.resolve("claude-opus") == "claude-opus-6"
