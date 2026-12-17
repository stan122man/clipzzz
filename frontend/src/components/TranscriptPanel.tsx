import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import {
  ArrowLeftToLine,
  ArrowRightToLine,
  AudioLines,
  Check,
  ChevronDown,
  ChevronUp,
  CornerDownLeft,
  Download,
  Filter,
  MousePointer2,
  Pencil,
  Plus,
  Scissors,
  Search,
  TextCursorInput,
  Trash2,
  X,
} from "lucide-react";
import type { CameraScene, CandidateDetail, CaptionWord, ClipCut, MontageInfo, TranscriptWord } from "../types";
import { clamp, formatTime } from "../lib/timeline";
import { speechPauseCut } from "../lib/speechCuts";

/** Boundary index b sits between part b-1 and part b (0 = before the first, n = after the last). */
export function montageBoundaryLabel(montage: MontageInfo, boundary: number): string {
  const previous = montage.pieces[boundary - 1];
  const next = montage.pieces[boundary];
  if (previous && next) return `Add more between "${previous.title}" and "${next.title}"`;
  if (next) return `Add more before "${next.title}"`;
  if (previous) return `Add more after "${previous.title}"`;
  return "Add more footage";
}

function MontagePartDivider({ montage, boundary, onExtendPart }: { montage: MontageInfo; boundary: number; onExtendPart: (boundary: number) => void }) {
  const next = montage.pieces[boundary];
  return (
    <span className="montage-part-divider">
      <button aria-label={montageBoundaryLabel(montage, boundary)} onClick={() => onExtendPart(boundary)} title={montageBoundaryLabel(montage, boundary)} type="button"><Plus size={13} /></button>
      {next && <small>Part {next.index + 1}{next.sourceName ? ` · ${next.sourceName}` : ""}</small>}
    </span>
  );
}

interface TranscriptPanelProps {
  accuracyPanel?: ReactNode;
  cameraScenes?: CameraScene[];
  sceneOrder?: string[];
  candidate: CandidateDetail;
  currentTime: number;
  clipStart: number;
  clipEnd: number;
  onSeek: (time: number) => void;
  onSelectRange: (start: number, end: number) => void;
  onTrimBoundary: (boundary: "start" | "end", time: number) => void;
  onEditWord?: (wordId: string, text: string) => void;
  onInsertWords?: (wordId: string, side: "before" | "after", text: string) => void;
  scriptWords?: CaptionWord[];
  onExtendClip?: () => void;
  /** Present for montage clips: parts of the montage and where they came from. */
  montage?: MontageInfo;
  /** Opens the "add more from this part's episode" flow at a boundary between parts. */
  onExtendPart?: (boundary: number) => void;
  onAdjustTiming?: (wordIds: string[], start: number, end: number) => void;
  cuts?: ClipCut[];
  onRemoveRange?: (start: number, end: number) => void;
  onRestoreCut?: (cutId: string) => void;
  onRestoreRange?: (start: number, end: number, words: TranscriptWord[]) => void;
  onRemoveAllPauses?: () => void;
  onSpeechCleanup?: (pauseThreshold: number, removeFillers: boolean) => void;
  captionWords?: CaptionWord[];
  onToggleWordSubtitle?: (word: TranscriptWord) => void;
  onSetWordSubtitles?: (words: TranscriptWord[], visible: boolean) => void;
}

interface WordSelection {
  fromIndex: number;
  toIndex: number;
}

interface TranscriptOverlayAnchor {
  top: number;
  wordTop?: number;
  align: "start" | "end";
}

function TranscriptFloatingLayer({
  anchor,
  children,
  avoidWord = true,
}: {
  anchor: TranscriptOverlayAnchor;
  children: ReactNode;
  avoidWord?: boolean;
}) {
  const layerRef = useRef<HTMLDivElement | null>(null);
  useLayoutEffect(() => {
    const layer = layerRef.current, body = layer?.parentElement;
    const content = layer?.firstElementChild;
    if (!layer || !body || !(content instanceof HTMLElement)) return;
    const place = () => {
      if (body.clientHeight <= 0) return;
      const minTop = body.scrollTop + 8;
      const bottom = body.scrollTop + body.clientHeight - 8;
      const available = Math.max(0, bottom - minTop);
      // Measure the uncompressed content, not the previously capped layer.
      const naturalHeight = Math.ceil(content.getBoundingClientRect().height);
      const height = Math.min(naturalHeight, available);
      const wordTop = anchor.wordTop ?? anchor.top - 40;
      let top = anchor.top;
      if (avoidWord && naturalHeight > bottom - anchor.top && naturalHeight <= wordTop - minTop - 8) {
        top = wordTop - naturalHeight - 8;
      }
      // If neither side fits, use the whole pane instead of a tiny slice below
      // the word. Only genuinely short panes need an internally scrolling menu.
      layer.style.maxHeight = `${available}px`;
      layer.style.top = `${Math.max(minTop, Math.min(top, bottom - height))}px`;
    };
    place();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    observer?.observe(body);
    observer?.observe(content);
    body.addEventListener("scroll", place, { passive: true });
    window.addEventListener("resize", place);
    return () => {
      observer?.disconnect();
      body.removeEventListener("scroll", place);
      window.removeEventListener("resize", place);
    };
  }, [anchor, avoidWord]);
  return (
    <div ref={layerRef} className={`transcript-floating-layer align-${anchor.align}`} style={{ top: anchor.top }}>
      {children}
    </div>
  );
}

function srtTimestamp(seconds: number): string {
  const milliseconds = Math.max(0, Math.round(seconds * 1000));
  const hours = Math.floor(milliseconds / 3_600_000);
  const minutes = Math.floor((milliseconds % 3_600_000) / 60_000);
  const secs = Math.floor((milliseconds % 60_000) / 1000);
  const millis = milliseconds % 1000;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")},${String(millis).padStart(3, "0")}`;
}

function captionsToSrt(words: CaptionWord[]): string {
  const groups: CaptionWord[][] = [];
  for (const word of words) {
    const group = groups.at(-1);
    const previous = group?.at(-1);
    if (!group || group.length >= 8 || (previous && word.start - previous.end > .75)) groups.push([word]);
    else group.push(word);
    if (word.lineBreakAfter) groups.push([]);
  }
  return groups.filter((group) => group.length).map((group, index) => (
    `${index + 1}\n${srtTimestamp(group[0].start)} --> ${srtTimestamp(group.at(-1)!.end)}\n${group.map((word) => word.text).join(" ")}\n`
  )).join("\n");
}

function wordSpanBounds(words: TranscriptWord[]): { start: number; end: number } {
  let start = words[0]?.start ?? 0;
  let end = words[0]?.end ?? start;
  for (const word of words) {
    if (word.start < start) start = word.start;
    if (word.end > end) end = word.end;
  }
  return { start, end: Math.max(start, end) };
}

