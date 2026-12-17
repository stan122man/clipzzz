import { useEffect, useRef, useState } from "react";
import { Bug, Check, CircleAlert, Download, FileText, ExternalLink, FolderOpen, Lightbulb, LoaderCircle, Mail, MessageSquareText, MessageSquareWarning, Sparkles, Square, Video, Wrench, X } from "lucide-react";
import { OPEN_SETUP_EVENT } from "./SetupWizard";
import "./HelpCenter.css";

// Community links are independent of local diagnostics. No typed content or media goes in URLs.

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

interface SupportLinks {
  issue: string;
  feature: string;
  message: string;
  profile: string;
  handle: string;
}

interface SupportInfo {
  links?: SupportLinks;
  report_to: string;
  can_send: boolean;
  installed: boolean;
  fix_agent: "claude" | "codex" | null;
  /** The desktop app for their AI account (Claude or ChatGPT), whether it's installed, and its Store page. */
  fix_app?: { name: string; installed: boolean; get: string } | null;
  version: string;
  recording: { active: boolean; seconds_left: number };
}
interface ReportResult { sent: boolean; to: string; summary?: string | null; path: string; send_error?: string | null }

async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API_ROOT}/support/${path}`, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof payload?.detail === "string" ? payload.detail : "Something went wrong. Please try again.");
  return payload as T;
}

/** Capture only after an explicit click, with Help out of the frame. */
async function captureForHelp(): Promise<string | null> {
  try { return (await call<{ id: string | null }>("screenshot", {})).id; } catch { return null; }
}

function discardCapture(id: string | null) {
  if (id && /^[a-f0-9]{12}$/.test(id)) void call("captures/" + id + "/discard", {}).catch(() => undefined);
}

async function openFile(path: string): Promise<void> {
  const desktop = (window as unknown as { pywebview?: { api?: { open_support_file?: (path: string) => Promise<{ opened?: boolean }> } } }).pywebview?.api;
  if (desktop?.open_support_file) {
    try { if ((await desktop.open_support_file(path))?.opened) return; } catch { /* fall back to the server */ }
  }
  await call("open", { path });
}

const AGENT_NAMES = { claude: "Claude Code", codex: "Codex" } as const;

function CommunityLinks({ links }: { links: SupportLinks }) {
  const actions = [
    { label: "Report a bug", detail: "GitHub Issues", icon: Bug, href: links.issue },
    { label: "Request a feature", detail: "GitHub Discussions", icon: Lightbulb, href: links.feature },
    { label: "Message on X", detail: links.handle, icon: Mail, href: links.message },
  ];
  return (
    <nav className="help-contact" aria-label="Contact and feedback">
      <div className="help-contact-actions">
        {actions.map(({ label, detail, icon: Icon, href }) => (
          <a href={href} key={label} rel="noopener noreferrer" target="_blank">
            <Icon size={17} aria-hidden="true" />
            <strong>{label}</strong><span>{detail}</span>
            <ExternalLink aria-hidden="true" size={12} />
          </a>
        ))}
      </div>
      <div className="help-contact-hint">
        <span>Opens in your browser. No report or attachments are sent.</span>
        <a href={links.profile} rel="noopener noreferrer" target="_blank">View X profile <ExternalLink size={11} /></a>
      </div>
    </nav>
  );
}

export function HelpCenter({ onClose }: { onClose: () => void }) {
  const [info, setInfo] = useState<SupportInfo | null>(null);
  const [mode, setMode] = useState<"report" | "fix">("report");
  const [description, setDescription] = useState("");
  const [screenshotId, setScreenshotId] = useState<string | null>(null);
  const [capturing, setCapturing] = useState(false);
  const [recording, setRecording] = useState<{ id: string; seconds: number } | null>(null);
  const [recordingLeft, setRecordingLeft] = useState<number | null>(null);
  const [aiLook, setAiLook] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ReportResult | null>(null);
  const [fixOpened, setFixOpened] = useState<{ name: string; inApp: boolean } | null>(null);
  const timer = useRef<number | null>(null);
  const mountedRef = useRef(true);
  const stoppingRecordingRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    let live = true;
    void call<SupportInfo>("info").then((data) => { if (live) setInfo(data); }).catch(() => {
      if (live) setError("Couldn't load support options. Close this window and try again.");
    });
    return () => {
      live = false;
      mountedRef.current = false;
      if (timer.current) { window.clearInterval(timer.current); timer.current = null; }
    };
  }, []);

  useEffect(() => () => discardCapture(screenshotId), [screenshotId]);
  useEffect(() => () => discardCapture(recording?.id ?? null), [recording]);

  const reportTo = info?.report_to ?? "the developer";
  const agent = info?.fix_agent ? AGENT_NAMES[info.fix_agent] : null;
  const fixApp = info?.fix_app ?? null;
  const needsApp = mode === "fix" && Boolean(fixApp && !fixApp.installed) && !fixOpened;

  // While they install the app, notice when it's there so the button switches over.
  useEffect(() => {
    if (!needsApp) return undefined;
    let live = true;
    const poll = window.setInterval(() => {
      if (document.hidden) return;
      void call<SupportInfo>("info").then((data) => { if (live) setInfo(data); }).catch(() => undefined);
    }, 4000);
    return () => { live = false; window.clearInterval(poll); };
  }, [needsApp]);

  useEffect(() => {
    if (recordingLeft !== null) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== "Escape" || busy) return;
      event.preventDefault();
      event.stopPropagation();
      onClose();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [busy, onClose, recordingLeft]);

  const run = async (label: string, work: () => Promise<void>) => {
    setError(null);
    setBusy(label);
    try { await work(); } catch (exc) { if (mountedRef.current) setError(exc instanceof Error ? exc.message : String(exc)); } finally { if (mountedRef.current) setBusy(null); }
  };

  const addScreenshot = () => run("Taking screenshot…", async () => {
    setCapturing(true);
    try {
      // Give the composited desktop a chance to paint the editor, not the dialog.
      await new Promise((resolve) => window.setTimeout(resolve, 180));
      if (!mountedRef.current) return;
      const id = await captureForHelp();
      if (!id) throw new Error("Couldn't capture the Clipzzz window. You can still save a report without a screenshot.");
      if (mountedRef.current) setScreenshotId(id);
      else discardCapture(id);
    } finally {
      if (mountedRef.current) setCapturing(false);
    }
  });

  const stopRecording = () => {
    if (stoppingRecordingRef.current) return Promise.resolve();
    stoppingRecordingRef.current = true;
    return run("Saving the recording…", async () => {
      try {
        if (timer.current) { window.clearInterval(timer.current); timer.current = null; }
        setRecordingLeft(null);
        const saved = await call<{ id: string; seconds: number }>("recording/stop", {});
        if (mountedRef.current) setRecording(saved);
        else discardCapture(saved.id);
      } finally {
        stoppingRecordingRef.current = false;
      }
    });
  };

  const startRecording = () => run("Starting…", async () => {
    await call("recording/start", {});
    if (!mountedRef.current) {
      void call<{ id: string }>("recording/stop", {}).then((saved) => discardCapture(saved.id)).catch(() => undefined);
      return;
    }
    if (timer.current) { window.clearInterval(timer.current); timer.current = null; }
    setRecordingLeft(30);
    timer.current = window.setInterval(() => setRecordingLeft((left) => (left === null ? null : Math.max(0, left - 1))), 1000);
  });

  // The recording stops itself after 30 seconds.
  useEffect(() => { if (recordingLeft === 0) void stopRecording(); }, [recordingLeft]); // eslint-disable-line react-hooks/exhaustive-deps

  const send = () => run(aiLook ? "Your AI is taking a look… (about 30 seconds)" : info?.can_send ? "Sending…" : "Saving…", async () => {
    setResult(await call<ReportResult>("report", {
      description, screenshot_id: screenshotId, recording_id: recording?.id ?? null, ai: aiLook,
    }));
  });

  const openFixer = () => run("Getting your AI helper ready…", async () => {
    const prepared = await call<{ agent: "claude" | "codex"; app: string | null; link: string | null; script: string }>("fix", { description });
    if (prepared.link && prepared.app) {
      try {
        await openFile(prepared.link);
        setFixOpened({ name: prepared.app, inApp: true });
        return;
      } catch { /* the app didn't open: use the terminal instead */ }
    }
    await openFile(prepared.script);
    setFixOpened({ name: AGENT_NAMES[prepared.agent], inApp: false });
  });

  // While recording, step out of the way so the problem can be shown in the app.
  if (recordingLeft !== null) {
    return (
      <div className="help-recording-pill" role="status">
        <i aria-hidden="true" /> Recording · 0:{String(recordingLeft).padStart(2, "0")} left
        <button className="primary-button" disabled={Boolean(busy)} onClick={() => void stopRecording()} type="button"><Square size={12} /> Stop</button>
      </div>
    );
  }

  return (
    <div className={capturing ? "modal-backdrop help-backdrop help-capturing" : "modal-backdrop help-backdrop"} role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <div aria-labelledby="help-title" aria-modal="true" className="help-dialog" role="dialog" onKeyDown={(event) => { if (event.key !== "Escape") event.stopPropagation(); }}>
        <header>
          <span aria-hidden="true" className="help-icon"><MessageSquareWarning size={22} /></span>
          <div><strong id="help-title">Help &amp; feedback</strong><span>Clipzzz{info?.version ? " " + info.version : ""}</span></div>
          <button aria-label="Close" className="icon-button subtle" disabled={Boolean(busy)} onClick={onClose} type="button"><X size={16} /></button>
        </header>

        {info?.links && <CommunityLinks links={info.links} />}
        {!result && !fixOpened && <div className="help-modes" role="radiogroup" aria-label="What would you like to do?">
          <button aria-checked={mode === "report"} disabled={Boolean(busy)} onClick={() => setMode("report")} role="radio" type="button">
            <MessageSquareText size={18} /><strong>{info?.can_send ? "Tell " + reportTo : "Local report"}</strong><span>{info?.can_send ? "Send the details and selected attachments." : "Save diagnostics as a ZIP on this PC."}</span>
          </button>
          <button aria-checked={mode === "fix"} disabled={Boolean(busy) || !info?.installed} onClick={() => setMode("fix")} role="radio" type="button"
            title={info?.installed ? undefined : "Available in installed copies of Clipzzz"}>
            <Wrench size={18} /><strong>Fix it with AI</strong><span>Open the AI helper you’ve connected.</span>
          </button>
        </div>}

        <section className="help-body">
          {result ? (
            <div className="help-done">
              <span className="help-done-mark"><Check size={26} /></span>
              <h3>{result.sent ? `Sent to ${result.to}` : "Report saved"}</h3>
              <p>{result.sent ? `${result.to} will take a look. Thanks for letting them know.` : "Saved on this PC. Check the ZIP for personal details before sharing it."}</p>
              {!result.sent && <small className="help-local-path">{result.path}</small>}
              {!result.sent && <button className="secondary-button" onClick={() => void openFile(result.path).catch(() => undefined)} type="button"><FolderOpen size={14} /> Show the file</button>}
              {result.summary && <div className="help-summary"><strong><Sparkles size={13} /> Your AI's first look</strong><p>{result.summary}</p></div>}
            </div>
          ) : fixOpened ? (
            <div className="help-done">
              <span className="help-done-mark"><Check size={26} /></span>
              <h3>{fixOpened.name} is opening</h3>
              {fixOpened.inApp
                ? <p>A new chat opens in the Clipzzz folder with your message typed in. When {fixOpened.name} asks whether to <strong>trust the folder</strong>, say yes. Then press <strong>Send</strong>.</p>
                : <p>A new window opens inside the Clipzzz folder. It reads the error details, explains what it finds and asks before changing anything.</p>}
              <p className="help-muted">{fixOpened.inApp ? "It explains what it finds and asks before changing anything. " : ""}Changes may be included in your next report. Review it before sharing.</p>
            </div>
          ) : mode === "report" ? <>
            <label className="help-field"><span>What happened?</span>
              <textarea autoFocus disabled={Boolean(busy)} maxLength={4000} onChange={(event) => setDescription(event.target.value)} placeholder="For example: I clicked Export and nothing happened." rows={3} value={description} /></label>
            <div className="help-attachments" aria-label="Included with the report">
              <div className="help-attachment">
                {screenshotId ? <img alt="Screenshot of Clipzzz" src={`${API_ROOT}/support/captures/${screenshotId}.png`} /> : <span className="help-attachment-icon"><Bug size={16} /></span>}
                <div><strong>Screenshot of Clipzzz</strong><span>{screenshotId ? "Attached to this report only." : "Optional. Check what’s visible first."}</span></div>
                {screenshotId
                  ? <button aria-label="Remove screenshot" className="icon-button subtle" disabled={Boolean(busy)} onClick={() => setScreenshotId(null)} type="button"><X size={14} /></button>
                  : <button className="secondary-button" disabled={Boolean(busy)} onClick={() => void addScreenshot()} type="button">Take screenshot</button>}
              </div>
              <div className="help-attachment">
                <span className="help-attachment-icon"><FileText size={16} /></span>
                <div><strong>Error details and PC info</strong><span>Logs, app version, hardware and local changes. Review before sharing.</span></div>
                <Check className="help-included" size={16} />
              </div>
              <div className="help-attachment">
                <span className="help-attachment-icon"><Video size={16} /></span>
                <div><strong>Screen recording</strong><span>{recording ? `${recording.seconds}-second recording added.` : "Show the problem: records only the Clipzzz window, for up to 30 seconds."}</span></div>
                {recording
                  ? <button aria-label="Remove recording" className="icon-button subtle" disabled={Boolean(busy)} onClick={() => setRecording(null)} type="button"><X size={14} /></button>
                  : <button className="secondary-button" disabled={Boolean(busy)} onClick={() => void startRecording()} type="button">Record</button>}
              </div>
              {agent && <div className="help-attachment">
                <span className="help-attachment-icon"><Sparkles size={16} /></span>
                <div><strong>Let my AI take a first look</strong><span>Sends your description and error logs to your linked AI for a summary.</span></div>
                <label className="help-switch"><input checked={aiLook} disabled={Boolean(busy)} onChange={(event) => setAiLook(event.target.checked)} type="checkbox" /><span aria-hidden="true" /><em className="sr-only">Let my AI take a first look</em></label>
              </div>}
            </div>
          </> : <>
            <p className="help-lead">{!agent
              ? <>Link ChatGPT or Claude first, then your AI helper can look into problems here.</>
              : fixApp?.installed
                ? <>Opens a new chat in the <strong>{fixApp.name}</strong> app, inside the Clipzzz folder, with your message ready. It reads the error details, explains what it finds in plain English and <strong>asks before changing anything</strong>.</>
                : fixApp
                  ? <>Your AI helper works in the <strong>{fixApp.name}</strong> app, which comes with your {fixApp.name} plan. Get it once, then open it from here.</>
                  : <>Opens <strong>{agent}</strong> in a new window, inside the Clipzzz folder. It reads the error details, explains what it finds in plain English and <strong>asks before changing anything</strong>.</>}</p>
            {agent && fixApp && !fixApp.installed && <div className="help-attachment help-get-app">
              <span className="help-attachment-icon"><Download size={16} /></span>
              <div><strong>Get the {fixApp.name} app</strong><span>From the Microsoft Store. Sign in with your {fixApp.name} account. This window notices when it's ready.</span></div>
              <button className="secondary-button" onClick={() => void openFile(fixApp.get).catch(() => undefined)} type="button">Get it</button>
            </div>}
            {agent ? <label className="help-field"><span>What should it look at?</span>
              <textarea autoFocus disabled={Boolean(busy)} maxLength={4000} onChange={(event) => setDescription(event.target.value)} placeholder="For example: exports fail with an error." rows={4} value={description} /></label>
              : <button className="secondary-button" onClick={() => { onClose(); window.dispatchEvent(new Event(OPEN_SETUP_EVENT)); }} type="button">Run setup again</button>}
            {agent && <p className="help-muted">Changes may be included in your next report. Review it before sharing.</p>}
          </>}
          {error && <p className="help-error" role="alert"><CircleAlert size={14} /> {error}</p>}
        </section>

        <footer>
          {result || fixOpened
            ? <button className="primary-button" onClick={onClose} type="button">Done</button>
            : <>
              {busy ? <span className="help-busy"><LoaderCircle className="spin" size={14} /> {busy}</span> : <span />}
              {mode === "report"
                ? <button className="primary-button" disabled={Boolean(busy) || !info || (!description.trim() && !recording && !screenshotId)} onClick={() => void send()} type="button">{info?.can_send ? `Send to ${reportTo}` : "Save report"}</button>
                : <button className={needsApp ? "secondary-button" : "primary-button"} disabled={Boolean(busy) || !agent} onClick={() => void openFixer()} type="button">
                  <Wrench size={14} /> {fixApp?.installed ? `Open ${fixApp.name}` : fixApp ? "Use a terminal instead" : "Open AI helper"}</button>}
            </>}
        </footer>
      </div>
    </div>
  );
}
