import { useEffect, useMemo, useState } from "react";
import { LoaderCircle, Minus, Plus, X } from "lucide-react";
import { api } from "../api";
import type { MontageContextWord, MontageInfo, MontagePiece, MontagePieceContext } from "../types";
import { clamp, formatTime } from "../lib/timeline";

interface ExtendPartModalProps {
  montage: MontageInfo;
  /** Boundary index: between part boundary-1 and part boundary (0 = before the first, n = after the last). */
  boundary: number;
  onApply: (pieceIndex: number, beforeSeconds: number, afterSeconds: number) => Promise<void>;
  onClose: () => void;
}

interface SentenceRow {
  id: string;
  start: number;
  end: number;
  text: string;
}

/** Group episode words into sentence-ish rows split on speech gaps. */
export function buildContextRows(words: MontageContextWord[]): SentenceRow[] {
  const rows: SentenceRow[] = [];
  let bucket: MontageContextWord[] = [];
  const flush = () => {
    if (!bucket.length) return;
    rows.push({ id: bucket[0].id, start: bucket[0].start, end: bucket.at(-1)!.end, text: bucket.map((word) => word.text).join(" ") });
    bucket = [];
  };
  for (const word of words) {
    const previous = bucket.at(-1);
    if (previous && (word.start - previous.end >= 0.6 || /[.!?]$/.test(previous.text))) flush();
    bucket.push(word);
  }
  flush();
  return rows;
}

const CONTEXT_WINDOW = 90;
const BREATH = 0.25;

/** Keep chosen extensions on a tidy 0.05s grid so the steppers and rows agree. */
function tidy(seconds: number, limit: number): number {
  return clamp(Math.round(seconds * 20) / 20, 0, limit);
}

function PartSide({ piece, side, context, loading, seconds, onChange }: {
  piece: MontagePiece;
  side: "before" | "after";
  context?: MontagePieceContext;
  loading: boolean;
  seconds: number;
  onChange: (seconds: number) => void;
}) {
  const limit = side === "before" ? piece.maxBefore : piece.maxAfter;
  const words = side === "before" ? context?.before ?? [] : context?.after ?? [];
  const rows = useMemo(() => buildContextRows(words), [words]);
  const edge = side === "before" ? piece.originStart : piece.originEnd;
  const chosenStart = side === "before" ? edge - seconds : edge;
  const chosenEnd = side === "before" ? edge : edge + seconds;
  return (
    <section className="extend-part-side">
      <header>
        <div>
          <strong>{side === "before" ? "Start earlier" : "Continue"}: {piece.title}</strong>
          <small>{piece.sourceName ?? "Episode"} · {side === "before" ? `up to ${formatTime(limit)} available before` : `up to ${formatTime(limit)} available after`}</small>
        </div>
        <div className="extend-bound">
          <button aria-label={`${side === "before" ? "Start" : "End"} 0.5 seconds less`} disabled={seconds <= 0} onClick={() => onChange(tidy(seconds - 0.5, limit))} type="button"><Minus size={12} /></button>
          <strong>{seconds > 0 ? `+${seconds.toFixed(1)}s` : "0.0s"}</strong>
          <button aria-label={`${side === "before" ? "Start" : "End"} 0.5 seconds more`} disabled={seconds >= limit} onClick={() => onChange(tidy(seconds + 0.5, limit))} type="button"><Plus size={12} /></button>
        </div>
      </header>
      <div className="extend-rows extend-part-rows">
        {loading && <p className="extend-empty"><LoaderCircle className="spin" size={13} /> Reading the episode transcript…</p>}
        {!loading && !rows.length && <p className="extend-empty">{limit <= 0 ? "This part already reaches the edge of its episode." : "No spoken words nearby. Use the steppers to add silent footage."}</p>}
        {rows.map((row) => {
          const included = row.start >= chosenStart - 0.05 && row.end <= chosenEnd + 0.05;
          return (
            <button
              className={`extend-row ${included ? "included added" : ""}`}
              key={row.id}
              onClick={() => onChange(tidy(side === "before" ? edge - row.start + BREATH : row.end - edge + BREATH, limit))}
              type="button"
            >
              <time>{formatTime(row.start)}</time>
              <span>{row.text}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

export function ExtendPartModal({ montage, boundary, onApply, onClose }: ExtendPartModalProps) {
  const previous = montage.pieces[boundary - 1];
  const next = montage.pieces[boundary];
  const [afterSeconds, setAfterSeconds] = useState(0);
  const [beforeSeconds, setBeforeSeconds] = useState(0);
  const [previousContext, setPreviousContext] = useState<MontagePieceContext | undefined>();
  const [nextContext, setNextContext] = useState<MontagePieceContext | undefined>();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError("");
    const requests: Array<Promise<void>> = [];
    if (previous) requests.push(api.montagePieceContext(montage.id, previous.index, 0, CONTEXT_WINDOW).then((context) => { if (active) setPreviousContext(context); }));
    if (next) requests.push(api.montagePieceContext(montage.id, next.index, CONTEXT_WINDOW, 0).then((context) => { if (active) setNextContext(context); }));
    Promise.all(requests)
      .catch((caught) => { if (active) setLoadError(caught instanceof Error ? caught.message : "The episode transcript could not be loaded."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [montage.id, next, previous]);

  const changed = afterSeconds >= 0.1 || beforeSeconds >= 0.1;
  const apply = async () => {
    if (!changed || applying) return;
    setApplying(true);
    setApplyError("");
    try {
      if (previous && afterSeconds >= 0.1) await onApply(previous.index, 0, afterSeconds);
      if (next && beforeSeconds >= 0.1) await onApply(next.index, beforeSeconds, 0);
      onClose();
    } catch (reason) {
      setApplyError(reason instanceof Error ? reason.message : "The footage could not be added.");
      setApplying(false);
    }
  };

  return (
    <div className="modal-backdrop" role="presentation">
      <div aria-labelledby="extend-part-title" aria-modal="true" className="extend-dialog extend-part-dialog" role="dialog">
        <header>
          <div>
            <h2 id="extend-part-title">Add more from the episode</h2>
            <p>Click a sentence or use the steppers. Clipzzz rebuilds the montage with the extra footage and keeps every scene, cut and caption you have already edited.</p>
          </div>
          <button aria-label="Close" className="icon-button subtle" disabled={applying} onClick={onClose} type="button"><X size={16} /></button>
        </header>
        <div className="extend-part-sides">
          {previous && <PartSide context={previousContext} loading={loading} onChange={setAfterSeconds} piece={previous} seconds={afterSeconds} side="after" />}
          {next && <PartSide context={nextContext} loading={loading} onChange={setBeforeSeconds} piece={next} seconds={beforeSeconds} side="before" />}
        </div>
        {loadError && <p className="extend-apply-error" role="alert">{loadError}</p>}
        <footer>
          <span className="extend-duration">{changed ? `+${(afterSeconds + beforeSeconds).toFixed(1)}s` : "Nothing selected yet"}</span>
          <div className="dialog-actions">
            {applyError && <span className="extend-apply-error" role="alert">{applyError}</span>}
            <button className="secondary-button" disabled={applying} onClick={onClose} type="button">Cancel</button>
            <button className="primary-button" disabled={!changed || applying} onClick={() => void apply()} type="button">{applying ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} {applying ? "Rebuilding the montage…" : "Add footage"}</button>
          </div>
        </footer>
      </div>
    </div>
  );
}