/** Opus-style inline timing editor: the selection's audio on a mini waveform
 *  with draggable boundary handles, applied only on confirm. */
function TimingPopover({
  candidate,
  words,
  anchor,
  onApply,
  onCancel,
}: {
  candidate: CandidateDetail;
  words: TranscriptWord[];
  anchor: TranscriptOverlayAnchor;
  onApply: (start: number, end: number) => void;
  onCancel: () => void;
}) {
  const { start: selStart, end: selEnd } = wordSpanBounds(words);
  const windowStart = Math.max(0, selStart - 1.2);
  const windowEnd = Math.min(candidate.sourceDuration, selEnd + 1.2);
  const windowSpan = Math.max(0.2, windowEnd - windowStart);
  const [bounds, setBounds] = useState({ start: selStart, end: selEnd });
  const [peaks, setPeaks] = useState<number[]>([]);
  const stripRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<"start" | "end" | null>(null);
  useEffect(() => {
    const clearDrag = () => { dragRef.current = null; };
    window.addEventListener("blur", clearDrag);
    return () => window.removeEventListener("blur", clearDrag);
  }, []);

  useEffect(() => {
    if (!candidate.waveformUrl) return;
    const controller = new AbortController();
    const separator = candidate.waveformUrl.includes("?") ? "&" : "?";
    fetch(`${candidate.waveformUrl}${separator}format=json`, { signal: controller.signal })
      .then(async (response) => {
        const payload = await response.json() as { peaks?: number[]; duration?: number };
        if (!Array.isArray(payload.peaks) || !payload.duration) return;
        const from = Math.floor((windowStart / payload.duration) * payload.peaks.length);
        const to = Math.ceil((windowEnd / payload.duration) * payload.peaks.length);
        setPeaks(payload.peaks.slice(from, Math.max(from + 1, to)));
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [candidate.waveformUrl, windowEnd, windowStart]);

  const percent = (time: number) => clamp(((time - windowStart) / windowSpan) * 100, 0, 100);
  const timeAt = (clientX: number) => {
    const box = stripRef.current?.getBoundingClientRect();
    if (!box) return windowStart;
    return windowStart + clamp((clientX - box.left) / box.width, 0, 1) * windowSpan;
  };

  const moveHandle = (event: { clientX: number }) => {
    if (!dragRef.current) return;
    const time = timeAt(event.clientX);
    setBounds((current) => dragRef.current === "start"
      ? { ...current, start: clamp(time, windowStart, current.end - 0.05) }
      : { ...current, end: clamp(time, current.start + 0.05, windowEnd) });
  };

  return (
    <TranscriptFloatingLayer anchor={anchor}>
    <div className="timing-popover" role="dialog" aria-label="Adjust word timing">
      <div
        className="timing-strip"
        onPointerDown={(event) => { try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or exotic pointers */ } }}
        onPointerMove={moveHandle}
        onPointerUp={() => { dragRef.current = null; }}
        onPointerCancel={() => { dragRef.current = null; }}
        onLostPointerCapture={() => { dragRef.current = null; }}
        ref={stripRef}
      >
        {peaks.map((peak, index) => <span key={index} style={{ height: `${Math.max(6, Math.min(100, peak * 100))}%` }} />)}
        <div className="timing-window" style={{ left: `${percent(bounds.start)}%`, width: `${Math.max(1, percent(bounds.end) - percent(bounds.start))}%` }} />
        <button aria-label="Drag timing start" className="timing-handle" onPointerDown={(event) => { event.stopPropagation(); dragRef.current = "start"; try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or exotic pointers */ } }} onPointerMove={moveHandle} onPointerUp={() => { dragRef.current = null; }} onPointerCancel={() => { dragRef.current = null; }} onLostPointerCapture={() => { dragRef.current = null; }} style={{ left: `${percent(bounds.start)}%` }} type="button" />
        <button aria-label="Drag timing end" className="timing-handle end" onPointerDown={(event) => { event.stopPropagation(); dragRef.current = "end"; try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or exotic pointers */ } }} onPointerMove={moveHandle} onPointerUp={() => { dragRef.current = null; }} onPointerCancel={() => { dragRef.current = null; }} onLostPointerCapture={() => { dragRef.current = null; }} style={{ left: `${percent(bounds.end)}%` }} type="button" />
      </div>
      <div className="timing-actions">
        <span>{formatTime(bounds.start)} – {formatTime(bounds.end)}</span>
        <button className="secondary-button" onClick={onCancel} type="button">Cancel</button>
        <button className="primary-button" onClick={() => onApply(bounds.start, bounds.end)} type="button">Apply</button>
      </div>
    </div>
    </TranscriptFloatingLayer>
  );
}

/** Floating toolbar anchored under the selected words, Opus-style. */
function SelectionToolbar({
  words,
  anchor,
  onSetClip,
  onTrimStart,
  onTrimEnd,
  onEdit,
  onTiming,
  onSetCaptions,
  onDelete,
  onRestore,
  onDismiss,
  canEdit,
  hasCaptions,
  hasHiddenCaptions,
}: {
  words: TranscriptWord[];
  anchor: TranscriptOverlayAnchor;
  onSetClip: () => void;
  onTrimStart: () => void;
  onTrimEnd: () => void;
  onEdit: () => void;
  onTiming: () => void;
  onSetCaptions?: (visible: boolean) => void;
  onDelete?: () => void;
  onRestore?: () => void;
  onDismiss: () => void;
  canEdit: boolean;
  hasCaptions: boolean;
  hasHiddenCaptions: boolean;
}) {
  const span = wordSpanBounds(words);
  return (
    <TranscriptFloatingLayer anchor={anchor}>
    <div className="selection-toolbar" role="toolbar" aria-label="Selected words">
      <span className="selection-toolbar-range">{formatTime(span.start)}–{formatTime(span.end)}</span>
      <button onClick={onSetClip} title="Make the clip exactly this selection" type="button"><Scissors size={13} /> Clip to selection</button>
      <button onClick={onTrimStart} title="Start the clip at the first selected word" type="button"><ArrowLeftToLine size={13} /> Start here</button>
      <button onClick={onTrimEnd} title="End the clip after the last selected word" type="button"><ArrowRightToLine size={13} /> End here</button>
      {canEdit && <button onClick={onEdit} title="Correct this word's caption text" type="button"><Pencil size={13} /> Edit</button>}
      {onSetCaptions && hasCaptions && <button onClick={() => onSetCaptions(false)} title="Hide the selected captions and keep the video and audio" type="button"><TextCursorInput size={13} /> Remove captions only</button>}
      {onSetCaptions && hasHiddenCaptions && <button onClick={() => onSetCaptions(true)} title="Restore missing captions in this selection without changing the video" type="button"><TextCursorInput size={13} /> Restore captions</button>}
      <button onClick={onTiming} title="Fine-tune when these caption words appear" type="button"><AudioLines size={13} /> Timing</button>
      {onRestore && <button onClick={onRestore} title="Restore the selected footage and captions; keep cuts outside the selection" type="button"><CornerDownLeft size={13} /> Add subtitles + video back</button>}
      {onDelete && <button className="selection-toolbar-danger" onClick={onDelete} title="Cut these words and their sound out of the clip" type="button"><Trash2 size={13} /> Remove subtitle + video</button>}
      <button aria-label="Dismiss selection" className="selection-toolbar-close" onClick={onDismiss} type="button"><X size={12} /></button>
    </div>
    </TranscriptFloatingLayer>
  );
}

