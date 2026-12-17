import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDownToLine, ArrowUpCircle, Check, CircleAlert, LoaderCircle, RefreshCw, ShieldCheck, X } from "lucide-react";
import "./AppUpdates.css";

type Phase = "idle" | "checking" | "latest" | "unpublished" | "available" | "downloading" | "ready" | "verifying" | "installing" | "error";
interface UpdateState {
  enabled: boolean;
  current: string;
  version: string;
  phase: Phase;
  automatic: boolean;
  notes: string;
  message: string;
  received: number;
  size: number;
  checked: number;
}

interface UpdateBridge {
  update_status: () => Promise<UpdateState>;
  check_for_updates: () => Promise<UpdateState>;
  download_update: () => Promise<UpdateState>;
  update_preferences: (automatic: boolean) => Promise<UpdateState>;
  install_update: () => Promise<UpdateState>;
}

function desktop() {
  const api = (window as unknown as { pywebview?: { api?: UpdateBridge } }).pywebview?.api;
  return typeof api?.update_status === "function" ? api : null;
}

function fileSize(bytes: number) {
  return bytes < 1_000_000 ? Math.ceil(bytes / 1000) + " KB" : (bytes / 1_000_000).toFixed(bytes < 10_000_000 ? 1 : 0) + " MB";
}

const working = (phase?: Phase) => phase === "checking" || phase === "downloading" || phase === "verifying" || phase === "installing";

/** Native only. Merely viewing the editor in a browser never checks a remote host. */
export function useAppUpdates(beforeRestart: () => Promise<void>, beforeOpen: () => void) {
  const [state, setState] = useState<UpdateState | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const sequence = useRef(0);
  const acting = useRef(false);

  const refresh = useCallback(async () => {
    const api = desktop();
    if (!api || acting.current) return;
    const id = ++sequence.current;
    try {
      const result = await api.update_status();
      if (id === sequence.current) setState(result?.enabled ? result : null);
    } catch { /* Startup may be ahead of the native bridge. Never interrupt editing. */ }
  }, []);

  useEffect(() => {
    void refresh();
    window.addEventListener("pywebviewready", refresh);
    return () => { ++sequence.current; window.removeEventListener("pywebviewready", refresh); };
  }, [refresh]);

  useEffect(() => {
    if (!state?.enabled) return;
    const timer = window.setInterval(refresh, working(state.phase) ? 900 : 60_000);
    return () => window.clearInterval(timer);
  }, [state?.enabled, state?.phase, refresh]);

  const run = async (action: "check" | "download" | "install" | "automatic", enabled = false) => {
    if (acting.current) return;
    const api = desktop();
    if (!api) { setError("Reopen Clipzzz to reconnect to the updater."); return; }
    ++sequence.current;
    acting.current = true;
    setBusy(true);
    setError("");
    try {
      if (action === "install") {
        try { await beforeRestart(); } catch {
          setError("Your edits aren’t saved yet. Finish or save the current edit, then try again.");
          return;
        }
      }
      const result = await (action === "check" ? api.check_for_updates()
        : action === "download" ? api.download_update()
        : action === "automatic" ? api.update_preferences(enabled)
        : api.install_update());
      if (result?.enabled) setState(result);
      else setError("Only the installed Windows app can update itself.");
    } catch {
      setError("Couldn’t reach the Clipzzz updater. Please try again.");
    } finally {
      acting.current = false;
      setBusy(false);
    }
  };

  const show = () => {
    beforeOpen();
    setOpen(true);
    setError("");
    if (state && !state.version && !working(state.phase)) void run("check");
  };
  const label = state?.phase === "ready" ? "Update ready · Restart Clipzzz" : state?.phase === "downloading"
    ? "Downloading Clipzzz update" : "Clipzzz update available";
  const indicator = state?.version ? (
    <button aria-label={label} className="icon-button topbar-icon update-indicator" onClick={show} title={label} type="button">
      {state.phase === "downloading" ? <LoaderCircle size={18} className="spin" /> : <ArrowUpCircle size={19} />}
      <i aria-hidden="true" />
    </button>
  ) : null;
  const dialog = open && state ? (
    <UpdateDialog state={state} error={error} busy={busy} close={() => setOpen(false)}
      run={run} />
  ) : null;
  const checkFromSettings = () => {
    show();
    if (state?.version && !working(state.phase)) void run("check");
  };
  return { indicator, dialog, show: state?.enabled ? checkFromSettings : undefined };
}

