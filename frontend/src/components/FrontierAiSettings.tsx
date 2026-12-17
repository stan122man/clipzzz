import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Download, KeyRound, LoaderCircle, LogIn, Plus, RefreshCw, Sparkles, UserCheck } from "lucide-react";
import { loadAgentModels } from "../lib/agentModels";

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

export interface FrontierCliAccount {
  id: string;
  label: string;
  email?: string | null;
  name?: string | null;
  plan?: string | null;
  config_dir: string;
  connected: boolean;
  source: string;
  active: boolean;
}

export interface FrontierApiModel {
  id: string;
  provider: string;
  runs: string;
  label: string;
  via?: string;
}

export interface FrontierStatus {
  codex: {
    accounts: FrontierCliAccount[];
    active_account_id: string;
    connected: boolean;
  };
  claude: {
    installed: boolean;
    accounts: FrontierCliAccount[];
    active_account_id: string;
    connected: boolean;
  };
  gemini: {
    configured: boolean;
    mode?: "cli" | "api" | "none";
    has_api_key: boolean;
    base_url: string;
    models: FrontierApiModel[];
    cli?: { installed: boolean; app_installed?: boolean; connected?: boolean; via?: string; email?: string | null };
  };
  grok: {
    configured: boolean;
    mode?: "cli" | "api" | "none";
    has_api_key: boolean;
    base_url: string;
    models: FrontierApiModel[];
    cli?: { installed: boolean; connected?: boolean; default_model?: string | null };
  };
}

interface FrontierAiSettingsProps {
  selectedModel: string;
  onSelectModel: (modelId: string) => void;
}

type SignInProvider = "codex" | "claude" | "grok" | "gemini";

