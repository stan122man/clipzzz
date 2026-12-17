import { useCallback, useEffect, useState } from "react";
import { Check, LoaderCircle, Plug, RefreshCw, Server, Sparkles } from "lucide-react";
import { loadAgentModels } from "../lib/agentModels";

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

export interface LocalLlmProvider {
  key: string;
  label: string;
  base_url: string;
  reachable: boolean;
  model_count: number;
  error?: string;
}

export interface LocalLlmModel {
  id: string;
  runs: string;
  label: string;
  provider: string;
  local_provider: string;
  base_url: string;
}

export interface LocalLlmStatus {
  custom_url: string;
  has_api_key: boolean;
  ollama_url: string;
  lmstudio_url: string;
  providers: LocalLlmProvider[];
  models: LocalLlmModel[];
}

interface LocalAiSettingsProps {
  selectedModel: string;
  onSelectModel: (modelId: string) => void;
}

export function LocalAiSettings({ selectedModel, onSelectModel }: LocalAiSettingsProps) {
  const [status, setStatus] = useState<LocalLlmStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [customUrl, setCustomUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [hasSavedKey, setHasSavedKey] = useState(false);
  const [clearKey, setClearKey] = useState(false);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const loadStatus = useCallback(async (refresh = false) => {
    if (refresh) setRefreshing(true);
    else setLoading(true);
    try {
      const response = await fetch(`${API_ROOT}/agent/local-llm${refresh ? "?refresh=1" : ""}`);
      if (!response.ok) return;
      const payload = (await response.json()) as LocalLlmStatus;
      setStatus(payload);
      setCustomUrl(payload.custom_url || "");
      setHasSavedKey(Boolean(payload.has_api_key));
      setClearKey(false);
      if (refresh) {
        void loadAgentModels(true);
      }
    } catch {
      /* keep previous state if offline */
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus(false);
  }, [loadStatus]);

  const handleTest = async () => {
    if (testing || saving) return;
    setTesting(true);
    setFeedback(null);
    try {
      const response = await fetch(`${API_ROOT}/agent/local-llm/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: customUrl.trim(),
          api_key: apiKey.trim() || undefined,
        }),
      });
      const payload = (await response.json()) as { ok?: boolean; message?: string; detail?: string };
      if (!response.ok) {
        setFeedback({ kind: "error", text: payload.detail || "Could not test that server URL." });
      } else {
        setFeedback({
          kind: payload.ok ? "ok" : "error",
          text: payload.message || (payload.ok ? "Connected." : "Could not reach server."),
        });
      }
    } catch {
      setFeedback({ kind: "error", text: "Could not reach Clipzzz backend to run the connection test." });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    if (saving || testing) return;
    setSaving(true);
    setFeedback(null);
    try {
      const response = await fetch(`${API_ROOT}/agent/local-llm`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          custom_url: customUrl.trim(),
          api_key: apiKey.trim() ? apiKey.trim() : null,
          clear_api_key: clearKey,
        }),
      });
      const payload = (await response.json()) as LocalLlmStatus & { detail?: string };
      if (!response.ok) {
        setFeedback({ kind: "error", text: payload.detail || "Could not save endpoint settings." });
        return;
      }
      setStatus(payload);
      setCustomUrl(payload.custom_url || "");
      setApiKey("");
      setHasSavedKey(Boolean(payload.has_api_key));
      setClearKey(false);
      void loadAgentModels(true);
      const count = payload.models?.length ?? 0;
      setFeedback({
        kind: "ok",
        text: payload.custom_url
          ? count > 0
            ? `Saved endpoint — ${count} local model${count === 1 ? "" : "s"} available in Studio.`
            : "Saved endpoint. No chat models responded yet — start your server and click Refresh."
          : "Cleared custom endpoint. Ollama and LM Studio auto-detection remain active.",
      });
    } catch {
      setFeedback({ kind: "error", text: "Could not save local AI settings." });
    } finally {
      setSaving(false);
    }
  };

  const providers = status?.providers ?? [];
  const models = status?.models ?? [];

  return (
    <section className="settings-card settings-local-ai-card">
      <header className="settings-local-ai-header">
        <div className="settings-local-ai-title">
          <span><Server size={18} /></span>
          <div>
            <h2>Local &amp; Open-Source AI</h2>
            <p>Auto-detects Ollama and LM Studio, or connect any OpenAI-compatible server (vLLM, llama.cpp, OpenRouter).</p>
          </div>
        </div>
        <button
          aria-label="Refresh local models"
          className="secondary-button settings-local-refresh-btn"
          disabled={refreshing || loading}
          onClick={() => void loadStatus(true)}
          type="button"
        >
          <RefreshCw className={refreshing ? "spin" : undefined} size={13} />
          {refreshing ? "Scanning…" : "Refresh"}
        </button>
      </header>

      <div className="settings-local-providers" aria-label="Detected local AI servers">
        {loading && !providers.length ? (
          <span className="settings-status-pill">Scanning local servers…</span>
        ) : (
          providers.map((provider) => (
            <div className="settings-local-provider-pill" key={provider.key}>
              <span className={`settings-nav-dot${provider.reachable ? "" : " is-off"}`} aria-hidden="true" />
              <strong>{provider.label}</strong>
              <small>
                {provider.reachable
                  ? `${provider.model_count} model${provider.model_count === 1 ? "" : "s"}`
                  : "Not running"}
              </small>
            </div>
          ))
        )}
      </div>

      {models.length > 0 ? (
        <div className="settings-local-models-block">
          <span className="settings-local-sublabel">Detected models — click to use as default</span>
          <div className="settings-local-model-chips">
            {models.map((entry) => {
              const isSelected = selectedModel === entry.id;
              return (
                <button
                  aria-pressed={isSelected}
                  className={`settings-local-model-chip${isSelected ? " is-selected" : ""}`}
                  key={entry.id}
                  onClick={() => onSelectModel(entry.id)}
                  type="button"
                >
                  {isSelected ? <Check size={12} /> : <Sparkles size={12} />}
                  <span>{entry.runs}</span>
                  <small>{entry.local_provider}</small>
                </button>
              );
            })}
          </div>
        </div>
      ) : !loading ? (
        <p className="settings-local-empty-note">
          Start Ollama or LM Studio on this PC and click <strong>Refresh</strong>, or add a custom OpenAI-compatible server below.
        </p>
      ) : null}

      <div className="settings-divider-row settings-local-form-wrap">
        <div className="settings-local-form-grid">
          <label>
            <span>Custom server URL (optional)</span>
            <input
              aria-label="Custom OpenAI-compatible base URL"
              onChange={(event) => setCustomUrl(event.target.value)}
              placeholder="http://127.0.0.1:8080/v1 or https://openrouter.ai/api/v1"
              type="url"
              value={customUrl}
            />
          </label>
          <label>
            <span className="settings-local-key-label">
              API key (optional)
              {hasSavedKey && !clearKey && (
                <button
                  className="settings-local-clear-key"
                  onClick={() => { setClearKey(true); setApiKey(""); }}
                  type="button"
                >
                  Remove saved key
                </button>
              )}
            </span>
            <input
              aria-label="Custom server API key"
              autoComplete="off"
              onChange={(event) => { setApiKey(event.target.value); if (event.target.value) setClearKey(false); }}
              placeholder={hasSavedKey && !clearKey ? "Saved key stored locally (leave blank to keep)" : "Leave blank for local servers"}
              type="password"
              value={apiKey}
            />
          </label>
        </div>
        <div className="settings-card-actions settings-local-actions">
          <button
            className="secondary-button"
            disabled={testing || saving}
            onClick={() => void handleTest()}
            type="button"
          >
            {testing ? <LoaderCircle className="spin" size={14} /> : <Plug size={14} />}
            {testing ? "Testing…" : "Test connection"}
          </button>
          <button
            className="primary-button"
            disabled={saving || testing}
            onClick={() => void handleSave()}
            type="button"
          >
            {saving ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}
            {saving ? "Saving…" : "Save endpoint"}
          </button>
        </div>
        {feedback && (
          <p className={`settings-local-feedback${feedback.kind === "error" ? " is-error" : " is-ok"}`} role="status">
            {feedback.text}
          </p>
        )}
      </div>
    </section>
  );
}
