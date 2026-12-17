"""Which AI models Clipzzz offers, kept current without code changes.

Clipzzz stores a model *family* ("claude-opus", "gpt-sol") and runs that
family's newest model at the moment a job starts:

* Claude families run the newest model Anthropic's Models API lists for that
  family, by full name (`claude --model claude-fable-5-2`). The CLI's own
  aliases (`--model fable`) lag behind until Claude Code itself updates, so
  they are only the fallback: before a live list arrives, or when the
  installed Claude Code is too old for the newest model.
* GPT families run the newest model of that family in the ChatGPT plan's live
  `model/list`. A family that appears there later (a new name) is offered
  automatically.

Codex availability is rechecked when opening a picker or starting a chat, with
a short cooldown. Claude refreshes periodically in the background. The last
good list from each provider is kept on disk for offline starts.
Older concrete IDs ("claude-opus-5-5", "gpt-5.6-sol") keep working for old
conversations and jobs, and are upgraded to their family wherever a choice is
saved again.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

REFRESH_S = 6 * 3600
CODEX_REFRESH_S = 60
CLAUDE_ALIASES = {"fable", "opus", "sonnet"}

# Known families: (id, provider, family, display name, note). Order = picker order.
FAMILIES: list[tuple[str, str, str, str, str]] = [
    ("gpt-sol", "chatgpt", "sol", "GPT Sol", "balanced"),
    ("gpt-astra", "chatgpt", "astra", "GPT Astra", "visual framing"),
    ("gpt-terra", "chatgpt", "terra", "GPT Terra", "faster"),
    ("gpt-luna", "chatgpt", "luna", "GPT Luna", "fastest"),
    ("claude-fable", "claude", "fable", "Claude Fable", "Anthropic best"),
    ("claude-opus", "claude", "opus", "Claude Opus", "Anthropic"),
    ("claude-sonnet", "claude", "sonnet", "Claude Sonnet", "Anthropic, faster"),
]
# Newest models known when this was written; used only until a live list arrives.
FALLBACK_NEWEST = {
    "sol": "gpt-6.1-sol", "astra": "gpt-6-astra", "terra": "gpt-6.1-terra", "luna": "gpt-6-luna",
    "fable": "claude-fable-5-2", "opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5",
}

_CODEX_ID = re.compile(r"^gpt-(\d+(?:\.\d+)*)-([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)$")
_CLAUDE_ID = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$")


def is_claude(model: Optional[str]) -> bool:
    return str(model or "").startswith("claude")


def is_local(model: Optional[str]) -> bool:
    return str(model or "").startswith("local:")


def is_gemini(model: Optional[str]) -> bool:
    return str(model or "").startswith("gemini:")


def is_grok(model: Optional[str]) -> bool:
    return str(model or "").startswith("grok:")


def is_frontier_api(model: Optional[str]) -> bool:
    return is_gemini(model) or is_grok(model)


def family_of(model: Optional[str]) -> Optional[str]:
    """'gpt-6.1-sol' / 'gpt-sol' -> 'sol'; 'claude-opus-5-5' / 'claude-opus' -> 'opus'."""
    text = str(model or "")
    for family_id, _provider, family, _name, _note in FAMILIES:
        if text == family_id:
            return family
    if text.startswith("gpt-") and not _CODEX_ID.match(text) and re.fullmatch(r"gpt-[a-z][a-z0-9-]*", text):
        return text[4:]  # a dynamic family id such as "gpt-nova"
    match = _CODEX_ID.match(text)
    if match:
        return match.group(2)
    match = _CLAUDE_ID.match(text)
    return match.group(1) if match else None


def version_of(model: str) -> tuple[int, ...]:
    match = _CODEX_ID.match(model)
    if match:
        return tuple(int(part) for part in match.group(1).split("."))
    match = _CLAUDE_ID.match(model)
    if match:
        return tuple(int(part) for part in (match.group(2), match.group(3)) if part)
    return ()


def version_text(model: str) -> str:
    return ".".join(str(part) for part in version_of(model))


def is_astra(model: Optional[str]) -> bool:
    return family_of(model) == "astra" and not is_claude(model)


class ModelCatalog:
    def __init__(self, cache_file: Optional[Path] = None,
                 codex_lister: Optional[Callable[[], list[dict[str, Any]]]] = None,
                 claude_lister: Optional[Callable[[], list[dict[str, Any]]]] = None,
                 now: Callable[[], float] = time.time) -> None:
        self.cache_file = cache_file
        self.codex_lister = codex_lister
        self.claude_lister = claude_lister
        self.now = now
        self._lock = threading.Lock()
        self._codex_lock = threading.Lock()
        self._next_codex_check = 0.0
        self._next_claude_check = 0.0
        self._next_background_attempt = 0.0
        self._refreshing = False
        self.state: dict[str, Any] = {"fetched_at": 0.0, "codex": [], "claude": []}
        if cache_file and cache_file.is_file():
            try:
                saved = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    self.state.update({key: saved.get(key) or self.state[key] for key in ("fetched_at", "codex", "claude")})
            except (OSError, ValueError):
                pass

    # -- refresh -------------------------------------------------------------
    def stale(self) -> bool:
        return self.now() - float(self.state.get("fetched_at") or 0) > REFRESH_S

    def _update(self, key: str, lister: Optional[Callable[[], list[dict[str, Any]]]]) -> None:
        if lister is None:
            return
        try:
            listed = [dict(item) for item in lister() or [] if isinstance(item, dict) and item.get("id")]
        except Exception:  # Offline or signed out: keep the last good list.
            return
        if not listed:
            if key == "claude":
                self._next_claude_check = self.now() + 300.0
            return
        with self._lock:
            if key == "codex" and listed == self.state[key]:
                return
            updated = {**self.state, key: listed}
            # The persisted timestamp schedules the slow provider refresh. Codex
            # is checked separately on demand, including after a process restart.
            if key == "claude":
                updated["fetched_at"] = self.now()
            self.state = updated
            if self.cache_file:
                try:
                    self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                    temporary = self.cache_file.with_name(self.cache_file.name + ".partial")
                    temporary.write_text(json.dumps(updated, indent=1), encoding="utf-8")
                    temporary.replace(self.cache_file)
                except OSError:
                    pass

    def refresh_codex(self, *, force: bool = False) -> None:
        with self._codex_lock:
            if not force and self.now() < self._next_codex_check:
                return
            self._update("codex", self.codex_lister)
            self._next_codex_check = self.now() + CODEX_REFRESH_S

    def refresh(self, *, force: bool = True) -> None:
        self.refresh_codex(force=force)
        if force or (self.stale() and self.now() >= self._next_claude_check):
            self._update("claude", self.claude_lister)

    def refresh_in_background(self, force: bool = False) -> None:
        if self.codex_lister is None and self.claude_lister is None:
            return
        with self._lock:
            if self._refreshing or (not force and self.now() < self._next_background_attempt):
                return
            claude_due = self.stale() and self.now() >= self._next_claude_check
            if not force and not claude_due and self.now() < self._next_codex_check:
                return
            self._next_background_attempt = self.now() + CODEX_REFRESH_S
            self._refreshing = True

        def run() -> None:
            try:
                self.refresh(force=force)
            finally:
                with self._lock:
                    self._refreshing = False

        threading.Thread(target=run, name="stanley-model-catalog", daemon=True).start()

    # -- answers -------------------------------------------------------------
    def _listed(self, provider: str) -> list[dict[str, Any]]:
        return [item for item in self.state.get("codex" if provider == "chatgpt" else "claude") or [] if not item.get("hidden")]

    def newest(self, family: str, provider: str) -> Optional[str]:
        ids = [str(item["id"]) for item in self._listed(provider)
               if family_of(str(item["id"])) == family and version_of(str(item["id"]))]
        if ids:
            return max(ids, key=version_of)
        return FALLBACK_NEWEST.get(family)

    def families(self) -> list[tuple[str, str, str, str, str]]:
        known = list(FAMILIES)
        seen = {family for _id, provider, family, _name, _note in known if provider == "chatgpt"}
        for item in self._listed("chatgpt"):
            family = family_of(str(item["id"]))
            if family and family not in seen and version_of(str(item["id"])):
                seen.add(family)
                known.append((f"gpt-{family}", "chatgpt", family, f"GPT {family.replace('-', ' ').title()}", "new"))
        return known

    def default_codex(self) -> str:
        default = next((str(item["id"]) for item in self._listed("chatgpt") if item.get("is_default")), None)
        family = family_of(default) if default else None
        return f"gpt-{family}" if family else "gpt-sol"

    def choices(
        self,
        *,
        claude: bool = True,
        codex: bool = True,
        frontier_models: Optional[list[dict[str, Any]]] = None,
        local_models: Optional[list[dict[str, Any]]] = None,
    ) -> list[dict[str, Any]]:
        """Picker entries: one per family, plus configured Gemini/Grok models and discovered local models."""
        entries = []
        for family_id, provider, family, name, note in self.families():
            if (provider == "claude" and not claude) or (provider == "chatgpt" and not codex):
                continue
            # What really runs; an unlisted Claude family runs as an alias, so no version is claimed.
            newest = self.resolve(family_id)
            version = version_text(newest) if newest else ""
            entries.append({
                "id": family_id, "provider": provider, "family": family, "runs": newest,
                "label": f"{name} {version} ({note})".replace("  ", " ") if version else f"{name} ({note})",
                "latest": True,
                "efforts": ["low", "medium", "high", "xhigh", "max"] if provider == "claude" else ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
            })
        for item in frontier_models or []:
            model_id = str(item.get("id") or "").strip()
            if not model_id:
                continue
            item_provider = str(item.get("provider") or "frontier")
            default_efforts = ["low", "medium", "high"] if item_provider == "grok" else []
            item_efforts = list(item["efforts"]) if isinstance(item.get("efforts"), list) else default_efforts
            entries.append({
                "id": model_id,
                "provider": item_provider,
                "family": str(item.get("family") or item_provider),
                "runs": str(item.get("runs") or model_id),
                "label": str(item.get("label") or model_id),
                "latest": True,
                "efforts": item_efforts,
                "default_effort": item.get("default_effort") if "default_effort" in item else ("medium" if "medium" in item_efforts else (item_efforts[0] if item_efforts else None)),
            })
        for item in local_models or []:
            model_id = str(item.get("id") or "").strip()
            if not model_id:
                continue
            entries.append({
                "id": model_id,
                "provider": "local",
                "family": str(item.get("local_provider") or "local"),
                "runs": str(item.get("runs") or model_id),
                "label": str(item.get("label") or model_id),
                "latest": True,
                "efforts": [],
                "default_effort": None,
            })
        return entries

    def upgrades(self) -> dict[str, str]:
        """Every concrete model ID Clipzzz has seen, mapped to the family that now replaces it."""
        concrete = {str(item["id"]) for provider in ("chatgpt", "claude") for item in self._listed(provider)}
        concrete |= set(FALLBACK_NEWEST.values()) | LEGACY_IDS
        family_ids = {family_id: (provider, family) for family_id, provider, family, _n, _t in self.families()}
        result = {}
        for model in concrete:
            target = self.upgrade(model)
            if target != model and target in family_ids:
                result[model] = target
        return result

    def upgrade(self, model: Optional[str]) -> str:
        """A concrete ID -> its family ID when Clipzzz offers that family; otherwise unchanged."""
        text = str(model or "")
        if is_local(text) or is_frontier_api(text):
            return text
        family = family_of(text)
        if not family:
            return text
        candidate = f"claude-{family}" if is_claude(text) else f"gpt-{family}"
        offered = {family_id for family_id, *_rest in self.families()}
        if is_claude(text) and family not in CLAUDE_ALIASES:
            return text
        return candidate if candidate in offered else text

    def is_supported(self, model: Optional[str]) -> bool:
        text = str(model or "")
        if not text:
            return False
        if is_local(text):
            return len(text) > len("local:")
        if is_gemini(text):
            return len(text) > len("gemini:")
        if is_grok(text):
            return len(text) > len("grok:")
        if any(text == family_id for family_id, *_rest in self.families()):
            return True
        return bool(_CODEX_ID.match(text) or _CLAUDE_ID.match(text))

    def resolve(self, model: Optional[str]) -> str:
        """What actually runs: each family's newest listed model.

        A Claude family with no live list yet runs as the CLI alias (see claude_alias)."""
        text = str(model or "")
        if is_local(text):
            rest = text[len("local:"):]
            return rest.split(":", 1)[1].strip() if ":" in rest else rest.strip()
        if is_gemini(text):
            return text[len("gemini:"):].strip()
        if is_grok(text):
            return text[len("grok:"):].strip()
        for family_id, provider, family, _name, _note in self.families():
            if text == family_id:
                if provider == "claude":
                    listed = any(family_of(str(item["id"])) == family for item in self._listed("claude"))
                    return self.newest(family, provider) if listed else family
                return self.newest(family, provider) or FALLBACK_NEWEST["sol"]
        return text

    def claude_alias(self, model: Optional[str]) -> Optional[str]:
        """The Claude Code alias for a Claude model's family: the fallback when a full name is refused."""
        family = family_of(model) if is_claude(model) else None
        return family if family in CLAUDE_ALIASES else None

    def display_name(self, model: Optional[str]) -> str:
        text = str(model or "")
        if is_local(text):
            rest = text[len("local:"):]
            if ":" in rest:
                provider, raw_model = rest.split(":", 1)
                prefix = {"ollama": "Ollama", "lmstudio": "LM Studio", "custom": "Local"}.get(provider.lower(), provider.title())
                return f"{prefix} {raw_model}"
            return rest
        if is_gemini(text):
            return text[len("gemini:"):].replace("-", " ").title()
        if is_grok(text):
            return text[len("grok:"):].replace("-", " ").title()
        for family_id, _provider, family, name, _note in self.families():
            if text == family_id:
                return name
        match_family = family_of(text)
        version = version_text(text)
        if match_family and version:
            prefix = "Claude" if is_claude(text) else "GPT"
            return f"{prefix} {match_family.title()} {version}"
        return text


