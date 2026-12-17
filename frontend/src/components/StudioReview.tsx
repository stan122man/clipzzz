import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type RefObject } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, ArrowUp, ChevronDown, Clapperboard, Clock3, Focus, Headphones, LoaderCircle, Pause, Pencil, Play, Scissors, Sparkles, Volume2, VolumeX } from "lucide-react";
import { api } from "../api";
import { clipDay, reviewReason, reviewSeams, type ReviewGroup } from "../lib/clipReview";
import { clamp, clipTimeToSourceTime, effectiveClipDuration, formatRuntime, formatTime, sourceTimeToClipTime } from "../lib/timeline";
import { usePreparedPlayback } from "../lib/usePreparedPlayback";
import { seekVideo } from "../lib/videoSeek";
import type { CandidateDetail, CandidateSummary } from "../types";
import { clipProcessingProps } from "./ClipProcessing";
import { PreviewStage } from "./PreviewStage";
import "./StudioReview.css";

export interface ReviewPosition {
  id?: string;
  clipTime: number;
  scroll: number;
  muted: boolean;
  recentLimit?: number;
}

interface Props {
  group: ReviewGroup;
  groups: ReviewGroup[];
  position: RefObject<ReviewPosition>;
  onChoose: (id: string) => void;
  onEngage?: (selectedId?: string) => void;
  hasNewer?: boolean;
  followNewest?: boolean;
  onEdit: (id: string, order: string[], clipTime: number) => void;
}

const RECENT_PAGE = 30;

function groupLabel(group: ReviewGroup, index: number) {
  if (group.id === "recent") return "Recent clips";
  const auto = group.id.startsWith("run:");
  if (index === 0) return auto ? "Latest Auto Clip" : "Latest request";
  const date = new Date(group.createdAt.replace(" ", "T") + "Z");
  if (!Number.isFinite(date.valueOf())) return `Request ${index + 1}`;
  const when = date.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return auto ? `Auto Clip · ${when}` : when;
}

function clipHint(clip: CandidateSummary, check: boolean) {
  if (clip.processing) return <><LoaderCircle className="spin" /> Still editing</>;
  if (check) return <span className="review-concern"><Focus /> Check framing</span>;
  const removed = (clip.sourceSpan ?? clip.end - clip.start) - clip.duration;
  if (removed > .005) return <><Scissors /> {Number(removed.toFixed(2))}s cut</>;
  return clip.sourceName.replace(/\.[^.]+$/, "");
}

/** The queue owns selection. Only the selected clip mounts a player or asks
 * for its saved timeline; polling the library doesn't restart playback. */
