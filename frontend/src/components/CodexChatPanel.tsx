import { memo, useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, ChevronDown, ChevronRight, CircleAlert, History, LoaderCircle, Plus, Search, Send, Sparkles, Trash2, Wrench, X } from "lucide-react";
import type { ClipTemplate, JobStatus, Profile } from "../types";
import type { EditorChatContext } from "../lib/useEditorAgent";
import { type AgentModel, agentModelLabel, effortSpecForModel, isOfferedAgentModel, loadAgentModels, normalizeEffortForModel, readSavedAgentModel, setAgentModels, upgradeAgentModel, useAgentModels } from "../lib/agentModels";
import { ModelPicker } from "./ModelPicker";

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

interface CodexStatus {
  configured: boolean;
  codex_configured?: boolean | null;
  claude_configured?: boolean;
  gemini_configured?: boolean;
  grok_configured?: boolean;
  local_configured?: boolean;
  auth_state?: "connected" | "signed_out" | "unavailable";
  engine?: string;
  model: string;
  hint?: string | null;
  editor_context_supported?: boolean;
  models?: unknown;
  model_upgrades?: unknown;
}

interface ChatSessionSummary {
  id: string;
  profile_id: string;
  template_id?: string | null;
  title: string;
  model: string;
  updated_at: string;
  context_tokens?: number;
  activity_pending?: boolean;
}

type SessionPayload = ChatSessionSummary & { messages?: Array<{ role?: string; content?: Array<Record<string, unknown>> }> };

type ChatItem =
  | { kind: "user"; text: string }
  | { kind: "activity"; text: string }
  | { kind: "text"; text: string }
  | { kind: "tool"; name: string; done: boolean; jobId?: string; count?: number };

export function groupChatItems(items: ChatItem[]): ChatItem[] {
  const grouped: ChatItem[] = [];
  for (const item of items) {
    const last = grouped.at(-1);
    if (item.kind === "tool" && ["get_visual_framing_status", "get_astra_framing_status", "get_montage_status", "get_processing_status", "get_export_status"].includes(item.name) && last?.kind === "tool"
        && last.name === item.name && last.jobId === item.jobId) {
      grouped[grouped.length - 1] = { ...last, done: last.done && item.done, count: (last.count ?? 1) + 1 };
    } else grouped.push(item);
  }
  return grouped;
}

function toolJobId(input: unknown): string | undefined {
  if (!input || typeof input !== "object") return undefined;
  const data = input as Record<string, unknown>;
  const id = data.job_id ?? data.montage_id ?? data.export_id ?? data.source_id;
  return typeof id === "string" ? id : undefined;
}

function ChatFailure({ message }: { message: string }) {
  const diagnosticDump = message.includes("stderr_tail=");
  return <>
    <p>{diagnosticDump ? "The connection to Codex was interrupted. Saved edits are still available. Check the visual framing queue before continuing; do not recreate the clip." : message}</p>
    {diagnosticDump && <details className="codex-error-details"><summary>Technical details</summary><pre>{message}</pre></details>}
  </>;
}

interface ChatConversation {
  key: string;
  sessionId?: string;
  profileId: string;
  templateId?: string;
  title: string;
  items: ChatItem[];
  input: string;
  busy: boolean;
  activityPending?: boolean;
  loading?: boolean;
  loadingEpoch?: number;
  progress?: string;
  progressLevel?: "warning";
  error: string | null;
  updatedAt: string;
  /** Latest prompt context size (tokens) reported for this conversation. */
  contextTokens?: number;
  /** True for drafts the user opened on purpose; restore-on-open must not replace them. */
  pinnedDraft?: boolean;
}

