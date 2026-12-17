import { useEffect, useRef, useState } from "react";
import { ChevronDown, Sparkles, Play, X } from "lucide-react";
import { api } from "../api";
import type { CaptionWord } from "../types";
import "./CaptionPolish.css";

export interface PolishResult {
  timing_only?: boolean;
  timing_changes?: { text: string; start: number; end: number; before_start: number; before_end: number }[];
  changes: { before: string; after: string; start: number; end: number }[];
  preserved_edits: number;
  alignment_skipped?: string | null;
  quality: { review_count: number; issues: { text: string; start: number; end: number; reasons: string[] }[] };
}

interface Props {
  candidateId: string;
  profileId: string;
  words: CaptionWord[];
  beforeStart: () => Promise<void>;
  onApply: (jobId: string) => Promise<void>;
  onReplay: (start: number, end: number) => void;
}

export function CaptionPolish({ candidateId, profileId, words, beforeStart, onApply, onReplay }: Props) {
  const storageKey = `stanley-caption-polish:${candidateId}`;
  const [jobId, setJobId] = useState<string | null>(() => { try { return sessionStorage.getItem(storageKey); } catch { return null; } });
  const [open, setOpen] = useState(Boolean(jobId));
  const [menuOpen, setMenuOpen] = useState(false);
  const [busy, setBusy] = useState(Boolean(jobId));
  const [stage, setStage] = useState("");
  const [result, setResult] = useState<PolishResult | null>(null);
  const [error, setError] = useState("");
  const [remembered, setRemembered] = useState<string[]>([]);
  const menuWrapRef = useRef<HTMLDivElement | null>(null);
  // One-click fix: apply as soon as the fresh listen is ready. A page refresh
  // mid-job falls back to the review, so nothing is applied unattended.
  const applyWhenReady = useRef(false);
  const corrections = words.filter(w => w.text !== w.originalText);

  useEffect(() => {
    try { if (jobId) sessionStorage.setItem(storageKey, jobId); else sessionStorage.removeItem(storageKey); } catch { /* storage is optional */ }
  }, [jobId, storageKey]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (menuWrapRef.current && !menuWrapRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) {
        event.preventDefault();
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  useEffect(() => {
    if (!jobId || result) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const response = await api.captionPolishResult(candidateId, jobId);
        if (!active) return;
        setStage(response.stage);
        if (response.status === "completed") { setResult(response.result); setBusy(false); return; }
        if (["failed", "cancelled"].includes(response.status)) { setError(response.error || "Polishing stopped. Your captions are unchanged."); setBusy(false); setJobId(null); return; }
        timer = setTimeout(() => void poll(), 2000);
      } catch (caught) {
        if (active) { setError(caught instanceof Error ? caught.message : "Could not check progress."); setBusy(false); setJobId(null); }
      }
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [candidateId, jobId, result]);

  const start = async (timingOnly = false, fix = false) => {
    setMenuOpen(false);
    applyWhenReady.current = fix;
    setBusy(true); setError(""); setOpen(true); setResult(null); setJobId(null); setStage("Saving your edits…");
    try { await beforeStart(); const job = await api.polishCaptions(candidateId, timingOnly); setJobId(job.id); }
    catch (caught) { applyWhenReady.current = false; setError(caught instanceof Error ? caught.message : "Could not start polishing."); setBusy(false); }
  };
  const apply = async (summary = "Applied. You can undo this in Versions.") => {
    if (!jobId) return;
    setBusy(true); setError("");
    try {
      await onApply(jobId);
      try { sessionStorage.removeItem(storageKey); } catch { /* storage is optional */ }
      setResult(null); setJobId(null); setStage(summary);
    }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Could not apply subtitles."); }
    finally { setBusy(false); }
  };
  useEffect(() => {
    if (!result || !jobId || !applyWhenReady.current) return;
    applyWhenReady.current = false;
    const count = result.changes.length;
    const timingNote = result.alignment_skipped
      ? "used Whisper timing (aligner not installed)"
      : "every word timed to the audio";
    void apply(`Subtitles fixed: ${count} wording ${count === 1 ? "change" : "changes"}, ${timingNote}. Undo in Versions.`);
  }, [result, jobId]);

  return <section className="caption-polish" aria-label="Subtitle accuracy">
    <div className="caption-polish-heading">
      <div className="caption-polish-dropdown" ref={menuWrapRef}>
        <button
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          className="primary-button caption-polish-trigger"
          disabled={busy}
          onClick={() => setMenuOpen((current) => !current)}
          title="Re-listen, review wording diffs, or sync word timing to the audio"
          type="button"
        >
          <Sparkles size={13} />
          <span>{busy ? "Listening…" : "Fix subtitles"}</span>
          <ChevronDown size={13} className={menuOpen ? "is-open" : ""} />
        </button>
        {menuOpen && (
          <div className="caption-polish-menu" role="menu" aria-label="Fix subtitles options">
            <button role="menuitem" onClick={() => void start(false, true)} type="button">
              <strong>Fix subtitles</strong>
              <small>Re-listen, fix wording/spelling &amp; apply</small>
            </button>
            <button role="menuitem" onClick={() => void start(false, false)} type="button">
              <strong>Review changes first</strong>
              <small>Preview wording diffs before applying</small>
            </button>
            <button role="menuitem" onClick={() => void start(true, false)} type="button">
              <strong>Sync word timing</strong>
              <small>Keep wording, snap times to audio</small>
            </button>
            <div className="caption-polish-divider" role="separator" />
            <button role="menuitem" onClick={() => { setOpen((current) => !current); setMenuOpen(false); }} type="button">
              <strong>{open ? "Hide review" : "Caption review"}</strong>
              <small>{corrections.length > 0 ? `${corrections.length} manual edit${corrections.length === 1 ? "" : "s"} ready to remember` : "Inspect flags and recent results"}</small>
            </button>
          </div>
        )}
      </div>
      {open && <button className="caption-review-toggle" onClick={() => setOpen(false)} type="button">Hide review</button>}
    </div>
    {open && <div className="caption-polish-review">
      <p>Fix subtitles listens to this clip again, corrects words and spelling, and aligns timing to the audio. Sync word timing only fixes the timing and keeps your wording. Both keep your own caption edits, removed words, cuts and framing.</p>
      {stage && <small role="status">{stage}</small>}
      {error && <p role="alert">{error}</p>}
      {busy && jobId && <button className="secondary-button" onClick={() => void api.jobAction(jobId, "cancel").catch(caught => setError(String(caught)))} type="button"><X size={12} /> Cancel</button>}
      {result && <>
        <strong>{result.timing_only ? `${result.timing_changes?.length ?? 0} timing adjustments · wording unchanged` : `${result.changes.length} wording changes`} · {result.quality.review_count} timing / speech flags</strong>
        <small>{result.timing_only ? `${result.preserved_edits} words kept exactly as written.` : `${result.preserved_edits} deliberate edits or hidden words protected.`} Changes are suggestions—not guaranteed corrections.</small>
        {result.alignment_skipped && <small className="caption-polish-note">{result.alignment_skipped}</small>}
        <div className="caption-polish-list">
          {result.timing_changes?.map((change, i) => <div className="caption-review-row" key={`timing-${i}`}><button aria-label={`Replay timing adjustment ${i+1}`} onClick={() => onReplay(Math.max(0, change.start-.3), change.end+.3)} type="button"><Play size={13}/></button><span>{change.text}<small>Source start {change.before_start.toFixed(2)}s → {change.start.toFixed(2)}s · End {change.before_end.toFixed(2)}s → {change.end.toFixed(2)}s</small></span></div>)}
          {result.changes.map((change, i) => <div className="caption-review-row" key={`change-${i}`}><button aria-label={`Replay change ${i+1}`} onClick={() => onReplay(change.start, change.end)} type="button"><Play size={13} /></button><span><del>{change.before || "[missing]"}</del><b>{change.after || "[removed]"}</b></span></div>)}
          {result.quality.issues.map((issue, i) => <div className="caption-review-row" key={`issue-${i}`}><button aria-label={`Replay uncertain phrase ${i+1}`} onClick={() => onReplay(issue.start, issue.end)} type="button"><Play size={13} /></button><span>{issue.text}<small>{issue.reasons.join(" · ")}</small></span></div>)}
        </div>
        <button className="primary-button" disabled={busy} onClick={() => void apply()} type="button">{result.timing_only ? "Apply word timing" : "Apply polished subtitles"}</button>
        <small>Saved as a reversible version. If you edited while this ran, rerun polishing before applying.</small>
      </>}
      {corrections.length > 0 && <div className="caption-polish-list"><strong>Remember your corrections for this show</strong>{corrections.map(word => <div className="caption-review-row" key={word.id}><span>{word.originalText} → {word.text}</span><button disabled={remembered.includes(word.id)} onClick={async () => { try { await api.rememberSpelling(profileId, word.originalText, word.text); setRemembered(old => [...old, word.id]); } catch (caught) { setError(String(caught)); } }} type="button">{remembered.includes(word.id) ? "Saved" : "Remember"}</button></div>)}</div>}
    </div>}
  </section>;
}
