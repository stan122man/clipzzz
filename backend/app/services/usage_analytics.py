"""Local AI token & subscription usage analytics service.

Records token counts emitted natively by Claude Code, ChatGPT/Codex, Google
Antigravity (Gemini), xAI Grok, and local/API OpenAI-compatible runners into
`ai_usage_events` so users can inspect usage by provider, linked account,
model, and task type in Settings -> Usage & Analytics.
"""
from __future__ import annotations

import csv
import io
import logging
from typing import Any, Optional
from uuid import uuid4

_LOG = logging.getLogger(__name__)

# Reference API rates ($ per 1M tokens: input, cache_read, cache_write, output)
# used purely to show users the approximate API value covered by subscriptions
# or local GPUs. Local models always compute as $0.00.
_REFERENCE_RATES_PER_M: list[tuple[str, tuple[float, float, float, float]]] = [
    ("claude-opus", (5.0, 0.50, 6.25, 25.0)),
    ("claude-sonnet", (3.0, 0.30, 3.75, 15.0)),
    ("claude-haiku", (0.80, 0.08, 1.00, 4.0)),
    ("opus", (5.0, 0.50, 6.25, 25.0)),
    ("sonnet", (3.0, 0.30, 3.75, 15.0)),
    ("haiku", (0.80, 0.08, 1.00, 4.0)),
    ("astra", (5.0, 0.50, 5.0, 20.0)),
    ("sol", (2.0, 0.20, 2.0, 8.0)),
    ("gpt-5", (2.5, 0.25, 2.5, 10.0)),
    ("gpt-6", (2.5, 0.25, 2.5, 10.0)),
    ("gemini-4-neon", (2.5, 0.25, 2.5, 12.0)),
    ("gemini-4-carbon", (2.0, 0.20, 2.0, 10.0)),
    ("gemini-4-argon", (1.25, 0.125, 1.25, 6.0)),
    ("gemini-4-hydrogen", (0.35, 0.04, 0.35, 1.5)),
    ("gemini-3.8-flash", (0.20, 0.02, 0.20, 0.8)),
    ("gemini-2.5-pro", (1.25, 0.31, 1.25, 10.0)),
    ("gemini-2.5-flash", (0.15, 0.04, 0.15, 0.60)),
    ("gemini", (1.25, 0.15, 1.25, 6.0)),
    ("grok-4", (3.0, 0.75, 3.0, 15.0)),
    ("grok-3-mini", (0.30, 0.075, 0.30, 0.50)),
    ("grok", (2.0, 0.50, 2.0, 10.0)),
]

_RANGE_SQL = {
    "today": "created_at >= datetime('now', 'start of day')",
    "7d": "created_at >= datetime('now', '-7 days')",
    "30d": "created_at >= datetime('now', '-30 days')",
    "all": "1 = 1",
}

TASK_LABELS = {
    "chat": "Studio Chat",
    "editor_chat": "Clip Editor Chat",
    "auto_clip": "Auto-Clip",
    "moment_index": "Moment Indexing",
    "visual_framing": "Visual Framing",
    "template_builder": "Template Builder",
}


def estimate_api_usd(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    billing_mode: str = "subscription",
) -> float:
    if billing_mode == "local" or provider == "local":
        return 0.0
    lower = f"{provider}:{model}".lower()
    rates = (2.0, 0.25, 2.0, 8.0)
    for needle, candidate in _REFERENCE_RATES_PER_M:
        if needle in lower:
            rates = candidate
            break
    in_rate, cr_rate, cw_rate, out_rate = rates
    usd = (
        max(0, input_tokens) * in_rate
        + max(0, cache_read_tokens) * cr_rate
        + max(0, cache_write_tokens) * cw_rate
        + max(0, output_tokens) * out_rate
    ) / 1_000_000.0
    return round(usd, 6)