function formatContextTokens(tokens: number): string {
  const n = Math.max(0, Math.round(tokens));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(n >= 100_000 ? 0 : 1)}k`;
  return String(n);
}

function buildFreshChatHandoff(conversation: ChatConversation): string {
  const recent = conversation.items
    .filter((item): item is { kind: "user"; text: string } | { kind: "text"; text: string } => item.kind === "user" || item.kind === "text")
    .slice(-6);
  const lines = recent.map((item) => {
    const clean = item.text.replace(/\s+/g, " ").trim().slice(0, 180);
    return `- ${item.kind === "user" ? "User" : "Assistant"}: ${clean}`;
  });
  const header = `Continuing from "${conversation.title}". Recent summary:`;
  return [header, ...lines, "", "Next: "].join("\n");
}

interface HistoryEntry extends ChatSessionSummary {
  conversationKey: string;
  localOnly?: boolean;
  busy?: boolean;
}

const ChatText = memo(function ChatText({ text }: { text: string }) {
  if (text.includes("stderr_tail=")) return <ChatFailure message={text} />;
  return (
    <p>{text.split(/(\*\*[^*]+\*\*)/g).map((part, index) => (
      part.startsWith("**") && part.endsWith("**")
        ? <strong key={index}>{part.slice(2, -2)}</strong>
        : part
    ))}</p>
  );
});

function formatChatTimestamp(iso?: string, dateOnly = false): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "";
  const d = new Date(ts);
  return dateOnly
    ? d.toLocaleDateString()
    : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

interface CodexChatPanelProps {
  open: boolean;
  studioImport?: { id: string; name: string; status: JobStatus };
  onClose?: () => void;
  activeProfileId?: string;
  brandTemplateId?: string;
  profiles: Profile[];
  templates: ClipTemplate[];
  onProfileChange?: (profileId: string) => void;
  onActivity: () => Promise<unknown> | void;
  inline?: boolean;
  defaultHistoryOpen?: boolean;
  historyOverlay?: boolean;
  scopeHistoryToProfile?: boolean;
  headerStart?: ReactNode;
  headerActions?: ReactNode;
  editorClip?: { id: string; title: string; profileId?: string; sourceTime: number; clipTime: number; selectedSceneCount: number };
  beforeSend?: (profileId: string) => Promise<EditorChatContext | undefined>;
  onToolEvent?: (toolName: string, phase: "start" | "done", context?: EditorChatContext) => void;
  onTurnComplete?: (context?: EditorChatContext) => Promise<void>;
  editorBusy?: boolean;
  editorError?: string | null;
  onRetryEditor?: () => void;
}

export const THINKING_LEVELS = [
  { id: "normal", label: "Thinking: Normal" },
  { id: "think", label: "Thinking: More" },
  { id: "hard", label: "Thinking: Hard" },
];

/** The offered choices, plus the current model if it is not one of them (so a select never shows a wrong value). */
export function modelChoices(models: AgentModel[], selected: string): AgentModel[] {
  return !selected || models.some((entry) => entry.id === selected) ? models : [...models, { id: selected, label: selected }];
}

function readCodexPreference(key: "model" | "thinking", fallback: string): string {
  try { return window.localStorage.getItem(`stanley.codex.default${key === "model" ? "Model" : "Thinking"}`) || fallback; }
  catch { return fallback; }
}

export function saveCodexPreference(key: "model" | "thinking", value: string): void {
  try { window.localStorage.setItem(`stanley.codex.default${key === "model" ? "Model" : "Thinking"}`, value); } catch { /* preferences still apply to this window */ }
  window.dispatchEvent(new CustomEvent("stanley-codex-preference", { detail: { key, value } }));
}

const TOOL_LABELS: Record<string, string> = {
  list_sources: "Checking your videos",
  get_moment_index: "Reviewing moments",
  get_episode_highlights: "Checking audience reactions",
  save_moment_index: "Saving moments",
  get_transcript: "Reading the transcript",
  search_transcript: "Searching the transcript",
  list_candidates: "Checking existing clips",
  get_candidate: "Opening clip details",
  create_clip: "Creating a clip",
  update_clip_timeline: "Editing the clip",
  queue_draft_export: "Rendering a draft",
  get_style_profile: "Reading the show style",
  suggest_camera_tracking: "Planning the camera framing",
  identify_speakers: "Identifying the speakers",
  import_episode: "Importing the episode",
  get_processing_status: "Checking processing",
  queue_visual_framing: "Starting visual editing",
  get_visual_framing_status: "Waiting for visual editing",
  // Chats saved before the pass followed the selected model: those ran on Astra.
  queue_astra_framing: "Starting Astra visual editing",
  get_astra_framing_status: "Waiting for Astra visual editing",
  create_montage: "Building the montage",
  get_montage_status: "Waiting for the montage",
  get_export_status: "Checking the export",
};

let draftSequence = 0;

function newDraftKey(): string {
  draftSequence += 1;
  return `draft-${Date.now()}-${draftSequence}`;
}

// A new window can still be connected to the previous desktop server until
// pending jobs finish. Filter its old payload before caching, search or handoff.
function legacyActivity(text: string, title = false): string | undefined {
  const prefix = /^(Auto Clip|Moment index) — /.exec(text);
  if (!prefix) return;
  const marker = ". Work only on source ID ";
  let end = text.indexOf(marker);
  if (end < 0) {
    end = text.lastIndexOf(".");
    if (!title || text.length < 80 || end < 0 || !marker.startsWith(text.slice(end))) return;
  }
  const name = text.slice(prefix[0].length, end).split(/[\\/]/).pop()
    ?.replace(/(?:\s*\[[A-Za-z0-9_-]{11}\])?\.(mp4|mkv|mov|webm|m4v|avi|ts|m2ts)$/i, "");
  const action = prefix[1] === "Auto Clip" ? "Auto Clip" : "Find moments";
  return name && !/^src-[a-f0-9]{24}$/.test(name) ? action + " · " + name : action;
}

function messagesFromPayload(payload: SessionPayload): ChatItem[] {
  const loaded: ChatItem[] = [];
  let steps: Set<string> | undefined;
  for (const message of payload.messages ?? []) {
    if (message.role === "user") steps = undefined;
    for (const block of message.content ?? []) {
      if (block.type === "text" && typeof block.text === "string" && block.text.trim()) {
        const legacy = legacyActivity(block.text);
        if (legacy || block.activity === "auto_clip" || block.activity === "moment_index") {
          steps = new Set();
          loaded.push({ kind: "activity", text: legacy ?? block.text });
        } else {
          loaded.push(message.role === "user" ? { kind: "user", text: block.text } : { kind: "text", text: block.text });
        }
      } else if (block.type === "tool_use" && typeof block.name === "string") {
        // One badge per background step, not dozens of near-identical calls
        // for each transcript window. Manual follow-ups keep their own tools.
        if (steps?.has(block.name)) continue;
        steps?.add(block.name);
        loaded.push({ kind: "tool", name: block.name, done: true, jobId: toolJobId(block.input) });
      }
    }
  }
  return loaded;
}

export function CodexChatPanel({
  open,
  studioImport,
  onClose,
  activeProfileId,
  brandTemplateId,
  profiles,
  templates,
  onProfileChange,
  onActivity,
  inline = false,
  defaultHistoryOpen,
  historyOverlay = false,
  scopeHistoryToProfile = false,
  headerStart,
  headerActions,
  editorClip, beforeSend, onToolEvent, onTurnComplete, editorBusy, editorError, onRetryEditor,
}: CodexChatPanelProps) {
  const profileId = activeProfileId ?? profiles[0]?.id;
  const profileName = profiles.find((profile) => profile.id === profileId)?.name ?? "this page";
  const [status, setStatus] = useState<CodexStatus | null>(null);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const initialDraftKeyRef = useRef<string | undefined>(profileId ? newDraftKey() : undefined);
  const [conversations, setConversations] = useState<Record<string, ChatConversation>>(() => {
    const key = initialDraftKeyRef.current;
    if (!key || !profileId) return {};
    return { [key]: {
      key,
      profileId,
      templateId: brandTemplateId,
      title: "New conversation",
      items: [],
      input: "",
      busy: false,
      error: null,
      updatedAt: new Date().toISOString(),
    } };
  });
  const conversationsRef = useRef(conversations);
  conversationsRef.current = conversations;
  const [draftInputs, setDraftInputs] = useState<Record<string, string>>({});
  const draftInputsRef = useRef(draftInputs);
  draftInputsRef.current = draftInputs;
  const sendingRef = useRef(new Set<string>());
  const loadAbortRef = useRef<AbortController | null>(null);
  const streamControllersRef = useRef<Map<string, AbortController>>(new Map());
  const selectionEpoch = useRef(0);
  const clipDraftKeysRef = useRef<Record<string, string>>({});
  const lastEditorClipIdRef = useRef<string | null>(null);
  const profileChangeRef = useRef(onProfileChange);
  profileChangeRef.current = onProfileChange;
  const [activeKey, setActiveKey] = useState<string | undefined>(initialDraftKeyRef.current);
  const activeKeyRef = useRef(activeKey);
  activeKeyRef.current = activeKey;
  const agentModels = useAgentModels({ load: false });
  const [model, setModel] = useState(() => readSavedAgentModel());
  const [thinking, setThinking] = useState(() => normalizeEffortForModel(readCodexPreference("thinking", "medium"), readSavedAgentModel()));
  const effortSpec = useMemo(() => effortSpecForModel(model, agentModels), [agentModels, model]);
  const effectiveThinking = useMemo(() => normalizeEffortForModel(thinking, model, agentModels), [agentModels, model, thinking]);
  const [historyOpen, setHistoryOpen] = useState(defaultHistoryOpen ?? inline);
  const [historyQuery, setHistoryQuery] = useState("");
  const [authNeeded, setAuthNeeded] = useState(false);
  const [connectionIssue, setConnectionIssue] = useState<string | null>(null);
  const statusRequest = useRef<Promise<CodexStatus | null> | null>(null);
  const [connectNote, setConnectNote] = useState<string | null>(null);
  const messagesRef = useRef<HTMLDivElement | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const lastScrolledKeyRef = useRef<string | undefined>(undefined);
  const activeConversation = activeKey ? conversations[activeKey] : undefined;
  const [importDraft, setImportDraft] = useState<{ jobId: string; key: string }>();
  const attachedVideo = inline && !editorClip && studioImport && importDraft?.jobId === studioImport.id
    && activeKey === importDraft.key && activeConversation?.profileId === profileId ? studioImport : undefined;

  useEffect(() => () => {
    loadAbortRef.current?.abort();
    for (const controller of streamControllersRef.current.values()) controller.abort();
    streamControllersRef.current.clear();
  }, []);

  useEffect(() => { setHistoryOpen(defaultHistoryOpen ?? inline); }, [defaultHistoryOpen, inline]);
  useEffect(() => { if (!historyOpen) setHistoryQuery(""); }, [historyOpen, profileId]);
  useEffect(() => {
    if (!historyOpen || !historyOverlay) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key === "Escape") { event.preventDefault(); setHistoryOpen(false); }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [historyOpen, historyOverlay]);

  const updateConversation = useCallback((key: string, update: (current: ChatConversation) => ChatConversation) => {
    setConversations((current) => {
      const conversation = current[key];
      if (!conversation) return current;
      return { ...current, [key]: update(conversation) };
    });
  }, []);

  const createDraft = useCallback((nextProfileId: string, nextTemplateId?: string) => {
    selectionEpoch.current++;
    const key = newDraftKey();
    const draft: ChatConversation = {
      key,
      profileId: nextProfileId,
      templateId: nextTemplateId,
      title: "New conversation",
      items: [],
      input: "",
      busy: false,
      error: null,
      updatedAt: new Date().toISOString(),
      // A deliberately started draft must not be swapped for the most recent
      // session by the restore-on-open effect below.
      pinnedDraft: true,
    };
    setConversations((current) => ({ ...current, [key]: draft }));
    setActiveKey(key);
    return key;
  }, []);

  const refreshSessions = useCallback(async (): Promise<ChatSessionSummary[]> => {
    try {
      const response = await fetch(`${API_ROOT}/agent/codex/sessions?limit=200`);
      if (response.ok) {
        const list = (await response.json() as ChatSessionSummary[]).map(session => ({
          ...session, title: legacyActivity(session.title, true) ?? session.title,
        }));
        setSessions(list);
        return list;
      }
    } catch {
      /* session list is non-critical */
    }
    return [];
  }, []);

  const active = inline || open;

  const refreshStatus = useCallback(async () => {
    if (statusRequest.current) return statusRequest.current;
    const request = (async () => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 45_000);
    try {
      const response = await fetch(`${API_ROOT}/agent/codex/status`, { signal: controller.signal });
      if (!response.ok) throw new Error("Connection check failed");
      const payload = (await response.json()) as CodexStatus;
      if (typeof payload.configured !== "boolean") throw new Error("Invalid connection response");
      setStatus(payload);
      setAuthNeeded(payload.auth_state === "signed_out" || (!payload.auth_state && !payload.configured));
      setConnectionIssue(payload.auth_state === "unavailable" ? payload.hint || "Codex is temporarily unavailable. Retrying automatically." : null);
      if (payload.auth_state !== "unavailable") setConnectNote(null);
      setAgentModels(payload.models, payload.model_upgrades);
      const defaultModel = upgradeAgentModel(payload.model);
      if (!readCodexPreference("model", "") && defaultModel && isOfferedAgentModel(defaultModel)) setModel(defaultModel);
      return payload;
    } catch {
      // Keep the last confirmed account state, not a fabricated signed-out state.
      setConnectionIssue("Clipzzz could not check the Codex connection. Retrying automatically—no need to sign in again for this error.");
      setAuthNeeded(false);
      return null;
    } finally { window.clearTimeout(timeout); }
    })();
    statusRequest.current = request;
    try { return await request; } finally { statusRequest.current = null; }
  }, []);

  const isLocalModel = model.startsWith("local:");
  const isGeminiModel = model.startsWith("gemini:");
  const isGrokModel = model.startsWith("grok:");
  const providerReady = Boolean(status && (isLocalModel
    ? status.local_configured ?? status.configured
    : isGeminiModel
      ? status.gemini_configured ?? status.configured
      : isGrokModel
        ? status.grok_configured ?? status.configured
        : model.startsWith("claude")
          ? status.claude_configured ?? status.configured
          : status.codex_configured ?? status.configured));
  const independentProvider = isLocalModel || isGeminiModel || isGrokModel;
  const canSend = providerReady && !activeConversation?.activityPending && (independentProvider || !connectionIssue)
    && (!attachedVideo || attachedVideo.status === "completed");

  const loadSession = useCallback(async (session: ChatSessionSummary) => {
    loadAbortRef.current?.abort();
    const epoch = ++selectionEpoch.current;
    const cached = Object.values(conversationsRef.current).find((item) => item.sessionId === session.id && !item.loading && !(item.error && !item.items.length));
    if (cached) {
      setActiveKey(cached.key);
      profileChangeRef.current?.(cached.profileId);
      return;
    }
    const controller = new AbortController();
    loadAbortRef.current = controller;
    // Select immediately, even if processing makes the history request slow.
    // This is a history read only: never abort another conversation's stream.
    const placeholder: ChatConversation = { key: session.id, sessionId: session.id, profileId: session.profile_id, templateId: session.template_id ?? undefined, title: session.title, items: [], input: "", busy: false, loading: true, loadingEpoch: epoch, error: null, updatedAt: session.updated_at };
    setConversations(current => ({ ...current, [placeholder.key]: placeholder }));
    setActiveKey(placeholder.key);
    profileChangeRef.current?.(placeholder.profileId);
    try {
      const response = await fetch(`${API_ROOT}/agent/codex/sessions/${encodeURIComponent(session.id)}`, { signal: controller.signal });
      if (!response.ok) throw new Error("History unavailable");
      const payload = await response.json() as SessionPayload;
      if (epoch !== selectionEpoch.current) {
        setConversations((current) => {
          const existing = current[session.id];
          if (!existing || !existing.loading || existing.loadingEpoch !== epoch) return current;
          const next = { ...current };
          delete next[session.id];
          return next;
        });
        return;
      }
      const conversation: ChatConversation = {
        key: session.id,
        sessionId: session.id,
        profileId: payload.profile_id ?? session.profile_id,
        templateId: payload.template_id ?? session.template_id ?? undefined,
        title: legacyActivity(payload.title ?? session.title, true) ?? payload.title ?? session.title,
        items: messagesFromPayload(payload),
        activityPending: payload.activity_pending,
        input: "",
        busy: false,
        loading: false,
        error: null,
        updatedAt: payload.updated_at ?? session.updated_at,
        contextTokens: typeof payload.context_tokens === "number" && payload.context_tokens > 0 ? payload.context_tokens : undefined,
      };
      setConversations((current) => ({ ...current, [conversation.key]: conversation }));
      setActiveKey(conversation.key);
      const sessionModel = upgradeAgentModel(payload.model);
      if (isOfferedAgentModel(sessionModel)) setModel(sessionModel);
    } catch {
      if (controller.signal.aborted || epoch !== selectionEpoch.current) {
        // Clear only THIS fetch's loading placeholder if the user switched away mid-load.
        setConversations((current) => {
          const existing = current[session.id];
          if (!existing || !existing.loading || existing.loadingEpoch !== epoch) return current;
          const next = { ...current };
          delete next[session.id];
          return next;
        });
        return;
      }
      updateConversation(session.id, item => ({ ...item, loading: false, loadingEpoch: undefined, error: "Could not load that conversation. Select it again to retry." }));
    }
  }, [updateConversation]);

  // A saved Auto Clip chat can open while its worker is still choosing clips.
  // Update just that conversation when the reply lands, never the user's draft.
  const pendingSession = active && activeConversation?.activityPending ? activeConversation.sessionId : undefined;
  useEffect(() => {
    if (!pendingSession || !activeKey) return;
    const controller = new AbortController();
    let timer: number;
    const checkReply = async () => {
      try {
        const response = await fetch(`${API_ROOT}/agent/codex/sessions/${encodeURIComponent(pendingSession)}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 404) {
          updateConversation(activeKey, item => ({ ...item, activityPending: false, error: "This conversation is no longer available." }));
          return;
        }
        if (response.ok) {
          const payload = await response.json() as SessionPayload;
          if (!controller.signal.aborted && !payload.activity_pending) {
            updateConversation(activeKey, item => item.sessionId === pendingSession && item.activityPending
              ? { ...item, activityPending: false, items: messagesFromPayload(payload), updatedAt: payload.updated_at,
                  contextTokens: payload.context_tokens ?? item.contextTokens }
              : item);
            return;
          }
        }
      } catch { /* A local server restart can briefly interrupt a read. */ }
      if (!controller.signal.aborted) timer = window.setTimeout(checkReply, 3000);
    };
    timer = window.setTimeout(checkReply, 2000);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [pendingSession, activeKey, updateConversation]);

  useEffect(() => {
    const onPreference = (event: Event) => {
      const detail = (event as CustomEvent<{ key?: string; value?: string }>).detail;
      if (!detail?.value) return;
      if (detail.key === "model" && isOfferedAgentModel(upgradeAgentModel(detail.value))) setModel(upgradeAgentModel(detail.value));
      if (detail.key === "thinking") setThinking(detail.value);
    };
    window.addEventListener("stanley-codex-preference", onPreference);
    return () => window.removeEventListener("stanley-codex-preference", onPreference);
  }, []);

  useEffect(() => {
    if (active) void refreshStatus();
  }, [active, refreshStatus]);

  useEffect(() => {
    if (!active || (!connectionIssue && !authNeeded)) return;
    // Retry only the read-only status check, never a partially executed edit.
    const check = () => { void refreshStatus(); };
    const timer = window.setInterval(check, 15_000);
    window.addEventListener("online", check);
    window.addEventListener("focus", check);
    return () => { window.clearInterval(timer); window.removeEventListener("online", check); window.removeEventListener("focus", check); };
  }, [active, connectionIssue, authNeeded, refreshStatus]);

  // "Find a moment" opens a separate draft. Keep the old conversation intact,
  // and never attach the import to a different chat or the manual editor.
  useEffect(() => {
    if (!inline || !open || !profileId || !studioImport || importDraft?.jobId === studioImport.id) return;
    setImportDraft({ jobId: studioImport.id, key: createDraft(profileId, brandTemplateId) });
  }, [inline, open, studioImport?.id, importDraft?.jobId, profileId, brandTemplateId, createDraft]);

  // When opening the floating AI popup inside a clip, default to a clean
  // conversation scoped to that clip rather than dropping into an older Studio
  // chat for a different clip. Preserve any unsent Studio draft or active turn.
  useEffect(() => {
    if (!open || inline || !editorClip?.id || !profileId) {
      if (inline) lastEditorClipIdRef.current = null;
      return;
    }
    if (lastEditorClipIdRef.current === editorClip.id) return;
    lastEditorClipIdRef.current = editorClip.id;
    const current = activeKey ? conversationsRef.current[activeKey] : undefined;
    const currentInput = (activeKey ? draftInputsRef.current[activeKey] : "") ?? current?.input ?? "";
    if (current && (current.busy || currentInput.trim())) return;
    const existingClipKey = clipDraftKeysRef.current[editorClip.id];
    if (existingClipKey && conversationsRef.current[existingClipKey]) {
      setActiveKey(existingClipKey);
      return;
    }
    const clipProfileId = editorClip.profileId || profileId;
    const key = createDraft(clipProfileId, brandTemplateId);
    clipDraftKeysRef.current[editorClip.id] = key;
  }, [activeKey, brandTemplateId, createDraft, editorClip?.id, editorClip?.profileId, inline, open, profileId]);

  useEffect(() => {
    if (!active || !profileId) return;
    let cancelled = false;
    const epoch = selectionEpoch.current;
    const hasDraftText = (conv?: ChatConversation) => Boolean(conv && ((draftInputsRef.current[conv.key] ?? conv.input) || "").length);
    void (async () => {
      const currentKey = activeKeyRef.current;
      const selected = currentKey ? conversationsRef.current[currentKey] : undefined;
      if (selected?.profileId === profileId && (selected.sessionId || selected.items.length || hasDraftText(selected) || selected.busy || selected.pinnedDraft)) {
        // Keep the list fresh, but never restore a different conversation over
        // a user's selection just because a background update rerendered App.
        void refreshSessions();
        return;
      }
      const list = await refreshSessions();
      if (cancelled || epoch !== selectionEpoch.current) return;
      // In the floating editor popup, stay on the clip's clean chat; Studio
      // conversations remain available via the History button.
      if (!inline && editorClip?.id) return;
      const latestKey = activeKeyRef.current;
      const current = latestKey ? conversationsRef.current[latestKey] : undefined;
      if (current?.profileId === profileId) {
        if (current.sessionId || current.items.length || hasDraftText(current) || current.busy || current.pinnedDraft) return;
        const recent = list.find((session) => session.profile_id === profileId);
        if (recent) await loadSession(recent);
        return;
      }
      const inMemory = Object.values(conversationsRef.current)
        .filter((item) => item.profileId === profileId && !item.loading)
        .sort((left, right) => right.updatedAt.localeCompare(left.updatedAt))[0];
      if (inMemory) {
        setActiveKey(inMemory.key);
        return;
      }
      const recent = list.find((session) => session.profile_id === profileId);
      if (recent) await loadSession(recent);
      else createDraft(profileId, brandTemplateId);
    })();
    return () => { cancelled = true; };
  }, [active, brandTemplateId, createDraft, editorClip?.id, inline, loadSession, profileId, refreshSessions]);

  useEffect(() => {
    const container = messagesRef.current;
    const switched = lastScrolledKeyRef.current !== activeKey;
    lastScrolledKeyRef.current = activeKey;
    const nearBottom = !container || (container.scrollHeight - container.scrollTop - container.clientHeight < 120);
    if (switched || nearBottom) {
      endRef.current?.scrollIntoView?.({ block: "nearest" });
    }
  }, [activeConversation?.items, activeConversation?.busy, activeKey]);

  const deleteSession = useCallback(async (session: ChatSessionSummary) => {
    const response = await fetch(`${API_ROOT}/agent/codex/sessions/${encodeURIComponent(session.id)}`, { method: "DELETE" }).catch(() => null);
    if (!response || !response.ok) {
      const detail = response ? await response.json().catch(() => ({})) : {};
      const msg = (detail as { detail?: string }).detail ?? "Could not delete that conversation.";
      if (activeKeyRef.current) updateConversation(activeKeyRef.current, (current) => ({ ...current, error: msg }));
      return;
    }
    for (const [k, item] of Object.entries(conversationsRef.current)) {
      if (item.sessionId === session.id || item.key === session.id) {
        streamControllersRef.current.get(k)?.abort();
        streamControllersRef.current.delete(k);
      }
    }
    setConversations((current) => Object.fromEntries(
      Object.entries(current).filter(([, item]) => item.sessionId !== session.id && item.key !== session.id),
    ));
    const currentKey = activeKeyRef.current;
    const currentConv = currentKey ? conversationsRef.current[currentKey] : undefined;
    if (currentConv?.sessionId === session.id || currentKey === session.id) {
      createDraft(session.profile_id, session.template_id ?? undefined);
    }
    await refreshSessions();
  }, [createDraft, refreshSessions, updateConversation]);

  const send = useCallback(async (event?: FormEvent) => {
    event?.preventDefault();
    const key = activeKey;
    const conversation = key ? conversationsRef.current[key] : undefined;
    const rawInput = key ? (draftInputsRef.current[key] ?? conversation?.input ?? "") : "";
    const text = rawInput.trim();
    const editorBlocked = editorBusy || Boolean(editorError) || (Boolean(editorClip?.profileId) && conversation?.profileId !== editorClip?.profileId);
    if (!canSend || editorBlocked || !key || !conversation || !text || conversation.busy || conversation.loading || sendingRef.current.has(key)) return;
    sendingRef.current.add(key);
    const streamController = new AbortController();
    streamControllersRef.current.set(key, streamController);
    let context: EditorChatContext | undefined;
    let submitted = false;
    let pendingDelta = "";
    let deltaRaf: number | null = null;
    const flushPendingDelta = () => {
      if (deltaRaf !== null) { window.cancelAnimationFrame(deltaRaf); deltaRaf = null; }
      if (!pendingDelta) return;
      const chunk = pendingDelta;
      pendingDelta = "";
      updateConversation(key, (current) => {
        const last = current.items[current.items.length - 1];
        const items = last?.kind === "text"
          ? [...current.items.slice(0, -1), { kind: "text" as const, text: last.text + chunk }]
          : [...current.items, { kind: "text" as const, text: chunk }];
        return { ...current, items };
      });
    };
    const restoreDraft = (value: string) => {
      setDraftInputs((prev) => (prev[key] ? prev : { ...prev, [key]: value }));
      updateConversation(key, (current) => ({ ...current, input: current.input || value }));
    };
    try {
      if (editorClip && status?.editor_context_supported !== true) throw new Error("Restart Clipzzz’s background server to enable linked editor chat. No edit was sent.");
      if (beforeSend) {
        updateConversation(key, (current) => ({ ...current, busy: true, progress: undefined, error: null }));
        context = await beforeSend(conversation.profileId);
      }
      setDraftInputs((prev) => ({ ...prev, [key]: "" }));
      updateConversation(key, (current) => ({
        ...current,
        input: "",
        error: null,
        busy: true,
        progress: undefined,
        title: current.title === "New conversation" ? text.slice(0, 80) : current.title,
        items: [...current.items, { kind: "user", text }],
        updatedAt: new Date().toISOString(),
      }));
      submitted = true;
      const response = await fetch(`${API_ROOT}/agent/codex/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: streamController.signal,
        body: JSON.stringify({
          profile_id: conversation.profileId,
          template_id: conversation.templateId,
          message: text,
          session_id: conversation.sessionId,
          model,
          ...(effectiveThinking ? { thinking: effectiveThinking } : {}),
          ...(context ? { editor_context: context } : {}),
          ...(attachedVideo && !context ? { import_job_id: attachedVideo.id } : {}),
        }),
      });
      if (!response.ok || !response.body) {
        const detail = await response.json().catch(() => ({}));
        restoreDraft(text);
        throw new Error((detail as { detail?: string }).detail ?? `Chat failed (${response.status})`);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let sawEdit = false;
      const processFrame = (frame: string) => {
        const line = frame.split(/\r?\n/).find((entry) => entry.startsWith("data: "));
        if (!line) return;
        let payload: Record<string, unknown>;
        try { payload = JSON.parse(line.slice(6)); } catch { return; }
        if (payload.type === "text" && typeof payload.delta === "string") {
          pendingDelta += payload.delta;
          if (deltaRaf === null) {
            deltaRaf = window.requestAnimationFrame(() => {
              deltaRaf = null;
              flushPendingDelta();
            });
          }
          return;
        }
        flushPendingDelta();
        if (payload.type === "session" && typeof payload.session_id === "string") {
          const serverId = payload.session_id;
          updateConversation(key, (current) => ({ ...current, sessionId: serverId }));
          setSessions((current) => {
            const summary: ChatSessionSummary = {
              id: serverId,
              profile_id: conversation.profileId,
              template_id: conversation.templateId,
              title: text.slice(0, 80),
              model,
              updated_at: new Date().toISOString(),
            };
            return [summary, ...current.filter((item) => item.id !== serverId)];
          });
        } else if (payload.type === "tool" && typeof payload.name === "string") {
          const name = payload.name;
          if (["create_clip", "update_clip_timeline", "queue_draft_export", "queue_visual_framing", "queue_astra_framing"].includes(name)) sawEdit = true;
          onToolEvent?.(name, "start", context);
          updateConversation(key, (current) => ({ ...current, items: [...current.items, { kind: "tool", name, done: false, jobId: toolJobId(payload.input) }] }));
        } else if (payload.type === "tool_done" && typeof payload.name === "string") {
          const name = payload.name;
          onToolEvent?.(name, "done", context);
          updateConversation(key, (current) => {
            const index = [...current.items].reverse().findIndex((item) => item.kind === "tool" && !item.done && item.name === name);
            if (index < 0) return current;
            const target = current.items.length - 1 - index;
            return { ...current, items: current.items.map((item, position) => (position === target && item.kind === "tool" ? { ...item, done: true } : item)) };
          });
        } else if (payload.type === "status" && typeof payload.message === "string") {
          updateConversation(key, (current) => ({ ...current, progress: payload.message as string, progressLevel: payload.level === "warning" ? "warning" : undefined }));
        } else if (payload.type === "done") {
          if (typeof payload.context_tokens === "number" && payload.context_tokens > 0) {
            const ctx = payload.context_tokens;
            updateConversation(key, (current) => ({ ...current, contextTokens: ctx }));
          }
        } else if (payload.type === "error" && typeof payload.message === "string") {
          if (payload.retryable === true) restoreDraft(text);
          updateConversation(key, (current) => ({
            ...current,
            error: payload.message as string,
            progress: undefined,
            input: payload.retryable === true && !current.input ? text : current.input,
          }));
          void refreshStatus();
        }
      };
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? "";
        for (const frame of frames) processFrame(frame);
      }
      buffer += decoder.decode();
      if (buffer.trim()) {
        for (const frame of buffer.split(/\r?\n\r?\n/)) processFrame(frame);
      }
      flushPendingDelta();
      if (sawEdit) await onActivity();
      await refreshSessions();
    } catch (caught) {
      flushPendingDelta();
      if (!streamController.signal.aborted) {
        updateConversation(key, (current) => ({ ...current, error: caught instanceof Error ? caught.message : "Chat failed." }));
      }
    } finally {
      flushPendingDelta();
      streamControllersRef.current.delete(key);
      if (submitted || context) {
        try { await onTurnComplete?.(context); } catch { /* parent reports reload failures without replaying the request */ }
      }
      sendingRef.current.delete(key);
      updateConversation(key, (current) => ({
        ...current,
        busy: false,
        items: current.items.some((item) => item.kind === "tool" && !item.done)
          ? current.items.map((item) => (item.kind === "tool" && !item.done ? { ...item, done: true } : item))
          : current.items,
        updatedAt: new Date().toISOString(),
      }));
    }
  }, [activeKey, attachedVideo, beforeSend, canSend, editorClip, effectiveThinking, model, onActivity, onToolEvent, onTurnComplete, refreshSessions, refreshStatus, status?.editor_context_supported, updateConversation]);

  const historyEntries = useMemo(() => {
    const entries: HistoryEntry[] = sessions.map((session) => {
      const runtime = Object.values(conversations).find((item) => item.sessionId === session.id || item.key === session.id);
      return { ...session, conversationKey: runtime?.key ?? session.id, busy: runtime?.busy };
    });
    for (const conversation of Object.values(conversations)) {
      const alreadyListed = entries.some((entry) => entry.id === conversation.sessionId || entry.conversationKey === conversation.key);
      if (alreadyListed || (!conversation.items.length && !conversation.busy)) continue;
      entries.push({
        id: conversation.sessionId ?? conversation.key,
        conversationKey: conversation.key,
        profile_id: conversation.profileId,
        template_id: conversation.templateId,
        title: conversation.title,
        model,
        updated_at: conversation.updatedAt,
        localOnly: !conversation.sessionId,
        busy: conversation.busy,
      });
    }
    return entries.sort((left, right) => right.updated_at.localeCompare(left.updated_at));
  }, [conversations, model, sessions]);

  const sessionGroups = useMemo(() => {
    const targetProfiles = scopeHistoryToProfile && profileId
      ? profiles.filter((profile) => profile.id === profileId)
      : profiles;
    return targetProfiles.map((profile) => {
      const profileEntries = historyEntries.filter((entry) => entry.profile_id === profile.id);
      const templateGroups = templates
        .filter((template) => template.profileId === profile.id)
        .map((template) => ({ template, entries: profileEntries.filter((entry) => entry.template_id === template.id) }))
        .filter((group) => group.entries.length);
      const unassigned = profileEntries.filter((entry) => !entry.template_id || !templates.some((template) => template.id === entry.template_id));
      return { profile, templateGroups, unassigned, count: profileEntries.length };
    }).sort((left, right) => Number(right.profile.id === profileId) - Number(left.profile.id === profileId));
  }, [historyEntries, profileId, profiles, scopeHistoryToProfile, templates]);
  const visibleHistoryCount = useMemo(
    () => (scopeHistoryToProfile ? sessionGroups.reduce((sum, group) => sum + group.count, 0) : historyEntries.length),
    [historyEntries.length, scopeHistoryToProfile, sessionGroups],
  );
  const scopedTimeGroups = useMemo(() => {
    if (!scopeHistoryToProfile) return [];
    const q = historyQuery.trim().toLocaleLowerCase();
    const list = historyEntries
      .filter((entry) => !profileId || entry.profile_id === profileId)
      .filter((entry) => !q || entry.title.toLocaleLowerCase().includes(q));
    const now = Date.now();
    const dayMs = 24 * 60 * 60 * 1000;
    const buckets: Array<{ label: string; entries: HistoryEntry[] }> = [
      { label: "Today", entries: [] },
      { label: "This week", entries: [] },
      { label: "Earlier", entries: [] },
    ];
    for (const entry of list) {
      const ts = entry.updated_at ? Date.parse(entry.updated_at) : NaN;
      const age = Number.isFinite(ts) ? now - ts : Infinity;
      if (entry.busy || age < dayMs) buckets[0].entries.push(entry);
      else if (age < dayMs * 7) buckets[1].entries.push(entry);
      else buckets[2].entries.push(entry);
    }
    return buckets.filter((bucket) => bucket.entries.length > 0);
  }, [historyEntries, historyQuery, profileId, scopeHistoryToProfile]);

  const openHistoryEntry = useCallback((entry: HistoryEntry) => {
    const runtime = conversationsRef.current[entry.conversationKey];
    if (!inline || historyOverlay) setHistoryOpen(false);
    if (runtime) {
      if (runtime.loading || (runtime.error && !runtime.items.length)) { void loadSession(entry); return; }
      selectionEpoch.current++;
      setActiveKey(runtime.key);
      onProfileChange?.(runtime.profileId);
      return;
    }
    void loadSession(entry);
  }, [historyOverlay, inline, loadSession, onProfileChange]);

  const shell = inline
    ? { className: "codex-inline", aria: {} as Record<string, unknown> }
    : {
        className: `agent-drawer codex-drawer ${open ? "open" : ""}`,
        aria: { "aria-hidden": !open, role: open ? ("dialog" as const) : undefined },
      };

  const items = activeConversation?.items ?? [];
  const groupedItems = useMemo(() => groupChatItems(items), [items]);
  const busy = activeConversation?.busy ?? false;
  const error = activeConversation?.error ?? null;
  const input = (activeKey ? draftInputs[activeKey] : undefined) ?? activeConversation?.input ?? "";
  const contextTokens = activeConversation?.contextTokens ?? 0;
  const userMessageCount = items.reduce((count, item) => count + (item.kind === "user" ? 1 : 0), 0);
  const showFreshChatOffer = !busy && !activeConversation?.activityPending && (contextTokens >= 60_000 || userMessageCount >= 6);

  const continueInFreshChat = useCallback(() => {
    if (!activeConversation) return;
    const handoff = buildFreshChatHandoff(activeConversation);
    const nextKey = createDraft(activeConversation.profileId, activeConversation.templateId ?? brandTemplateId);
    setDraftInputs((prev) => ({ ...prev, [nextKey]: handoff }));
    updateConversation(nextKey, (current) => ({
      ...current,
      input: handoff,
      updatedAt: new Date().toISOString(),
    }));
  }, [activeConversation, brandTemplateId, createDraft, updateConversation]);

  return (
    <div aria-label="Codex editor" className={shell.className} {...shell.aria}>
      <div className={`agent-header${headerStart ? " has-custom-header" : ""}`}>
        {headerStart ? (
          <div className="codex-header-slot">{headerStart}</div>
        ) : (
          <div><span><Sparkles size={16} /></span><div><strong>{model.startsWith("claude") ? "Claude editor" : "Codex editor"}</strong><small>Editing {profileName} with {agentModelLabel(model, agentModels)}{model.startsWith("claude") ? " · your Claude plan" : status?.engine === "chatgpt" ? " · your ChatGPT plan" : ""}</small></div></div>
        )}
        <div className="codex-header-controls">
          <button
            aria-label="Conversation history"
            aria-pressed={historyOpen}
            className={historyOverlay ? "studio-header-btn" : "icon-button"}
            onClick={() => setHistoryOpen((current) => !current)}
            title="Conversations"
            type="button"
          >
            <History size={15} />
            {historyOverlay && <span>Chats</span>}
          </button>
          <button
            aria-label="New conversation"
            className={historyOverlay ? "studio-header-btn" : "icon-button"}
            onClick={() => { if (profileId) createDraft(profileId, brandTemplateId); if (historyOverlay) setHistoryOpen(false); }}
            title="New conversation"
            type="button"
          >
            <Plus size={15} />
            {historyOverlay && <span>New</span>}
          </button>
          {headerActions}
          {!inline && <button aria-label="Close Codex editor" className="icon-button" onClick={onClose} type="button"><X size={17} /></button>}
        </div>
      </div>

      {editorClip && <div className="editor-agent-context">
        <strong title={editorClip.title}>Linked clip: {editorClip.title}</strong>
        <small>Playhead {editorClip.clipTime.toFixed(1)}s · {editorClip.selectedSceneCount ? `${editorClip.selectedSceneCount} selected scene(s)` : "Whole clip"} · Live edits on</small>
        {status && !status.editor_context_supported && <small role="alert">Restart Clipzzz’s background server to enable linked editor chat. Your message will stay here.</small>}
        {editorClip.profileId && activeConversation?.profileId !== editorClip.profileId && <button className="secondary-button" onClick={() => {
          const targetProfile = editorClip.profileId;
          if (!targetProfile) return;
          onProfileChange?.(targetProfile);
          const existingClipKey = clipDraftKeysRef.current[editorClip.id];
          if (existingClipKey && conversationsRef.current[existingClipKey]?.profileId === targetProfile) {
            setActiveKey(existingClipKey);
          } else {
            const key = createDraft(targetProfile, brandTemplateId);
            clipDraftKeysRef.current[editorClip.id] = key;
          }
        }} type="button">Use this clip’s show chat</button>}
        {editorBusy && <small role="status">AI editing · playback is available; manual changes resume when it finishes.</small>}
        {editorError && <div role="alert"><span>{editorError}</span><button className="secondary-button" onClick={onRetryEditor} type="button">Retry loading AI changes</button></div>}
      </div>}

      {connectionIssue && <div className="codex-connect-card" role="status">
        <strong><CircleAlert size={13} /> Connection interrupted—not a sign-out</strong>
        <small>{connectionIssue}</small>
        <small>Your chats and draft are kept. You can keep typing while Clipzzz reconnects.</small>
        <button className="secondary-button" onClick={() => void refreshStatus()} type="button">Retry connection</button>
      </div>}

      {authNeeded && !connectionIssue && !independentProvider && !model.startsWith("claude") && (
        <div className="codex-connect-card">
          <strong><CircleAlert size={13} /> Connect Codex to your ChatGPT plan</strong>
          <small>{status?.hint ?? "No API key is needed."}</small>
          <div className="codex-connect-actions">
            <button className="secondary-button" onClick={async () => {
              try {
                const response = await fetch(`${API_ROOT}/agent/codex/connect`, { method: "POST" });
                const payload = await response.json().catch(() => ({}));
                setConnectNote(response.ok
                  ? "A sign-in window opened. Finish in the browser, then check the connection here."
                  : (payload as { detail?: string }).detail ?? "Could not open the sign-in window.");
              } catch { setConnectNote("Could not reach the app backend."); }
            }} type="button">Open ChatGPT sign-in</button>
            <button className="primary-button" onClick={async () => {
              const updated = await refreshStatus();
              setConnectNote(!updated || updated.auth_state === "unavailable" ? null : updated.configured ? "Connected — Codex is ready." : "Not connected yet. Finish the browser sign-in, then try again.");
            }} type="button">Check connection</button>
          </div>
          {connectNote && <small>{connectNote}</small>}
        </div>
      )}

      <div className={`codex-chat-body${historyOpen ? " history-open" : ""}${historyOverlay ? " history-overlay" : ""}`}>
        <div className="codex-chat-main">
          <div aria-live="polite" className="agent-messages" ref={messagesRef}>
            {activeConversation?.loading && <div className="codex-tool-chip" role="status"><LoaderCircle className="spin" size={12} /><span>Loading conversation… Other clips keep processing.</span></div>}
            {items.length === 0 && !activeConversation?.loading && (
              <div className="agent-empty">
                <Sparkles size={20} />
                <strong>Tell the AI what you added or want edited.</strong>
                <p>Start several chats and switch between them while edits continue. Source camera cuts are detected frame by frame, while speaker labels help keep the right person framed.</p>
              </div>
            )}
            {groupedItems.map((item, index) => {
              if (item.kind === "activity") return <div className="codex-activity" key={index}><Sparkles aria-hidden="true" size={14} /><span>{item.text}</span></div>;
              if (item.kind === "user") return <div className="agent-message codex-user" key={index}><span>You</span><p>{item.text}</p></div>;
              if (item.kind === "tool") return <div className="codex-tool-chip" key={index}>{item.done ? <Check size={12} /> : <LoaderCircle className="spin" size={12} />}<Wrench size={12} /><span>{TOOL_LABELS[item.name] ?? item.name}{(item.count ?? 1) > 1 ? ` · ${item.count} checks` : ""}</span></div>;
              return <div className="agent-message codex-assistant" key={index}><span><Sparkles size={11} /> {isLocalModel ? "Local AI" : isGeminiModel ? "Gemini" : isGrokModel ? "Grok" : model.startsWith("claude") ? "Claude" : "Codex"}</span><ChatText text={item.text} /></div>;
            })}
            {activeConversation?.activityPending && <div className="codex-tool-chip" role="status"><LoaderCircle className="spin" size={12} /><span>Finding moments…</span></div>}
            {busy && items[items.length - 1]?.kind === "user" && <div className="codex-tool-chip"><LoaderCircle className="spin" size={12} /><span>Thinking…</span></div>}
            {activeConversation?.progress && <div className={`codex-tool-chip${activeConversation.progressLevel === "warning" ? " codex-review-warning" : ""}`} role="status">{activeConversation.progressLevel === "warning" ? <CircleAlert size={12} /> : busy ? <LoaderCircle className="spin" size={12} /> : <Check size={12} />}<span>{activeConversation.progress}</span></div>}
            {error && <div className="agent-message codex-error"><span><CircleAlert size={11} /> Error</span><ChatFailure message={error} /></div>}
            <div aria-hidden="true" className="agent-message-end" ref={endRef} />
          </div>

          <form className="agent-composer" data-tour="ai-composer" onSubmit={(event) => void send(event)}>
            {attachedVideo && <div className="codex-context-strip studio-import-source">
              <span className="codex-ctx-pill" role="status" title={attachedVideo.name}>
                {attachedVideo.status === "completed" ? "Attached" : attachedVideo.status === "failed" || attachedVideo.status === "cancelled"
                  ? "Check Activity" : attachedVideo.status === "paused" ? "Paused" : "Transcribing"} · {attachedVideo.name}
              </span>
              <button aria-label="Detach video" title="Detach video" className="codex-fresh-chat-btn" disabled={busy} onClick={() => setImportDraft({ jobId: attachedVideo.id, key: "" })} type="button"><X size={13} /></button>
            </div>}
            {(contextTokens > 0 || showFreshChatOffer) && (
              <div className="codex-context-strip">
                {contextTokens > 0 && (
                  <span
                    className={`codex-ctx-pill${contextTokens >= 120_000 ? " is-warn" : ""}`}
                    title={contextTokens >= 120_000
                      ? "Long chat context — continuing in a fresh chat can save usage and keep answers sharp."
                      : "Current conversation context sent to the model."}
                  >
                    {formatContextTokens(contextTokens)} ctx
                  </span>
                )}
                {showFreshChatOffer && (
                  <button
                    className="codex-fresh-chat-btn"
                    onClick={continueInFreshChat}
                    title="Start a clean chat pre-filled with a short summary of this thread"
                    type="button"
                  >
                    Continue in fresh chat
                  </button>
                )}
              </div>
            )}
            <textarea
              disabled={busy || activeConversation?.loading || !activeConversation}
              onChange={(event) => {
                const value = event.currentTarget.value;
                if (activeKey) setDraftInputs((prev) => ({ ...prev, [activeKey]: value }));
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(); }
              }}
              placeholder={connectionIssue && !independentProvider ? "Keep drafting here while the connection recovers…" : providerReady ? `Message ${isLocalModel ? "local AI" : isGeminiModel ? "Gemini" : isGrokModel ? "Grok" : model.startsWith("claude") ? "Claude" : "Codex"} about ${profileName}…` : "Write your message here; connect an AI provider to send"}
              rows={3}
              value={input}
            />
            <div className="agent-composer-meta">
              <ModelPicker
                ariaLabel="Studio clipping model"
                className="codex-model-picker-host"
                disabled={busy}
                models={modelChoices(agentModels.models, model)}
                onChange={(nextModel) => { setModel(nextModel); saveCodexPreference("model", nextModel); }}
                onOpen={() => void loadAgentModels()}
                placement="up"
                value={model}
              />
              {effortSpec.options.length > 0 && (
                <label className="codex-model-picker"><ChevronDown size={12} /><select aria-label="Thinking level" disabled={busy} onChange={(event) => { setThinking(event.target.value); saveCodexPreference("thinking", event.target.value); }} value={effectiveThinking}>{effortSpec.options.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}</select></label>
              )}
              <button className="primary-button" disabled={busy || activeConversation?.loading || editorBusy || Boolean(editorError) || (Boolean(editorClip?.profileId) && activeConversation?.profileId !== editorClip?.profileId) || !input.trim() || !canSend} type="submit">{busy ? <LoaderCircle className="spin" size={14} /> : <Send size={14} />} Send</button>
            </div>
          </form>
        </div>

        {historyOpen && historyOverlay && (
          <div aria-hidden="true" className="codex-history-backdrop" onClick={() => setHistoryOpen(false)} />
        )}
        {historyOpen && <aside aria-label="Conversation history" className={`codex-history-sidebar${scopeHistoryToProfile ? " is-scoped" : ""}`}>
          <header>
            <div className="codex-history-title-row">
              <strong>{scopeHistoryToProfile ? profileName : "Chats"}</strong>
              {scopeHistoryToProfile ? (
                <span className="codex-history-count">{visibleHistoryCount}</span>
              ) : (
                <small>{visibleHistoryCount} conversation{visibleHistoryCount === 1 ? "" : "s"}</small>
              )}
            </div>
            <div className="codex-history-header-actions">
              <button
                aria-label="Start another conversation"
                className={scopeHistoryToProfile ? "codex-history-new-btn" : "icon-button"}
                onClick={() => { if (profileId) createDraft(profileId, brandTemplateId); if (historyOverlay) setHistoryOpen(false); }}
                type="button"
              >
                <Plus size={13} />
                {scopeHistoryToProfile && <span>New</span>}
              </button>
              {historyOverlay && (
                <button
                  aria-label="Close conversation history"
                  className="codex-history-close-btn"
                  onClick={() => setHistoryOpen(false)}
                  type="button"
                >
                  <X size={14} />
                </button>
              )}
            </div>
          </header>

          {scopeHistoryToProfile && (
            <label className="codex-history-search">
              <Search size={13} />
              <input
                aria-label="Search chats"
                onChange={(event) => setHistoryQuery(event.target.value)}
                placeholder={`Search ${profileName} chats…`}
                type="search"
                value={historyQuery}
              />
            </label>
          )}

          <div className="codex-history-scroll">
            {scopeHistoryToProfile ? (
              scopedTimeGroups.length ? (
                scopedTimeGroups.map((bucket) => (
                  <section className="codex-history-bucket" key={bucket.label}>
                    <h3>{bucket.label}</h3>
                    {bucket.entries.map((entry) => {
                      const active = entry.conversationKey === activeKey;
                      const formattedTime = entry.busy
                        ? "Working now"
                        : formatChatTimestamp(entry.updated_at);
                      return (
                        <div className={`codex-session-row${active ? " active" : ""}`} key={entry.id}>
                          <button onClick={() => openHistoryEntry(entry)} type="button">
                            <span className="codex-session-title">
                              <i aria-hidden="true" className={`codex-session-dot${active ? " is-active" : ""}`} />
                              {entry.busy && <LoaderCircle className="spin" size={11} />}
                              <b>{entry.title}</b>
                            </span>
                            <small>{formattedTime}</small>
                          </button>
                          {!entry.localOnly && !entry.busy && (
                            <button
                              aria-label={`Delete conversation ${entry.title}`}
                              className="icon-button subtle"
                              onClick={() => void deleteSession(entry)}
                              title="Delete chat"
                              type="button"
                            >
                              <Trash2 size={12} />
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </section>
                ))
              ) : (
                <div className="codex-history-empty">
                  <History size={18} />
                  <span>{historyQuery.trim() ? `No chats match “${historyQuery.trim()}”.` : `No ${profileName} chats yet.`}</span>
                </div>
              )
            ) : (
              <>
                {!sessionGroups.length && <div className="codex-history-empty"><History size={18} /><span>Your conversations will be grouped here by show and brand template.</span></div>}
                {sessionGroups.map((group) => <section className="codex-history-profile" key={group.profile.id}>
                  <h3>{group.profile.name}<span>{group.count}</span></h3>
                  {group.count === 0 && <div className="codex-show-empty">
                    <small>No chats yet</small>
                    <button className="link-button" disabled={!onProfileChange && group.profile.id !== profileId} onClick={() => {
                      onProfileChange?.(group.profile.id);
                      createDraft(group.profile.id, group.profile.defaultTemplateId);
                    }} type="button"><Plus size={12} /> Start {group.profile.name} chat</button>
                  </div>}
                  {group.templateGroups.map(({ template, entries }) => <div className="codex-history-template" key={template.id}>
                    <h4><ChevronRight size={11} /> {template.name}</h4>
                    {entries.map((entry) => <div className={`codex-session-row${entry.conversationKey === activeKey ? " active" : ""}`} key={entry.id}>
                      <button onClick={() => openHistoryEntry(entry)} type="button"><span>{entry.busy && <LoaderCircle className="spin" size={11} />}{entry.title}</span><small>{entry.busy ? "Working now" : formatChatTimestamp(entry.updated_at)}</small></button>
                      {!entry.localOnly && !entry.busy && <button aria-label={`Delete conversation ${entry.title}`} className="icon-button subtle" onClick={() => void deleteSession(entry)} type="button"><Trash2 size={12} /></button>}
                    </div>)}
                  </div>)}
                  {group.unassigned.length > 0 && <div className="codex-history-template"><h4><ChevronRight size={11} /> Previous default</h4>{group.unassigned.map((entry) => <div className={`codex-session-row${entry.conversationKey === activeKey ? " active" : ""}`} key={entry.id}><button onClick={() => openHistoryEntry(entry)} type="button"><span>{entry.busy && <LoaderCircle className="spin" size={11} />}{entry.title}</span><small>{entry.busy ? "Working now" : formatChatTimestamp(entry.updated_at, true)}</small></button></div>)}</div>}
                </section>)}
              </>
            )}
          </div>
        </aside>}
      </div>
    </div>
  );
}
