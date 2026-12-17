import { useCallback, useEffect, useRef, useState } from "react";
import { BarChart3, Download, LoaderCircle, RefreshCcw, Trash2 } from "lucide-react";

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

export type UsageRange = "today" | "7d" | "30d" | "all";

export interface UsageSummaryData {
  range: UsageRange;
  summary: {
    runs: number;
    input_tokens: number;
    fresh_tokens: number;
    cache_read_tokens: number;
    cache_write_tokens: number;
    output_tokens: number;
    thinking_tokens: number;
    total_tokens: number;
    cache_hit_pct: number;
    avg_tokens_per_run: number;
    avg_fresh_per_run: number;
    duration_ms: number;
    estimated_api_usd: number;
    covered_api_usd: number;
  };
  by_provider: Array<{
    provider: string;
    billing_mode: string;
    account_label: string;
    runs: number;
    fresh_tokens: number;
    cache_read_tokens: number;
    output_tokens: number;
    total_tokens: number;
    estimated_api_usd: number;
  }>;
  by_task: Array<{
    task_kind: string;
    label: string;
    runs: number;
    fresh_tokens: number;
    cache_read_tokens: number;
    output_tokens: number;
    total_tokens: number;
    avg_tokens_per_run: number;
    estimated_api_usd: number;
  }>;
  by_model: Array<{
    provider: string;
    model: string;
    runs: number;
    fresh_tokens: number;
    cache_read_tokens: number;
    total_tokens: number;
    estimated_api_usd: number;
  }>;
  recent: Array<{
    id: string;
    created_at: string;
    provider: string;
    billing_mode: string;
    account_label: string;
    model: string;
    task_kind: string;
    task_label: string;
    subject: string;
    fresh_tokens: number;
    cache_read_tokens: number;
    output_tokens: number;
    total_tokens: number;
    cache_hit_pct: number;
    duration_ms: number;
    estimated_api_usd: number;
    status: string;
  }>;
}

const RANGE_OPTIONS: Array<{ id: UsageRange; label: string }> = [
  { id: "today", label: "Today" },
  { id: "7d", label: "7 days" },
  { id: "30d", label: "30 days" },
  { id: "all", label: "All time" },
];

const PROVIDER_NAMES: Record<string, string> = {
  claude: "Claude",
  codex: "ChatGPT / Codex",
  gemini: "Google Gemini",
  grok: "xAI Grok",
  local: "Local AI",
};

const BILLING_LABELS: Record<string, string> = {
  subscription: "Plan",
  api: "API key",
  local: "Local",
};

