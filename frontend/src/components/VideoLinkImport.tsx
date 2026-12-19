import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, Captions, Check, CircleAlert, Clipboard, Download, FileVideo, Film, HardDrive, Link2, LoaderCircle, MessageSquareText, Minus, ScanFace, X } from "lucide-react";
import { api, ApiError, type VideoLinkMode, type VideoLinkTransfer } from "../api";
import type { ClipTemplate, Profile } from "../types";
import { readSavedAgentModel, useAgentModels } from "../lib/agentModels";
import { modelChoices, saveCodexPreference } from "./CodexChatPanel";
import { ModelPicker } from "./ModelPicker";
import "./VideoLinkImport.css";

const modes = [
  { id: "auto", title: "Clip full show", hint: "Find and edit the best moments", icon: Film, action: "Import & clip" },
  { id: "studio", title: "Find a moment", hint: "Transcribe, then ask in Studio", icon: MessageSquareText, action: "Import to Studio" },
  { id: "auto_reframe", title: "Auto reframe", hint: "Reframe for 9:16 and caption", icon: ScanFace, action: "Import & reframe" },
  { id: "caption", title: "Caption a clip", hint: "Add subtitles without recutting", icon: Captions, action: "Import & caption" },
] as const;

export type LinkResult = Pick<VideoLinkTransfer, "mode" | "profileId" | "sourceId" | "jobId">;
interface Props {
  open: boolean;
  initialUrl?: string;
  statusSlot?: HTMLDivElement | null;
  transferId: string;
  profiles: Profile[];
  templates: ClipTemplate[];
  initialProfileId: string;
  onTransfer: (id: string) => void;
  onOpen: (open: boolean) => void;
  onComplete: (result: LinkResult) => void;
  onLocal: (mode: VideoLinkMode) => void;
  onRefresh: () => void;
}

function bytes(value: number) {
  if (value < 1024 ** 2) return Math.round(value / 1024) + " KB";
  return value >= 1024 ** 3 ? (value / 1024 ** 3).toFixed(2) + " GB" : (value / 1024 ** 2).toFixed(1) + " MB";
}

