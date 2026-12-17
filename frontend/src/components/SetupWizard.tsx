import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowLeft, ArrowRight, Check, CircleAlert, Cpu, ExternalLink, FolderOpen, HardDrive, LoaderCircle, Palette, RefreshCw, Server, Sparkles, Wand2, X } from "lucide-react";
import { AiTemplateBuilderModal } from "./AiTemplateBuilderModal";
import { saveCodexPreference } from "./CodexChatPanel";
import { DEFAULT_AGENT_MODEL, readSavedAgentModel } from "../lib/agentModels";
import type { FrontierStatus } from "./FrontierAiSettings";
import type { LocalLlmStatus } from "./LocalAiSettings";
import "./SetupWizard.css";

// First-run welcome for people who installed Clipzzz with the installer:
// PC check, link their own AI subscription, their first show, its brand
// template (starting look, AI builder, or the full editor), and how to start.

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
export const OPEN_SETUP_EVENT = "stanley-open-setup";

export function openShowSetup() {
  window.dispatchEvent(new CustomEvent(OPEN_SETUP_EVENT, { detail: { step: "show" } }));
}
const POLL_MS = 2500;

type Look = "podcast" | "stand-up" | "tv-show" | "general";
interface SetupTask { state: "running" | "done" | "failed"; url?: string | null; message?: string }
interface SetupShow { id: string; name: string; look?: Look | null }
export interface SetupStatus {
  offer: boolean;
  completed: boolean;
  pc: { nvidia_gpu: string | null; free_gb: number; enough_space: boolean; min_free_gb?: number };
  folders: { episodes?: string; clips?: string };
  shows?: SetupShow[];
  chatgpt: { connected: boolean | null; task: SetupTask | null };
  claude: { installed: boolean; connected: boolean; plan?: string | null; install_task: SetupTask | null; sign_in_task: SetupTask | null };
}

const LOOKS: Array<{ id: Exclude<Look, "general">; title: string; tag: string; detail: string }> = [
  { id: "podcast", title: "Podcast", tag: "50/50 Split · Cyan", detail: "Two speakers stacked 50/50 (or Fill), crisp cyan karaoke captions." },
  { id: "stand-up", title: "Stand-up comedy", tag: "Stage Follow · Yellow", detail: "Full 9:16 stage follow with punchy yellow pop captions." },
  { id: "tv-show", title: "TV show", tag: "Fill + Fit · Mint", detail: "Cinematic Fill & Fit layouts with bold uppercase mint captions." },
];