def record_usage(
    db: Any,
    *,
    provider: str,
    model: str,
    task_kind: str = "chat",
    billing_mode: str = "subscription",
    account_label: str = "",
    profile_id: Optional[str] = None,
    candidate_id: Optional[str] = None,
    session_id: Optional[str] = None,
    input_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    output_tokens: int = 0,
    thinking_tokens: int = 0,
    total_tokens: Optional[int] = None,
    context_tokens: int = 0,
    duration_ms: int = 0,
    reported_cost_usd: Optional[float] = None,
    status: str = "completed",
) -> Optional[str]:
    """Persist one AI usage telemetry record. Never raises into caller workflows."""
    try:
        inp = max(0, int(input_tokens or 0))
        cr = max(0, int(cache_read_tokens or 0))
        cw = max(0, int(cache_write_tokens or 0))
        out = max(0, int(output_tokens or 0))
        think = max(0, int(thinking_tokens or 0))
        computed_total = inp + cr + cw + out
        tot = max(computed_total, int(total_tokens or 0)) if total_tokens is not None else computed_total
        if tot <= 0:
            return None
        ctx = max(0, int(context_tokens or 0)) or (inp + cr + cw)
        if reported_cost_usd is not None and float(reported_cost_usd) > 0 and billing_mode != "local":
            est_usd = round(float(reported_cost_usd), 6)
        else:
            est_usd = estimate_api_usd(
                provider=provider,
                model=model,
                input_tokens=inp,
                cache_read_tokens=cr,
                cache_write_tokens=cw,
                output_tokens=out,
                billing_mode=billing_mode,
            )
        row_id = f"usage-{uuid4().hex[:16]}"
        db.execute(
            """INSERT INTO ai_usage_events(
                id, provider, billing_mode, account_label, model, task_kind,
                profile_id, candidate_id, session_id,
                input_tokens, cache_read_tokens, cache_write_tokens, output_tokens,
                thinking_tokens, total_tokens, context_tokens, duration_ms,
                estimated_api_usd, status
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row_id,
                str(provider or "unknown").lower(),
                str(billing_mode or "subscription").lower(),
                str(account_label or "").strip()[:120],
                str(model or "unknown").strip()[:120],
                str(task_kind or "chat").strip()[:40],
                profile_id,
                candidate_id,
                session_id,
                inp,
                cr,
                cw,
                out,
                think,
                tot,
                ctx,
                max(0, int(duration_ms or 0)),
                est_usd,
                str(status or "completed")[:32],
            ),
        )
        return row_id
    except Exception:
        _LOG.debug("Skipping ai_usage_events insert", exc_info=True)
        return None


def session_context_tokens(db: Any, session_id: str) -> int:
    try:
        row = db.query_one(
            "SELECT context_tokens FROM ai_usage_events WHERE session_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (session_id,),
        )
        return int((row or {}).get("context_tokens") or 0)
    except Exception:
        return 0


def summarize_usage(db: Any, range_key: str = "7d") -> dict[str, Any]:
    clean_range = range_key if range_key in _RANGE_SQL else "7d"
    where = _RANGE_SQL[clean_range]

    agg = db.query_one(
        f"""SELECT
            COUNT(*) AS runs,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
            COALESCE(SUM(total_tokens), 0) AS total_tokens,
            COALESCE(SUM(duration_ms), 0) AS duration_ms,
            COALESCE(SUM(estimated_api_usd), 0.0) AS estimated_api_usd,
            COALESCE(SUM(CASE WHEN billing_mode IN ('subscription', 'local') THEN estimated_api_usd ELSE 0.0 END), 0.0) AS covered_api_usd
        FROM ai_usage_events WHERE {where}"""
    ) or {}

    runs = int(agg.get("runs") or 0)
    inp = int(agg.get("input_tokens") or 0)
    cr = int(agg.get("cache_read_tokens") or 0)
    cw = int(agg.get("cache_write_tokens") or 0)
    out = int(agg.get("output_tokens") or 0)
    think = int(agg.get("thinking_tokens") or 0)
    total = int(agg.get("total_tokens") or 0)
    fresh = inp + cw + out
    all_prompt_in = inp + cr + cw
    cache_hit_pct = round((cr / all_prompt_in) * 100.0, 1) if all_prompt_in > 0 else 0.0

    provider_rows = db.query_all(
        f"""SELECT
            provider,
            billing_mode,
            account_label,
            COUNT(*) AS runs,
            COALESCE(SUM(input_tokens + cache_write_tokens + output_tokens), 0) AS fresh_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(total_tokens), 0) AS total_tokens,
            COALESCE(SUM(estimated_api_usd), 0.0) AS estimated_api_usd
        FROM ai_usage_events
        WHERE {where}
        GROUP BY provider, billing_mode, account_label
        ORDER BY total_tokens DESC"""
    )

    task_rows = db.query_all(
        f"""SELECT
            task_kind,
            COUNT(*) AS runs,
            COALESCE(SUM(input_tokens + cache_write_tokens + output_tokens), 0) AS fresh_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(total_tokens), 0) AS total_tokens,
            COALESCE(SUM(estimated_api_usd), 0.0) AS estimated_api_usd
        FROM ai_usage_events
        WHERE {where}
        GROUP BY task_kind
        ORDER BY total_tokens DESC"""
    )

    model_rows = db.query_all(
        f"""SELECT
            provider,
            model,
            COUNT(*) AS runs,
            COALESCE(SUM(input_tokens + cache_write_tokens + output_tokens), 0) AS fresh_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(total_tokens), 0) AS total_tokens,
            COALESCE(SUM(estimated_api_usd), 0.0) AS estimated_api_usd
        FROM ai_usage_events
        WHERE {where}
        GROUP BY provider, model
        ORDER BY total_tokens DESC
        LIMIT 12"""
    )

    where_e = where.replace("created_at", "e.created_at")
    recent_rows = db.query_all(
        f"""SELECT
            e.id, e.created_at, e.provider, e.billing_mode, e.account_label, e.model,
            e.task_kind, e.profile_id, e.candidate_id, e.session_id,
            e.input_tokens, e.cache_read_tokens, e.cache_write_tokens,
            e.output_tokens, e.thinking_tokens, e.total_tokens, e.context_tokens,
            e.duration_ms, e.estimated_api_usd, e.status,
            p.name AS profile_name,
            c.title AS candidate_title
        FROM ai_usage_events e
        LEFT JOIN page_profiles p ON p.id = e.profile_id
        LEFT JOIN clip_candidates c ON c.id = e.candidate_id
        WHERE {where_e}
        ORDER BY e.created_at DESC, e.rowid DESC
        LIMIT 40"""
    )

    recent = []
    for row in recent_rows:
        r_inp = int(row.get("input_tokens") or 0)
        r_cr = int(row.get("cache_read_tokens") or 0)
        r_cw = int(row.get("cache_write_tokens") or 0)
        r_out = int(row.get("output_tokens") or 0)
        r_prompt = r_inp + r_cr + r_cw
        recent.append({
            "id": row["id"],
            "created_at": row["created_at"],
            "provider": row["provider"],
            "billing_mode": row["billing_mode"],
            "account_label": row["account_label"],
            "model": row["model"],
            "task_kind": row["task_kind"],
            "task_label": TASK_LABELS.get(str(row["task_kind"]), str(row["task_kind"]).replace("_", " ").title()),
            "subject": row.get("candidate_title") or row.get("profile_name") or "",
            "fresh_tokens": r_inp + r_cw + r_out,
            "cache_read_tokens": r_cr,
            "output_tokens": r_out,
            "total_tokens": int(row.get("total_tokens") or 0),
            "cache_hit_pct": round((r_cr / r_prompt) * 100.0, 1) if r_prompt > 0 else 0.0,
            "duration_ms": int(row.get("duration_ms") or 0),
            "estimated_api_usd": round(float(row.get("estimated_api_usd") or 0.0), 4),
            "status": row["status"],
        })

    return {
        "range": clean_range,
        "summary": {
            "runs": runs,
            "input_tokens": inp,
            "fresh_tokens": fresh,
            "cache_read_tokens": cr,
            "cache_write_tokens": cw,
            "output_tokens": out,
            "thinking_tokens": think,
            "total_tokens": total,
            "cache_hit_pct": cache_hit_pct,
            "avg_tokens_per_run": round(total / runs) if runs else 0,
            "avg_fresh_per_run": round(fresh / runs) if runs else 0,
            "duration_ms": int(agg.get("duration_ms") or 0),
            "estimated_api_usd": round(float(agg.get("estimated_api_usd") or 0.0), 2),
            "covered_api_usd": round(float(agg.get("covered_api_usd") or 0.0), 2),
        },
        "by_provider": [
            {
                "provider": r["provider"],
                "billing_mode": r["billing_mode"],
                "account_label": r["account_label"],
                "runs": int(r["runs"] or 0),
                "fresh_tokens": int(r["fresh_tokens"] or 0),
                "cache_read_tokens": int(r["cache_read_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "estimated_api_usd": round(float(r["estimated_api_usd"] or 0.0), 2),
            }
            for r in provider_rows
        ],
        "by_task": [
            {
                "task_kind": r["task_kind"],
                "label": TASK_LABELS.get(str(r["task_kind"]), str(r["task_kind"]).replace("_", " ").title()),
                "runs": int(r["runs"] or 0),
                "fresh_tokens": int(r["fresh_tokens"] or 0),
                "cache_read_tokens": int(r["cache_read_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "avg_tokens_per_run": round(int(r["total_tokens"] or 0) / max(1, int(r["runs"] or 1))),
                "estimated_api_usd": round(float(r["estimated_api_usd"] or 0.0), 2),
            }
            for r in task_rows
        ],
        "by_model": [
            {
                "provider": r["provider"],
                "model": r["model"],
                "runs": int(r["runs"] or 0),
                "fresh_tokens": int(r["fresh_tokens"] or 0),
                "cache_read_tokens": int(r["cache_read_tokens"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "estimated_api_usd": round(float(r["estimated_api_usd"] or 0.0), 2),
            }
            for r in model_rows
        ],
        "recent": recent,
    }


def export_usage_csv(db: Any, range_key: str = "all") -> str:
    clean_range = range_key if range_key in _RANGE_SQL else "all"
    where = _RANGE_SQL[clean_range]
    rows = db.query_all(
        f"""SELECT
            created_at, provider, billing_mode, account_label, model, task_kind,
            input_tokens, cache_read_tokens, cache_write_tokens, output_tokens,
            thinking_tokens, total_tokens, duration_ms, estimated_api_usd, status
        FROM ai_usage_events
        WHERE {where}
        ORDER BY created_at DESC, rowid DESC"""
    )
    buf = io.StringIO()
    fields = [
        "created_at", "provider", "billing_mode", "account_label", "model", "task_kind",
        "input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens",
        "thinking_tokens", "total_tokens", "duration_ms", "estimated_api_usd", "status",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fields})
    return buf.getvalue()


def clear_usage(db: Any) -> int:
    return int(db.execute("DELETE FROM ai_usage_events") or 0)