function WordActionMenu({
  word,
  anchor,
  hasSubtitle,
  removedCutId,
  outsideClip,
  onToggleSubtitle,
  onRemoveVideo,
  onRestoreRemoved,
  onTrimStart,
  onTrimEnd,
  onDismiss,
  onEdit,
  onInsert,
  onTiming,
}: {
  word: TranscriptWord;
  anchor: TranscriptOverlayAnchor;
  hasSubtitle: boolean;
  removedCutId?: string;
  outsideClip: boolean;
  onToggleSubtitle?: () => void;
  onRemoveVideo?: () => void;
  onRestoreRemoved?: () => void;
  onTrimStart: () => void;
  onTrimEnd: () => void;
  onDismiss: () => void;
  onEdit?: () => void;
  onInsert?: (side: "before" | "after") => void;
  onTiming?: () => void;
}) {
  const removed = Boolean(removedCutId);
  return (
    <TranscriptFloatingLayer anchor={anchor}>
    <div className="word-action-menu" role="toolbar" aria-label={`Actions for ${word.text}`}>
      <header><strong>{word.text}</strong><span>{formatTime(word.start)}–{formatTime(word.end)}</span><button aria-label="Close word actions" onClick={onDismiss} type="button"><X size={12} /></button></header>
      <div>
        {onEdit && <button onClick={onEdit} type="button"><Pencil size={14} /><span>Edit word<small>Double-click a word to correct it</small></span></button>}
        {onTiming && <button onClick={onTiming} type="button"><AudioLines size={14} /><span>Timing<small>Adjust when this word appears</small></span></button>}
        {onInsert && !removed && hasSubtitle && <>
          <button onClick={() => onInsert("before")} type="button"><Plus size={14} /><span>Add word before<small>Or add a missing phrase</small></span></button>
          <button onClick={() => onInsert("after")} type="button"><Plus size={14} /><span>Add word after<small>Or add a missing phrase</small></span></button>
        </>}
        {removed ? (
          <button disabled={!onRestoreRemoved} onClick={onRestoreRemoved} type="button">
            <CornerDownLeft size={14} /><span>Add subtitle + video back<small>Restore this word’s footage and caption</small></span>
          </button>
        ) : (
          <>
            <button disabled={!onToggleSubtitle || outsideClip} onClick={onToggleSubtitle} type="button">
              <TextCursorInput size={14} /><span>{hasSubtitle ? "Remove word subtitle" : "Restore word subtitle"}<small>{outsideClip ? "Outside the clip — use Set as start/end" : hasSubtitle ? "Keep the video and sound" : "Show this word on screen again"}</small></span>
            </button>
            <button className="danger" disabled={!onRemoveVideo || outsideClip} onClick={onRemoveVideo} type="button">
              <Scissors size={14} /><span>Remove subtitle + video<small>{outsideClip ? "Outside the clip — nothing to remove" : "Also removes this word’s sound"}</small></span>
            </button>
          </>
        )}
        <button onClick={onTrimStart} type="button">
          <ArrowLeftToLine size={14} /><span>Set as start of clip<small>Everything before this word is excluded; a removed section here comes back</small></span>
        </button>
        <button onClick={onTrimEnd} type="button">
          <ArrowRightToLine size={14} /><span>Set as end of clip<small>The clip finishes after this word; a removed section here comes back</small></span>
        </button>
      </div>
    </div>
    </TranscriptFloatingLayer>
  );
}