export default function VideoLinkImport({ open, statusSlot, initialUrl = "", transferId, profiles, templates, initialProfileId, onTransfer, onOpen, onComplete, onLocal, onRefresh }: Props) {
  const [url, setUrl] = useState(initialUrl);
  const [mode, setMode] = useState<VideoLinkMode>("auto");
  const [profileId, setProfileId] = useState(initialProfileId);
  const [template, setTemplate] = useState("");
  const [model, setModel] = useState(readSavedAgentModel);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [transfer, setTransfer] = useState<VideoLinkTransfer>();
  const [disconnected, setDisconnected] = useState(false);
  const [missingId, setMissingId] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const delivered = useRef("");
  const refreshed = useRef("");
  const agentModels = useAgentModels();
  const profile = profiles.find(p => p.id === profileId) ?? profiles[0];
  const choices = templates.filter(t => t.profileId === profile?.id && !t.archived);
  const selected = choices.find(t => t.id === template) ?? choices.find(t => t.id === profile?.defaultTemplateId) ?? choices[0];
  const current = modes.find(item => item.id === mode)!;
  const state = transfer?.state;
  const missing = Boolean(transferId && missingId === transferId);
  const active = Boolean(transferId && !missing && (!state || state === "working" || state === "cancelling" || state === "adding"));
  const duplicate = state === "duplicate";
  const percent = transfer?.total ? Math.min(100, Math.floor(100 * transfer.received / transfer.total)) : null;

  useEffect(() => {
    if (!transferId || !active) return;
    let closed = false;
    let timer: number;
    const poll = async () => {
      try {
        const next = await api.linkStatus(transferId);
        if (closed) return;
        setDisconnected(false);
        setTransfer(next);
        timer = window.setTimeout(poll, 750);
      } catch (cause) {
        if (closed) return;
        if (cause instanceof ApiError && cause.status === 404) {
          // A restarted server can't resume its old transfer. Leave the
          // recovery action on the chip rather than opening over an edit.
          setDisconnected(false);
          setMissingId(transferId);
          setError(cause.message);
          setTransfer(undefined);
          return;
        }
        setDisconnected(true);
        timer = window.setTimeout(poll, 2500);
      }
    };
    void poll();
    return () => { closed = true; window.clearTimeout(timer); };
  }, [active, transferId]);

  // A background download must never pull someone out of an edit.
  useEffect(() => {
    if (!transfer || state !== "completed") return;
    if (!open) {
      if (refreshed.current !== transfer.id) {
        refreshed.current = transfer.id;
        onRefresh();
      }
    } else if (delivered.current !== transfer.id) {
      delivered.current = transfer.id;
      onTransfer("");
      onOpen(false);
      onComplete(transfer);
    }
  }, [transfer, state, open, onComplete, onRefresh, onOpen, onTransfer]);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement;
    (input.current ?? dialog.current)?.focus();
    return () => { if (previous instanceof HTMLElement && previous.isConnected) previous.focus(); };
  }, [open, active, duplicate]);

  function close() {
    if (busy) return;
    if (!active) onTransfer("");
    onOpen(false);
  }

  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
    if (event.key !== "Tab" || !dialog.current) return;
    const focusable = dialog.current.querySelectorAll<HTMLElement>("button:enabled,input:enabled,select:enabled");
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) {
      event.preventDefault(); last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first?.focus();
    }
  }

  async function submit() {
    if (busy || active || !url.trim() || !profile || (mode !== "studio" && !selected)) return;
    setBusy(true);
    setError("");
    setDisconnected(false);
    try {
      const task = await api.importLink(url.trim(), mode, profile.id, mode === "studio" ? undefined : selected.id, mode === "auto" ? model : undefined);
      setTransfer(task);
      onTransfer(task.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t start this import. Try again.");
      input.current?.focus();
    } finally { setBusy(false); }
  }

  async function cancel() {
    if (busy || !transferId) return;
    setBusy(true);
    try {
      const next = await api.cancelLink(transferId);
      setTransfer(next);
      setError("");
    } catch { setError("Couldn’t confirm cancellation. Check the connection and retry."); }
    finally { setBusy(false); }
  }

  async function reprocess() {
    if (!transfer?.sourceId || busy) return;
    setBusy(true);
    try {
      const job = await api.autoClipSource(transfer.sourceId, transfer.profileId, transfer.templateId ?? undefined, transfer.model ?? undefined);
      setTransfer({ ...transfer, state: "completed", jobId: job.id });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t start a fresh clip run.");
    } finally { setBusy(false); }
  }

  async function local() {
    if (mode !== "studio") { close(); onLocal(mode); return; }
    if (!profile) return;
    setBusy(true);
    try {
      const path = await api.selectSource();
      if (!path) return;
      const result = await api.importSource(path, profile.id, undefined, undefined, false);
      onTransfer("");
      onOpen(false);
      onComplete({ mode, profileId: profile.id, jobId: result.job?.id, sourceId: result.source?.id });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Couldn’t import this file.");
    } finally { setBusy(false); }
  }

  async function paste() {
    try {
      const text = await navigator.clipboard.readText();
      if (!text.trim()) throw new Error();
      setUrl(text.trim());
      onTransfer("");
      setTransfer(undefined);
      setError("");
    } catch { setError("Click the link field and press Ctrl+V to paste."); }
    input.current?.focus();
  }

  if (!open) {
    const status = missing ? "Check import" : disconnected ? "Reconnecting…" : transfer?.stage ?? "Checking import";
    const chip = <button className="link-import-chip" title={status} onClick={() => onOpen(true)} type="button">
      {active ? <LoaderCircle className="spin" size={15} /> : state === "completed" ? <Check size={15} /> : <Link2 size={15} />}
      <span>{status}</span>
      {active && percent !== null ? <b>{percent}%</b> : <ArrowRight size={14} />}
    </button>;
    return statusSlot ? createPortal(chip, statusSlot) : statusSlot === undefined ? chip : null;
  }

  const showProgress = active || duplicate || state === "completed";
  return <div className="dialog-backdrop link-import-layer" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
    <div className="link-import-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="link-heading" tabIndex={-1} onKeyDown={keyDown}>
      <header>
        <span className="link-import-icon">{active ? <LoaderCircle className="spin" size={20} /> : <Link2 size={21} />}</span>
        <div><h2 id="link-heading">{duplicate ? "Already in your library" : active ? "Importing video" : "Paste a link"}</h2>
          <p>{showProgress ? transfer?.title || "Looking up the video…" : "Import a YouTube video or a public video URL."}</p></div>
        <button type="button" className="icon-button" disabled={busy} aria-label={active ? "Minimise import" : "Close link import"} onClick={close}>
          {active ? <Minus size={17} /> : <X size={17} />}
        </button>
      </header>
      {showProgress ? <>
        {duplicate ? <p className="link-import-note">No extra copy was saved. Generate a new set of clips for <strong>{profiles.find(p => p.id === transfer?.profileId)?.name ?? "this page"}</strong> with <strong>{templates.find(t => t.id === transfer?.templateId)?.name ?? "the chosen template"}</strong>? Your existing clips will stay as they are.</p> : <>
          <div className="link-import-stat" role="status">
            <strong>{disconnected ? "Reconnecting…" : transfer?.stage ?? "Checking import"}</strong>
            {percent !== null && <span>{percent}%</span>}
          </div>
          <progress aria-label="Download progress" value={percent ?? undefined} max={100} />
          <div className="link-import-stat">
            <span>{transfer?.received ? bytes(transfer.received) + (transfer.total ? " of " + bytes(transfer.total) : "") : "Preparing your video…"}</span>
            {Boolean(transfer?.speed) && <span>{bytes(transfer!.speed)}/s</span>}
          </div>
          {transfer?.directory && <p className="link-import-path"><HardDrive size={15} /> {transfer.directory}</p>}
        </>}
        {error && <p role="alert">{error}</p>}
        <footer>
          {duplicate ? <>
            <button type="button" className="secondary-button" disabled={busy} onClick={close}>Keep existing</button>
            <button type="button" className="primary-button" disabled={busy} onClick={() => void reprocess()}>Generate clips</button>
          </> : <>
            <button type="button" className="secondary-button" disabled={busy || state !== "working"} onClick={() => void cancel()}>Cancel import</button>
            <button type="button" className="primary-button" disabled={busy} onClick={close}>Run in background</button>
          </>}
        </footer>
      </> : <form onSubmit={event => { event.preventDefault(); void submit(); }}>
        <div className="link-import-entry">
          <input ref={input} autoComplete="off" autoCorrect="off" spellCheck={false} inputMode="url" type="text" aria-label="Video link"
            placeholder="https://www.youtube.com/watch?v=…" disabled={busy} maxLength={8192} value={url}
            onChange={event => { setUrl(event.target.value); setError(""); onTransfer(""); setTransfer(undefined); }} />
          <button type="button" disabled={busy} onClick={() => void paste()}><Clipboard size={14} /> Paste</button>
        </div>
        <div className="link-import-options" role="group" aria-label="What to do with this video">
          {modes.map(({ id, title, hint, icon: Icon }) => <button key={id} type="button" disabled={busy} aria-pressed={id === mode} onClick={() => setMode(id)}>
            <Icon size={17} /><span><strong>{title}</strong><small>{hint}</small></span>
          </button>)}
        </div>
        <div className="link-import-fields">
          <label>Page<select title={profile?.name} disabled={busy} value={profile?.id ?? ""} onChange={event => { setProfileId(event.target.value); setTemplate(""); }}>
            {profiles.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select></label>
          {mode !== "studio" && <label>Brand template<select title={selected?.name} disabled={busy || !choices.length} value={selected?.id ?? ""} onChange={event => setTemplate(event.target.value)}>
            {choices.map(t => <option key={t.id} value={t.id}>{t.name}{t.id === profile?.defaultTemplateId ? " (Default)" : ""}</option>)}
            {!choices.length && <option value="">No saved templates</option>}
          </select></label>}
        </div>
        {mode === "auto" && <div className="link-import-agent"><span>Clipping agent</span>
          <ModelPicker ariaLabel="Clipping agent" className="import-model-picker" disabled={busy} models={modelChoices(agentModels.models, model)} onChange={(next) => { setModel(next); saveCodexPreference("model", next); }} placement="up" value={model} />
        </div>}
        {!profile || (mode !== "studio" && !selected)
          ? <p role="alert">Select a page with a saved brand template or create one in Settings.</p>
          : (error || transfer?.error) ? <p role="alert"><CircleAlert size={15} />{error || transfer?.error}</p>
          : state === "cancelled" ? <p className="link-import-note" role="status">Import cancelled. No video was added.</p>
          : <p className="link-import-note">Saves one video on this PC. Only import videos you have the right to edit.</p>}
        <footer>
          <button type="button" className="secondary-button" disabled={busy} onClick={() => void local()}><FileVideo size={15} /> Choose a file</button>
          <button type="submit" className="primary-button" disabled={busy || !url.trim() || !profile || (mode !== "studio" && !selected)}>
            {busy ? <LoaderCircle className="spin" size={15} /> : <Download size={15} />}{current.action}
          </button>
        </footer>
      </form>}
    </div>
  </div>;
}