export function StudioReview({ group, groups, position, onChoose, onEngage, hasNewer, followNewest, onEdit }: Props) {
  const { clips, job } = group;
  const recent = group.id === "recent";
  const [chosen, setChosen] = useState(position.current.id);
  const ready = useMemo(() => clips.filter((clip) => !clip.processing), [clips]);
  const selected = recent && followNewest ? ready[0] : ready.find((clip) => clip.id === chosen) ?? ready[0];
  const index = ready.indexOf(selected);
  // Keep the full navigation order, but don't mount hundreds of thumbnails
  // on startup. Next and returning from Edit can reveal a later page directly.
  const [limit, setLimit] = useState(followNewest ? RECENT_PAGE : position.current.recentLimit ?? RECENT_PAGE);
  const selectedPage = recent ? Math.ceil((clips.indexOf(selected) + 1) / RECENT_PAGE) : 0;
  const end = Math.max(limit, selectedPage * RECENT_PAGE);
  const visible = useMemo(() => (recent ? clips.slice(0, end) : clips), [recent, clips, end]);
  const more = Math.min(RECENT_PAGE, clips.length - visible.length);
  const days = useMemo(() => (recent ? visible.map((clip) => clipDay(clip.createdAt ?? clip.updatedAt)) : []), [recent, visible]);
  const [loaded, setLoaded] = useState<{ key: string; detail?: CandidateDetail; error?: string }>();
  const [retry, setRetry] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const activeRow = useRef<HTMLButtonElement>(null);
  const id = selected?.id;
  const key = `${id}:${selected?.timelineRevision ?? 0}:${Boolean(selected?.framingAttention)}:${retry}`;
  const detail = loaded?.key === key ? loaded.detail : undefined;
  const error = loaded?.key === key ? loaded.error : undefined;
  const running = job && ["queued", "running", "paused"].includes(job.status);
  const total = useMemo(() => (recent ? 0 : clips.reduce((sum, clip) => sum + clip.duration, 0)), [recent, clips]);
  const reason = selected && reviewReason(selected);
  const offset = groups[0]?.id === "recent" ? 1 : 0;
  const groupIndex = groups.findIndex((item) => item.id === group.id) - offset;
  const flagged = useMemo(() => new Set((recent ? groups : [group]).flatMap((item) =>
    item.job?.framingReviewIds ?? [])), [recent, groups, group]);
  const hasConcern = (clip: CandidateSummary) => Boolean(flagged.has(clip.id)
    || (clip.id === id && detail ? detail.framingPoints?.length : clip.framingAttention));

  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    void api.previewCandidate(id, controller.signal).then((next) => {
      if (!controller.signal.aborted) setLoaded({ key, detail: next });
    }).catch((caught) => {
      if (!controller.signal.aborted) setLoaded({ key, error: caught instanceof Error ? caught.message : "Preview unavailable" });
    });
    return () => controller.abort();
  }, [id, key]);

  useLayoutEffect(() => {
    if (list.current) list.current.scrollTop = position.current.scroll;
  }, [position]);
  useLayoutEffect(() => {
    if (!recent) return;
    position.current.recentLimit = end;
    if (end > limit) setLimit(end);
  }, [recent, end, limit, position]);
  useLayoutEffect(() => {
    // Include the date divider when jumping up from deep in the list.
    if (recent && followNewest && list.current) list.current.scrollTop = 0;
  }, [recent, followNewest, id]);
  const userScrolledList = useRef(false);
  useLayoutEffect(() => {
    // Remember the currently playing clip once the user starts reviewing.
    if (id) setChosen(id);
    if (position.current.id !== id) {
      position.current.id = id;
      position.current.clipTime = 0;
    }
    userScrolledList.current = false;
    // Only scroll the list. scrollIntoView can also push the player and the
    // request switcher offscreen in a narrow or short panel.
    const container = list.current;
    if (!container) return;
    const reveal = () => {
      if (userScrolledList.current) return;
      const row = activeRow.current?.getBoundingClientRect();
      if (!row) return;
      const bounds = container.getBoundingClientRect();
      if (row.top < bounds.top) container.scrollTop += row.top - bounds.top;
      else if (row.bottom > bounds.bottom) container.scrollTop += row.bottom - bounds.bottom;
    };
    reveal();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(reveal);
    observer.observe(container);
    return () => observer.disconnect();
  }, [id, position]);
  const previous = ready[index - 1];
  const next = ready[index + 1];
  const selectClip = useCallback((clip: CandidateSummary) => {
    onEngage?.(clip.id);
    setChosen(clip.id);
  }, [onEngage]);
  const navRef = useRef({ previous, next, selectClip });
  navRef.current = { previous, next, selectClip };
  useEffect(() => {
    const navigate = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.altKey || event.metaKey || event.ctrlKey
        || (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true'], [role='textbox']"))
        || document.querySelector("[aria-modal='true']")) return;
      const { previous: prevClip, next: nextClip, selectClip: chooseClip } = navRef.current;
      const target = event.key.toLowerCase() === "n" ? nextClip : event.key.toLowerCase() === "p" ? prevClip : undefined;
      if (target) { event.preventDefault(); chooseClip(target); }
    };
    window.addEventListener("keydown", navigate);
    return () => window.removeEventListener("keydown", navigate);
  }, []);

  const retryButton = <button type="button" className="review-small-button" onClick={() => setRetry((value) => value + 1)}>Retry preview</button>;
  return <section className="studio-review" aria-label="Review clips">
    <header className="review-header">
      <div className="review-batch-title">
        {recent ? <Clock3 size={16} /> : <Sparkles size={16} />}
        <strong>{groupLabel(group, groupIndex)}</strong>
        {groups.length > 1 && <>
          <ChevronDown size={15} />
          <select aria-label="Review request" value={group.id} onChange={(event) => onChoose(event.target.value)}>
            {groups.map((item, i) => <option value={item.id} key={item.id}>{groupLabel(item, i - offset)} · {item.clips.length} {item.clips.length === 1 ? "clip" : "clips"}</option>)}
          </select>
        </>}
      </div>
      {hasNewer && <button type="button" className="review-small-button review-new" onClick={() => onChoose(groups[0].id)}>
        <ArrowUp size={13} /> New clips
      </button>}
      {recent ? <span>Newest first{more > 0 && ` · ${visible.length} of ${clips.length}`}</span>
        : clips.length > 0 && <span>{clips.length} {clips.length === 1 ? "clip" : "clips"}{running ? " so far" : ""} · {formatRuntime(total, true)} total</span>}
    </header>
    {clips.length === 0 ? <div className="studio-clip-empty" role="status">
      {running ? <LoaderCircle className="spin" size={23} /> : <Clapperboard size={23} />}
      <strong>{running ? (job?.status === "paused" ? "Auto Clip paused" : "Finding moments…") : job?.status === "failed" ? "Auto Clip stopped" : "No new clips"}</strong>
      <p>{running ? "New clips will appear here as they finish." : job?.status === "failed" ? "See Activity for details. Earlier clips are still available." : "Nothing new from this request. Your earlier clips are still in the gallery."}</p>
    </div> : <div className="review-layout" onClickCapture={() => onEngage?.()} onFocusCapture={() => onEngage?.()}>
      <div className="review-screen">
        {detail && selected ? <ReviewPlayer key={key} detail={detail} checkFraming={hasConcern(selected)} position={position} retry={retryButton} />
          : <div className="review-placeholder" role="status">
            {error ? <><AlertCircle /><span>{error}</span>{retryButton}</>
              : <><LoaderCircle className="spin" /><span>{selected ? "Loading preview…" : "Finishing these clips…"}</span></>}
          </div>}
      </div>
      <div className="review-details">
        <div className="review-list" aria-label={recent ? "Recent clips" : "Clips in this request"} ref={list}
          onScroll={(event) => {
            if (Math.abs(event.currentTarget.scrollTop - position.current.scroll) > 1) {
              userScrolledList.current = true;
            }
            position.current.scroll = event.currentTarget.scrollTop;
          }}>
          {visible.map((clip, i) => <Fragment key={clip.id}>
            {days[i] && days[i] !== days[i - 1] && <div className="review-day">{days[i]}</div>}
            <button type="button" className="review-row" aria-pressed={clip.id === id}
              ref={clip.id === id ? activeRow : undefined} onClick={() => selectClip(clip)} {...clipProcessingProps(clip)}>
              {clip.thumbnailUrl ? <img loading="lazy" alt="" src={clip.thumbnailUrl} /> : <span className="review-still"><Clapperboard size={16} /></span>}
              <span className="review-row-copy"><strong title={clip.title}>{clip.title}</strong><small>{clipHint(clip, hasConcern(clip))}</small></span>
              <span className="review-length" title={`Source ${formatRuntime(clip.start, true)} – ${formatRuntime(clip.end, true)}`}>{formatRuntime(clip.duration, true)}</span>
            </button>
          </Fragment>)}
          {more > 0 && <button type="button" className="review-small-button review-more"
            onClick={() => setLimit(end + RECENT_PAGE)}>Show {more} more</button>}
        </div>
        {selected && <>
          <div className="review-reason" aria-live="polite">
            <strong><Sparkles size={14} />{reason.heading}</strong>
            <p>{reason.text}</p>
          </div>
          <div className="review-actions">
            <button type="button" aria-label="Previous clip" aria-keyshortcuts="P" title="Previous clip (P)" disabled={!previous} onClick={() => selectClip(previous)}><ArrowLeft size={16} /></button>
            <button type="button" className="review-edit" title="Open editor here" onClick={() => onEdit(selected.id, ready.map((item) => item.id), position.current.clipTime)}><Pencil size={14} /> Edit</button>
            <button type="button" className="review-next" aria-label="Next clip" aria-keyshortcuts="N" title="Next clip (N)" disabled={!next} onClick={() => selectClip(next)}>Next <ArrowRight size={15} /></button>
          </div>
        </>}
      </div>
    </div>}
  </section>;
}