function TranscriptPanelComponent({
  accuracyPanel,
  cameraScenes,
  sceneOrder,
  candidate,
  currentTime,
  clipStart,
  clipEnd,
  onSeek,
  onSelectRange,
  onTrimBoundary,
  onEditWord,
  onInsertWords,
  scriptWords,
  onExtendClip,
  montage,
  onExtendPart,
  onAdjustTiming,
  cuts = [],
  onRemoveRange,
  onRestoreCut,
  onRestoreRange,
  onRemoveAllPauses,
  onSpeechCleanup,
  captionWords,
  onToggleWordSubtitle,
  onSetWordSubtitles,
}: TranscriptPanelProps) {
  const [timingWords, setTimingWords] = useState<TranscriptWord[] | null>(null);
  const [timingAnchor, setTimingAnchor] = useState<TranscriptOverlayAnchor | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [filterRemoved, setFilterRemoved] = useState(false);
  const [query, setQuery] = useState("");
  const [activeSearchMatch, setActiveSearchMatch] = useState(0);
  const [selection, setSelection] = useState<WordSelection | null>(null);
  const [dragging, setDragging] = useState(false);
  const [toolbarAnchor, setToolbarAnchor] = useState<TranscriptOverlayAnchor | null>(null);
  const [editingWordId, setEditingWordId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [insertion, setInsertion] = useState<{ word: TranscriptWord; side: "before" | "after" } | null>(null);
  const [insertText, setInsertText] = useState("");
  const [insertError, setInsertError] = useState("");
  const lastWordClick = useRef<{ id: string; time: number } | null>(null);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [pauseCleanup, setPauseCleanup] = useState(true);
  const [fillerCleanup, setFillerCleanup] = useState(true);
  const [pauseThreshold, setPauseThreshold] = useState(.5);
  const [activePause, setActivePause] = useState(0);
  const [activeFiller, setActiveFiller] = useState(0);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const activeWordRef = useRef<HTMLButtonElement | null>(null);
  const wordRefs = useRef(new Map<number, HTMLButtonElement>());
  const dragRef = useRef<{ fromIndex: number; toIndex: number; moved: boolean; pointerId: number; x: number; y: number } | null>(null);
  const manualScrollUntil = useRef(0);

  const systemGapCuts = useMemo(
    () => cuts.filter((cut) => cut.source === "system"),
    [cuts],
  );

  const sourceClipWords = useMemo(
    // Opus presents the clip's editable script, not a dimmed slice of the
    // whole episode. Extra context belongs in the explicit Extend clip flow.
    () => {
      const saved = new Map([...(scriptWords ?? []), ...(captionWords ?? [])].map(word => [word.id, word]));
      const source = scriptWords ?? candidate.words;
      const sourceIds = new Set(source.map(word => word.id));
      const filtered = [...source.map(word => {
        const caption = saved.get(word.id);
        return caption ? { ...word, text: caption.text, start: caption.start, end: caption.end } : word;
      }), ...[...saved.values()].filter(word => word.id.startsWith("manual-") && !sourceIds.has(word.id))]
        .filter(word => word.end >= clipStart - .05 && word.start <= clipEnd + .05)
        .filter(word => {
          if (!systemGapCuts.length) return true;
          const mid = (word.start + word.end) / 2;
          return !systemGapCuts.some((cut) => mid >= cut.start - .01 && mid <= cut.end + .01);
        });

      if (cameraScenes?.length && sceneOrder?.length) {
        const orderIndex = new Map(sceneOrder.map((id, index) => [id, index]));
        const sceneRank = (time: number): number => {
          const found = cameraScenes.find((scene, index) => (
            time >= scene.start - .001 && (time < scene.end - .001 || (index === cameraScenes.length - 1 && time <= scene.end + .001))
          ));
          return found ? (orderIndex.get(found.id) ?? Number.MAX_SAFE_INTEGER) : Number.MAX_SAFE_INTEGER;
        };
        return filtered.sort((a, b) => {
          const rankDiff = sceneRank((a.start + a.end) / 2) - sceneRank((b.start + b.end) / 2);
          return rankDiff !== 0 ? rankDiff : a.start - b.start;
        });
      }
      return filtered.sort((a, b) => a.start - b.start);
    },
    [cameraScenes, candidate.words, captionWords, clipEnd, clipStart, sceneOrder, scriptWords, systemGapCuts],
  );
  const captionMatches = useMemo(() => {
    const captions = captionWords ?? candidate.words.map((word) => ({ ...word, originalText: word.text, lineBreakAfter: false }));
    const matches = new Map<string, CaptionWord>();
    const byId = new Map(captions.map((word) => [word.id, word]));
    for (const word of sourceClipWords) {
      const direct = byId.get(word.id);
      if (direct) { matches.set(word.id, direct); continue; }
      // Imported/saved templates can own stable caption IDs that differ from
      // transcript IDs. Timing is the authoritative identity in that case.
      let nearest: CaptionWord | undefined;
      let nearestDistance = Number.POSITIVE_INFINITY;
      for (const caption of captions) {
        if (caption.id.startsWith("manual-") || word.id.startsWith("manual-")) continue;
        const distance = Math.abs(caption.start - word.start) + Math.abs(caption.end - word.end);
        if (distance < nearestDistance) { nearest = caption; nearestDistance = distance; }
      }
      if (nearest && nearestDistance <= .12) matches.set(word.id, nearest);
    }
    return matches;
  }, [candidate.words, captionWords, sourceClipWords]);
  // The source transcript is immutable. User corrections live in the saved
  // caption timeline, so merge their text back into the editable script. This
  // keeps Enter corrections visible and makes the transcript match subtitles
  // and export without rewriting the original transcription.
  const clipWords = useMemo(() => sourceClipWords.map((word) => {
    const caption = captionMatches.get(word.id);
    return caption ? { ...word, text: caption.text, start: caption.start, end: caption.end } : word;
  }), [captionMatches, sourceClipWords]);
  const activeWordId = useMemo(() => clipWords.find((word) => currentTime >= word.start && currentTime < word.end)?.id, [clipWords, currentTime]);
  const selectedRange = useMemo(() => {
    if (!selection) return null;
    const from = Math.min(selection.fromIndex, selection.toIndex);
    const to = Math.max(selection.fromIndex, selection.toIndex);
    return { from, to, words: clipWords.slice(from, to + 1) };
  }, [clipWords, selection]);
  const captionWordIds = useMemo(() => new Set(captionMatches.keys()), [captionMatches]);
  const selectionHasCut = Boolean(selectedRange?.words.length && cuts.some(cut => cut.start < selectedRange.words.at(-1)!.end && cut.end > selectedRange.words[0].start));
  const selectionFullyCut = Boolean(selectedRange?.words.length && selectedRange.words.every(word => cuts.some(cut => cut.start <= (word.start + word.end) / 2 && cut.end >= (word.start + word.end) / 2)));
  const cleanupPauses = useMemo(() => clipWords.slice(1).map((word, index) => ({ start: clipWords[index].end, end: word.start })).filter((gap) => gap.end - gap.start >= pauseThreshold), [clipWords, pauseThreshold]);
  const cleanupFillers = useMemo(() => {
    const fillers = new Set(["um", "uh", "erm", "er", "ah", "hmm", "basically", "literally"]);
    return clipWords.filter((word) => fillers.has(word.text.toLocaleLowerCase().replace(/[^a-z']/g, "")));
  }, [clipWords]);
  const searchMatches = useMemo(() => {
    const tokens = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    if (!tokens.length) return [] as Array<{ from: number; to: number }>;
    const normalizedWords = clipWords.map((word) => word.text.toLocaleLowerCase().replace(/^[^\p{L}\p{N}']+|[^\p{L}\p{N}']+$/gu, ""));
    const matches: Array<{ from: number; to: number }> = [];
    for (let from = 0; from <= normalizedWords.length - tokens.length; from += 1) {
      if (tokens.every((token, offset) => normalizedWords[from + offset].includes(token))) {
        matches.push({ from, to: from + tokens.length - 1 });
      }
    }
    return matches;
  }, [clipWords, query]);
  const searchWordIndexes = useMemo(
    () => new Set(searchMatches.flatMap((match) => Array.from({ length: match.to - match.from + 1 }, (_, offset) => match.from + offset))),
    [searchMatches],
  );
  const activeSearchIndexes = useMemo(() => {
    const match = searchMatches[activeSearchMatch];
    return new Set(match ? Array.from({ length: match.to - match.from + 1 }, (_, offset) => match.from + offset) : []);
  }, [activeSearchMatch, searchMatches]);

  useEffect(() => {
    // Word indexes shift when the clip moves; a stale selection would act on
    // the wrong words, so drop it instead of remapping.
    dragRef.current = null;
    lastWordClick.current = null;
    setInsertion(null);
    setDragging(false);
    setSelection(null);
    setToolbarAnchor(null);
    setEditingWordId(null);
    setTimingWords(null);
  }, [clipStart, clipEnd, candidate.id, candidate.words]);

  const lastSearchSeekRef = useRef<string>("");
  useEffect(() => { setActiveSearchMatch(0); lastSearchSeekRef.current = ""; }, [query, candidate.id]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed || !searchMatches.length) {
      lastSearchSeekRef.current = "";
      return;
    }
    const idx = Math.min(activeSearchMatch, searchMatches.length - 1);
    const seekKey = `${candidate.id}::${trimmed}::${idx}`;
    if (lastSearchSeekRef.current === seekKey) return;
    lastSearchSeekRef.current = seekKey;
    const match = searchMatches[idx];
    const targetWord = clipWords[match.from];
    if (!targetWord) return;
    const element = wordRefs.current.get(match.from);
    element?.scrollIntoView?.({ block: "center", behavior: "smooth" });
    onSeek(targetWord.start);
  }, [activeSearchMatch, candidate.id, clipWords, onSeek, query, searchMatches]);

  const moveSearch = (direction: number) => {
    if (!searchMatches.length) return;
    setActiveSearchMatch((current) => (current + direction + searchMatches.length) % searchMatches.length);
  };

  useEffect(() => {
    if (dragRef.current || Date.now() < manualScrollUntil.current || selection || insertion || editingWordId || !activeWordId || !activeWordRef.current || typeof activeWordRef.current.scrollIntoView !== "function") return;
    const viewport = bodyRef.current?.getBoundingClientRect();
    const word = activeWordRef.current.getBoundingClientRect();
    // Do not restart a smooth scroll on every spoken word. Keep a generous
    // reading band and scroll only when the active line approaches its edge.
    if (viewport && viewport.height > 0 && word.top >= viewport.top + viewport.height * .15
      && word.bottom <= viewport.bottom - viewport.height * .15) return;
    activeWordRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [activeWordId, editingWordId, insertion, selection]);

  useEffect(() => {
    if (!cleanupOpen && !searchOpen && !selection && !insertion && !timingWords && !editingWordId) return;
    const closeTransientEditors = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setInsertion(null);
      setCleanupOpen(false);
      setSearchOpen(false);
      setQuery("");
      setSelection(null);
      setToolbarAnchor(null);
      setTimingWords(null);
      setTimingAnchor(null);
      setEditingWordId(null);
    };
    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (cleanupOpen && !target.closest(".speech-cleanup-button, .speech-cleanup-popover")) setCleanupOpen(false);
      if ((selection || timingWords) && !target.closest(".transcript-word, .transcript-floating-layer")) {
        setSelection(null);
        setToolbarAnchor(null);
        setTimingWords(null);
        setTimingAnchor(null);
      }
    };
    window.addEventListener("keydown", closeTransientEditors);
    window.addEventListener("pointerdown", closeOnOutsidePointer, true);
    return () => {
      window.removeEventListener("keydown", closeTransientEditors);
      window.removeEventListener("pointerdown", closeOnOutsidePointer, true);
    };
  }, [cleanupOpen, editingWordId, insertion, searchOpen, selection, timingWords]);

  const placeToolbar = (lastWordElement: HTMLElement) => {
    const body = bodyRef.current;
    if (!body) return;
    const wordBounds = lastWordElement.getBoundingClientRect();
    const bodyBounds = body.getBoundingClientRect();
    setToolbarAnchor({
      top: wordBounds.bottom - bodyBounds.top + body.scrollTop + 8,
      wordTop: wordBounds.top - bodyBounds.top + body.scrollTop,
      align: wordBounds.left + wordBounds.width / 2 < bodyBounds.left + bodyBounds.width / 2 ? "start" : "end",
    });
  };

  const wordBoxesRef = useRef<Array<{ index: number; rect: DOMRect }>>([]);
  const geometryScrollTop = useRef(0);
  const dragFrame = useRef(0);

  const updateDragPoint = (x: number, y: number, fallback?: EventTarget | null) => {
    const drag = dragRef.current;
    const body = bodyRef.current;
    if (!drag || !body) return;
    drag.x = x; drag.y = y;
    const hit = typeof document.elementFromPoint === "function" ? document.elementFromPoint(x, y) : fallback;
    const button = hit instanceof Element ? hit.closest<HTMLElement>("[data-word-index]") : null;
    let index = button && body.contains(button) ? Number(button.dataset.wordIndex) : undefined;
    if (index === undefined) {
      // Whitespace and line ends still have a predictable nearest word. Measure
      // lazily only when a drag actually crosses whitespace so simple clicks pay zero layout cost.
      if (!wordBoxesRef.current.length) {
        wordBoxesRef.current = [...wordRefs.current]
          .map(([wordIdx, element]) => ({ index: wordIdx, rect: element.getBoundingClientRect() }))
          .filter((item) => item.rect.width > 0 && item.rect.height > 0);
        geometryScrollTop.current = body.scrollTop;
      }
      const shiftedY = y + body.scrollTop - geometryScrollTop.current;
      let bestY = Infinity, bestX = Infinity;
      for (const item of wordBoxesRef.current) {
        const r = item.rect;
        const dy = Math.max(r.top - shiftedY, 0, shiftedY - r.bottom);
        const dx = Math.max(r.left - x, 0, x - r.right);
        if (dy < bestY || (dy === bestY && dx < bestX)) { bestY = dy; bestX = dx; index = item.index; }
      }
    }
    if (index === undefined || !Number.isInteger(index) || !clipWords[index]) return;
    if (index !== drag.fromIndex) drag.moved = true;
    if (index !== drag.toIndex) {
      drag.toIndex = index;
      setSelection({ fromIndex: drag.fromIndex, toIndex: index });
    }
  };

  const beginWordDrag = (index: number, event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const body = bodyRef.current;
    if (!body) return;
    dragRef.current = { fromIndex: index, toIndex: index, moved: false, pointerId: event.pointerId, x: event.clientX, y: event.clientY };
    wordBoxesRef.current = [];
    geometryScrollTop.current = body.scrollTop;
    try { body.setPointerCapture(event.pointerId); } catch { /* synthetic pointers */ }
    setSelection({ fromIndex: index, toIndex: index });
    setDragging(true);
    setToolbarAnchor(null);
    setEditingWordId(null);
    setInsertion(null);
    setTimingWords(null);
  };

  useEffect(() => {
    const release = () => {
      const drag = dragRef.current;
      dragRef.current = null;
      setDragging(false);
      if (drag) { try { bodyRef.current?.releasePointerCapture(drag.pointerId); } catch { /* already released */ } }
    };
    const move = (event: PointerEvent) => {
      if (!dragRef.current || event.pointerId !== dragRef.current.pointerId) return;
      updateDragPoint(event.clientX, event.clientY, event.target);
    };
    const end = (event: PointerEvent) => {
      const drag = dragRef.current;
      if (!drag || event.pointerId !== drag.pointerId) return;
      // Last known endpoint survives release outside the panel. Do not let
      // pointer capture's original target snap it back to the first word.
      const range = { fromIndex: drag.fromIndex, toIndex: drag.toIndex };
      const element = wordRefs.current.get(drag.toIndex);
      release();
      setSelection(range);
      if (element) placeToolbar(element);
      if (!drag.moved) {
        const word = clipWords[drag.fromIndex];
        if (!word) return;
        const now = Date.now();
        // Capture retargets native dblclick to the body; recognise it here too.
        if (onEditWord && lastWordClick.current?.id === word.id && now - lastWordClick.current.time < 450) {
          setEditingWordId(word.id); setEditDraft(word.text);
          setSelection(null); setToolbarAnchor(null); lastWordClick.current = null;
        } else { lastWordClick.current = { id: word.id, time: now }; onSeek(word.start); }
      } else lastWordClick.current = null;
    };
    const cancel = () => { if (!dragRef.current) return; release(); setSelection(null); setToolbarAnchor(null); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape" && !event.defaultPrevented && dragRef.current) { event.preventDefault(); cancel(); } };
    const scrollAtEdge = () => {
      const drag = dragRef.current, body = bodyRef.current;
      if (drag && body) {
        const rect = body.getBoundingClientRect();
        if (rect.height > 0) {
          const delta = drag.y < rect.top + 28 ? -8 : drag.y > rect.bottom - 28 ? 8 : 0;
          if (delta) { body.scrollTop += delta; updateDragPoint(drag.x, drag.y); }
        }
      }
      dragFrame.current = requestAnimationFrame(scrollAtEdge);
    };
    if (dragging) dragFrame.current = requestAnimationFrame(scrollAtEdge);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("blur", cancel);
    window.addEventListener("keydown", escape);
    return () => {
      cancelAnimationFrame(dragFrame.current);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", cancel);
      window.removeEventListener("blur", cancel);
      window.removeEventListener("keydown", escape);
    };
  }, [clipWords, onSeek, onEditWord, dragging]);

  const dismissSelection = () => {
    lastWordClick.current = null;
    setSelection(null);
    setToolbarAnchor(null);
    setTimingWords(null);
    setTimingAnchor(null);
  };

  const applySelection = (apply: (start: number, end: number) => void) => {
    if (!selectedRange?.words.length) return;
    const span = wordSpanBounds(selectedRange.words);
    apply(span.start, span.end);
    dismissSelection();
  };

  // With several words selected, Delete removes those words - the same as the
  // toolbar's red button - rather than falling through to the timeline, which
  // would remove the whole chunk under the playhead.
  const deleteSelectedWords = useRef<(() => void) | null>(null);
  deleteSelectedWords.current = onRemoveRange && selectedRange && selectedRange.words.length > 1 && !dragging && !timingWords && !selectionFullyCut
    ? () => applySelection((start, end) => onRemoveRange(Math.max(clipStart, start - 0.02), Math.min(clipEnd, end + 0.02)))
    : null;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.key !== "Delete" && event.key !== "Backspace") || event.ctrlKey || event.metaKey || event.altKey) return;
      const remove = deleteSelectedWords.current;
      const typing = event.target instanceof Element && Boolean(event.target.closest("input, textarea, select, [contenteditable='true']"));
      if (!remove || typing || document.querySelector("[aria-modal='true']")) return;
      event.preventDefault();
      event.stopPropagation();
      remove();
    };
    // Capture phase: the timeline listens for the same key further along.
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, []);

  const startInlineEdit = () => {
    if (!selectedRange?.words.length) return;
    const word = selectedRange.words[0];
    setEditingWordId(word.id);
    setEditDraft(word.text);
    dismissSelection();
  };

  const commitInlineEdit = () => {
    if (editingWordId && onEditWord && editDraft.trim()) onEditWord(captionMatches.get(editingWordId)?.id ?? editingWordId, editDraft.trim());
    setEditingWordId(null);
  };
  const downloadSubtitles = () => {
    const words = (captionWords ?? []).filter((word) => word.start >= clipStart - .05 && word.end <= clipEnd + .05);
    const blob = new Blob([captionsToSrt(words)], { type: "application/x-subrip;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${candidate.title.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "") || "clip"}.srt`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="transcript-panel panel-surface" aria-label="Editable script">
      <div className="transcript-heading">
        <div>{(onSpeechCleanup || onRemoveAllPauses) && <button aria-expanded={cleanupOpen} className="speech-cleanup-button" onClick={() => setCleanupOpen((open) => !open)} type="button"><Scissors size={13} /> Speech cleanup</button>}</div>
        <div className="script-heading-actions">
          {searchOpen ? <label className="script-search"><Search size={13} /><input aria-label="Search script" autoFocus onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); moveSearch(event.shiftKey ? -1 : 1); } }} placeholder="Find a phrase" value={query} />{query.trim() && <span>{searchMatches.length ? `${Math.min(activeSearchMatch + 1, searchMatches.length)}/${searchMatches.length}` : "0"}</span>}<button aria-label="Previous script match" disabled={!searchMatches.length} onClick={() => moveSearch(-1)} type="button"><ChevronUp size={12} /></button><button aria-label="Next script match" disabled={!searchMatches.length} onClick={() => moveSearch(1)} type="button"><ChevronDown size={12} /></button><button aria-label="Close script search" onClick={() => { setSearchOpen(false); setQuery(""); }} type="button"><X size={12} /></button></label> : <button aria-label="Search script" className="script-icon-button" onClick={() => setSearchOpen(true)} type="button"><Search size={14} /></button>}
          <button aria-label="Filter deleted words" aria-pressed={filterRemoved} className={`script-icon-button${filterRemoved ? " active" : ""}`} onClick={() => setFilterRemoved((active) => !active)} title={filterRemoved ? "Show deleted words" : "Hide deleted words"} type="button"><Filter size={14} /></button>
          <button aria-label="Subtitle export options" className="script-icon-button" disabled={!(captionWords?.length)} onClick={downloadSubtitles} title="Download captions as SRT" type="button"><Download size={14} /></button>
        </div>
      </div>
      {accuracyPanel}
      {cleanupOpen && <div aria-label="Speech cleanup" className="speech-cleanup-popover" role="dialog">
        <header><strong>Speech cleanup</strong><button aria-label="Close speech cleanup" onClick={() => setCleanupOpen(false)} type="button"><X size={13} /></button></header>
        <section><label><input checked={pauseCleanup} onChange={(event) => setPauseCleanup(event.target.checked)} type="checkbox" /><strong>Pause duration</strong></label><span><b>{cleanupPauses.length}</b> pauses found</span><div><button aria-label="Previous pause" disabled={!cleanupPauses.length} onClick={() => { const next = (activePause - 1 + cleanupPauses.length) % cleanupPauses.length; setActivePause(next); onSeek(cleanupPauses[next].start); }} type="button"><ChevronUp size={12} /></button><small>{cleanupPauses.length ? `${Math.min(activePause + 1, cleanupPauses.length)}/${cleanupPauses.length}` : "0/0"}</small><button aria-label="Next pause" disabled={!cleanupPauses.length} onClick={() => { const next = (activePause + 1) % cleanupPauses.length; setActivePause(next); onSeek(cleanupPauses[next].start); }} type="button"><ChevronDown size={12} /></button></div><label className="cleanup-slider"><small>Pause duration</small><input aria-label="Pause duration threshold" max="1.5" min=".2" onChange={(event) => { setPauseThreshold(Number(event.target.value)); setActivePause(0); }} step=".05" type="range" value={pauseThreshold} /><b>{pauseThreshold.toFixed(1)}s</b></label></section>
        <section><label><input checked={fillerCleanup} onChange={(event) => setFillerCleanup(event.target.checked)} type="checkbox" /><strong>All filler words</strong></label><span><b>{cleanupFillers.length}</b> filler words found</span><div><button aria-label="Previous filler word" disabled={!cleanupFillers.length} onClick={() => { const next = (activeFiller - 1 + cleanupFillers.length) % cleanupFillers.length; setActiveFiller(next); onSeek(cleanupFillers[next].start); }} type="button"><ChevronUp size={12} /></button><small>{cleanupFillers.length ? `${Math.min(activeFiller + 1, cleanupFillers.length)}/${cleanupFillers.length}` : "0/0"}</small><button aria-label="Next filler word" disabled={!cleanupFillers.length} onClick={() => { const next = (activeFiller + 1) % cleanupFillers.length; setActiveFiller(next); onSeek(cleanupFillers[next].start); }} type="button"><ChevronDown size={12} /></button></div></section>
        <footer><span><strong>Bad takes</strong><small>Manual transcript cuts stay available</small></span><button className="primary-button" disabled={(!pauseCleanup || !cleanupPauses.length) && (!fillerCleanup || !cleanupFillers.length)} onClick={() => { if (onSpeechCleanup) onSpeechCleanup(pauseCleanup ? pauseThreshold : Number.POSITIVE_INFINITY, fillerCleanup); else onRemoveAllPauses?.(); setCleanupOpen(false); }} type="button">Remove all</button></footer>
      </div>}
      <div
        className={`transcript-body ${selection ? "selecting" : ""} ${dragging ? "dragging-words" : ""} ${filterRemoved ? "filter-removed" : ""}`}
        onWheel={() => { manualScrollUntil.current = Date.now() + 3000; }}
        ref={bodyRef}
      >
        {montage && onExtendPart
          ? <div className="script-extend-row montage-extend-row"><MontagePartDivider boundary={0} montage={montage} onExtendPart={onExtendPart} /></div>
          : onExtendClip && <div className="script-extend-row"><button aria-label="Extend clip" onClick={onExtendClip} title="Pull more of the source transcript into this clip" type="button"><Plus size={13} /> Extend a clip</button></div>}
        {clipWords.map((word, index) => {
          const active = currentTime >= word.start && currentTime < word.end;
          const inClip = word.end >= clipStart - 0.05 && word.start <= clipEnd + 0.05;
          const previousWord = clipWords[index - 1];
          const crossedSplice = Boolean(previousWord && (
            word.start < previousWord.end - 0.05
            || systemGapCuts.some((cut) => cut.start >= previousWord.end - 0.15 && cut.end <= word.start + 0.15)
          ));
          const gap = previousWord && !crossedSplice ? Math.max(0, word.start - previousWord.end) : 0;
          // A montage part boundary falls between the last word of one part
          // and the first word of the next; the "+" there pulls more footage
          // from either part's own episode.
          const wordMidpoint = (word.start + word.end) / 2;
          const previousMidpoint = previousWord ? (previousWord.start + previousWord.end) / 2 : Number.NEGATIVE_INFINITY;
          const partBoundary = montage && onExtendPart && previousWord
            ? montage.pieces.find((piece) => piece.index > 0 && piece.start > previousMidpoint && piece.start <= wordMidpoint)?.index
            : undefined;
          const sectionBreak = gap >= 0.85;
          const matchesSearch = searchWordIndexes.has(index);
          const activeSearch = activeSearchIndexes.has(index);
          const selected = selectedRange ? index >= selectedRange.from && index <= selectedRange.to : false;
          const subtitleHidden = !captionWordIds.has(word.id);
          const videoRemoved = Boolean(cuts.find((cut) => cut.start <= (word.start + word.end) / 2 && cut.end >= (word.start + word.end) / 2));
          return (
            <span className="transcript-word-wrap" key={word.id}>
              {partBoundary !== undefined && montage && onExtendPart && <MontagePartDivider boundary={partBoundary} montage={montage} onExtendPart={onExtendPart} />}
              {gap >= 0.35 && partBoundary === undefined && (() => {
                const pause = speechPauseCut(previousWord.end, word.start);
                const coveringCut = pause && cuts.find((cut) => cut.start <= pause.start + .001 && cut.end >= pause.end - .001);
                const removable = Boolean(onRemoveRange && pause) && gap >= 0.45 && previousWord.end >= clipStart && word.start <= clipEnd;
                return (
                  <span className={`script-pause-chip ${sectionBreak ? "major" : ""} ${coveringCut ? "is-removed" : ""}`}>
                    <button onClick={() => onSeek(previousWord.end)} title={`Pause from ${formatTime(previousWord.end)} to ${formatTime(word.start)}`} type="button">{gap.toFixed(2)}s</button>
                    {coveringCut && (onRestoreRange || onRestoreCut) ? (
                      <button aria-label={`Restore ${gap.toFixed(2)} second pause`} className="pause-chip-action" onClick={() => onRestoreRange ? onRestoreRange(previousWord.end, word.start, []) : onRestoreCut?.(coveringCut.id)} title="Restore this pause" type="button"><CornerDownLeft size={10} /></button>
                    ) : removable ? (
                      <button aria-label={`Remove ${gap.toFixed(2)} second pause`} className="pause-chip-action" onClick={() => { if (pause) onRemoveRange!(pause.start, pause.end); }} title="Shorten this pause, keeping room for word endings" type="button"><Scissors size={10} /></button>
                    ) : null}
                  </span>
                );
              })()}
              {editingWordId === word.id ? (
                <input
                  aria-label={`Edit caption word at ${formatTime(word.start)}`}
                  autoFocus
                  onFocus={event => event.currentTarget.select()}
                  className="transcript-word-input"
                  onBlur={commitInlineEdit}
                  onChange={(event) => setEditDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      event.stopPropagation();
                      commitInlineEdit();
                    } else if (event.key === "Escape") {
                      event.preventDefault();
                      event.stopPropagation();
                      setEditingWordId(null);
                    }
                  }}
                  size={Math.max(3, editDraft.length + 1)}
                  value={editDraft}
                />
              ) : (
                <button
                  className={`transcript-word ${active ? "active" : ""} ${!inClip ? "outside" : ""} ${selected ? "selected" : ""} ${subtitleHidden ? "subtitle-hidden" : ""} ${videoRemoved ? "video-removed" : ""} ${(word.confidence ?? 1) < 0.65 ? "uncertain" : ""} ${matchesSearch ? "search-match" : ""} ${activeSearch ? "search-current" : ""}`}
                  data-word-index={index}
                  onDoubleClick={() => { if (onEditWord && inClip) { setEditingWordId(word.id); setEditDraft(word.text); dismissSelection(); } }}
                  onPointerDown={(event) => beginWordDrag(index, event)}
                  ref={(element) => {
                    if (element) wordRefs.current.set(index, element); else wordRefs.current.delete(index);
                    if (active) activeWordRef.current = element;
                  }}
                  aria-description={`${formatTime(word.start)}${word.confidence === undefined ? "" : ` · ${Math.round(word.confidence * 100)}% confidence`}`}
                  type="button"
                >
                  {word.text}
                </button>
              )}{" "}
            </span>
          );
        })}
        {montage && onExtendPart && clipWords.length > 0 && <div className="script-extend-row montage-extend-row"><MontagePartDivider boundary={montage.pieces.length} montage={montage} onExtendPart={onExtendPart} /></div>}
        {!clipWords.length && (
          <div className="inline-empty"><MousePointer2 size={20} /><span>Transcript words will appear here after transcription.</span></div>
        )}
        {insertion && toolbarAnchor && <TranscriptFloatingLayer anchor={toolbarAnchor} avoidWord={false}>
          <form className="transcript-insert-form" aria-label={`Add words ${insertion.side}`} onSubmit={event => {
            event.preventDefault();
            try {
              onInsertWords?.(captionMatches.get(insertion.word.id)?.id ?? insertion.word.id, insertion.side, insertText);
              setInsertion(null); dismissSelection();
            } catch (error) { setInsertError(error instanceof Error ? error.message : "Could not add words."); }
          }}>
            <strong>Add words {insertion.side} “{insertion.word.text}”</strong>
            <input autoFocus aria-label="Missing words or phrase" placeholder="Type the missing word or phrase" maxLength={300} value={insertText} onChange={event => setInsertText(event.target.value)} />
            <small>Uses nearby subtitle timing. Play it back and use Timing to fine-tune. Audio and cuts stay unchanged.</small>
            {insertError && <span role="alert">{insertError}</span>}
            <footer><button type="button" onClick={() => { setInsertion(null); dismissSelection(); }}>Cancel</button><button className="primary-button" disabled={!insertText.trim()} type="submit">Add words</button></footer>
          </form>
        </TranscriptFloatingLayer>}
        {!dragging && selectedRange && toolbarAnchor && selectedRange.words.length === 1 && !timingWords && (() => {
          const menuWord = selectedRange.words[0];
          // Same midpoint rule as the strike-through display: a word shown as
          // removed must offer restore, even when a cut only covers most of it.
          const menuWordMidpoint = (menuWord.start + menuWord.end) / 2;
          const removedCut = cuts.find((cut) => cut.start <= menuWordMidpoint && cut.end >= menuWordMidpoint);
          return (
          <WordActionMenu
            anchor={toolbarAnchor}
            hasSubtitle={captionWordIds.has(menuWord.id)}
            onDismiss={dismissSelection}
            onEdit={onEditWord ? startInlineEdit : undefined}
            onTiming={onAdjustTiming ? () => { setTimingWords([menuWord]); setTimingAnchor(toolbarAnchor); } : undefined}
            onInsert={onInsertWords ? side => { setInsertion({ word: menuWord, side }); setInsertText(""); setInsertError(""); setSelection(null); lastWordClick.current = null; } : undefined}
            onRestoreRemoved={removedCut && (onRestoreRange || onRestoreCut) ? () => { if (onRestoreRange) onRestoreRange(Math.max(clipStart, menuWord.start - .02), Math.min(clipEnd, menuWord.end + .02), [menuWord]); else onRestoreCut?.(removedCut.id); dismissSelection(); } : undefined}
            outsideClip={menuWord.end <= clipStart || menuWord.start >= clipEnd}
            removedCutId={removedCut?.id}
            onRemoveVideo={onRemoveRange ? () => applySelection((start, end) => onRemoveRange(Math.max(clipStart, start - 0.02), Math.min(clipEnd, end + 0.02))) : undefined}
            onToggleSubtitle={onToggleWordSubtitle ? () => {
              const word = selectedRange.words[0];
              const caption = captionMatches.get(word.id);
              onToggleWordSubtitle(caption ? { ...word, id: caption.id } : word);
              dismissSelection();
            } : undefined}
            onTrimEnd={() => applySelection((_, end) => onTrimBoundary("end", end))}
            onTrimStart={() => applySelection((start) => onTrimBoundary("start", start))}
            word={menuWord}
          />
          );
        })()}
        {!dragging && selectedRange && toolbarAnchor && selectedRange.words.length > 1 && !timingWords && (
          <SelectionToolbar
            anchor={toolbarAnchor}
            canEdit={Boolean(onEditWord) && selectedRange.words.length === 1}
            hasCaptions={selectedRange.words.some((word) => captionWordIds.has(word.id))}
            hasHiddenCaptions={selectedRange.words.some((word) => !captionWordIds.has(word.id))}
            onDismiss={dismissSelection}
            onEdit={startInlineEdit}
            onDelete={onRemoveRange && !selectionFullyCut ? () => applySelection((start, end) => onRemoveRange(Math.max(clipStart, start - 0.02), Math.min(clipEnd, end + 0.02))) : undefined}
            onRestore={selectionHasCut && onRestoreRange ? () => { const span = wordSpanBounds(selectedRange.words); onRestoreRange(Math.max(clipStart, span.start - .02), Math.min(clipEnd, span.end + .02), selectedRange.words); dismissSelection(); } : undefined}
            onSetClip={() => applySelection(onSelectRange)}
            onTiming={() => { setTimingWords(selectedRange.words); setTimingAnchor(toolbarAnchor); }}
            onSetCaptions={onSetWordSubtitles && !selectionHasCut ? (visible) => {
              onSetWordSubtitles(selectedRange.words.map((word) => {
                const caption = captionMatches.get(word.id);
                return caption ? { ...word, id: caption.id } : word;
              }), visible);
              dismissSelection();
            } : undefined}
            onTrimEnd={() => applySelection((_, end) => onTrimBoundary("end", end))}
            onTrimStart={() => applySelection((start) => onTrimBoundary("start", start))}
            words={selectedRange.words}
          />
        )}
        {timingWords && timingAnchor && (
          <TimingPopover
            anchor={timingAnchor}
            candidate={candidate}
            onApply={(start, end) => {
              onAdjustTiming?.(timingWords.map((word) => captionMatches.get(word.id)?.id ?? word.id), start, end);
              setTimingWords(null);
              dismissSelection();
            }}
            onCancel={() => setTimingWords(null)}
            words={timingWords}
          />
        )}
      </div>
    </section>
  );
}

// The transcript can contain hundreds or thousands of word buttons. Camera,
// B-roll, text and music edits do not change any transcript props, so keep this
// expensive tree parked while the rest of the editor previews those drags.
export const TranscriptPanel = memo(TranscriptPanelComponent);
