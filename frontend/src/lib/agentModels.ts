import { useEffect, useSyncExternalStore } from "react";

// The AI model choices offered in Studio, Settings and Import.
//
// Each choice is a model *family* ("gpt-sol", "claude-opus") that always runs
// that family's newest model. The backend reads each provider's live model list
// and sends labels like "Claude Opus 5.5 (Anthropic)"; this file only holds a
// fallback for the moment before that list arrives, plus the upgrades that move
// choices saved by older versions ("gpt-5.6-sol") onto their family.

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
const PREFERENCE_KEY = "stanley.codex.defaultModel";
const REFRESH_MS = 60_000;

export interface AgentModel {
  id: string;
  label: string;
  provider?: string;
  runs?: string | null;
  efforts?: string[];
  default_effort?: string | null;
}

export interface EffortOption {
  id: string;
  label: string;
  shortLabel: string;
}

export interface EffortSpec {
  heading: string;
  prefix: string;
  options: EffortOption[];
  defaultId: string;
  hint: string;
}

const EFFORT_LABELS: Record<string, { openai: string; default: string }> = {
  none: { openai: "None", default: "None" },
  minimal: { openai: "Minimal", default: "Minimal" },
  low: { openai: "Low", default: "Low" },
  medium: { openai: "Medium", default: "Medium" },
  high: { openai: "High", default: "High" },
  xhigh: { openai: "Extra High", default: "XHigh" },
  max: { openai: "Max", default: "Max" },
};

const LEGACY_EFFORT_MAP: Record<string, string> = {
  normal: "medium",
  think: "high",
  hard: "xhigh",
};

const EFFORT_RANK = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];

export function effortSpecForModel(modelId: string, list: AgentModelList = current): EffortSpec {
  const entry = list.models.find((item) => item.id === modelId);
  const provider = String(entry?.provider || "").toLowerCase();
  const id = String(modelId || "").toLowerCase();

  const isLocal = provider === "local" || provider === "ollama" || provider === "lmstudio" || id.startsWith("local:");
  const isClaude = provider === "claude" || provider === "anthropic" || id.startsWith("claude");
  const isGemini = provider === "gemini" || provider === "antigravity" || provider === "google" || id.startsWith("gemini");
  const isGrok = provider === "grok" || provider === "xai" || id.startsWith("grok");
  const isOpenAI = !isLocal && !isClaude && !isGemini && !isGrok;

  let rawEfforts: string[];
  if (entry && Array.isArray(entry.efforts)) {
    rawEfforts = entry.efforts;
  } else if (isLocal) {
    rawEfforts = [];
  } else if (isClaude) {
    rawEfforts = ["low", "medium", "high", "xhigh", "max"];
  } else if (isGrok) {
    rawEfforts = ["low", "medium", "high"];
  } else if (isGemini) {
    if (id.includes("orchestrator")) rawEfforts = [];
    else if (id.includes("carbon")) rawEfforts = ["low", "medium", "high"];
    else rawEfforts = ["low", "medium", "high", "xhigh"];
  } else {
    rawEfforts = ["low", "medium", "high", "xhigh"];
  }

  const heading = isClaude ? "Effort level" : isGemini ? "Thinking level" : "Reasoning effort";
  const prefix = isGemini ? "Thinking" : "Effort";
  const options: EffortOption[] = rawEfforts.map((effortId) => {
    const clean = effortId.toLowerCase();
    const names = EFFORT_LABELS[clean] ?? { openai: effortId, default: effortId };
    const shortLabel = isOpenAI ? names.openai : names.default;
    return {
      id: clean,
      shortLabel,
      label: `${prefix}: ${shortLabel}`,
    };
  });

  const explicitDefault = entry?.default_effort ? String(entry.default_effort).toLowerCase() : "";
  const defaultId =
    (explicitDefault && options.some((opt) => opt.id === explicitDefault) ? explicitDefault : "") ||
    (options.some((opt) => opt.id === "medium") ? "medium" : options[0]?.id ?? "");

  const hint = options.length === 0
    ? isLocal
      ? "Local models manage their own reasoning behaviour."
      : "This model manages reasoning effort automatically."
    : isClaude
      ? "Claude Code native --effort level (Low through Max)."
      : isGemini
        ? "Google Antigravity native thinking tier for this Gemini model."
        : isGrok
          ? "xAI Grok native --reasoning-effort level."
          : "OpenAI Codex native reasoning effort (Low through Extra High).";

  return { heading, prefix, options, defaultId, hint };
}

export function normalizeEffortForModel(savedEffort: string | null | undefined, modelId: string, list: AgentModelList = current): string {
  const spec = effortSpecForModel(modelId, list);
  if (!spec.options.length) return "";
  const raw = String(savedEffort || "").trim().toLowerCase();
  const mapped = LEGACY_EFFORT_MAP[raw] ?? raw;
  if (spec.options.some((opt) => opt.id === mapped)) return mapped;
  const targetRank = EFFORT_RANK.indexOf(mapped);
  if (targetRank >= 0) {
    let best = spec.options[0];
    let bestDiff = Infinity;
    for (const opt of spec.options) {
      const rank = EFFORT_RANK.indexOf(opt.id);
      const diff = rank >= 0 ? Math.abs(rank - targetRank) : 99;
      if (diff < bestDiff) {
        bestDiff = diff;
        best = opt;
      }
    }
    return best.id;
  }
  return spec.defaultId;
}