async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API_ROOT}/setup/${path}`, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : "Something went wrong. Please try again.");
  return payload as T;
}

/** Open one of Clipzzz's folders. The desktop window opens it in front of itself;
 * the background server is only the fallback (Windows would put that window behind). */
export async function openSetupFolder(which: "episodes" | "clips"): Promise<void> {
  const desktop = (window as unknown as { pywebview?: { api?: { open_folder?: (which: string) => Promise<{ opened?: boolean }> } } }).pywebview?.api;
  if (desktop?.open_folder) {
    try {
      if ((await desktop.open_folder(which))?.opened) return;
    } catch { /* fall back to the server */ }
  }
  await call("open-folder", { which });
}
const openFolder = openSetupFolder;

const STEPS = ["Welcome", "Link your AI", "Your show", "Brand template", "Ready"] as const;

interface SetupWizardCallbacks {
  /** When bootstrap already knows setup should open, show it on the first frame without waiting. */
  initialOffer?: boolean;
  /** A show was made: refresh the app's lists and select it. */
  onShowCreated?: (profileId: string | null) => void;
  /** Open the full brand template editor for this show. */
  onOpenBrandTemplate?: (profileId: string) => void;
  /** Setup finished: refresh bootstrap state so the workspace stays current. */
  onComplete?: () => void;
}

/** Shows the welcome on first start (installer builds) or when Settings asks for it again. */
export function SetupWizardHost({ initialOffer, ...callbacks }: SetupWizardCallbacks) {
  const [open, setOpen] = useState(Boolean(initialOffer));
  const [startAtShow, setStartAtShow] = useState(false);
  useEffect(() => {
    if (initialOffer) setOpen(true);
  }, [initialOffer]);
  useEffect(() => {
    let cancelled = false;
    if (initialOffer === undefined) {
      void call<SetupStatus>("status").then((status) => { if (!cancelled && status.offer) setOpen(true); }).catch(() => undefined);
    }
    const reopen = (event: Event) => {
      setStartAtShow(event instanceof CustomEvent && event.detail?.step === "show");
      setOpen(true);
    };
    window.addEventListener(OPEN_SETUP_EVENT, reopen);
    return () => { cancelled = true; window.removeEventListener(OPEN_SETUP_EVENT, reopen); };
  }, [initialOffer]);
  if (!open) return null;
  return <SetupWizard {...callbacks} startAtShow={startAtShow} onClose={() => setOpen(false)} />;
}

export function SetupWizard({ onClose, onShowCreated, onOpenBrandTemplate, onComplete, startAtShow }: SetupWizardCallbacks & { onClose: () => void; startAtShow?: boolean }) {
  const [step, setStep] = useState(startAtShow ? 2 : 0);
  const [status, setStatus] = useState<SetupStatus | null>(null);
  const [frontier, setFrontier] = useState<FrontierStatus | null>(null);
  const [localLlm, setLocalLlm] = useState<LocalLlmStatus | null>(null);
  const [geminiInstalling, setGeminiInstalling] = useState(false);
  const [frontierSigningIn, setFrontierSigningIn] = useState<"gemini" | "grok" | null>(null);
  const [grokKeyOpen, setGrokKeyOpen] = useState(false);
  const [grokKeyValue, setGrokKeyValue] = useState("");
  const [localChecking, setLocalChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showName, setShowName] = useState("");
  const [createdShow, setCreatedShow] = useState<SetupShow | null>(null);
  const [addingAnother, setAddingAnother] = useState(false);
  const [chosenShowId, setChosenShowId] = useState<string | null>(null);
  const [aiBuilderOpen, setAiBuilderOpen] = useState(false);
  const [aiTemplateApplied, setAiTemplateApplied] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);

  const refreshFrontierAndLocal = useCallback(async (force = false) => {
    const [frontierRes, localRes] = await Promise.all([
      fetch(`${API_ROOT}/agent/frontier${force ? "?refresh=1" : ""}`).then((res) => (res.ok ? res.json() : null)).catch(() => null),
      fetch(`${API_ROOT}/agent/local-llm${force ? "?refresh=1" : ""}`).then((res) => (res.ok ? res.json() : null)).catch(() => null),
    ]);
    if (!mounted.current) return;
    if (frontierRes && typeof frontierRes === "object" && "gemini" in frontierRes && "grok" in frontierRes) {
      const nextFrontier = frontierRes as FrontierStatus;
      setFrontier(nextFrontier);
      if (frontierSigningIn === "gemini" && nextFrontier.gemini?.configured) setFrontierSigningIn(null);
      if (frontierSigningIn === "grok" && nextFrontier.grok?.configured) setFrontierSigningIn(null);
    }
    if (localRes && typeof localRes === "object" && Array.isArray((localRes as LocalLlmStatus).models)) {
      setLocalLlm(localRes as LocalLlmStatus);
    }
  }, [frontierSigningIn]);

  const refresh = useCallback(async () => {
    try {
      const next = await call<SetupStatus>("status");
      if (mounted.current) setStatus(next);
    } catch { /* keep the last answer; the next poll retries */ }
  }, []);

  useEffect(() => {
    mounted.current = true;
    let cancelled = false;
    let timer = 0;
    const poll = async () => {
      if (!document.hidden) await refresh();
      if (!cancelled) timer = window.setTimeout(() => void poll(), POLL_MS);
    };
    void poll();
    return () => { cancelled = true; mounted.current = false; window.clearTimeout(timer); };
  }, [refresh]);

  useEffect(() => {
    // Load frontier/local connection status once on mount too so startAtShow knows linked providers.
    void refreshFrontierAndLocal(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (step !== 1) return;
    let cancelled = false;
    let timer = 0;
    const poll = async () => {
      if (!document.hidden) await refreshFrontierAndLocal(Boolean(frontierSigningIn));
      if (!cancelled) timer = window.setTimeout(() => void poll(), POLL_MS);
    };
    void poll();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [step, frontierSigningIn, refreshFrontierAndLocal]);

  const run = async (work: () => Promise<unknown>) => {
    setError(null);
    setBusy(true);
    try { await work(); await refresh(); }
    catch (exc) { setError(exc instanceof Error ? exc.message : String(exc)); }
    finally { setBusy(false); }
  };
  const act = (path: string, body: unknown = {}) => run(() => call(path, body));

  const installGeminiCli = async () => {
    setError(null);
    setGeminiInstalling(true);
    try {
      const res = await fetch(`${API_ROOT}/agent/frontier/install`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "gemini" }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : "Could not install Google Antigravity CLI.");
      if (payload?.status && "gemini" in payload.status) setFrontier(payload.status as FrontierStatus);
      else await refreshFrontierAndLocal(true);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (mounted.current) setGeminiInstalling(false);
    }
  };

  const signInFrontier = async (provider: "gemini" | "grok") => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_ROOT}/agent/frontier/sign-in`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : `Could not start ${provider === "gemini" ? "Google" : "Grok"} sign-in.`);
      setFrontierSigningIn(provider);
      await refreshFrontierAndLocal(true);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const saveGrokKey = async (event: FormEvent) => {
    event.preventDefault();
    if (!grokKeyValue.trim()) return;
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_ROOT}/agent/frontier/api-key`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "grok", api_key: grokKeyValue.trim() }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : "Could not save Grok API key.");
      if (payload?.status && "grok" in payload.status) setFrontier(payload.status as FrontierStatus);
      else await refreshFrontierAndLocal(true);
      setGrokKeyValue("");
      setGrokKeyOpen(false);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  const checkLocalAi = async () => {
    setLocalChecking(true);
    try { await refreshFrontierAndLocal(true); }
    finally { if (mounted.current) setLocalChecking(false); }
  };

  const shows = status?.shows ?? [];
  const show = shows.find((item) => item.id === (chosenShowId ?? createdShow?.id)) ?? shows[shows.length - 1] ?? null;
  const rawLook = show?.look;
  const look: Exclude<Look, "general"> = rawLook === "podcast" || rawLook === "stand-up" || rawLook === "tv-show" ? rawLook : "tv-show";
  const geminiConnected = Boolean(frontier?.gemini?.configured);
  const grokConnected = Boolean(frontier?.grok?.configured);
  const localModels = localLlm?.models ?? [];
  const localConnected = localModels.length > 0;
  const linked = Boolean(status?.chatgpt.connected || status?.claude.connected || geminiConnected || grokConnected || localConnected);

  const createShow = (event: FormEvent) => {
    event.preventDefault();
    if (!showName.trim()) return;
    void run(async () => {
      const made = await call<{ name: string; profile_id: string | null }>("show", { name: showName });
      if (!made.profile_id) throw new Error("That show couldn't be set up. Try a different name.");
      setAddingAnother(false);
      setCreatedShow({ id: made.profile_id, name: made.name });
      setChosenShowId(made.profile_id);
      setShowName("");
      onShowCreated?.(made.profile_id);
      await openFolder("episodes").catch(() => undefined);
    });
  };

  const finish = async (openingTemplates = false) => {
    // Match the default AI editor model to whichever provider they actually linked,
    // without overwriting an already-customised model when adding another show.
    const savedModel = readSavedAgentModel();
    const hasCustomSaved = Boolean(savedModel && savedModel !== DEFAULT_AGENT_MODEL);
    if (!status?.chatgpt.connected && !(startAtShow && hasCustomSaved)) {
      if (status?.claude.connected) saveCodexPreference("model", "claude-opus");
      else if (geminiConnected) saveCodexPreference("model", frontier?.gemini?.models?.[0]?.id || "gemini:gemini-2.5-pro");
      else if (grokConnected) saveCodexPreference("model", frontier?.grok?.models?.[0]?.id || "grok:grok-4");
      else if (localConnected) saveCodexPreference("model", localModels[0].id);
    }
    await call("complete", { completed: true }).catch(() => undefined);
    if (!openingTemplates) onComplete?.();
    onClose();
  };

  const customise = async () => {
    if (!show) return;
    await finish(true);
    onOpenBrandTemplate?.(show.id);
  };

  const nextLabel = step === 0 ? "Let's start" : step === 1 && !linked ? "Skip for now" : "Next";
  const nextBlocked = step === 2 && shows.length === 0;

  return (
    <div className="modal-backdrop setup-wizard-backdrop" role="presentation">
      <div aria-labelledby="setup-wizard-title" aria-modal="true" className="setup-wizard" role="dialog">
        <header>
          <div className="setup-wizard-brand"><Sparkles size={18} /><strong id="setup-wizard-title">Set up Clipzzz</strong></div>
          <ol className="setup-wizard-steps" aria-label="Setup steps">
            {STEPS.map((label, index) => <li aria-current={index === step ? "step" : undefined} className={index < step ? "done" : index === step ? "current" : ""} key={label}>{index < step ? <Check size={11} /> : index + 1}<span>{label}</span></li>)}
          </ol>
          <button aria-label="Finish setup later" className="icon-button subtle" onClick={onClose} title="Finish later" type="button"><X size={16} /></button>
        </header>

        <section className="setup-wizard-body">
          {step === 0 && <>
            <h2>Welcome! Let's get you set up.</h2>
            <p>This takes about five minutes. Clipzzz turns long videos into short, captioned clips for TikTok, Reels and Shorts.</p>
            <h3>Checking your computer</h3>
            {!status ? <Checking label="Checking your computer…" /> : <ul className="sw-checks">
              <CheckRow good={Boolean(status.pc.nvidia_gpu)} icon={<Cpu size={16} />}
                title={status.pc.nvidia_gpu ? `${status.pc.nvidia_gpu} found` : "No NVIDIA graphics card found"}
                detail={status.pc.nvidia_gpu ? "Reading episodes and exporting clips will be quick." : "Everything still works, but reading episodes and exporting clips will be slower."} />
              <CheckRow good={status.pc.enough_space} icon={<HardDrive size={16} />}
                title={`${Math.round(status.pc.free_gb)} GB free`}
                detail={status.pc.enough_space ? "Plenty of room for episodes and clips." : `Free up at least ${status.pc.min_free_gb ?? 30} GB before adding episodes.`} />
            </ul>}
            <p className="sw-note">The first time Clipzzz reads an episode it downloads its speech model (about 1.5 GB), so stay online for that.</p>
          </>}

          {step === 1 && <>
            <h2>Choose your AI editor</h2>
            <p>Use your own subscription — ChatGPT, Claude, Gemini, or Grok — or run a free local model on this PC. <strong>You only need one.</strong></p>
            <div className="sw-ai-cards">
              <AiCard
                title="ChatGPT" plan="Plus or Pro plan"
                connected={status?.chatgpt.connected === true}
                task={status?.chatgpt.task ?? null}
                unknown={status?.chatgpt.connected === null}
                action={{ label: "Sign in with ChatGPT", run: () => void act("chatgpt/sign-in") }}
                onOpenLink={() => void act("open-link", { task: "chatgpt" })}
                busy={busy}
              />
              <AiCard
                title="Claude" plan="Pro or Max plan"
                connected={Boolean(status?.claude.connected)}
                task={status?.claude.installed ? status?.claude.sign_in_task ?? null : status?.claude.install_task ?? null}
                installing={!status?.claude.installed && status?.claude.install_task?.state === "running"}
                action={status?.claude.installed
                  ? { label: "Sign in with Claude", run: () => void act("claude/sign-in") }
                  : { label: "Install Claude (about 1 minute)", run: () => void act("claude/install") }}
                onOpenLink={() => void act("open-link", { task: "claude-login" })}
                busy={busy || !status}
              />
              <div className={`sw-ai-card${geminiConnected ? " connected" : ""}`}>
                <div className="sw-ai-head"><strong>Google Gemini</strong><span>Google plan (Antigravity) or API key</span></div>
                {geminiConnected ? (
                  <p className="sw-good"><Check size={15} /> Connected{frontier?.gemini?.cli?.email ? ` (${frontier.gemini.cli.email})` : ""}</p>
                ) : geminiInstalling ? (
                  <div className="sw-ai-running"><p><LoaderCircle className="spin" size={15} /> Installing Google Antigravity CLI…</p></div>
                ) : frontierSigningIn === "gemini" ? (
                  <div className="sw-ai-running">
                    <p><LoaderCircle className="spin" size={15} /> Finish signing in to Google in your browser.</p>
                    <button className="secondary-button" onClick={() => setFrontierSigningIn(null)} type="button">Cancel</button>
                  </div>
                ) : frontier?.gemini?.cli?.installed ? (
                  <button className="primary-button" disabled={busy} onClick={() => void signInFrontier("gemini")} type="button">Sign in with Google</button>
                ) : (
                  <>
                    <p className="sw-muted">Install Antigravity CLI to sign in with your Google plan, or add a Gemini key later in Settings.</p>
                    <button className="primary-button" disabled={busy} onClick={() => void installGeminiCli()} type="button">Install Gemini CLI</button>
                  </>
                )}
              </div>
              <div className={`sw-ai-card${grokConnected ? " connected" : ""}`}>
                <div className="sw-ai-head"><strong>Grok</strong><span>SuperGrok / X Premium+ or API key</span></div>
                {grokConnected ? (
                  <p className="sw-good"><Check size={15} /> Connected</p>
                ) : frontierSigningIn === "grok" ? (
                  <div className="sw-ai-running">
                    <p><LoaderCircle className="spin" size={15} /> Finish signing in to Grok in your browser.</p>
                    <button className="secondary-button" onClick={() => setFrontierSigningIn(null)} type="button">Cancel</button>
                  </div>
                ) : frontier?.grok?.cli?.installed ? (
                  <button className="primary-button" disabled={busy} onClick={() => void signInFrontier("grok")} type="button">Sign in with Grok</button>
                ) : grokKeyOpen ? (
                  <form className="sw-ai-key-form" onSubmit={(event) => void saveGrokKey(event)}>
                    <input autoFocus disabled={busy} onChange={(event) => setGrokKeyValue(event.target.value)} placeholder="xai-…" type="password" value={grokKeyValue} />
                    <button className="primary-button" disabled={busy || !grokKeyValue.trim()} type="submit">Save</button>
                  </form>
                ) : (
                  <>
                    <p className="sw-muted">Sign in with Grok CLI if installed, or connect with an xAI API key.</p>
                    <button className="primary-button" disabled={busy} onClick={() => setGrokKeyOpen(true)} type="button">Connect Grok</button>
                  </>
                )}
              </div>
              <div className={`sw-ai-card sw-ai-card-wide${localConnected ? " connected" : ""}`}>
                <div className="sw-ai-wide-row">
                  <div className="sw-ai-head">
                    <strong><Server size={15} /> Local AI</strong>
                    <span>Ollama, LM Studio, or any OpenAI-compatible server — 100% free &amp; offline</span>
                  </div>
                  {localConnected ? (
                    <p className="sw-good"><Check size={15} /> Ready ({localModels.length} local model{localModels.length === 1 ? "" : "s"})</p>
                  ) : (
                    <button className="secondary-button" disabled={localChecking} onClick={() => void checkLocalAi()} type="button">
                      {localChecking ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />} Check local AI
                    </button>
                  )}
                </div>
                {!localConnected && <p className="sw-muted">Start Ollama or LM Studio on this PC and click Check, or add a custom URL anytime in Settings → AI &amp; Shows.</p>}
              </div>
            </div>
            {!linked && <p className="sw-note">Not ready to connect one? You can still look around, and link any AI later in Settings → AI &amp; Shows.</p>}
          </>}

          {step === 2 && <>
            <h2>Set up your first show</h2>
            <p>A show is what you clip: a podcast, a comedian, a series. Each show gets its own folder for full episodes and its own brand template.</p>
            {shows.length > 0 && !addingAnother ? (
              // One show is all the setup needs: say so plainly, and keep extra shows optional.
              <div className="sw-show sw-show-done">
                <p className="sw-good"><Check size={16} /> <strong>{createdShow?.name ?? shows[shows.length - 1].name}</strong>&nbsp;is set up.</p>
                <span>{createdShow ? "Its episode folder just opened: put that show's full episodes in there. " : ""}Click <strong>Next</strong> to choose how its clips look.</span>
                <button className="link-button" onClick={() => setAddingAnother(true)} type="button">Add another show (optional)</button>
              </div>
            ) : (
              <form className="sw-show" onSubmit={createShow}>
                <label htmlFor="sw-show-name"><strong>{shows.length ? "Another show's name" : "Show name"}</strong><span>For example "Friday Night Podcast".</span></label>
                <div><input autoFocus disabled={busy} id="sw-show-name" maxLength={60} onChange={(event) => setShowName(event.target.value)} placeholder="Show name" value={showName} /><button className="primary-button" disabled={busy || !showName.trim()} type="submit">Create show</button></div>
              </form>
            )}
            <div className="sw-folder">
              <div><strong>Full episodes</strong><span>One folder per show, with its episodes inside.</span><code>{status?.folders.episodes ?? "…"}</code></div>
              <button className="secondary-button" onClick={() => void run(() => openFolder("episodes"))} type="button"><FolderOpen size={14} /> Open</button>
            </div>
            <div className="sw-folder">
              <div><strong>Finished clips</strong><span>Exported clips appear here, ready to post.</span><code>{status?.folders.clips ?? "…"}</code></div>
              <button className="secondary-button" onClick={() => void run(() => openFolder("clips"))} type="button"><FolderOpen size={14} /> Open</button>
            </div>
            {nextBlocked && <p className="sw-muted">Create a show to continue.</p>}
          </>}

          {step === 3 && show && <>
            <h2>Brand template for {show.name}</h2>
            <p>Pick a ready-made starting style, build one from example reels with AI, or customise everything yourself.</p>
            {shows.length > 1 && <label className="sw-show-pick"><span>Show</span><select onChange={(event) => { setChosenShowId(event.target.value); setAiTemplateApplied(null); }} value={show.id}>{shows.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
            <div className="sw-looks" role="radiogroup" aria-label="Starting look">
              {LOOKS.map((option) => (
                <button aria-checked={!aiTemplateApplied && look === option.id} className={`sw-look look-card-${option.id}${!aiTemplateApplied && look === option.id ? " selected" : ""}`} disabled={busy} key={option.id}
                  onClick={() => { setAiTemplateApplied(null); if (look !== option.id || aiTemplateApplied) void act("look", { profile_id: show.id, look: option.id }); }} role="radio" type="button">
                  <LookPreview look={option.id} />
                  <span className="sw-look-tag">{option.tag}</span>
                  <strong>{option.title}</strong>
                  <span>{option.detail}</span>
                  {!aiTemplateApplied && look === option.id && <Check className="sw-look-tick" size={16} />}
                </button>
              ))}
            </div>
            {aiTemplateApplied && (
              <p className="sw-good sw-ai-applied" role="status"><Check size={15} /> Custom AI template <strong>{aiTemplateApplied}</strong> is ready for {show.name}.</p>
            )}
            <div className="sw-customise">
              <div><strong>Make it yours</strong><span>Drop example reels or screenshots for AI to recreate, or tweak fonts, colours and layout by hand.</span></div>
              <div className="sw-customise-actions">
                <button className="primary-button" disabled={busy} onClick={() => setAiBuilderOpen(true)} type="button"><Wand2 size={14} /> Make a template with examples &amp; AI</button>
                <button className="secondary-button" disabled={busy} onClick={() => void customise()} type="button"><Palette size={14} /> Customise fonts, sizes and layout</button>
              </div>
            </div>
            {aiBuilderOpen && (
              <AiTemplateBuilderModal
                initialProfileId={show.id}
                onClose={() => setAiBuilderOpen(false)}
                onCreated={(created, targetProfile) => {
                  setAiBuilderOpen(false);
                  setAiTemplateApplied(created.name);
                  const targetId = targetProfile?.id || show.id;
                  if (targetProfile?.id && targetProfile.id !== show.id) setChosenShowId(targetProfile.id);
                  void refresh();
                  onShowCreated?.(targetId);
                }}
                profiles={shows.map((item) => ({ id: item.id, name: item.name }))}
              />
            )}
          </>}

          {step === 4 && <>
            <h2>You're ready to make clips</h2>
            <ol className="sw-how">
              <li><strong>Import an episode.</strong> Click <em>Import video</em> at the top right and pick an episode of {show?.name ?? "your show"}.</li>
              <li><strong>Let Clipzzz read it.</strong> It writes the subtitles and finds the moments worth clipping. A long episode takes a while; you can keep working.</li>
              <li><strong>Check and export.</strong> Open a clip, ask the AI editor for changes in plain words, then click <em>Export</em>.</li>
            </ol>
            {!linked && <p className="sw-warning"><CircleAlert size={14} /> No AI is linked yet, so Clipzzz can't pick or edit clips for you. Use Settings → Run setup again when you're ready.</p>}
            <p className="sw-note">You can change the brand template any time with <strong>Brand templates</strong> at the top, and run this setup again from Settings.</p>
          </>}

          {error && <p className="sw-error" role="alert"><CircleAlert size={14} /> {error}</p>}
        </section>

        <footer>
          {step > 0 ? <button className="secondary-button" onClick={() => setStep(step - 1)} type="button"><ArrowLeft size={14} /> Back</button> : <span />}
          {step < STEPS.length - 1
            ? <button className="primary-button" disabled={nextBlocked} onClick={() => { setError(null); setStep(step + 1); }} type="button">{nextLabel} <ArrowRight size={14} /></button>
            : <button className="primary-button" onClick={() => void finish()} type="button">Start clipping <ArrowRight size={14} /></button>}
        </footer>
      </div>
    </div>
  );
}

/** A polished 9:16 mini-reel preview for each starting look. */
function LookPreview({ look }: { look: Exclude<Look, "general"> }) {
  return (
    <span aria-hidden="true" className={`sw-look-preview look-${look}`}>
      {look === "podcast" && (
        <svg className="sw-look-art" viewBox="0 0 100 176" preserveAspectRatio="xMidYMid slice">
          <defs>
            <linearGradient id="swPodTop" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor="#1e1b4b" />
              <stop offset="60%" stopColor="#172554" />
              <stop offset="100%" stopColor="#0c1222" />
            </linearGradient>
            <linearGradient id="swPodBot" x1="1" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#0f2f38" />
              <stop offset="60%" stopColor="#14233b" />
              <stop offset="100%" stopColor="#0a0f1c" />
            </linearGradient>
            <radialGradient id="swPodGlow1" cx="78%" cy="22%" r="48%">
              <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.45" />
              <stop offset="100%" stopColor="#38bdf8" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="swPodGlow2" cx="22%" cy="76%" r="50%">
              <stop offset="0%" stopColor="#a855f7" stopOpacity="0.42" />
              <stop offset="100%" stopColor="#a855f7" stopOpacity="0" />
            </radialGradient>
          </defs>
          {/* Top studio panel */}
          <rect x="0" y="0" width="100" height="87" fill="url(#swPodTop)" />
          <rect x="0" y="0" width="100" height="87" fill="url(#swPodGlow1)" />
          {/* Acoustic wall panels */}
          <g fill="#ffffff" opacity="0.06">
            <rect x="8" y="10" width="12" height="22" rx="2" />
            <rect x="24" y="10" width="12" height="22" rx="2" />
            <rect x="76" y="12" width="14" height="26" rx="2" />
          </g>
          {/* Top host with headphones + boom mic */}
          <circle cx="48" cy="40" r="13" fill="#334155" />
          <path d="M34 40 C34 25, 62 25, 62 40" fill="none" stroke="#59E1FF" strokeWidth="2.8" strokeLinecap="round" />
          <rect x="31" y="36" width="5" height="10" rx="2.5" fill="#7dd3fc" />
          <rect x="60" y="36" width="5" height="10" rx="2.5" fill="#7dd3fc" />
          <path d="M24 87 C26 62, 70 62, 72 87 Z" fill="#1e293b" />
          <path d="M98 70 L68 54" stroke="#64748b" strokeWidth="2.5" strokeLinecap="round" />
          <rect x="61" y="49" width="11" height="7" rx="3.5" transform="rotate(-22 66 52)" fill="#0f172a" stroke="#94a3b8" strokeWidth="1.2" />

          {/* Split divider */}
          <rect x="0" y="87" width="100" height="2" fill="#05070c" />

          {/* Bottom studio panel */}
          <rect x="0" y="89" width="100" height="87" fill="url(#swPodBot)" />
          <rect x="0" y="89" width="100" height="87" fill="url(#swPodGlow2)" />
          {/* Second speaker with headphones + mic */}
          <circle cx="53" cy="130" r="13" fill="#334155" />
          <path d="M39 130 C39 115, 67 115, 67 130" fill="none" stroke="#c084fc" strokeWidth="2.8" strokeLinecap="round" />
          <rect x="36" y="126" width="5" height="10" rx="2.5" fill="#d8b4fe" />
          <rect x="65" y="126" width="5" height="10" rx="2.5" fill="#d8b4fe" />
          <path d="M29 176 C31 151, 75 151, 77 176 Z" fill="#1e293b" />
          <path d="M2 162 L33 145" stroke="#64748b" strokeWidth="2.5" strokeLinecap="round" />
          <rect x="29" y="140" width="11" height="7" rx="3.5" transform="rotate(20 34 143)" fill="#0f172a" stroke="#94a3b8" strokeWidth="1.2" />
          {/* Subtle EQ waveform */}
          <g fill="#59E1FF" opacity="0.55">
            <rect x="78" y="159" width="2.5" height="8" rx="1.2" />
            <rect x="83" y="155" width="2.5" height="12" rx="1.2" />
            <rect x="88" y="161" width="2.5" height="6" rx="1.2" />
          </g>
        </svg>
      )}

      {look === "stand-up" && (
        <svg className="sw-look-art" viewBox="0 0 100 176" preserveAspectRatio="xMidYMid slice">
          <defs>
            <linearGradient id="swStageBg" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#1b0d18" />
              <stop offset="55%" stopColor="#321420" />
              <stop offset="100%" stopColor="#0b0b12" />
            </linearGradient>
            <linearGradient id="swSpotCone" x1="0.5" y1="0" x2="0.5" y2="1">
              <stop offset="0%" stopColor="#FFE14A" stopOpacity="0.48" />
              <stop offset="65%" stopColor="#fb923c" stopOpacity="0.14" />
              <stop offset="100%" stopColor="#fb923c" stopOpacity="0" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="100" height="176" fill="url(#swStageBg)" />
          {/* Comedy club warm brick pattern */}
          <g fill="#7f1d1d" opacity="0.22">
            <rect x="4" y="24" width="18" height="7" rx="1" />
            <rect x="26" y="24" width="18" height="7" rx="1" />
            <rect x="48" y="24" width="18" height="7" rx="1" />
            <rect x="70" y="24" width="22" height="7" rx="1" />
            <rect x="14" y="34" width="18" height="7" rx="1" />
            <rect x="36" y="34" width="18" height="7" rx="1" />
            <rect x="58" y="34" width="18" height="7" rx="1" />
            <rect x="80" y="34" width="16" height="7" rx="1" />
            <rect x="4" y="44" width="18" height="7" rx="1" />
            <rect x="26" y="44" width="18" height="7" rx="1" />
            <rect x="48" y="44" width="18" height="7" rx="1" />
            <rect x="70" y="44" width="22" height="7" rx="1" />
          </g>
          {/* Overhead spotlight beam */}
          <polygon points="34,0 66,0 96,176 4,176" fill="url(#swSpotCone)" />
          <ellipse cx="50" cy="4" rx="16" ry="5" fill="#FFE14A" opacity="0.7" />
          {/* Comedian silhouette + mic stand */}
          <circle cx="50" cy="64" r="14" fill="#1e1b29" stroke="#fde68a" strokeOpacity="0.35" strokeWidth="1.2" />
          <path d="M26 176 L31 96 C32 82, 68 82, 69 96 L74 176 Z" fill="#171421" />
          {/* Mic stand + handheld mic */}
          <line x1="60" y1="84" x2="60" y2="176" stroke="#cbd5e1" strokeWidth="2.2" />
          <circle cx="59" cy="82" r="4.2" fill="#FFE14A" />
          {/* Stage rim bokeh */}
          <circle cx="14" cy="158" r="5" fill="#fb923c" opacity="0.22" />
          <circle cx="88" cy="152" r="6" fill="#FFE14A" opacity="0.18" />
        </svg>
      )}

      {look === "tv-show" && (
        <svg className="sw-look-art" viewBox="0 0 100 176" preserveAspectRatio="xMidYMid slice">
          <defs>
            <linearGradient id="swTvBg" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor="#09202e" />
              <stop offset="50%" stopColor="#133a47" />
              <stop offset="100%" stopColor="#261b14" />
            </linearGradient>
            <radialGradient id="swTvSun" cx="72%" cy="32%" r="48%">
              <stop offset="0%" stopColor="#6EE7B7" stopOpacity="0.45" />
              <stop offset="55%" stopColor="#0ea5e9" stopOpacity="0.18" />
              <stop offset="100%" stopColor="#0ea5e9" stopOpacity="0" />
            </radialGradient>
            <linearGradient id="swTvFlare" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stopColor="#6EE7B7" stopOpacity="0" />
              <stop offset="50%" stopColor="#a7f3d0" stopOpacity="0.55" />
              <stop offset="100%" stopColor="#6EE7B7" stopOpacity="0" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="100" height="176" fill="url(#swTvBg)" />
          <rect x="0" y="0" width="100" height="176" fill="url(#swTvSun)" />
          {/* Atmospheric horizon hills / set background */}
          <path d="M0 102 Q28 84, 58 96 T100 88 L100 176 L0 176 Z" fill="#0d1e2b" opacity="0.72" />
          {/* Anamorphic cinema lens flare */}
          <rect x="8" y="44" width="84" height="2.2" rx="1" fill="url(#swTvFlare)" />
          <circle cx="68" cy="45" r="5" fill="#a7f3d0" opacity="0.35" />
          {/* Two dramatic characters in scene */}
          <circle cx="37" cy="76" r="12" fill="#18293a" stroke="#6EE7B7" strokeOpacity="0.32" strokeWidth="1" />
          <path d="M12 176 L18 102 C20 90, 54 90, 56 102 L60 176 Z" fill="#0f1b28" />
          <circle cx="71" cy="84" r="10" fill="#1e3445" opacity="0.82" />
          <path d="M54 176 L58 108 C60 98, 84 98, 86 108 L92 176 Z" fill="#132433" opacity="0.88" />
          {/* Subtle cinema frame bars cue */}
          <rect x="8" y="10" width="22" height="10" rx="5" fill="#040810" opacity="0.65" />
          <text x="19" y="17.5" textAnchor="middle" fill="#6EE7B7" fontSize="6" fontWeight="800" fontFamily="Arial, sans-serif">9:16</text>
        </svg>
      )}

      <i className="sw-look-scrim" />
      <b className="sw-caption">{look === "tv-show" ? <>SO THEN<br />HE <em>SAID</em></> : <>so then he<br /><em>said</em></>}</b>
    </span>
  );
}

function Checking({ label }: { label: string }) {
  return <p className="sw-checking"><LoaderCircle className="spin" size={15} /> {label}</p>;
}

function CheckRow({ good, icon, title, detail }: { good: boolean; icon: ReactNode; title: string; detail: string }) {
  return <li className={good ? "good" : "warn"}><span className="sw-check-icon">{icon}</span><div><strong>{title}</strong><span>{detail}</span></div>{good ? <Check size={16} /> : <CircleAlert size={16} />}</li>;
}

interface AiCardProps {
  title: string;
  plan: string;
  connected: boolean;
  unknown?: boolean;
  installing?: boolean;
  task: SetupTask | null;
  action: { label: string; run: () => void };
  onOpenLink: () => void;
  busy: boolean;
}

function AiCard({ title, plan, connected, unknown, installing, task, action, onOpenLink, busy }: AiCardProps) {
  const running = task?.state === "running";
  return (
    <div className={`sw-ai-card${connected ? " connected" : ""}`}>
      <div className="sw-ai-head"><strong>{title}</strong><span>{plan}</span></div>
      {connected ? <p className="sw-good"><Check size={15} /> Connected</p>
        : running ? <div className="sw-ai-running">
            <p><LoaderCircle className="spin" size={15} /> {installing ? "Installing Claude…" : "Finish signing in on the page that opened in your browser."}</p>
            {!installing && task?.url && <button className="link-button" onClick={onOpenLink} type="button"><ExternalLink size={13} /> Browser didn't open? Open the sign-in page</button>}
          </div>
        : <>
            {unknown && <p className="sw-muted">Couldn't check yet. Sign in below, or wait a moment.</p>}
            {task?.state === "failed" && <p className="sw-error"><CircleAlert size={14} /> That didn't finish. {task.message ? <small>{task.message}</small> : null} Try again.</p>}
            <button className="primary-button" disabled={busy} onClick={action.run} type="button">{action.label}</button>
          </>}
    </div>
  );
}