# Concrete IDs earlier versions of Clipzzz saved, so they keep upgrading.
LEGACY_IDS = {
    "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-6-sol", "gpt-6-astra", "gpt-6-luna",
    "claude-fable-5", "claude-fable-5-1", "claude-opus-5", "claude-opus-5-5", "claude-sonnet-5", "claude-sonnet-5-5",
}

CATALOG = ModelCatalog()


def configure(cache_file: Path, codex_lister: Optional[Callable[[], list[dict[str, Any]]]],
              claude_lister: Optional[Callable[[], list[dict[str, Any]]]]) -> ModelCatalog:
    """Called once at start-up with the app's data folder and both providers' listers."""
    global CATALOG
    CATALOG = ModelCatalog(cache_file, codex_lister, claude_lister)
    CATALOG.refresh_in_background()
    return CATALOG


def catalog() -> ModelCatalog:
    return CATALOG


def list_claude_models() -> list[dict[str, Any]]:
    """Anthropic's Models API with the Claude Code sign-in token (labels only)."""
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    if not token:
        return []
    import anthropic

    client = anthropic.Anthropic(auth_token=token, default_headers={"anthropic-beta": "oauth-2025-04-20"},
                                 max_retries=3, timeout=20.0)
    return [{"id": model.id, "display_name": model.display_name} for model in client.models.list(limit=100)]