export interface AgentModelList {
  models: AgentModel[];
  upgrades: Record<string, string>;
}

export const DEFAULT_AGENT_MODEL = "gpt-sol";

export const FALLBACK_AGENT_MODELS: AgentModel[] = [
  { id: "gpt-sol", label: "GPT Sol (balanced)", provider: "chatgpt" },
  { id: "gpt-astra", label: "GPT Astra (visual framing)", provider: "chatgpt" },
  { id: "gpt-terra", label: "GPT Terra (faster)", provider: "chatgpt" },
  { id: "gpt-luna", label: "GPT Luna (fastest)", provider: "chatgpt" },
  { id: "claude-fable", label: "Claude Fable (Anthropic best)", provider: "claude" },
  { id: "claude-opus", label: "Claude Opus (Anthropic)", provider: "claude" },
  { id: "claude-sonnet", label: "Claude Sonnet (Anthropic, faster)", provider: "claude" },
];

let current: AgentModelList = { models: FALLBACK_AGENT_MODELS, upgrades: {} };
const listeners = new Set<() => void>();
let lastLoad = 0;
let loading: Promise<void> | null = null;
let loadingForced = false;
let pendingForceRefresh = false;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Replace the offered choices with the backend's live list (ignored if empty or malformed). */
export function setAgentModels(models: unknown, upgrades?: unknown): void {
  if (!Array.isArray(models)) return;
  const valid = models.filter((entry): entry is AgentModel => Boolean(entry && typeof entry.id === "string" && typeof entry.label === "string"));
  if (!valid.length) return;
  const map = upgrades && typeof upgrades === "object" ? upgrades as Record<string, string> : {};
  const same = JSON.stringify(valid) === JSON.stringify(current.models) && JSON.stringify(map) === JSON.stringify(current.upgrades);
  if (same) return;
  current = { models: valid, upgrades: map };
  listeners.forEach((listener) => listener());
}

/** Ask the backend for the live list at most every few minutes. */
export function loadAgentModels(force = false): Promise<void> {
  if (loading) {
    if (force && !loadingForced) {
      pendingForceRefresh = true;
      return loading.then(() => loadAgentModels(true));
    }
    return loading;
  }
  if (!force && Date.now() - lastLoad < REFRESH_MS) return Promise.resolve();
  loadingForced = force;
  loading = (async () => {
    try {
      const response = await fetch(`${API_ROOT}/agent/models${force ? "?refresh=1" : ""}`);
      if (!response.ok) return;
      const payload = await response.json() as { models?: unknown; upgrades?: unknown };
      setAgentModels(payload?.models, payload?.upgrades);
      lastLoad = Date.now();
    } catch { /* keep the last list; the fallback families still run the newest models */ }
    finally {
      loading = null;
      loadingForced = false;
      if (pendingForceRefresh) {
        pendingForceRefresh = false;
        void loadAgentModels(true);
      }
    }
  })();
  return loading;
}

/** The live choices. `load: false` when the caller already feeds the list (Studio's status check). */
export function useAgentModels({ load = true }: { load?: boolean } = {}): AgentModelList {
  const list = useSyncExternalStore(subscribe, () => current, () => current);
  useEffect(() => { if (load) void loadAgentModels(); }, [load]);
  return list;
}

/** An older saved model ID -> the family that now always runs its newest model. */
export function upgradeAgentModel(model: string | null | undefined, list: AgentModelList = current): string {
  const id = String(model ?? "");
  const offered = new Set(list.models.map((entry) => entry.id));
  if (!id || offered.has(id)) return id;
  if (list.upgrades[id]) return list.upgrades[id];
  const gpt = /^gpt-\d+(?:\.\d+)*-([a-z][a-z0-9-]*)$/.exec(id);
  const claude = /^claude-(fable|opus|sonnet)-\d/.exec(id);
  const family = gpt ? `gpt-${gpt[1]}` : claude ? `claude-${claude[1]}` : null;
  return family && (offered.has(family) || FALLBACK_AGENT_MODELS.some((entry) => entry.id === family)) ? family : id;
}

export function isOfferedAgentModel(model: string | null | undefined, list: AgentModelList = current): boolean {
  return list.models.some((entry) => entry.id === model);
}

export function agentModelLabel(model: string, list: AgentModelList = current): string {
  return list.models.find((entry) => entry.id === model)?.label ?? model;
}

/** The saved default model, moved onto its family (and re-saved) if an older version stored it. */
export function readSavedAgentModel(fallback = DEFAULT_AGENT_MODEL): string {
  let saved = "";
  try { saved = window.localStorage.getItem(PREFERENCE_KEY) || ""; } catch { /* no saved choice */ }
  if (!saved) return fallback;
  const upgraded = upgradeAgentModel(saved);
  if (upgraded !== saved) {
    try { window.localStorage.setItem(PREFERENCE_KEY, upgraded); } catch { /* still applies to this window */ }
  }
  return upgraded;
}
