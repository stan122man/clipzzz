"""OpenAI-compatible streaming tool-calling runner for local & open-source LLMs.

Connects natively to Ollama (/v1), LM Studio (127.0.0.1:1234/v1), llama.cpp,
vLLM, OpenRouter, or any custom OpenAI-compatible endpoint using only Python's
standard library. Uses compact prompts and bounded tool payloads so 8k-32k
local models can search transcripts, create clips, and edit timelines reliably.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, AsyncGenerator, Callable, Mapping, Optional

from .. import mcp_server

LOCAL_MODEL_PREFIX = "local:"

_EMBEDDING_MARKERS = ("embed", "bge-", "rerank", "whisper", "tts", "moderation", "clip-vit")
_DISCOVERY_CACHE_TTL_S = 15.0
_discovery_lock = threading.Lock()
_discovery_cache: dict[tuple[str, str, bool], tuple[float, list[dict[str, Any]]]] = {}


def is_local_model(model: Optional[str]) -> bool:
    return bool(model) and str(model).startswith(LOCAL_MODEL_PREFIX)


def parse_local_model_id(model_id: str) -> tuple[str, str]:
    """Parse 'local:<provider>:<model>' into (provider_key, raw_model_name)."""
    rest = str(model_id)[len(LOCAL_MODEL_PREFIX):]
    if ":" in rest:
        provider, raw_model = rest.split(":", 1)
        return provider.strip().lower(), raw_model.strip()
    return "custom", rest.strip()


def validate_endpoint_url(url: str) -> str:
    """Validate and clean a user-provided OpenAI-compatible base URL (empty clears it)."""
    cleaned = str(url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Enter a valid http:// or https:// server URL (for example http://127.0.0.1:8080/v1).")
    return cleaned


def _normalize_v1_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urllib.parse.urlparse(cleaned)
    # Preserve explicit versioned paths (e.g. /v1, /v1beta/openai, /v4);
    # only append /v1 when the URL has no path component.
    if parsed.path and parsed.path != "/":
        return cleaned
    return f"{cleaned}/v1"


def configured_endpoints(
    ollama_url: str = "",
    *,
    custom_url: str = "",
    custom_key: str = "",
) -> list[dict[str, str]]:
    """Return candidate OpenAI-compatible endpoints (explicit custom first, then Ollama & LM Studio)."""
    endpoints: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(key: str, label: str, url: str, api_key: str = "") -> None:
        base = _normalize_v1_url(url)
        if not base or base in seen:
            return
        seen.add(base)
        endpoints.append({"key": key, "label": label, "base_url": base, "api_key": api_key})

    resolved_custom_url = custom_url.strip() or os.environ.get("STANLEY_LOCAL_LLM_URL") or os.environ.get("STANLEY_OPENAI_BASE_URL") or ""
    resolved_custom_key = custom_key.strip() or os.environ.get("STANLEY_LOCAL_LLM_API_KEY") or os.environ.get("STANLEY_OPENAI_API_KEY") or ""
    if resolved_custom_url.strip():
        add("custom", "Local API", resolved_custom_url, resolved_custom_key)

    resolved_ollama = ollama_url or os.environ.get("STANLEY_OLLAMA_URL") or "http://127.0.0.1:11434"
    add("ollama", "Ollama", resolved_ollama, "")

    lmstudio_url = os.environ.get("STANLEY_LMSTUDIO_URL") or "http://127.0.0.1:1234"
    add("lmstudio", "LM Studio", lmstudio_url, "")
    return endpoints


def _is_chat_capable_model(model_id: str) -> bool:
    lower = model_id.strip().lower()
    if not lower:
        return False
    return not any(marker in lower for marker in _EMBEDDING_MARKERS)


def _probe_timeout_for(base_url: str) -> float:
    host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    if host in {"127.0.0.1", "localhost", "::1"}:
        return 0.45
    return 1.5


def _fetch_models_detailed(
    endpoint: Mapping[str, str],
    timeout: Optional[float] = None,
) -> tuple[bool, list[dict[str, Any]], str]:
    effective_timeout = timeout if timeout is not None else _probe_timeout_for(endpoint["base_url"])
    url = f"{endpoint['base_url']}/models"
    headers = {"Accept": "application/json"}
    if endpoint.get("api_key"):
        headers["Authorization"] = f"Bearer {endpoint['api_key']}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    raw_items: Any = None
    last_error = ""
    try:
        with urllib.request.urlopen(request, timeout=effective_timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        raw_items = payload.get("data") if isinstance(payload, dict) else payload
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            return False, [], f"Server rejected the API key (HTTP {exc.code})."
        last_error = f"Server returned HTTP {exc.code}."
    except (OSError, urllib.error.URLError, ValueError) as exc:
        last_error = str(exc) or "Could not reach server."

    if raw_items is None:
        if endpoint.get("key") == "ollama":
            # Older Ollama builds expose /api/tags even when /v1/models is unavailable.
            tags_url = endpoint["base_url"].removesuffix("/v1") + "/api/tags"
            try:
                with urllib.request.urlopen(urllib.request.Request(tags_url, headers={"Accept": "application/json"}), timeout=effective_timeout) as response:
                    tags_payload = json.loads(response.read().decode("utf-8", errors="replace"))
                raw_items = [{"id": m.get("name")} for m in (tags_payload.get("models") or []) if isinstance(m, dict) and m.get("name")]
            except (OSError, urllib.error.URLError, ValueError):
                return False, [], last_error or "Ollama is not running."
        else:
            return False, [], last_error or "Could not reach server."

    if not isinstance(raw_items, list):
        return True, [], "Connected, but the server returned no model list."
    discovered: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        raw_id = str(item.get("id") if isinstance(item, dict) else item or "").strip()
        if not raw_id or raw_id in seen_ids or not _is_chat_capable_model(raw_id):
            continue
        seen_ids.add(raw_id)
        key = endpoint["key"]
        label = endpoint["label"]
        discovered.append({
            "id": f"{LOCAL_MODEL_PREFIX}{key}:{raw_id}",
            "runs": raw_id,
            "label": f"{label} · {raw_id} (local)",
            "provider": "local",
            "local_provider": key,
            "base_url": endpoint["base_url"],
        })
    return True, discovered, ""


def _fetch_models_from_endpoint(endpoint: Mapping[str, str], timeout: Optional[float] = None) -> list[dict[str, Any]]:
    _ok, models, _err = _fetch_models_detailed(endpoint, timeout=timeout)
    return models


def probe_endpoint(url: str, api_key: str = "", *, timeout: float = 3.0) -> dict[str, Any]:
    """Actively test one OpenAI-compatible URL and return {ok, base_url, models, message}."""
    cleaned = validate_endpoint_url(url)
    if not cleaned:
        raise ValueError("Enter a server URL to test.")
    base_url = _normalize_v1_url(cleaned)
    ok, models, err = _fetch_models_detailed(
        {"key": "custom", "label": "Local API", "base_url": base_url, "api_key": api_key.strip()},
        timeout=timeout,
    )
    if not ok:
        return {"ok": False, "base_url": base_url, "models": [], "message": err or f"Could not connect to {base_url}."}
    if not models:
        return {"ok": True, "base_url": base_url, "models": [], "message": f"Connected to {base_url}, but no chat models were listed yet."}
    return {
        "ok": True,
        "base_url": base_url,
        "models": models,
        "message": f"Connected — found {len(models)} chat model{'s' if len(models) != 1 else ''}.",
    }


def clear_discovery_cache() -> None:
    with _discovery_lock:
        _discovery_cache.clear()


def discover_with_providers(
    ollama_url: str = "",
    *,
    custom_url: str = "",
    custom_key: str = "",
) -> dict[str, Any]:
    """Probe all configured endpoints in parallel and return both per-provider status and discovered models."""
    endpoints = configured_endpoints(ollama_url, custom_url=custom_url, custom_key=custom_key)

    def probe_one(ep: dict[str, str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        ok, models, err = _fetch_models_detailed(ep)
        return (
            {
                "key": ep["key"],
                "label": ep["label"],
                "base_url": ep["base_url"],
                "reachable": ok,
                "model_count": len(models),
                "error": "" if ok else err,
            },
            models,
        )

    providers: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    if len(endpoints) <= 1:
        for ep in endpoints:
            info, models = probe_one(ep)
            providers.append(info)
            found.extend(models)
    else:
        with ThreadPoolExecutor(max_workers=len(endpoints), thread_name_prefix="clipzzz-local-llm") as pool:
            for info, models in pool.map(probe_one, endpoints):
                providers.append(info)
                found.extend(models)
    cache_key = (ollama_url, custom_url, bool(custom_key))
    with _discovery_lock:
        _discovery_cache[cache_key] = (time.monotonic(), list(found))
    return {"providers": providers, "models": found}


def discover_local_models(
    ollama_url: str = "",
    *,
    custom_url: str = "",
    custom_key: str = "",
    force: bool = False,
) -> list[dict[str, Any]]:
    """Probe local OpenAI-compatible servers (custom, Ollama, LM Studio) in parallel with a short TTL cache."""
    cache_key = (ollama_url, custom_url, bool(custom_key))
    now = time.monotonic()
    with _discovery_lock:
        entry = _discovery_cache.get(cache_key)
    if not force and entry is not None and (now - entry[0]) < _DISCOVERY_CACHE_TTL_S:
        return list(entry[1])
    result = discover_with_providers(ollama_url, custom_url=custom_url, custom_key=custom_key)
    return list(result["models"])


def resolve_local_endpoint(
    model_id: str,
    ollama_url: str = "",
    *,
    custom_url: str = "",
    custom_key: str = "",
) -> tuple[str, str, str]:
    """Return (base_url, api_key, raw_model_name) for a 'local:<provider>:<model>' ID."""
    provider_key, raw_model = parse_local_model_id(model_id)
    endpoints = configured_endpoints(ollama_url, custom_url=custom_url, custom_key=custom_key)
    for endpoint in endpoints:
        if endpoint["key"] == provider_key:
            return endpoint["base_url"], endpoint.get("api_key", ""), raw_model
    # Fallback to first configured endpoint (usually custom or Ollama)
    first = endpoints[0]
    return first["base_url"], first.get("api_key", ""), raw_model


# Compact, high-signal tool schemas specifically tuned for 8k-32k local models.
def _tool_def(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


LOCAL_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    _tool_def("list_episode_library", "List imported and unimported show videos. When truncated, pass next_offset as offset for the next page.", {
        "profile_id": {"type": "string"},
        "query": {"type": "string", "description": "Optional filename filter"},
        "limit": {"type": "integer"},
        "offset": {"type": "integer"},
    }, ["profile_id"]),
    _tool_def("list_sources", "List imported episodes and their transcript status.", {
        "query": {"type": "string"},
        "limit": {"type": "integer"},
        "offset": {"type": "integer"},
    }),
    _tool_def("search_transcript", "Search one episode's transcript for keywords or quotes; returns matching timestamps and lines.", {
        "source_id": {"type": "string"},
        "query": {"type": "string"},
        "context_s": {"type": "number"},
        "limit": {"type": "integer"},
    }, ["source_id", "query"]),
    _tool_def("get_transcript", "Read a time window of an episode transcript ([start-end] speaker: text).", {
        "source_id": {"type": "string"},
        "start_s": {"type": "number"},
        "end_s": {"type": "number"},
        "max_chars": {"type": "integer"},
    }, ["source_id"]),
    _tool_def("get_episode_highlights", "Read chapters, replay peaks, and audience reaction markers for one source.", {
        "source_id": {"type": "string"},
    }, ["source_id"]),
    _tool_def("get_moment_index", "Read ranked unused moments saved for a show or one episode.", {
        "profile_id": {"type": "string"},
        "source_id": {"type": "string"},
        "include_used": {"type": "boolean"},
        "include_rejected": {"type": "boolean"},
        "limit": {"type": "integer"},
    }),
    _tool_def("save_moment_index", "Save ranked moments found while reading an episode transcript.", {
        "source_id": {"type": "string"},
        "profile_id": {"type": "string"},
        "moments": {"type": "array", "items": {"type": "object"}},
    }, ["source_id", "profile_id", "moments"]),
    _tool_def("get_style_profile", "Read a show's saved style rubric and brand templates.", {
        "profile_id": {"type": "string"},
    }, ["profile_id"]),
    _tool_def("list_candidates", "List existing clips for a show or source.", {
        "profile_id": {"type": "string"},
        "source_id": {"type": "string"},
        "limit": {"type": "integer"},
    }, ["profile_id"]),
    _tool_def("get_candidate", "Read one clip's timeline, revision, and nearby transcript.", {
        "candidate_id": {"type": "string"},
        "include_caption_words": {"type": "boolean"},
    }, ["candidate_id"]),
    _tool_def("create_clip", "Create a new clip candidate from exact transcript start/end seconds.", {
        "source_id": {"type": "string"},
        "profile_id": {"type": "string"},
        "start_s": {"type": "number"},
        "end_s": {"type": "number"},
        "title": {"type": "string"},
        "why": {"type": "string"},
        "template_id": {"type": "string"},
    }, ["source_id", "profile_id", "start_s", "end_s"]),
    _tool_def("update_clip_timeline", "Update an existing clip timeline (prefer merge=true for focused edits).", {
        "candidate_id": {"type": "string"},
        "timeline": {"type": "object"},
        "expected_revision": {"type": "integer"},
        "merge": {"type": "boolean"},
        "reason": {"type": "string"},
    }, ["candidate_id", "timeline", "expected_revision"]),
    _tool_def("suggest_camera_tracking", "Run local face/cut analysis on a clip to get exact source-cut scenes.", {
        "candidate_id": {"type": "string"},
        "focus": {"type": "string", "enum": ["auto", "face", "body"]},
        "movement_speed": {"type": "string", "enum": ["locked", "smooth", "responsive"]},
    }, ["candidate_id"]),
    _tool_def("suggest_audio_levels", "Measure clip loudness and propose balanced audio_levels.", {
        "candidate_id": {"type": "string"},
    }, ["candidate_id"]),
    _tool_def("queue_draft_export", "Queue a local draft preview MP4 render (never final export).", {
        "candidate_id": {"type": "string"},
    }, ["candidate_id"]),
    _tool_def("open_candidate_in_editor", "Return the editor link for a clip so the user can open it.", {
        "candidate_id": {"type": "string"},
    }, ["candidate_id"]),
]

_EXTRA_FRONTIER_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    _tool_def("identify_speakers", "Run or read speaker diarization for a source or time window.", {
        "source_id": {"type": "string"},
        "start_s": {"type": "number"},
        "end_s": {"type": "number"},
        "user_confirmed": {"type": "boolean"},
    }, ["source_id"]),
    _tool_def("name_speaker", "Assign a human name to a diarized speaker label.", {
        "source_id": {"type": "string"},
        "speaker_id": {"type": "string"},
        "display_name": {"type": "string"},
        "profile_id": {"type": "string"},
    }, ["source_id", "speaker_id", "display_name", "profile_id"]),
    _tool_def("import_episode", "Import and transcribe a local episode file from list_episode_library.", {
        "path": {"type": "string"},
        "profile_id": {"type": "string"},
        "template_id": {"type": "string"},
    }, ["path", "profile_id"]),
    _tool_def("transcribe_source", "Queue transcription for an imported source without a transcript.", {
        "source_id": {"type": "string"},
        "profile_id": {"type": "string"},
    }, ["source_id", "profile_id"]),
    _tool_def("get_processing_status", "Check progress on background import, transcription, or speaker jobs.", {
        "source_id": {"type": "string"},
        "recent_finished": {"type": "integer"},
    }),
    _tool_def("mark_moment", "Mark a saved moment as rejected (skip) or available.", {
        "moment_id": {"type": "string"},
        "status": {"type": "string", "enum": ["rejected", "available"]},
        "reason": {"type": "string"},
    }, ["moment_id", "status"]),
    _tool_def("queue_visual_framing", "Queue the visual framing pass on a clip candidate's camera scenes.", {
        "candidate_id": {"type": "string"},
        "scene_ids": {"type": "array", "items": {"type": "string"}},
    }, ["candidate_id"]),
    _tool_def("get_visual_framing_status", "Check visual framing progress and summary for a queued framing job.", {
        "job_id": {"type": "string"},
    }, ["job_id"]),
    _tool_def("check_candidate_export_readiness", "Check whether a clip candidate is ready for export.", {
        "candidate_id": {"type": "string"},
    }, ["candidate_id"]),
    _tool_def("list_clip_templates", "List saved brand templates for a show.", {
        "profile_id": {"type": "string"},
    }),
    _tool_def("create_montage", "Combine multiple clip candidates into one montage clip.", {
        "candidate_ids": {"type": "array", "items": {"type": "string"}},
        "title": {"type": "string"},
        "profile_id": {"type": "string"},
    }, ["candidate_ids", "title", "profile_id"]),
    _tool_def("get_montage_status", "Check montage build progress and resulting candidate_id.", {
        "montage_id": {"type": "string"},
    }, ["montage_id"]),
    _tool_def("get_export_status", "Check draft export render status.", {
        "export_id": {"type": "string"},
    }, ["export_id"]),
]

FRONTIER_TOOL_DEFINITIONS: list[dict[str, Any]] = LOCAL_TOOL_DEFINITIONS + _EXTRA_FRONTIER_TOOL_DEFINITIONS

_TOOL_HANDLERS: dict[str, Callable[..., Any]] = {
    "list_episode_library": mcp_server.list_episode_library,
    "list_sources": mcp_server.list_sources,
    "search_transcript": mcp_server.search_transcript,
    "get_transcript": mcp_server.get_transcript,
    "get_episode_highlights": mcp_server.get_episode_highlights,
    "get_moment_index": mcp_server.get_moment_index,
    "save_moment_index": mcp_server.save_moment_index,
    "mark_moment": mcp_server.mark_moment,
    "get_style_profile": mcp_server.get_style_profile,
    "list_clip_templates": mcp_server.list_clip_templates,
    "list_candidates": mcp_server.list_candidates,
    "get_candidate": mcp_server.get_candidate,
    "create_clip": mcp_server.create_clip,
    "update_clip_timeline": mcp_server.update_clip_timeline,
    "suggest_camera_tracking": mcp_server.suggest_camera_tracking,
    "suggest_audio_levels": mcp_server.suggest_audio_levels,
    "queue_visual_framing": mcp_server.queue_visual_framing,
    "get_visual_framing_status": mcp_server.get_visual_framing_status,
    "check_candidate_export_readiness": mcp_server.check_candidate_export_readiness,
    "identify_speakers": mcp_server.identify_speakers,
    "name_speaker": mcp_server.name_speaker,
    "import_episode": mcp_server.import_episode,
    "transcribe_source": mcp_server.transcribe_source,
    "get_processing_status": mcp_server.get_processing_status,
    "create_montage": mcp_server.create_montage,
    "get_montage_status": mcp_server.get_montage_status,
    "queue_draft_export": mcp_server.queue_draft_export,
    "get_export_status": mcp_server.get_export_status,
    "open_candidate_in_editor": mcp_server.open_candidate_in_editor,
}

MAX_TOOL_ROUNDS = 12
MAX_TOOL_RESULT_CHARS = 12_000


def _parse_tool_args(raw: str) -> tuple[dict[str, Any], Optional[str]]:
    text = (raw or "").strip()
    if not text:
        return {}, None
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed, None
        return {}, "Tool arguments must be a JSON object."
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed, None
            return {}, "Tool arguments must be a JSON object."
        except json.JSONDecodeError as exc:
            return {}, f"Invalid JSON tool arguments: {exc.msg}"


def _execute_local_tool(
    name: str,
    args: dict[str, Any],
    api_root: str,
    *,
    request_id: Optional[str] = None,
    max_result_chars: int = MAX_TOOL_RESULT_CHARS,
    max_transcript_chars: int = 7000,
    allowed_tool_names: Optional[set[str]] = None,
) -> tuple[str, Optional[str]]:
    if allowed_tool_names is not None and name not in allowed_tool_names:
        msg = f"Tool not permitted in this mode: {name}"
        return json.dumps({"error": msg}), msg
    handler = _TOOL_HANDLERS.get(name)
    if handler is None:
        return json.dumps({"error": f"Unknown tool: {name}"}), f"Unknown tool: {name}"
    token = mcp_server.local_turn.set((api_root.rstrip("/"), request_id))
    try:
        safe_args = dict(args)
        # Protect smaller context windows from oversized payloads by default.
        if name == "get_candidate" and "include_caption_words" not in safe_args:
            safe_args["include_caption_words"] = False
        elif name == "get_transcript" and "max_chars" not in safe_args:
            safe_args["max_chars"] = max_transcript_chars
        result = handler(**safe_args)
        serialized = json.dumps(result, ensure_ascii=False)
        if len(serialized) > max_result_chars:
            serialized = serialized[:max_result_chars] + "...(truncated for context budget)"
        return serialized, None
    except Exception as exc:  # noqa: BLE001
        err = str(exc) or f"{name} failed"
        return json.dumps({"error": err}), err
    finally:
        mcp_server.local_turn.reset(token)


def _stream_once_to_queue(
    *,
    loop: asyncio.AbstractEventLoop,
    queue: asyncio.Queue[dict[str, Any] | None],
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]],
    include_usage: bool = True,
    timeout: float = 180.0,
    cancel_event: Optional[threading.Event] = None,
    active_response_holder: Optional[dict[str, Any]] = None,
    response_lock: Optional[threading.Lock] = None,
) -> None:
    url = f"{base_url.rstrip('/')}/chat/completions"
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.2,
    }
    if include_usage:
        body["stream_options"] = {"include_usage": True}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    def push(item: dict[str, Any] | None) -> None:
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            pass

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if active_response_holder is not None:
                if response_lock is not None:
                    with response_lock:
                        active_response_holder["response"] = response
                else:
                    active_response_holder["response"] = response
                if cancel_event is not None and cancel_event.is_set():
                    try:
                        response.close()
                    except Exception:
                        pass
                    return
            content_type = (response.headers.get("Content-Type") or "").lower()
            if "application/json" in content_type:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
                choice = (payload.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                if msg.get("content"):
                    push({"type": "text", "delta": str(msg["content"])})
                if msg.get("tool_calls"):
                    push({"type": "tool_calls", "tool_calls": msg["tool_calls"]})
                if isinstance(payload.get("usage"), dict):
                    push({"type": "usage", "usage": payload["usage"]})
                return

            tool_accum: dict[int, dict[str, Any]] = {}
            id_to_slot: dict[str, int] = {}
            last_slot: Optional[int] = None
            for raw_line in response:
                if cancel_event is not None and cancel_event.is_set():
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk.get("usage"), dict):
                    push({"type": "usage", "usage": chunk["usage"]})
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    push({"type": "text", "delta": str(content)})
                for tc in delta.get("tool_calls") or []:
                    tc_id = str(tc.get("id") or "").strip()
                    has_explicit_index = "index" in tc and tc.get("index") is not None
                    raw_idx = int(tc["index"]) if has_explicit_index else (last_slot if last_slot is not None else 0)
                    if tc_id and tc_id in id_to_slot:
                        slot = id_to_slot[tc_id]
                    elif tc_id and raw_idx in tool_accum and tool_accum[raw_idx].get("id") not in {"", f"call_{raw_idx}", tc_id}:
                        slot = max(tool_accum) + 1
                    else:
                        slot = raw_idx
                    last_slot = slot
                    entry = tool_accum.setdefault(slot, {
                        "id": tc_id or f"call_{slot}",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    })
                    if tc_id:
                        entry["id"] = tc_id
                        id_to_slot[tc_id] = slot
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        name_part = str(fn["name"])
                        if entry["function"]["name"] != name_part:
                            entry["function"]["name"] += name_part
                    raw_args = fn.get("arguments")
                    if raw_args is not None and raw_args != "":
                        if isinstance(raw_args, (dict, list)):
                            entry["function"]["arguments"] = json.dumps(raw_args)
                        else:
                            entry["function"]["arguments"] += str(raw_args)
            if tool_accum:
                ordered = [tool_accum[i] for i in sorted(tool_accum)]
                push({"type": "tool_calls", "tool_calls": ordered})
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:600]
        except Exception:
            detail = str(exc)
        push({"type": "http_error", "status": exc.code, "detail": detail})
    except Exception as exc:  # noqa: BLE001
        if cancel_event is None or not cancel_event.is_set():
            push({"type": "error", "detail": str(exc) or "Local model request failed"})
    finally:
        if active_response_holder is not None:
            if response_lock is not None:
                with response_lock:
                    active_response_holder.pop("response", None)
            else:
                active_response_holder.pop("response", None)
        push(None)


async def stream_turn(
    *,
    model_id: str,
    system_prompt: str,
    history_messages: list[dict[str, Any]],
    prompt: str,
    api_root: str,
    request_id: Optional[str] = None,
    ollama_url: str = "",
    custom_url: str = "",
    custom_key: str = "",
    explicit_base_url: str = "",
    explicit_api_key: str = "",
    explicit_raw_model: str = "",
    tool_definitions: Optional[list[dict[str, Any]]] = None,
    max_tool_result_chars: int = MAX_TOOL_RESULT_CHARS,
    max_transcript_chars: int = 7000,
    allowed_tool_names: Optional[list[str]] = None,
    max_tool_rounds: int = MAX_TOOL_ROUNDS,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run a streaming OpenAI-compatible tool-calling turn and yield normalized chat events."""
    if explicit_base_url:
        base_url, api_key, raw_model = explicit_base_url, explicit_api_key, explicit_raw_model
    else:
        base_url, api_key, raw_model = resolve_local_endpoint(
            model_id, ollama_url, custom_url=custom_url, custom_key=custom_key
        )
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in history_messages[-12:]:
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content[:4000]})
    messages.append({"role": "user", "content": prompt})

    catalog_defs = tool_definitions if tool_definitions is not None else LOCAL_TOOL_DEFINITIONS
    allowed_set = {t["function"]["name"] for t in catalog_defs}
    if allowed_tool_names is not None:
        allowed_set.intersection_update(allowed_tool_names)
    tools = [t for t in catalog_defs if t["function"]["name"] in allowed_set]
    use_tools = bool(tools)
    use_stream_options = True
    loop = asyncio.get_running_loop()
    total_prompt = 0
    total_cached = 0
    total_completion = 0
    total_thinking = 0
    last_context = 0

    for _round in range(max(1, int(max_tool_rounds))):
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        cancel_event = threading.Event()
        response_lock = threading.Lock()
        active_response_holder: dict[str, Any] = {}
        worker = asyncio.to_thread(
            _stream_once_to_queue,
            loop=loop,
            queue=queue,
            base_url=base_url,
            api_key=api_key,
            model=raw_model,
            messages=messages,
            tools=tools if use_tools else None,
            include_usage=use_stream_options,
            cancel_event=cancel_event,
            active_response_holder=active_response_holder,
            response_lock=response_lock,
        )
        worker_task = asyncio.ensure_future(worker)
        round_text = ""
        round_tool_calls: list[dict[str, Any]] = []
        round_usage: tuple[int, int, int, int] | None = None
        retry_round = False
        timed_out = False

        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=200.0)
                except asyncio.TimeoutError:
                    timed_out = True
                    cancel_event.set()
                    yield {"kind": "error", "message": f"Model endpoint at {base_url} timed out while streaming."}
                    return
                if item is None:
                    break
                kind = item.get("type")
                if kind == "text":
                    delta = str(item.get("delta") or "")
                    if delta:
                        round_text += delta
                        yield {"kind": "text", "delta": delta}
                elif kind == "tool_calls":
                    round_tool_calls = list(item.get("tool_calls") or [])
                elif kind == "usage":
                    u = item.get("usage") if isinstance(item.get("usage"), dict) else {}
                    p_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
                    c_tok = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
                    p_details = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
                    c_details = u.get("completion_tokens_details") if isinstance(u.get("completion_tokens_details"), dict) else {}
                    cached = int(p_details.get("cached_tokens") or u.get("cached_tokens") or u.get("cache_read_input_tokens") or 0)
                    thinking = int(c_details.get("reasoning_tokens") or u.get("reasoning_tokens") or u.get("thinking_tokens") or 0)
                    if p_tok or c_tok:
                        # Record the latest cumulative usage for this round (avoids 10-100x overcount on multi-chunk usage).
                        round_usage = (p_tok, cached, c_tok, thinking)
                elif kind == "http_error":
                    detail = str(item.get("detail") or "")
                    status = int(item.get("status") or 0)
                    if status == 400 and use_stream_options and "stream_options" in detail.lower():
                        use_stream_options = False
                        retry_round = True
                        break
                    if status == 400 and use_tools and "tool" in detail.lower():
                        use_tools = False
                        retry_round = True
                        break
                    yield {"kind": "error", "message": f"Model API error (HTTP {status}): {detail or 'request rejected'}"}
                    return
                elif kind == "error":
                    yield {"kind": "error", "message": f"Could not reach model endpoint at {base_url}: {item.get('detail')}"}
                    return
        finally:
            cancel_event.set()
            with response_lock:
                active_resp = active_response_holder.get("response")
            if active_resp is not None:
                try:
                    active_resp.close()
                except Exception:
                    pass
            if not timed_out:
                try:
                    await asyncio.wait_for(asyncio.gather(worker_task, return_exceptions=True), timeout=2.0)
                except asyncio.TimeoutError:
                    pass

        if round_usage is not None:
            p_tok, cached, c_tok, thinking = round_usage
            total_prompt += p_tok
            total_cached += cached
            total_completion += c_tok
            total_thinking += thinking
            last_context = p_tok

        if retry_round:
            continue

        if not round_tool_calls:
            if total_prompt or total_completion:
                fresh_in = max(0, total_prompt - total_cached)
                yield {
                    "kind": "usage",
                    "input_tokens": fresh_in,
                    "cache_read_tokens": total_cached,
                    "cache_write_tokens": 0,
                    "output_tokens": total_completion,
                    "thinking_tokens": total_thinking,
                    "total_tokens": total_prompt + total_completion,
                    "context_tokens": last_context,
                }
            return

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": round_text or None,
            "tool_calls": round_tool_calls,
        }
        messages.append(assistant_msg)

        for tc in round_tool_calls:
            fn = tc.get("function") or {}
            tool_name = str(fn.get("name") or "").strip()
            tool_id = str(tc.get("id") or f"call_{tool_name}")
            parsed_args, parse_err = _parse_tool_args(str(fn.get("arguments") or ""))
            yield {"kind": "tool", "id": tool_id, "name": tool_name, "input": parsed_args}
            if parse_err:
                result_json = json.dumps({"error": parse_err})
                err: Optional[str] = parse_err
            else:
                result_json, err = await asyncio.to_thread(
                    _execute_local_tool,
                    tool_name,
                    parsed_args,
                    api_root,
                    request_id=request_id,
                    max_result_chars=max_tool_result_chars,
                    max_transcript_chars=max_transcript_chars,
                    allowed_tool_names=allowed_set,
                )
            yield {"kind": "tool_done", "name": tool_name, "error": err}
            messages.append({
                "role": "tool",
                "tool_call_id": tool_id,
                "name": tool_name,
                "content": result_json,
            })

    yield {"kind": "text", "delta": "\n\n(Stopped after reaching the maximum tool steps for one turn.)"}
    if total_prompt or total_completion:
        fresh_in = max(0, total_prompt - total_cached)
        yield {
            "kind": "usage",
            "input_tokens": fresh_in,
            "cache_read_tokens": total_cached,
            "cache_write_tokens": 0,
            "output_tokens": total_completion,
            "thinking_tokens": total_thinking,
            "total_tokens": total_prompt + total_completion,
            "context_tokens": last_context,
        }