const noEdit = () => {};

function ReviewPlayer({ detail, checkFraming, position, retry }: {
  detail: CandidateDetail; checkFraming: boolean; position: RefObject<ReviewPosition>; retry: React.ReactNode;
}) {
  const { timeline } = detail;
  const video = useRef<HTMLVideoElement>(null);
  const [time, setTime] = useState(() => clipTimeToSourceTime(timeline, position.current.id === detail.id ? position.current.clipTime : 0));
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(position.current.muted);
  const [mediaError, setMediaError] = useState(false);
  const [playError, setPlayError] = useState(false);
  const [cutIndex, setCutIndex] = useState(0);
  const [lastChecked, setLastChecked] = useState<number>();
  const smooth = usePreparedPlayback(detail, timeline, playing, video, setTime);
  const duration = effectiveClipDuration(timeline);
  const elapsed = clamp(sourceTimeToClipTime(timeline, time), 0, duration);
  const seams = useMemo(() => reviewSeams(timeline), [timeline]);
  const flags = useMemo(() => (detail.framingPoints ?? []).map((point) => ({
    time: sourceTimeToClipTime(timeline, point.time), note: point.note,
  })).sort((a, b) => a.time - b.time), [detail.framingPoints, timeline]);
  const frameIndex = lastChecked === undefined || !flags.length ? 0 : (lastChecked + 1) % flags.length;
  const unavailable = mediaError || !detail.mediaUrl || duration <= 0;
  useLayoutEffect(() => { position.current.clipTime = elapsed; }, [elapsed, position]);
  useEffect(() => () => {
    const master = video.current;
    if (master && !master.paused) master.pause();
  }, []);

  const seek = (seconds: number) => {
    const source = clipTimeToSourceTime(timeline, seconds);
    if (video.current) seekVideo(video.current, source);
    setTime(source);
  };
  const play = (from: number) => {
    const master = video.current;
    if (!master || unavailable) return;
    setPlayError(false);
    seek(from);
    void master.play().catch((error) => { if (error?.name !== "AbortError") setPlayError(true); });
  };
  const toggle = () => playing ? video.current?.pause() : play(elapsed >= duration - .02 ? 0 : elapsed);
  const listen = () => {
    if (!seams.length) { play(0); return; }
    play(Math.max(0, seams[cutIndex] - 1.6));
    setCutIndex((cutIndex + 1) % seams.length);
  };
  const check = () => {
    play(Math.max(0, (flags[frameIndex]?.time ?? 0) - .5));
    if (flags.length) setLastChecked(frameIndex);
  };
  const ratio = Math.max(1, timeline.output.width) / Math.max(1, timeline.output.height);
  return <div className="review-player">
    <div className="review-picture" style={{ "--review-aspect": ratio } as CSSProperties}>
      <PreviewStage readOnly muted={muted} candidate={detail} timeline={timeline} currentTime={time}
        videoRef={video} playing={playing} playback={smooth.playback} onPlayingChange={setPlaying}
        onTimeChange={setTime} onMediaError={() => { setMediaError(true); setPlaying(false); }}
        onPreviewTimeline={noEdit} onCommitTimeline={noEdit} />
      {!unavailable && <button type="button" aria-label={playing ? "Pause preview" : "Play preview"}
        className={`review-picture-toggle${playing ? " is-playing" : ""}`} onClick={toggle}>
        <span>{playing ? <Pause size={17} /> : <Play fill="currentColor" size={16} />}</span>
      </button>}
    </div>
    {unavailable ? retry : <>
      <div className="review-transport">
        <button type="button" onClick={toggle} aria-label={playing ? "Pause" : "Play"}>{playing ? <Pause size={15} /> : <Play fill="currentColor" size={14} />}</button>
        <div className="review-track">
          <input aria-label="Clip position" type="range" min={0} max={duration} step="0.01" value={elapsed}
            aria-valuetext={`${formatRuntime(elapsed, true)} of ${formatRuntime(duration, true)}`}
            style={{ "--played": `${elapsed / duration * 100}%` } as CSSProperties}
            onChange={(event) => seek(Number(event.target.value))} />
          {seams.map((seam) => <i aria-hidden="true" key={seam} style={{ left: `${seam / duration * 100}%` }} />)}
        </div>
        <span>{formatRuntime(elapsed, true)}</span>
        <button type="button" aria-label={muted ? "Unmute preview" : "Mute preview"} onClick={() => { position.current.muted = !muted; setMuted(!muted); }}>
          {muted ? <VolumeX size={15} /> : <Volume2 size={15} />}
        </button>
      </div>
      <div className="review-jumps">
        <button type="button" className="review-small-button" onClick={listen} title={seams.length ? `Play through the edit at ${formatTime(seams[cutIndex])}` : "Play from the start"}>
          <Headphones size={14} />{seams.length > 1 ? `Hear cut ${cutIndex + 1}/${seams.length}` : seams.length ? "Hear the cut" : "Hear the hook"}
        </button>
        {checkFraming && <button type="button" className="review-small-button review-concern" onClick={check}
          title={flags[frameIndex]?.note || "Automatic framing didn't finish. Check this clip from the start."}>
          <Focus size={14} /> Check framing{flags.length > 1 ? ` ${frameIndex + 1}/${flags.length}` : ""}
        </button>}
      </div>
      {flags.length > 0 && <small className="review-flag-note">{flags[lastChecked ?? 0].note}</small>}
      {playError && <small role="alert">Couldn’t start playback. Try again or open the editor.</small>}
    </>}
  </div>;
}