export function FrontierAiSettings({ selectedModel, onSelectModel }: FrontierAiSettingsProps) {
  const [status, setStatus] = useState<FrontierStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const [addingProvider, setAddingProvider] = useState<"codex" | "claude" | null>(null);
  const [newAccountLabel, setNewAccountLabel] = useState("");
  const [accountNotice, setAccountNotice] = useState<Record<string, { kind: "ok" | "error"; text: string }>>({});
  const [pendingSignIn, setPendingSignIn] = useState<{ provider: SignInProvider; accountId: string; startedAt: number } | null>(null);
  const pollingRef = useRef(false);
  const statusSeqRef = useRef(0);
  const statusAbortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      statusAbortRef.current?.abort();
    };
  }, []);

  const [geminiKey, setGeminiKey] = useState("");
  const [grokKey, setGrokKey] = useState("");
  const [apiFeedback, setApiFeedback] = useState<Record<string, { kind: "ok" | "error"; text: string }>>({});

  const loadStatus = useCallback(async (refresh = false, silent = false) => {
    statusAbortRef.current?.abort();
    const controller = new AbortController();
    statusAbortRef.current = controller;
    const seq = ++statusSeqRef.current;
    if (!silent) {
      if (refresh) setRefreshing(true);
      else setLoading(true);
    }
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier${refresh ? "?refresh=1" : ""}`, { signal: controller.signal });
      if (!response.ok || seq !== statusSeqRef.current || !mountedRef.current) return null;
      const payload = (await response.json()) as FrontierStatus;
      if (seq !== statusSeqRef.current || !mountedRef.current) return null;
      setStatus(payload);
      if (refresh) {
        void loadAgentModels(true);
      }
      return payload;
    } catch {
      return null;
    } finally {
      if (!silent && seq === statusSeqRef.current && mountedRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadStatus(false);
  }, [loadStatus]);

  // Auto-check connection status while a browser sign-in is in progress, and when returning to the window.
  useEffect(() => {
    if (!pendingSignIn) return;
    const checkNow = async () => {
      if (pollingRef.current || document.hidden) return;
      pollingRef.current = true;
      try {
        const latest = await loadStatus(true, true);
        if (!latest || !mountedRef.current) return;
        let isNowConnected = false;
        let who: string = pendingSignIn.provider;
        if (pendingSignIn.provider === "codex" || pendingSignIn.provider === "claude") {
          const list = pendingSignIn.provider === "codex" ? latest.codex.accounts : latest.claude.accounts;
          const matched = list.find((acc) => acc.id === pendingSignIn.accountId);
          if (matched?.connected) {
            isNowConnected = true;
            who = matched.email || matched.label;
          }
        } else if (pendingSignIn.provider === "grok") {
          if (latest.grok.cli?.connected) {
            isNowConnected = true;
            who = "Grok subscription";
          }
        } else if (pendingSignIn.provider === "gemini") {
          if (latest.gemini.cli?.connected) {
            isNowConnected = true;
            who = latest.gemini.cli.email || "Google Antigravity";
          }
        }
        if (isNowConnected) {
          setPendingSignIn(null);
          setAccountNotice((prev) => ({
            ...prev,
            [pendingSignIn.provider]: { kind: "ok", text: `Signed in and connected (${who}).` },
          }));
        } else if (Date.now() - pendingSignIn.startedAt > 120_000) {
          setPendingSignIn(null);
        }
      } finally {
        pollingRef.current = false;
      }
    };

    const onFocusOrVisible = () => {
      if (document.visibilityState === "hidden") return;
      void checkNow();
    };
    window.addEventListener("focus", onFocusOrVisible);
    document.addEventListener("visibilitychange", onFocusOrVisible);

    const timer = window.setInterval(() => void checkNow(), 2500);
    return () => {
      window.removeEventListener("focus", onFocusOrVisible);
      document.removeEventListener("visibilitychange", onFocusOrVisible);
      window.clearInterval(timer);
    };
  }, [loadStatus, pendingSignIn]);

  const handleSelectAccount = async (provider: "codex" | "claude", accountId: string) => {
    setBusyKey(`select:${provider}:${accountId}`);
    setAccountNotice((prev) => { const next = { ...prev }; delete next[provider]; return next; });
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/account`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, account_id: accountId }),
      });
      const payload = (await response.json()) as FrontierStatus & { detail?: string };
      if (!response.ok) {
        setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: payload.detail || "Could not switch account." } }));
        return;
      }
      setStatus(payload);
      void loadAgentModels(true);
      setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "ok", text: "Switched active account. New chats will use this login." } }));
    } catch {
      setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not switch account." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const handleSignInAccount = async (provider: SignInProvider, accountId = "") => {
    setBusyKey(`signin:${provider}:${accountId}`);
    setAccountNotice((prev) => { const next = { ...prev }; delete next[provider]; return next; });
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/sign-in`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, account_id: accountId }),
      });
      const payload = (await response.json()) as { launched?: boolean; next?: string; detail?: string };
      if (!response.ok) {
        setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: payload.detail || "Could not start sign-in." } }));
        return;
      }
      setPendingSignIn({ provider, accountId, startedAt: Date.now() });
      setAccountNotice((prev) => ({
        ...prev,
        [provider]: { kind: "ok", text: "Sign-in opened — watching for your login automatically…" },
      }));
    } catch {
      setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not launch sign-in." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const handleInstallCli = async (provider: "gemini") => {
    setBusyKey(`install:${provider}`);
    setAccountNotice((prev) => { const next = { ...prev }; delete next[provider]; return next; });
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/install`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider }),
      });
      const payload = (await response.json()) as {
        installed?: boolean;
        connected?: boolean;
        message?: string;
        status?: FrontierStatus;
        detail?: string;
      };
      if (!response.ok) {
        setAccountNotice((prev) => ({
          ...prev,
          [provider]: { kind: "error", text: payload.detail || "Could not install Antigravity CLI." },
        }));
        return;
      }
      if (payload.status) setStatus(payload.status);
      void loadAgentModels(true);
      setAccountNotice((prev) => ({
        ...prev,
        [provider]: {
          kind: "ok",
          text: payload.message || "Google Antigravity CLI installed.",
        },
      }));
    } catch {
      setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not install Antigravity CLI." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const handleAddAccount = async (provider: "codex" | "claude") => {
    const label = newAccountLabel.trim();
    if (!label) return;
    setBusyKey(`add:${provider}`);
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/account`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, label, sign_in: true }),
      });
      const payload = (await response.json()) as {
        account?: FrontierCliAccount;
        status?: FrontierStatus;
        sign_in?: { launched?: boolean; next?: string; error?: string };
        detail?: string;
      };
      if (!response.ok) {
        setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: payload.detail || "Could not add account." } }));
        return;
      }
      if (payload.status) setStatus(payload.status);
      if (payload.sign_in?.launched && payload.account?.id) {
        setPendingSignIn({ provider, accountId: payload.account.id, startedAt: Date.now() });
      }
      setAddingProvider(null);
      setNewAccountLabel("");
      setAccountNotice((prev) => ({
        ...prev,
        [provider]: {
          kind: "ok",
          text: payload.sign_in?.launched
            ? `Added "${label}" and opened browser sign-in — watching for your login automatically…`
            : `Added "${label}". Click Sign in next to it to link your account.`,
        },
      }));
    } catch {
      setAccountNotice((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not create account profile." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const handleApiTest = async (provider: "gemini" | "grok") => {
    const rawKey = (provider === "gemini" ? geminiKey : grokKey).trim();
    setBusyKey(`test:${provider}`);
    setApiFeedback((prev) => { const next = { ...prev }; delete next[provider]; return next; });
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/api-key/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, api_key: rawKey || null }),
      });
      const payload = (await response.json()) as { ok?: boolean; message?: string; detail?: string };
      setApiFeedback((prev) => ({
        ...prev,
        [provider]: {
          kind: response.ok && payload.ok ? "ok" : "error",
          text: payload.message || payload.detail || "Connection test failed.",
        },
      }));
    } catch {
      setApiFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not reach backend to test API key." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const handleApiSave = async (provider: "gemini" | "grok", clear = false) => {
    const rawKey = (provider === "gemini" ? geminiKey : grokKey).trim();
    if (!clear && !rawKey) {
      setApiFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: "Paste an API key first." } }));
      return;
    }
    setBusyKey(`save:${provider}`);
    setApiFeedback((prev) => { const next = { ...prev }; delete next[provider]; return next; });
    try {
      const response = await fetch(`${API_ROOT}/agent/frontier/api-key`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, api_key: clear ? null : rawKey, clear }),
      });
      const payload = (await response.json()) as {
        status?: FrontierStatus;
        verified?: boolean;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        setApiFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: payload.detail || "Could not save API key." } }));
        return;
      }
      if (payload.status) setStatus(payload.status);
      if (provider === "gemini") setGeminiKey("");
      else setGrokKey("");
      void loadAgentModels(true);
      setApiFeedback((prev) => ({
        ...prev,
        [provider]: {
          kind: clear || payload.verified !== false ? "ok" : "error",
          text: payload.message || (clear ? "Key removed." : "API key saved."),
        },
      }));
    } catch {
      setApiFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: "Could not save API key." } }));
    } finally {
      setBusyKey(null);
    }
  };

  const renderCliProvider = (
    provider: "codex" | "claude",
    title: string,
    subtitle: string,
    accounts: FrontierCliAccount[],
    connected: boolean,
  ) => (
    <div className="frontier-provider-block">
      <div className="frontier-provider-head">
        <div>
          <strong>{title}</strong>
          <small>{subtitle}</small>
        </div>
        <div className="frontier-provider-head-actions">
          <span className={`settings-status-pill${connected ? " is-ready" : ""}`}>
            {connected ? "Connected" : "Sign in needed"}
          </span>
          <button
            className="settings-inline-open"
            onClick={() => {
              setAddingProvider(addingProvider === provider ? null : provider);
              setNewAccountLabel("");
            }}
            type="button"
          >
            <Plus size={12} /> Add account
          </button>
        </div>
      </div>

      {addingProvider === provider && (
        <div className="frontier-add-account-row">
          <input
            aria-label={`New ${title} account label`}
            onChange={(event) => setNewAccountLabel(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void handleAddAccount(provider);
              }
            }}
            placeholder="Account name (e.g. Work or Account 2)"
            type="text"
            value={newAccountLabel}
          />
          <button
            className="primary-button"
            disabled={!newAccountLabel.trim() || busyKey === `add:${provider}`}
            onClick={() => void handleAddAccount(provider)}
            type="button"
          >
            {busyKey === `add:${provider}` ? <LoaderCircle className="spin" size={13} /> : <LogIn size={13} />}
            Create &amp; sign in
          </button>
          <button
            className="secondary-button"
            onClick={() => { setAddingProvider(null); setNewAccountLabel(""); }}
            type="button"
          >
            Cancel
          </button>
        </div>
      )}

      <div className="frontier-account-list" role="radiogroup" aria-label={`${title} accounts`}>
        {accounts.map((acc) => {
          const isSelecting = busyKey === `select:${provider}:${acc.id}`;
          const isSigningIn = busyKey === `signin:${provider}:${acc.id}`;
          const secondary = [acc.email || acc.name, acc.plan].filter(Boolean).join(" · ") || (acc.connected ? "Signed in" : "Not signed in yet");
          return (
            <div className={`frontier-account-row${acc.active ? " is-active" : ""}`} key={acc.id}>
              <div className="frontier-account-info">
                <span className={`settings-nav-dot${acc.connected ? "" : " is-off"}`} aria-hidden="true" />
                <div className="frontier-account-text">
                  <strong>
                    {acc.label}
                    {acc.active && <span className="frontier-active-tag">Active</span>}
                  </strong>
                  <small title={acc.config_dir || undefined}>{secondary}</small>
                </div>
              </div>
              <div className="frontier-account-actions">
                {acc.source !== "env" && (
                  <button
                    className="settings-inline-open"
                    disabled={Boolean(busyKey)}
                    onClick={() => void handleSignInAccount(provider, acc.id)}
                    type="button"
                  >
                    {isSigningIn ? <LoaderCircle className="spin" size={11} /> : <LogIn size={11} />}
                    {acc.connected ? "Re-sign in" : "Sign in"}
                  </button>
                )}
                <button
                  aria-checked={acc.active}
                  className={`frontier-use-btn${acc.active ? " is-selected" : ""}`}
                  disabled={acc.active || Boolean(busyKey)}
                  onClick={() => void handleSelectAccount(provider, acc.id)}
                  role="radio"
                  type="button"
                >
                  {isSelecting ? <LoaderCircle className="spin" size={12} /> : acc.active ? <UserCheck size={12} /> : null}
                  {acc.active ? "Using" : "Use"}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {accountNotice[provider] && (
        <p className={`settings-local-feedback${accountNotice[provider].kind === "error" ? " is-error" : " is-ok"}`} role="status">
          {accountNotice[provider].text}
        </p>
      )}
    </div>
  );

  const renderSubscriptionWithApiFallback = (
    provider: "grok" | "gemini",
    title: string,
    subtitle: string,
    appName: string,
    cliInstalled: boolean,
    cliConnected: boolean,
    cliDetail: string,
    mode: "cli" | "api" | "none" | undefined,
    hasKey: boolean,
    models: FrontierApiModel[],
    apiPlaceholder: string,
  ) => {
    const value = provider === "gemini" ? geminiKey : grokKey;
    const setValue = provider === "gemini" ? setGeminiKey : setGrokKey;
    const isTesting = busyKey === `test:${provider}`;
    const isSaving = busyKey === `save:${provider}`;
    const isSigningIn = busyKey === `signin:${provider}:`;
    const isInstalling = busyKey === `install:${provider}`;
    const feedback = apiFeedback[provider];
    const notice = accountNotice[provider];
    const ready = Boolean(cliConnected || hasKey);
    const pillText = mode === "cli"
      ? `${provider === "gemini" ? "Antigravity" : "Subscription"} · ${models.length} model${models.length === 1 ? "" : "s"}`
      : mode === "api"
        ? `API key · ${models.length} model${models.length === 1 ? "" : "s"}`
        : cliInstalled
          ? "Sign in needed"
          : "Not installed";

    return (
      <div className="frontier-provider-block">
        <div className="frontier-provider-head">
          <div>
            <strong>{title}</strong>
            <small>{subtitle}</small>
          </div>
          <span className={`settings-status-pill${ready ? " is-ready" : ""}`}>
            {pillText}
          </span>
        </div>

        <div className={`frontier-account-row${cliConnected ? " is-active" : ""}`}>
          <div className="frontier-account-info">
            <span className={`settings-nav-dot${cliConnected ? "" : " is-off"}`} aria-hidden="true" />
            <div className="frontier-account-text">
              <strong>
                {appName}
                {mode === "cli" && <span className="frontier-active-tag">{provider === "gemini" ? "Antigravity" : "Subscription"}</span>}
                {mode === "api" && <span className="frontier-active-tag">API override</span>}
              </strong>
              <small>{cliDetail}</small>
            </div>
          </div>
          <div className="frontier-account-actions">
            {cliInstalled ? (
              <button
                className="settings-inline-open"
                disabled={Boolean(busyKey)}
                onClick={() => void handleSignInAccount(provider, "")}
                type="button"
              >
                {isSigningIn ? <LoaderCircle className="spin" size={11} /> : <LogIn size={11} />}
                {cliConnected ? "Re-sign in" : "Sign in"}
              </button>
            ) : provider === "gemini" ? (
              <button
                className="settings-inline-open"
                disabled={Boolean(busyKey)}
                onClick={() => void handleInstallCli("gemini")}
                type="button"
              >
                {isInstalling ? <LoaderCircle className="spin" size={11} /> : <Download size={11} />}
                {isInstalling ? "Installing…" : "Install Antigravity CLI"}
              </button>
            ) : null}
          </div>
        </div>

        {models.length > 0 && (
          <div className="settings-local-model-chips frontier-model-chips">
            {models.map((entry) => {
              const isSelected = selectedModel === entry.id;
              const chipText = entry.via === "antigravity"
                ? entry.label.replace(/\s*\(Antigravity\)\s*$/i, "")
                : entry.runs;
              return (
                <button
                  aria-pressed={isSelected}
                  className={`settings-local-model-chip${isSelected ? " is-selected" : ""}`}
                  key={entry.id}
                  onClick={() => onSelectModel(entry.id)}
                  title={entry.runs}
                  type="button"
                >
                  {isSelected ? <Check size={12} /> : <Sparkles size={12} />}
                  <span>{chipText}</span>
                </button>
              );
            })}
          </div>
        )}

        {notice && (
          <p className={`settings-local-feedback${notice.kind === "error" ? " is-error" : " is-ok"}`} role="status">
            {notice.text}
          </p>
        )}

        <details className="frontier-api-disclosure" open={hasKey ? undefined : false}>
          <summary>
            <ChevronRight size={13} />
            <span>{hasKey ? `API key saved (advanced) — click to manage` : `Advanced: Use ${title} API key instead`}</span>
          </summary>
          <div className="frontier-api-disclosure-body">
            <div className="frontier-api-row">
              <label className="frontier-api-input-wrap">
                <span className="settings-local-key-label">
                  {title} API key
                  {hasKey && (
                    <button
                      className="settings-local-clear-key"
                      disabled={Boolean(busyKey)}
                      onClick={() => void handleApiSave(provider, true)}
                      type="button"
                    >
                      Remove saved key
                    </button>
                  )}
                </span>
                <input
                  aria-label={`${title} API key`}
                  autoComplete="off"
                  onChange={(event) => setValue(event.target.value)}
                  placeholder={hasKey ? "Saved key stored locally — paste a new key to replace" : apiPlaceholder}
                  type="password"
                  value={value}
                />
              </label>
              <div className="frontier-api-buttons">
                <button
                  className="secondary-button"
                  disabled={Boolean(busyKey)}
                  onClick={() => void handleApiTest(provider)}
                  type="button"
                >
                  {isTesting ? <LoaderCircle className="spin" size={13} /> : <KeyRound size={13} />}
                  {isTesting ? "Testing…" : "Test"}
                </button>
                <button
                  className="primary-button"
                  disabled={Boolean(busyKey) || !value.trim()}
                  onClick={() => void handleApiSave(provider, false)}
                  type="button"
                >
                  {isSaving ? <LoaderCircle className="spin" size={13} /> : <Check size={13} />}
                  {isSaving ? "Saving…" : "Save"}
                </button>
              </div>
            </div>
            {feedback && (
              <p className={`settings-local-feedback${feedback.kind === "error" ? " is-error" : " is-ok"}`} role="status">
                {feedback.text}
              </p>
            )}
          </div>
        </details>
      </div>
    );
  };

  return (
    <section className="settings-card settings-frontier-card">
      <header className="settings-local-ai-header">
        <div className="settings-local-ai-title">
          <span><Sparkles size={18} /></span>
          <div>
            <h2>Frontier AI &amp; Accounts</h2>
            <p>Connect your existing ChatGPT, Claude, Grok, and Google Gemini subscriptions — no API keys required.</p>
          </div>
        </div>
        <button
          aria-label="Refresh frontier accounts"
          className="secondary-button settings-local-refresh-btn"
          disabled={refreshing || loading}
          onClick={() => void loadStatus(true)}
          type="button"
        >
          <RefreshCw className={refreshing ? "spin" : undefined} size={13} />
          {refreshing ? "Refreshing…" : "Refresh"}
        </button>
      </header>

      {loading && !status ? (
        <p className="settings-local-empty-note">Checking linked accounts and frontier providers…</p>
      ) : status ? (
        <div className="frontier-providers-stack">
          {renderCliProvider(
            "codex",
            "ChatGPT / Codex",
            "Uses your ChatGPT subscription via Codex CLI. Switch between accounts anytime.",
            status.codex.accounts,
            status.codex.connected,
          )}
          {renderCliProvider(
            "claude",
            "Anthropic Claude",
            "Uses Claude Code sign-ins on this PC. Pick which account Clipzzz runs with.",
            status.claude.accounts,
            status.claude.connected,
          )}
          {renderSubscriptionWithApiFallback(
            "grok",
            "xAI Grok",
            "Uses your SuperGrok / X Premium+ subscription via the Grok CLI app.",
            "Grok CLI (SuperGrok subscription)",
            Boolean(status.grok.cli?.installed),
            Boolean(status.grok.cli?.connected),
            status.grok.cli?.connected
              ? `Signed in · default model ${status.grok.cli.default_model || "grok-4.6"}`
              : status.grok.cli?.installed
                ? "Installed on this PC — click Sign in to link your SuperGrok account."
                : "Install Grok CLI from x.ai to use your subscription (or expand Advanced below for an API key).",
            status.grok.mode,
            status.grok.has_api_key,
            status.grok.models,
            "Paste xAI API key (xai-…)",
          )}
          {renderSubscriptionWithApiFallback(
            "gemini",
            "Google Gemini",
            "Uses your Google subscription via Google Antigravity — shares your desktop sign-in automatically.",
            "Google Antigravity (Gemini subscription)",
            Boolean(status.gemini.cli?.installed),
            Boolean(status.gemini.cli?.connected),
            status.gemini.cli?.connected
              ? "Connected via Google Antigravity · shared desktop sign-in"
              : status.gemini.cli?.installed
                ? "Antigravity CLI installed — click Sign in (or sign in to Antigravity App) to link your Google account."
                : status.gemini.cli?.app_installed
                  ? "Antigravity App detected — click Install Antigravity CLI to link your Google sign-in automatically."
                  : "Install Google Antigravity CLI to use your Google subscription (or expand Advanced below for an API key).",
            status.gemini.mode,
            status.gemini.has_api_key,
            status.gemini.models,
            "Paste Gemini API key (AIza…)",
          )}
        </div>
      ) : null}
    </section>
  );
}