function UpdateDialog({ state, error, busy, close, run }: {
  state: UpdateState; error: string; busy: boolean; close: () => void;
  run: (action: "check" | "download" | "install" | "automatic", enabled?: boolean) => Promise<void>;
}) {
  const { phase, version, current, notes, size, received } = state;
  const restarting = phase === "installing" || phase === "verifying";
  const disabled = busy || restarting;
  const dialog = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const prior = document.activeElement;
    const target = closeButton.current?.disabled ? dialog.current : closeButton.current;
    target?.focus();
    return () => { if (prior instanceof HTMLElement) prior.focus(); };
  }, []);
  useEffect(() => {
    // A button can lose focus as it becomes disabled during a bridge call.
    if (!dialog.current?.contains(document.activeElement)) dialog.current?.focus();
  }, [disabled, phase]);
  const title = phase === "checking" ? "Checking for updates…"
    : phase === "latest" ? "You’re up to date"
    : phase === "unpublished" ? "No public release yet"
    : phase === "downloading" ? "Downloading Clipzzz " + version
    : phase === "ready" ? "Ready to restart"
    : phase === "verifying" ? "Verifying the update…"
    : phase === "installing" ? "Restarting Clipzzz…"
    : phase === "error" ? "Update paused"
    : version ? "Clipzzz " + version + " is available" : "Clipzzz updates";
  const percent = size ? Math.min(100, Math.floor(received / size * 100)) : 0;
  return (
    <div className="modal-backdrop update-backdrop" onMouseDown={(event) => { if (!disabled && event.target === event.currentTarget) close(); }}>
      <div className="update-dialog" aria-labelledby="update-title" aria-modal="true" role="dialog" tabIndex={-1} ref={dialog}
        onKeyDown={(event) => {
          event.stopPropagation();
          if (!disabled && event.key === "Escape") close();
          if (event.key === "Tab") {
            const items = dialog.current?.querySelectorAll<HTMLElement>("button:enabled,input:enabled");
            if (!items?.length) return;
            const first = items[0], last = items[items.length - 1];
            if (event.target === dialog.current || event.target === (event.shiftKey ? first : last)) {
              event.preventDefault();
              (event.shiftKey ? last : first).focus();
            }
          }
        }}>
        <header>
          <span className="update-mark">{working(phase) ? <LoaderCircle className="spin" size={22} />
            : phase === "latest" ? <Check size={22} /> : <ArrowUpCircle size={22} />}</span>
          <div>
            <strong id="update-title" role="status">{title}</strong>
            <span>Clipzzz {current}{version && phase !== "checking" ? " → " + version : ""}</span>
          </div>
          <button ref={closeButton} aria-label="Close updates" className="icon-button subtle" disabled={disabled} onClick={close} type="button"><X size={16} /></button>
        </header>
        {version && notes && phase !== "checking" && <section className="update-notes">
          <strong>What’s new</strong><p>{notes}</p>
        </section>}
        {phase === "downloading" && <div className="update-progress">
          <progress aria-label="Download progress" max="100" value={percent} />
          <span>{fileSize(received)} of {fileSize(size)} · {percent}%</span>
          <span>You can keep editing while this downloads.</span>
        </div>}
        {phase === "ready" && <p className="update-verified"><ShieldCheck size={17} /> Verified update · Clipzzz will reopen after installation.</p>}
        {(error || state.message) && <p role="alert" className="update-message"><CircleAlert size={16} /> {error || state.message}</p>}
        <label className="update-pref">
          <input type="checkbox" checked={state.automatic} disabled={disabled}
            onChange={(event) => void run("automatic", event.target.checked)} />
          <span><strong>Check for updates automatically</strong>
            <small>Check GitHub daily and download updates up to 64 MB in the background. You decide when to restart.</small></span>
        </label>
        <footer>
          <button className="secondary-button" disabled={disabled} onClick={close} type="button">{version ? "Later" : "Close"}</button>
          {phase === "ready" ? <button className="primary-button" disabled={disabled} onClick={() => void run("install")} type="button"><RefreshCw size={15} /> Update &amp; restart</button>
            : !working(phase) && (version
              ? <button className="primary-button" disabled={disabled} onClick={() => void run("download")} type="button"><ArrowDownToLine size={16} /> {phase === "error" ? "Retry download" : "Download update"} · {fileSize(size)}</button>
              : <button className="primary-button" disabled={disabled} onClick={() => void run("check")} type="button"><RefreshCw size={15} /> Check again</button>)}
        </footer>
      </div>
    </div>
  );
}