export function formatTokenCount(count: number): string {
  const n = Math.max(0, Math.round(count || 0));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n >= 10_000_000 ? 1 : 2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(n >= 100_000 ? 0 : 1)}k`;
  return String(n);
}

function formatUsd(amount: number, billingMode?: string): string {
  if (billingMode === "local") return "$0.00";
  if (!Number.isFinite(amount) || amount <= 0) return "$0.00";
  if (amount < 0.01) return "<$0.01";
  return `$${amount.toFixed(2)}`;
}

function formatDuration(ms: number): string {
  if (!ms || ms < 1000) return `${Math.max(0, Math.round(ms))}ms`;
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const totalSecs = Math.round(secs);
  const mins = Math.floor(totalSecs / 60);
  const rem = totalSecs % 60;
  return `${mins}m ${rem}s`;
}

function formatShortTime(iso: string): string {
  if (!iso) return "";
  const parsed = Date.parse(iso.includes("T") ? iso : `${iso.replace(" ", "T")}Z`);
  if (!Number.isFinite(parsed)) return iso;
  return new Date(parsed).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function UsageAnalyticsSettings() {
  const [range, setRange] = useState<UsageRange>("7d");
  const [data, setData] = useState<UsageSummaryData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);

  const load = useCallback(async (targetRange: UsageRange) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++requestSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API_ROOT}/analytics/usage?range=${encodeURIComponent(targetRange)}`, { signal: controller.signal });
      if (!res.ok) throw new Error(`Could not load usage analytics (${res.status}).`);
      const payload = (await res.json()) as UsageSummaryData;
      if (seq === requestSeqRef.current) setData(payload);
    } catch (caught) {
      if (controller.signal.aborted || seq !== requestSeqRef.current) return;
      setError(caught instanceof Error ? caught.message : "Could not load usage analytics.");
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setConfirmClear(false);
    void load(range);
    return () => { abortRef.current?.abort(); };
  }, [load, range]);

  const handleClear = async () => {
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    setClearing(true);
    setError(null);
    try {
      const res = await fetch(`${API_ROOT}/analytics/usage`, { method: "DELETE" });
      if (!res.ok) throw new Error(`Could not clear history (${res.status}).`);
      setConfirmClear(false);
      await load(range);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not clear usage history.");
    } finally {
      setClearing(false);
    }
  };

  const summary = data?.summary;
  const maxProviderTokens = Math.max(1, ...(data?.by_provider.map((r) => r.total_tokens) ?? [1]));
  const maxTaskTokens = Math.max(1, ...(data?.by_task.map((r) => r.total_tokens) ?? [1]));

  return (
    <>
      <section className="settings-card usage-analytics-card">
        <header className="usage-analytics-header">
          <span><BarChart3 size={18} /></span>
          <div className="usage-analytics-heading-text">
            <h2>AI Usage &amp; Token Analytics</h2>
            <p>Track tokens, prompt cache hits, and subscription coverage locally across every provider and task.</p>
          </div>
          <div className="usage-analytics-toolbar">
            <div aria-label="Usage timeframe" className="usage-range-pills" role="group">
              {RANGE_OPTIONS.map((option) => (
                <button
                  aria-pressed={range === option.id}
                  key={option.id}
                  onClick={() => setRange(option.id)}
                  type="button"
                >
                  {option.label}
                </button>
              ))}
            </div>
            <button
              aria-label="Refresh usage analytics"
              className="secondary-button"
              disabled={loading}
              onClick={() => void load(range)}
              type="button"
            >
              <RefreshCcw className={loading ? "spin" : undefined} size={13} />
              Refresh
            </button>
          </div>
        </header>

        {error && (
          <div className="usage-analytics-error" role="alert">
            {error}
          </div>
        )}

        {loading && !data ? (
          <div className="usage-analytics-empty">
            <LoaderCircle className="spin" size={18} />
            <span>Loading AI usage telemetry…</span>
          </div>
        ) : !summary || summary.runs === 0 ? (
          <div className="usage-analytics-empty">
            <BarChart3 size={22} />
            <strong>No AI usage recorded in this timeframe yet</strong>
            <p>
              As you chat in Studio, run Auto-Clip, or fix Visual Framing, Clipzzz automatically logs native token
              counts and cache hits here — stored 100% locally on your machine.
            </p>
          </div>
        ) : (
          <>
            <div className="usage-kpi-grid">
              <div className="usage-kpi-card">
                <span className="usage-kpi-label">Fresh tokens</span>
                <strong className="usage-kpi-value">{formatTokenCount(summary.fresh_tokens)}</strong>
                <small className="usage-kpi-sub">
                  {summary.runs.toLocaleString()} run{summary.runs === 1 ? "" : "s"} · {formatTokenCount(summary.output_tokens)} output
                </small>
              </div>
              <div className="usage-kpi-card">
                <span className="usage-kpi-label">Prompt cache hit rate</span>
                <strong className="usage-kpi-value">{summary.cache_hit_pct.toFixed(1)}%</strong>
                <small className="usage-kpi-sub">
                  {formatTokenCount(summary.cache_read_tokens)} cached reads
                </small>
              </div>
              <div className="usage-kpi-card">
                <span className="usage-kpi-label">Avg per run</span>
                <strong className="usage-kpi-value">{formatTokenCount(summary.avg_fresh_per_run)}</strong>
                <small className="usage-kpi-sub">
                  {formatTokenCount(summary.avg_tokens_per_run)} total incl. cache
                </small>
              </div>
              <div className="usage-kpi-card">
                <span className="usage-kpi-label">Est. API equivalent</span>
                <strong className="usage-kpi-value">{formatUsd(summary.estimated_api_usd)}</strong>
                <small className="usage-kpi-sub">
                  {summary.covered_api_usd > 0
                    ? `${formatUsd(summary.covered_api_usd)} covered by plan / local`
                    : "Reference API rates"}
                </small>
              </div>
            </div>

            <div className="usage-breakdown-grid">
              <div className="usage-panel">
                <h3>By provider &amp; account</h3>
                <div className="usage-bar-list">
                  {data.by_provider.map((row) => {
                    const pct = Math.max(4, Math.round((row.total_tokens / maxProviderTokens) * 100));
                    const freshPct = row.total_tokens > 0
                      ? Math.round((row.fresh_tokens / row.total_tokens) * 100)
                      : 100;
                    const providerLabel = PROVIDER_NAMES[row.provider] ?? row.provider;
                    const modeLabel = BILLING_LABELS[row.billing_mode] ?? row.billing_mode;
                    return (
                      <div className="usage-bar-row" key={`${row.provider}-${row.billing_mode}-${row.account_label}`}>
                        <div className="usage-bar-head">
                          <span className="usage-bar-title">
                            <strong>{providerLabel}</strong>
                            <span className={`usage-mode-pill is-${row.billing_mode}`}>{modeLabel}</span>
                            {row.account_label && <small className="usage-account-label">{row.account_label}</small>}
                          </span>
                          <span className="usage-bar-nums">
                            <b>{formatTokenCount(row.fresh_tokens)}</b> fresh · {row.runs} run{row.runs === 1 ? "" : "s"} · {formatUsd(row.estimated_api_usd, row.billing_mode)}
                          </span>
                        </div>
                        <div className="usage-bar-track" title={`${formatTokenCount(row.total_tokens)} total tokens (${freshPct}% fresh)`}>
                          <div className="usage-bar-fill" style={{ width: `${pct}%` }}>
                            <span className="usage-bar-fresh" style={{ width: `${freshPct}%` }} />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="usage-panel">
                <h3>By task type</h3>
                <div className="usage-bar-list">
                  {data.by_task.map((row) => {
                    const pct = Math.max(4, Math.round((row.total_tokens / maxTaskTokens) * 100));
                    const freshPct = row.total_tokens > 0
                      ? Math.round((row.fresh_tokens / row.total_tokens) * 100)
                      : 100;
                    return (
                      <div className="usage-bar-row" key={row.task_kind}>
                        <div className="usage-bar-head">
                          <span className="usage-bar-title">
                            <strong>{row.label}</strong>
                          </span>
                          <span className="usage-bar-nums">
                            <b>{formatTokenCount(row.fresh_tokens)}</b> fresh · {row.runs} run{row.runs === 1 ? "" : "s"} · avg {formatTokenCount(row.avg_tokens_per_run)}
                          </span>
                        </div>
                        <div className="usage-bar-track" title={`${formatTokenCount(row.total_tokens)} total tokens`}>
                          <div className="usage-bar-fill" style={{ width: `${pct}%` }}>
                            <span className="usage-bar-fresh" style={{ width: `${freshPct}%` }} />
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>

            {data.recent.length > 0 && (
              <div className="usage-recent-wrap">
                <h3>Recent AI runs</h3>
                <div className="usage-table-scroll">
                  <table className="usage-table">
                    <thead>
                      <tr>
                        <th>When</th>
                        <th>Task</th>
                        <th>Provider</th>
                        <th>Model</th>
                        <th>Fresh</th>
                        <th>Cache</th>
                        <th>Total</th>
                        <th>Time</th>
                        <th>Est.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.recent.map((row) => (
                        <tr key={row.id}>
                          <td className="usage-cell-muted">{formatShortTime(row.created_at)}</td>
                          <td>
                            <span className="usage-task-name">{row.task_label}</span>
                            {row.subject && <small className="usage-task-subject">{row.subject}</small>}
                          </td>
                          <td>
                            <span>{PROVIDER_NAMES[row.provider] ?? row.provider}</span>
                            {row.account_label && <small className="usage-task-subject">{row.account_label}</small>}
                          </td>
                          <td className="usage-cell-mono">{row.model}</td>
                          <td className="usage-cell-num">{formatTokenCount(row.fresh_tokens)}</td>
                          <td className="usage-cell-num">{row.cache_hit_pct.toFixed(0)}%</td>
                          <td className="usage-cell-num">{formatTokenCount(row.total_tokens)}</td>
                          <td className="usage-cell-muted">{formatDuration(row.duration_ms)}</td>
                          <td className="usage-cell-num">{formatUsd(row.estimated_api_usd, row.billing_mode)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </>
        )}

        <div className="settings-divider-row">
          <div>
            <strong>Local usage history</strong>
            <span>Stored privately in your Clipzzz library database. Reference dollar estimates show approximate pay-as-you-go API value.</span>
          </div>
          <div className="settings-card-actions">
            <a
              className="secondary-button"
              download="clipzzz-ai-usage.csv"
              href={`${API_ROOT}/analytics/usage/export?range=${encodeURIComponent(range)}`}
            >
              <Download size={13} />
              Export CSV
            </a>
            <button
              className={confirmClear ? "danger-button" : "secondary-button"}
              disabled={clearing || !summary || summary.runs === 0}
              onClick={() => void handleClear()}
              type="button"
            >
              <Trash2 size={13} />
              {clearing ? "Clearing…" : confirmClear ? "Confirm clear history" : "Clear history"}
            </button>
          </div>
        </div>
      </section>
    </>
  );
}
