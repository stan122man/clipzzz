import { sourceTimeToMedia, type PreparedPlayback } from "../lib/playbackMedia";
import { requestedVideoTime } from "../lib/videoSeek";
import { canSplitBroll, splitBroll, trimBroll } from "../lib/brollEditing";
import { useBrollDurations } from "../lib/useBrollDurations";
import { useVideoPlayhead } from "../lib/useVideoPlayhead";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type RefObject, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import { chunkAfterDelete, chunkDropTarget, cutsRemovingScenes, reorderChunks, type ChunkDropTarget } from "../lib/chunkEditing";
import { useFilmstrip } from "../lib/useFilmstrip";
import { ChevronDown, ChevronUp, GripVertical, Magnet, MousePointer2, Pause, Play, Plus, RotateCcw, Scissors, SkipBack, SkipForward, Trash2, Volume2, VolumeX, ZoomIn, ZoomOut } from "lucide-react";
import type { CandidateDetail, EditTimeline } from "../types";
import {
  cameraSceneClipSpan,
  canSplitCameraScene,
  cameraSceneAtTime,
  clamp,
  clipTimeToSourceTime,
  effectiveCameraScenes,
  effectiveClipDuration,
  formatTime,
  joinCameraScenes,
  mergeCameraScene,
  orderedCameraScenes,
  resetCameraScene,
  sourceTimeToClipTime,
  splitCameraScene,
  visibleSourceSegments,
} from "../lib/timeline";

type Boundary = "start" | "end";

interface EditorTimelineProps {
  playback?: PreparedPlayback;
  preparingPlayback?: boolean;
  candidate: CandidateDetail;
  timeline: EditTimeline;
  currentTime: number;
  videoRef?: RefObject<HTMLVideoElement | null>;
  playing: boolean;
  activeBoundary: Boundary;
  onActiveBoundary: (boundary: Boundary) => void;
  onExtendClip: () => void;
  onSeek: (time: number) => void;
  onTogglePlay: () => void;
  onPreviewTimeline: (timeline: EditTimeline) => void;
  onCommitTimeline: (timeline: EditTimeline, base?: EditTimeline) => void;
  onSelectCamera?: () => void;
  onReframeScene?: () => void;
  selectedSceneIds?: string[];
  onSelectedSceneIdsChange?: (sceneIds: string[]) => void;
  selectedMusicId?: string;
  onSelectMusic?: (id: string) => void;
  onAddMusic?: () => void;
  selectedTextId?: string | null;
  selectedOverlayId?: string | null;
  selectedItemKind?: "music" | "text" | "overlay" | "tag" | null;
  onSelectLayer?: (kind: "text" | "overlay", id: string | null) => void;
  tagSelected?: boolean;
  onSelectTag?: (selected?: boolean) => void;
}

interface HandleDrag {
  pointerId: number;
  boundary: Boundary;
  base: EditTimeline;
  latest: EditTimeline;
}

interface SceneBoundaryDrag {
  pointerId: number;
  index: number;
  baseBoundary: number;
  base: EditTimeline;
  latest: EditTimeline;
}

interface AddedMediaDrag {
  startClientX: number;
  pointerId: number;
  kind: "tag" | "overlay" | "text" | "sfx" | "music" | "music-track" | "voiceover";
  id?: string;
  mode: "move" | "start" | "end";
  startPointer: number;
  baseStart: number;
  baseEnd: number;
  base: EditTimeline;
  latest: EditTimeline;
  moved: boolean;
}



interface SceneSelectionDrag {
  pointerId: number;
  startClientX: number;
  startClientY: number;
  moved: boolean;
  selectedIds: string[];
}

interface SceneReorderPointer {
  pointerId: number;
  startClientX: number;
  sceneIds: string[];
  target: ChunkDropTarget | null;
  deltaX: number;
  moved: boolean;
}

const FRAME_SLOTS = 36;
const TARGET_MAX_PX_PER_FRAME = 24;
const MIN_MAX_TIMELINE_SCALE = 2;
const HARD_MAX_TIMELINE_SCALE = 48;
const DETAIL_TILE_TARGET_PX = 68;
const MAX_DETAIL_SLOTS = 44;
const MEDIA_LANE_ROW_HEIGHT = 30;
const MAX_VISIBLE_MEDIA_ROWS = 3;
const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

function mediaLaneKey(kind: AddedMediaDrag["kind"], id?: string): string {
  return `${kind}:${id ?? "primary"}`;
}

/** A source-timed layer can cross several chunks after the video is reordered.
 * Keep its timeline bar covering the same finished-video area as the export. */
function finishedRangeBounds(timeline: EditTimeline, start: number, end: number): { start: number; end: number } {
  const spans = visibleSourceSegments(timeline).flatMap((segment) => {
    const overlapStart = Math.max(start, segment.sourceStart);
    const overlapEnd = Math.min(end, segment.sourceEnd);
    if (overlapEnd <= overlapStart) return [];
    return [{
      start: segment.clipStart + overlapStart - segment.sourceStart,
      end: segment.clipStart + overlapEnd - segment.sourceStart,
    }];
  });
  if (!spans.length) {
    const projected = sourceTimeToClipTime(timeline, start);
    return { start: projected, end: projected };
  }
  return {
    start: Math.min(...spans.map((span) => span.start)),
    end: Math.max(...spans.map((span) => span.end)),
  };
}

/** Put overlapping assets on separate rows while reusing a row when its prior
 * asset has finished. There is no fixed row limit; the lane scrolls after the
 * first few rows so large edits remain usable. */
function arrangeMediaLanes(timeline: EditTimeline): { rowByKey: Map<string, number>; rowCount: number } {
  const items: Array<{ key: string; start: number; end: number }> = [];
  const push = (key: string, start: number, end: number) => items.push({ key, ...finishedRangeBounds(timeline, start, end) });
  if (timeline.tag) push(mediaLaneKey("tag"), timeline.tag_start ?? timeline.clip_start, timeline.tag_end ?? timeline.clip_end);
  (timeline.text_overlays ?? []).forEach((item) => push(mediaLaneKey("text", item.id), item.start, item.end));
  (timeline.overlays ?? []).forEach((item) => push(mediaLaneKey("overlay", item.id), item.start, item.end));
  if (timeline.music) push(mediaLaneKey("music"), timeline.music.start, timeline.music.end);
  (timeline.music_tracks ?? []).forEach((item) => push(mediaLaneKey("music-track", item.id), item.start, item.end));
  if (timeline.voiceover) push(mediaLaneKey("voiceover"), timeline.voiceover.start, timeline.voiceover.end);
  (timeline.sound_effects ?? []).forEach((item) => push(mediaLaneKey("sfx", item.id), item.start, item.end));
  const rowEnds: number[] = [];
  const rowByKey = new Map<string, number>();
  for (const item of items) {
    let row = rowEnds.findIndex((end) => end <= item.start + .001);
    if (row < 0) row = rowEnds.length;
    rowEnds[row] = item.end;
    rowByKey.set(item.key, row);
  }
  return { rowByKey, rowCount: rowEnds.length };
}

/** Always open on the complete finished clip. Zoom remains available for fine
 * edits, but footage outside the clip must never be the opening timeline view. */
function defaultTimelineZoom(_timeline: EditTimeline): number {
  return 0;
}

function timelineZoomLabel(scale: number): string {
  const readable = scale >= 10 ? Math.round(scale) : Math.round(scale * 10) / 10;
  return `${readable}×`;
}

function sceneLayoutLabel(layout: EditTimeline["layout"]): string {
  if (layout === "lotr_story") return "Story split";
  return layout === "center"
    ? "Fill"
    : layout === "three"
      ? "Three"
      : layout === "four"
        ? "Four"
    : layout === "split_50_50"
      ? "Split"
      : layout === "show_stack"
        ? "Stacked"
        : layout === "background"
          ? "Fit"
          : "Screenshare";
}

interface DetailFilmstripOverlay {
  key: string;
  leftPct: number;
  widthPct: number;
  url: string;
}

// The playhead moves many times a second. Thumbnails, waveform bars and ruler
// ticks only change with the edit or the zoom, so they render apart from it.
const FilmstripFrames = memo(function FilmstripFrames({
  frames,
  slotCount,
  detailFrames,
}: {
  frames: ReturnType<typeof useFilmstrip>;
  slotCount: number;
  detailFrames?: DetailFilmstripOverlay[];
}) {
  return <div className="filmstrip-track">
    {frames.length ? frames.map((frame) => (
      <img alt="" draggable={false} key={frame.slot} src={frame.url} style={{ left: `${(frame.slot / slotCount) * 100}%`, width: `${100 / slotCount + .03}%` }} />
    )) : <div className="filmstrip-pending">Preparing preview frames…</div>}
    {detailFrames?.length ? detailFrames.map((frame) => (
      <img alt="" className="filmstrip-detail-tile" draggable={false} key={frame.key} src={frame.url} style={{ left: `${frame.leftPct}%`, width: `${frame.widthPct + .02}%` }} />
    )) : null}
  </div>;
});

const WaveformBars = memo(function WaveformBars({ peaks, failed }: { peaks: number[]; failed: boolean }) {
  return <div className="waveform-track" aria-label="Audio waveform">
    {peaks.length ? peaks.map((peak, index) => (
      <span key={index} style={{ height: `${Math.max(4, Math.min(100, peak * 100))}%` }} />
    )) : <div className="waveform-pending"><Volume2 size={13} /> {failed ? "Waveform pending" : "Loading waveform"}</div>}
  </div>;
});

const RulerMarks = memo(function RulerMarks({
  ruler,
  duration,
  fps,
}: {
  ruler: { labels: number[]; marks: Array<{ time: number; major: boolean; frame?: boolean }>; step: number };
  duration: number;
  fps: number;
}) {
  const left = (time: number) => `${clamp((time / duration) * 100, 0, 100)}%`;
  return <>
    {ruler.marks.map((tick) => (
      <i
        aria-hidden="true"
        className={tick.major ? "major" : tick.frame ? "minor frame-tick" : "minor"}
        key={`mark-${tick.time}`}
        style={{ left: left(tick.time) }}
      />
    ))}
    {ruler.labels.map((tick) => (
      <span key={tick} style={{ left: left(tick) }}>
        {ruler.step < 1 ? formatTime(tick, true, fps) : formatTime(tick).replace(".0", "")}
      </span>
    ))}
  </>;
});

export const EditorTimeline = memo(function EditorTimeline({
  playback, preparingPlayback,
  candidate,
  timeline,
  currentTime,
  videoRef,
  playing,
  activeBoundary,
  onActiveBoundary,
  onExtendClip,
  onSeek,
  onTogglePlay,
  onPreviewTimeline,
  onCommitTimeline,
  onSelectCamera,
  onReframeScene,
  selectedSceneIds: controlledSelectedSceneIds,
  onSelectedSceneIdsChange,
  selectedMusicId = "primary",
  onSelectMusic,
  onAddMusic,
  selectedTextId,
  selectedOverlayId,
  selectedItemKind,
  onSelectLayer,
  tagSelected = false,
  onSelectTag,
}: EditorTimelineProps) {
  const playheadRootRef = useRef<HTMLElement>(null);
  const trackAreaRef = useRef<HTMLDivElement>(null);
  const sceneStripRef = useRef<HTMLDivElement>(null);
  const scrollViewportRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<HandleDrag | null>(null);
  const sceneBoundaryDragRef = useRef<SceneBoundaryDrag | null>(null);
  const sceneSelectionDragRef = useRef<SceneSelectionDrag | null>(null);
  const sceneReorderPointerRef = useRef<SceneReorderPointer | null>(null);
  const addedMediaDragRef = useRef<AddedMediaDrag | null>(null);
  const addedMediaAnimationRef = useRef<number | null>(null);
  const pendingAddedMediaRef = useRef<EditTimeline | null>(null);
  const handleAnimationRef = useRef<number | null>(null);
  const pendingHandleRef = useRef<{ timeline: EditTimeline; seek: number } | null>(null);
  const sceneBoundaryAnimationRef = useRef<number | null>(null);
  const pendingSceneBoundaryRef = useRef<{ timeline: EditTimeline; seek: number } | null>(null);
  const zoomAnimationRef = useRef<number | null>(null);
  const scrubRef = useRef(false);
  const scrubAnimationRef = useRef<number | null>(null);
  const pendingScrubTimeRef = useRef<number | null>(null);
  const [waveformPeaks, setWaveformPeaks] = useState<number[]>([]);
  const [waveformFailed, setWaveformFailed] = useState(false);
  const [detectedSceneCuts, setDetectedSceneCuts] = useState<number[]>([]);
  const [viewportBox, setViewportBox] = useState({ width: 1000, scrollLeft: 0, scrollWidth: 1000 });
  const viewportScrollRafRef = useRef<number | null>(null);
  const [expanded, setExpanded] = useState(true);
  const [zoom, setZoom] = useState(() => defaultTimelineZoom(timeline));
  const [snapEditing, setSnapEditing] = useState(true);
  const [snapGuideTime, setSnapGuideTime] = useState<number | null>(null);
  const [localSelectedSceneIds, setLocalSelectedSceneIds] = useState<string[]>([]);
  const selectedSceneIds = controlledSelectedSceneIds ?? localSelectedSceneIds;
  const setSelectedSceneIds = useCallback((next: string[] | ((current: string[]) => string[])) => {
    const resolved = typeof next === "function" ? next(selectedSceneIds) : next;
    if (resolved === selectedSceneIds) return;
    if (controlledSelectedSceneIds === undefined) setLocalSelectedSceneIds(resolved);
    onSelectedSceneIdsChange?.(resolved);
  }, [controlledSelectedSceneIds, onSelectedSceneIdsChange, selectedSceneIds]);
  const [sceneSelectMode, setSceneSelectMode] = useState(false);
  const [sceneSelectionMarquee, setSceneSelectionMarquee] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  const [sceneContextMenu, setSceneContextMenu] = useState<{ x: number; y: number; sceneIds: string[] } | null>(null);
  const [draggingSceneIds, setDraggingSceneIds] = useState<string[]>([]);
  const [sceneDragDeltaX, setSceneDragDeltaX] = useState(0);
  const [sceneDropTarget, setSceneDropTarget] = useState<ChunkDropTarget | null>(null);
  const hoverGuideRef = useRef<HTMLSpanElement>(null);
  const hoverBoundsRef = useRef<DOMRect | null>(null);
  const zoomAnchorRef = useRef<{ fraction: number; viewportX: number; until: number } | null>(null);
  const zoomSettleTimerRef = useRef<number | null>(null);
  const sceneContextMenuRef = useRef<HTMLDivElement>(null);
  const lastAudibleVolumeRef = useRef(timeline.volume > 0 ? timeline.volume : 1);
  const sourceDuration = Math.max(candidate.sourceDuration, timeline.clip_end, 1);
  const fps = candidate.sourceFps && candidate.sourceFps > 0 ? candidate.sourceFps : 30;
  const minimumCameraSceneDuration = 1 / fps;
  const clipDuration = effectiveClipDuration(timeline);
  const displayDuration = Math.max(.1, clipDuration);
  // Cap maximum zoom by real pixels-per-frame (~24px/frame) instead of a blind
  // 64x multiplier so short clips never over-stretch into mushy dead space,
  // while long clips still reach clean frame-accurate editing.
  const maxTimelineScale = clamp(
    (displayDuration * fps * TARGET_MAX_PX_PER_FRAME) / Math.max(400, viewportBox.width),
    MIN_MAX_TIMELINE_SCALE,
    HARD_MAX_TIMELINE_SCALE,
  );
  const timelineScale = maxTimelineScale ** zoom;
  const zoomLabel = timelineZoomLabel(timelineScale);
  const effectiveCanvasWidth = Math.max(400, viewportBox.width) * timelineScale;
  const pxPerFrame = effectiveCanvasWidth / Math.max(1, displayDuration * fps);
  const visibleWindow = useMemo(() => {
    const sw = Math.max(1, viewportBox.scrollWidth > viewportBox.width ? viewportBox.scrollWidth : effectiveCanvasWidth);
    const width = Math.max(1, viewportBox.width);
    const startRatio = clamp(viewportBox.scrollLeft / sw, 0, 1);
    const endRatio = clamp((viewportBox.scrollLeft + width) / sw, startRatio, 1);
    return {
      startClipTime: startRatio * displayDuration,
      endClipTime: endRatio * displayDuration,
    };
  }, [displayDuration, effectiveCanvasWidth, viewportBox.scrollLeft, viewportBox.scrollWidth, viewportBox.width]);
  const quantizeToFrame = useCallback((sourceTime: number, reference: EditTimeline = timeline): number => {
    const referenceDuration = Math.max(.1, effectiveClipDuration(reference));
    const clipTime = clamp(sourceTimeToClipTime(reference, sourceTime), 0, referenceDuration);
    const snappedClip = clamp(Math.round(clipTime * fps) / fps, 0, referenceDuration);
    return clipTimeToSourceTime(reference, snappedClip);
  }, [fps, timeline]);
  const position = useCallback(
    (sourceTime: number) => clamp((sourceTimeToClipTime(timeline, sourceTime) / displayDuration) * 100, 0, 100),
    [displayDuration, timeline],
  );
  const clipPosition = useCallback(
    (clipTime: number) => clamp((clipTime / displayDuration) * 100, 0, 100),
    [displayDuration],
  );

  const syncViewportBox = useCallback(() => {
    hoverBoundsRef.current = null;
    const viewport = scrollViewportRef.current;
    if (!viewport) return;
    const width = viewport.clientWidth || 1000;
    const scrollLeft = viewport.scrollLeft || 0;
    const scrollWidth = viewport.scrollWidth || width;
    setViewportBox((prev) => (
      Math.abs(prev.width - width) < 2
      && Math.abs(prev.scrollLeft - scrollLeft) < 2
      && Math.abs(prev.scrollWidth - scrollWidth) < 2
        ? prev
        : { width, scrollLeft, scrollWidth }
    ));
  }, []);

  const handleTimelineScroll = useCallback(() => {
    if (viewportScrollRafRef.current !== null) return;
    viewportScrollRafRef.current = window.requestAnimationFrame(() => {
      viewportScrollRafRef.current = null;
      syncViewportBox();
    });
  }, [syncViewportBox]);

  useEffect(() => {
    syncViewportBox();
    const viewport = scrollViewportRef.current;
    if (!viewport || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => syncViewportBox());
    observer.observe(viewport);
    return () => observer.disconnect();
  }, [expanded, syncViewportBox, timelineScale]);

  const cutWindowStart = Math.floor(timeline.clip_start);
  const cutWindowEnd = Math.ceil(timeline.clip_end);
  useEffect(() => {
    if (!candidate.sourceId || typeof fetch !== "function" || cutWindowEnd <= cutWindowStart) {
      setDetectedSceneCuts([]);
      return;
    }
    const controller = new AbortController();
    fetch(
      `${API_ROOT}/sources/${encodeURIComponent(candidate.sourceId)}/scene-cuts?start=${cutWindowStart}&end=${cutWindowEnd}`,
      { signal: controller.signal },
    ).then(async (response) => {
      if (!response.ok) return;
      const payload = (await response.json()) as { cuts?: unknown };
      if (Array.isArray(payload.cuts)) {
        setDetectedSceneCuts(payload.cuts.map(Number).filter(Number.isFinite));
      }
    }).catch(() => {
      // Scene cut detection is an optional editing assist; never disturb the timeline on failure.
    });
    return () => controller.abort();
  }, [candidate.sourceId, cutWindowEnd, cutWindowStart]);

  useEffect(() => {
    setZoom(defaultTimelineZoom(timeline));
    if (scrollViewportRef.current) scrollViewportRef.current.scrollLeft = 0;
  // A new clip needs a fresh readable opening scale. Ordinary edits must not
  // keep snapping the zoom back while the user is working.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidate.id]);

  /** Zoom while keeping one point of the clip under the same screen position:
   * the cursor for wheel zoom, otherwise the playhead (or the view's centre
   * when the playhead is off screen). The canvas width animates, so the
   * anchor is re-applied every frame until it settles. */
  const zoomAround = useCallback((next: number | ((current: number) => number), viewportX?: number) => {
    const viewport = scrollViewportRef.current;
    if (viewport && viewport.scrollWidth > 0) {
      let anchorX = viewportX;
      if (anchorX === undefined) {
        const playheadX = (position(currentTime) / 100) * viewport.scrollWidth - viewport.scrollLeft;
        anchorX = playheadX >= 0 && playheadX <= viewport.clientWidth ? playheadX : viewport.clientWidth / 2;
      }
      zoomAnchorRef.current = { fraction: (viewport.scrollLeft + anchorX) / viewport.scrollWidth, viewportX: anchorX, until: performance.now() + 260 };
      const settle = (final: boolean) => {
        const anchor = zoomAnchorRef.current;
        const element = scrollViewportRef.current;
        if (!anchor || !element) return false;
        element.scrollLeft = clamp(anchor.fraction * element.scrollWidth - anchor.viewportX, 0, Math.max(0, element.scrollWidth - element.clientWidth));
        if (!final && performance.now() < anchor.until) return true;
        zoomAnchorRef.current = null;
        syncViewportBox();
        return false;
      };
      if (zoomAnimationRef.current === null) {
        const hold = () => { zoomAnimationRef.current = settle(false) ? window.requestAnimationFrame(hold) : null; };
        zoomAnimationRef.current = window.requestAnimationFrame(hold);
      }
      // Frames stop while the window is covered; a timer still lands the view
      // on its anchor once the width has finished changing.
      if (zoomSettleTimerRef.current !== null) window.clearTimeout(zoomSettleTimerRef.current);
      zoomSettleTimerRef.current = window.setTimeout(() => {
        zoomSettleTimerRef.current = null;
        if (zoomAnchorRef.current && performance.now() >= zoomAnchorRef.current.until) settle(true);
      }, 320);
    }
    setZoom((current) => clamp(typeof next === "function" ? next(current) : next, 0, 1));
  }, [currentTime, position]);

  const handleTimelineWheelRef = useRef<(event: WheelEvent) => void>(() => undefined);
  handleTimelineWheelRef.current = (event: WheelEvent) => {
    const viewport = scrollViewportRef.current;
    if (!viewport) return;
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      const bounds = viewport.getBoundingClientRect();
      zoomAround((current) => current - event.deltaY * .001, clamp(event.clientX - bounds.left, 0, viewport.clientWidth));
      return;
    }
    if (viewport.scrollWidth <= viewport.clientWidth) return;
    event.preventDefault();
    viewport.scrollLeft += Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
  };

  useEffect(() => {
    const viewport = scrollViewportRef.current;
    if (!viewport) return;
    const onWheel = (event: WheelEvent) => handleTimelineWheelRef.current(event);
    viewport.addEventListener("wheel", onWheel, { passive: false });
    return () => viewport.removeEventListener("wheel", onWheel);
  }, []);

  const baseFrameSourceTimes = useMemo(() => Array.from({ length: FRAME_SLOTS }, (_, slot) => (
    clipTimeToSourceTime(timeline, displayDuration * ((slot + .5) / FRAME_SLOTS))
  )), [displayDuration, timeline]);
  const baseMediaSampleTimes = useMemo(
    () => (playback ? baseFrameSourceTimes.map((time) => sourceTimeToMedia(playback.segments, time)) : baseFrameSourceTimes),
    [playback, baseFrameSourceTimes],
  );
  const baseFrames = useFilmstrip(playback?.media_url ?? candidate.mediaUrl, baseMediaSampleTimes, playing || Boolean(preparingPlayback));

  // Zoom-aware detail strip: when zoomed in past 1.35x, sample crisp
  // thumbnails across the visible viewport (down to every 1-2 real frames)
  // and layer them directly over the cached base strip.
  const detailLayout = useMemo(() => {
    if (timelineScale <= 1.35) return [] as Array<{ clipStart: number; clipEnd: number; sampleClip: number }>;
    const visibleSpan = Math.max(1 / fps, visibleWindow.endClipTime - visibleWindow.startClipTime);
    const tilesAcrossViewport = clamp(Math.ceil(Math.max(360, viewportBox.width) / DETAIL_TILE_TARGET_PX), 8, 28);
    const rawSlotDuration = visibleSpan / tilesAcrossViewport;
    const slotFrames = Math.max(1, Math.round(rawSlotDuration * fps));
    const slotDuration = slotFrames / fps;
    const overscan = visibleSpan * .35;
    const alignedStart = Math.max(0, Math.floor((visibleWindow.startClipTime - overscan) / slotDuration) * slotDuration);
    const alignedEnd = Math.min(displayDuration, Math.ceil((visibleWindow.endClipTime + overscan) / slotDuration) * slotDuration);
    const slots: Array<{ clipStart: number; clipEnd: number; sampleClip: number }> = [];
    for (let t = alignedStart; t < alignedEnd - .0005 && slots.length < MAX_DETAIL_SLOTS; t += slotDuration) {
      const end = Math.min(displayDuration, t + slotDuration);
      slots.push({ clipStart: t, clipEnd: end, sampleClip: t + (end - t) * .5 });
    }
    return slots;
  }, [displayDuration, fps, timelineScale, viewportBox.width, visibleWindow.endClipTime, visibleWindow.startClipTime]);
  const detailMediaSampleTimes = useMemo(() => {
    if (!detailLayout.length) return [];
    const sourceTimes = detailLayout.map((slot) => clipTimeToSourceTime(timeline, slot.sampleClip));
    return playback ? sourceTimes.map((time) => sourceTimeToMedia(playback.segments, time)) : sourceTimes;
  }, [detailLayout, playback, timeline]);
  const detailCaptured = useFilmstrip(
    playback?.media_url ?? candidate.mediaUrl,
    detailMediaSampleTimes,
    playing || Boolean(preparingPlayback),
    { debounceMs: 110, persist: false },
  );
  const detailOverlayFrames = useMemo<DetailFilmstripOverlay[]>(() => {
    if (!detailCaptured.length || !detailLayout.length) return [];
    return detailCaptured.flatMap((frame) => {
      const layout = detailLayout[frame.slot];
      if (!layout) return [];
      return [{
        key: `${layout.clipStart.toFixed(3)}-${layout.clipEnd.toFixed(3)}`,
        leftPct: clamp((layout.clipStart / displayDuration) * 100, 0, 100),
        widthPct: clamp(((layout.clipEnd - layout.clipStart) / displayDuration) * 100, 0, 100),
        url: frame.url,
      }];
    });
  }, [detailCaptured, detailLayout, displayDuration]);
  const sourceCameraScenes = useMemo(() => effectiveCameraScenes(timeline), [timeline]);
  const cameraScenes = useMemo(() => orderedCameraScenes(timeline), [timeline]);
  const sceneSpan = useCallback((sceneId: string) => cameraSceneClipSpan(timeline, sceneId), [timeline]);
  const visibleCameraScenes = useMemo(() => cameraScenes.filter((scene) => {
    // Every chunk with ANY visible footage renders - even a deliberate
    // few-frame slice. It gets a minimum clickable width instead of vanishing.
    const span = sceneSpan(scene.id);
    return span ? span.end - span.start > 0.001 : false;
  }), [cameraScenes, sceneSpan]);
  // Visible chunks on the finished clip, in playback order.
  const chunkSpans = useMemo(() => visibleCameraScenes.flatMap((scene) => {
    const span = sceneSpan(scene.id);
    return span ? [{ id: scene.id, start: span.start, end: span.end }] : [];
  }), [sceneSpan, visibleCameraScenes]);
  const applySceneOrder = useCallback((movingIds: string[], target: ChunkDropTarget) => {
    if (!movingIds.length) return;
    let nextTimeline = timeline;
    let anchorId = target.sceneId;
    let placeAfter = target.kind === "after";

    // A drop in the clear middle of a wide chunk places the moved footage at
    // that exact point: split the receiving chunk there and insert between
    // the two pieces. Drops near an edge keep the existing boundary.
    if (target.kind === "split") {
      const split = splitCameraScene(timeline, clipTimeToSourceTime(timeline, target.clipTime));
      const existing = new Set(cameraScenes.map((scene) => scene.id));
      const rightPiece = orderedCameraScenes(split).find((scene) => !existing.has(scene.id));
      placeAfter = false;
      if (rightPiece) {
        nextTimeline = split;
        anchorId = rightPiece.id;
      }
    }

    const order = orderedCameraScenes(nextTimeline).map((scene) => scene.id);
    const nextOrder = reorderChunks(order, movingIds, anchorId, placeAfter);
    if (!nextOrder) return;
    const committed = { ...nextTimeline, scene_order: nextOrder };
    onCommitTimeline(committed, timeline);
    const firstMoved = nextOrder.find((id) => movingIds.includes(id));
    const span = firstMoved ? cameraSceneClipSpan(committed, firstMoved) : undefined;
    if (span) onSeek(clipTimeToSourceTime(committed, span.start + .001));
  }, [cameraScenes, onCommitTimeline, onSeek, timeline]);
  const finishSceneReorder = useCallback((pointerId: number, commit: boolean) => {
    const reorder = sceneReorderPointerRef.current;
    if (!reorder || reorder.pointerId !== pointerId) return false;
    sceneReorderPointerRef.current = null;
    setSceneDragDeltaX(0);
    setDraggingSceneIds([]);
    setSceneDropTarget(null);
    if (commit && reorder.moved && reorder.target) applySceneOrder(reorder.sceneIds, reorder.target);
    return true;
  }, [applySceneOrder]);
  const beginSceneBoxSelection = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    setSelectedSceneIds([]);
    onSelectCamera?.();
    try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch { /* test and browser variations */ }
    sceneSelectionDragRef.current = {
      pointerId: event.pointerId,
      startClientX: event.clientX,
      startClientY: event.clientY,
      moved: false,
      selectedIds: [],
    };
  }, [onSelectCamera, setSelectedSceneIds]);
  const updateSceneSelectionDrag = useCallback((clientX: number, clientY: number) => {
    const drag = sceneSelectionDragRef.current;
    const strip = sceneStripRef.current;
    if (!drag || !strip) return;
    if (Math.hypot(clientX - drag.startClientX, clientY - drag.startClientY) < 5 && !drag.moved) return;
    const firstMove = !drag.moved;
    drag.moved = true;
    const bounds = strip.getBoundingClientRect();
    const start = clamp(((drag.startClientX - bounds.left) / Math.max(1, bounds.width)) * 100, 0, 100);
    const end = clamp(((clientX - bounds.left) / Math.max(1, bounds.width)) * 100, 0, 100);
    const left = Math.min(start, end);
    const right = Math.max(start, end);
    const selectionHeight = 22 + (timeline.tag
      || timeline.text_overlays?.length
      || timeline.overlays?.length
      || timeline.music
      || timeline.music_tracks?.length
      || timeline.voiceover
      || timeline.sound_effects?.length ? 54 : 72);
    const startY = clamp(drag.startClientY - bounds.top, 0, selectionHeight);
    const endY = clamp(clientY - bounds.top, 0, selectionHeight);
    const top = Math.min(startY, endY);
    const height = Math.max(6, Math.abs(endY - startY));
    setSceneSelectionMarquee({ left, top, width: Math.max(.1, right - left), height: Math.min(selectionHeight - top, height) });
    const nextIds = cameraScenes.filter((item) => {
      const span = sceneSpan(item.id);
      return span ? clipPosition(span.end) >= left && clipPosition(span.start) <= right : false;
    }).map((item) => item.id);
    drag.selectedIds = nextIds;
    setSelectedSceneIds(nextIds);
    if (firstMove) onSelectCamera?.();
  }, [cameraScenes, clipPosition, onSelectCamera, sceneSpan, setSelectedSceneIds, timeline]);
  const finishSceneSelection = useCallback((pointerId: number) => {
    const drag = sceneSelectionDragRef.current;
    if (!drag || drag.pointerId !== pointerId) return false;
    sceneSelectionDragRef.current = null;
    setSceneSelectionMarquee(null);
    setSceneSelectMode(false);
    // A box drawn around one chunk selects it like a click would: bring the
    // playhead to it so the selection has somewhere to live.
    if (drag.moved && drag.selectedIds.length === 1) {
      const scene = sourceCameraScenes.find((item) => item.id === drag.selectedIds[0]);
      const span = chunkSpans.find((item) => item.id === drag.selectedIds[0]);
      const alreadyThere = scene && currentTime >= scene.start && currentTime <= scene.end;
      if (span && !alreadyThere) onSeek(clipTimeToSourceTime(timeline, span.start + .001));
    }
    return true;
  }, [chunkSpans, currentTime, onSeek, sourceCameraScenes, timeline]);
  useEffect(() => {
    const move = (event: PointerEvent) => {
      const reorder = sceneReorderPointerRef.current;
      if (reorder && reorder.pointerId === event.pointerId) {
        if (Math.abs(event.clientX - reorder.startClientX) < 7 && !reorder.moved) return;
        reorder.moved = true;
        const strip = sceneStripRef.current;
        if (!strip) return;
        const bounds = strip.getBoundingClientRect();
        const width = Math.max(1, bounds.width);
        const pointerClipTime = displayDuration * clamp((event.clientX - bounds.left) / width, 0, 1);
        reorder.target = chunkDropTarget(chunkSpans, reorder.sceneIds, pointerClipTime, displayDuration / width);
        reorder.deltaX = event.clientX - reorder.startClientX;
        setSceneDragDeltaX(reorder.deltaX);
        setDraggingSceneIds(reorder.sceneIds);
        setSceneDropTarget(reorder.target);
        return;
      }
      const drag = sceneSelectionDragRef.current;
      if (!drag || drag.pointerId !== event.pointerId) return;
      updateSceneSelectionDrag(event.clientX, event.clientY);
    };
    const end = (event: PointerEvent) => {
      if (finishSceneReorder(event.pointerId, event.type === "pointerup")) return;
      finishSceneSelection(event.pointerId);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
  }, [chunkSpans, displayDuration, finishSceneReorder, finishSceneSelection, updateSceneSelectionDrag]);
  const visibleDetectedSceneCuts = useMemo(() => {
    if (!detectedSceneCuts.length) return [] as number[];
    const segments = visibleSourceSegments(timeline);
    const existingBoundaries = cameraScenes.flatMap((scene) => [scene.start, scene.end]);
    return detectedSceneCuts.filter((cutTime) => {
      if (cutTime <= timeline.clip_start + .05 || cutTime >= timeline.clip_end - .05) return false;
      const inVisibleSegment = segments.some((seg) => cutTime >= seg.sourceStart + .02 && cutTime <= seg.sourceEnd - .02);
      if (!inVisibleSegment) return false;
      return !existingBoundaries.some((boundary) => Math.abs(boundary - cutTime) < .06);
    });
  }, [cameraScenes, detectedSceneCuts, timeline]);

  // Visual snap points (scene cuts, chunk edges, clip ends) stay clean of
  // spoken-word noise so fine camera-cut drags never get pulled onto a word.
  const visualSnapPoints = useMemo(() => {
    const points = [timeline.clip_start, timeline.clip_end];
    points.push(...timeline.cuts.flatMap((cut) => [cut.start, cut.end]));
    points.push(...cameraScenes.flatMap((scene) => [scene.start, scene.end]));
    points.push(...detectedSceneCuts);
    return [...new Set(points.filter((time) => Number.isFinite(time) && time >= timeline.clip_start && time <= timeline.clip_end))];
  }, [cameraScenes, detectedSceneCuts, timeline]);

  const mediaSnapPoints = useMemo(() => {
    const points = [...visualSnapPoints];
    points.push(...candidate.words.flatMap((word) => [word.start, word.end]));
    if (timeline.tag) points.push(timeline.tag_start ?? timeline.clip_start, timeline.tag_end ?? timeline.clip_end);
    points.push(...(timeline.text_overlays ?? []).flatMap((item) => [item.start, item.end]));
    points.push(...(timeline.overlays ?? []).flatMap((item) => [item.start, item.end]));
    if (timeline.music) points.push(timeline.music.start, timeline.music.end);
    points.push(...(timeline.music_tracks ?? []).flatMap((item) => [item.start, item.end]));
    if (timeline.voiceover) points.push(timeline.voiceover.start, timeline.voiceover.end);
    points.push(...(timeline.sound_effects ?? []).flatMap((item) => [item.start, item.end]));
    return [...new Set(points.filter((time) => Number.isFinite(time) && time >= timeline.clip_start && time <= timeline.clip_end))];
  }, [candidate.words, timeline, visualSnapPoints]);
  const matchingChunkOptions = useMemo(() => ([
    { label: "Fill", layout: "center" as const },
    { label: "Split", layout: "split_50_50" as const },
    { label: "Fit", layout: "background" as const },
  ]).map((option) => ({
    ...option,
    sceneIds: visibleCameraScenes
      .filter((scene) => (scene.layout ?? timeline.layout) === option.layout)
      .map((scene) => scene.id),
  })), [timeline.layout, visibleCameraScenes]);
  const selectMatchingChunks = useCallback((sceneIds: string[]) => {
    if (!sceneIds.length) return;
    setSelectedSceneIds(sceneIds);
    setSceneSelectMode(false);
    const firstSpan = sceneSpan(sceneIds[0]);
    if (firstSpan) onSeek(clipTimeToSourceTime(timeline, Math.min(displayDuration, firstSpan.start + .001)));
    onSelectCamera?.();
  }, [displayDuration, onSeek, onSelectCamera, sceneSpan, setSelectedSceneIds, timeline]);
  const hasMediaLane = Boolean(
    timeline.tag
    || timeline.text_overlays?.length
    || timeline.overlays?.length
    || timeline.music
    || timeline.music_tracks?.length
    || timeline.voiceover
    || timeline.sound_effects?.length,
  );
  const mediaLaneLayout = useMemo(() => arrangeMediaLanes(timeline), [timeline]);
  const visibleMediaRows = Math.min(MAX_VISIBLE_MEDIA_ROWS, mediaLaneLayout.rowCount);
  const mediaLaneHeight = visibleMediaRows * MEDIA_LANE_ROW_HEIGHT;
  const sceneLaneTop = hasMediaLane ? mediaLaneHeight + 6 : 0;
  const filmstripTop = sceneLaneTop + 22;
  const filmstripHeight = hasMediaLane ? 54 : 72;
  const timelineTrackHeight = hasMediaLane ? mediaLaneHeight + 116 : 146;
  const timelineTrackStyle = {
    height: `${timelineTrackHeight}px`,
    "--asset-lane-height": `${mediaLaneHeight}px`,
    "--scene-lane-top": `${sceneLaneTop}px`,
    "--filmstrip-top": `${filmstripTop}px`,
    "--filmstrip-height": `${filmstripHeight}px`,
  } as CSSProperties;
  const tagStart = timeline.tag_start ?? timeline.clip_start;
  const tagEnd = timeline.tag_end ?? timeline.clip_end;
  const mediaLaneStyle = (key: string, start: number, end: number): CSSProperties => {
    const bounds = finishedRangeBounds(timeline, start, end);
    return {
      left: `${clipPosition(bounds.start)}%`,
      top: `${(mediaLaneLayout.rowByKey.get(key) ?? 0) * MEDIA_LANE_ROW_HEIGHT + 2}px`,
      width: `${Math.max(.2, clipPosition(bounds.end) - clipPosition(bounds.start))}%`,
    };
  };
  const brollDurations = useBrollDurations(timeline.overlays);
  const activeScene = cameraSceneAtTime(timeline, currentTime) ?? cameraScenes[0];
  const canSplitScene = selectedItemKind
    ? selectedItemKind === "overlay" && canSplitBroll(timeline, selectedOverlayId, currentTime)
    : canSplitCameraScene(timeline, currentTime, minimumCameraSceneDuration);
  const splitAtPlayhead = useCallback(() => {
    const rawTime = videoRef?.current ? requestedVideoTime(videoRef.current) : currentTime;
    const nearbyDetectedCut = detectedSceneCuts.find((cutTime) => Math.abs(cutTime - rawTime) < .002);
    const time = nearbyDetectedCut ?? quantizeToFrame(rawTime);
    if (selectedItemKind) {
      if (selectedItemKind !== "overlay" || !selectedOverlayId) return;
      const next = splitBroll(timeline, selectedOverlayId, time);
      if (next !== timeline) {
        onCommitTimeline(next, timeline);
        const index = next.overlays!.findIndex(item => item.id === selectedOverlayId);
        onSelectLayer?.("overlay", next.overlays![index + 1].id);
      }
      return;
    }
    const splitTime = canSplitCameraScene(timeline, time, minimumCameraSceneDuration) ? time : rawTime;
    if (canSplitCameraScene(timeline, splitTime, minimumCameraSceneDuration)) {
      onCommitTimeline(splitCameraScene(timeline, splitTime, minimumCameraSceneDuration));
    }
  }, [currentTime, detectedSceneCuts, minimumCameraSceneDuration, onCommitTimeline, onSelectLayer, quantizeToFrame, selectedItemKind, selectedOverlayId, timeline, videoRef]);
  useEffect(() => {
    const validIds = new Set(cameraScenes.map((scene) => scene.id));
    setSelectedSceneIds((current) => {
      const filtered = current.filter((id) => validIds.has(id));
      return filtered.length === current.length ? current : filtered;
    });
  }, [cameraScenes, setSelectedSceneIds]);
  useEffect(() => {
    if (!sceneContextMenu) return;
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !sceneContextMenuRef.current?.contains(event.target)) setSceneContextMenu(null);
    };
    const dismissWithKeyboard = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setSceneContextMenu(null);
    };
    const dismissOnBlur = () => setSceneContextMenu(null);
    window.addEventListener("pointerdown", dismiss);
    window.addEventListener("keydown", dismissWithKeyboard);
    window.addEventListener("blur", dismissOnBlur);
    return () => {
      window.removeEventListener("pointerdown", dismiss);
      window.removeEventListener("keydown", dismissWithKeyboard);
      window.removeEventListener("blur", dismissOnBlur);
    };
  }, [sceneContextMenu]);
  const applyLayoutToScenes = (layout: EditTimeline["layout"]) => {
    if (!sceneContextMenu?.sceneIds.length) return;
    const selected = new Set(sceneContextMenu.sceneIds);
    onCommitTimeline({
      ...timeline,
      camera_scenes: cameraScenes.map((scene) => selected.has(scene.id) ? { ...scene, layout, source: "manual" as const } : scene),
      crop_keyframes: [],
    }, timeline);
    setSceneContextMenu(null);
  };
  useEffect(() => {
    if (timeline.volume > 0) lastAudibleVolumeRef.current = timeline.volume;
  }, [timeline.volume]);
  const deleteSelectedItem = useCallback((): boolean => {
    if (selectedItemKind === "tag" && timeline.tag) {
      const next = { ...timeline };
      delete next.tag;
      delete next.tag_start;
      delete next.tag_end;
      delete next.tag_position;
      onCommitTimeline(next);
      onSelectTag?.(false);
      return true;
    }
    if (selectedItemKind === "text" && selectedTextId) {
      const remaining = (timeline.text_overlays ?? []).filter((item) => item.id !== selectedTextId);
      onCommitTimeline({ ...timeline, text_overlays: remaining });
      onSelectLayer?.("text", remaining.at(-1)?.id ?? null);
      return true;
    }
    if (selectedItemKind === "overlay" && selectedOverlayId) {
      const remaining = (timeline.overlays ?? []).filter((item) => item.id !== selectedOverlayId);
      onCommitTimeline({ ...timeline, overlays: remaining });
      onSelectLayer?.("overlay", remaining.at(-1)?.id ?? null);
      return true;
    }
    if (selectedItemKind === "music" && timeline.music) {
      if (selectedMusicId === "primary") {
        const [promoted, ...remaining] = timeline.music_tracks ?? [];
        const next = { ...timeline, music_tracks: remaining };
        if (promoted) {
          const { id: _id, ...track } = promoted;
          next.music = track;
        } else delete next.music;
        onCommitTimeline(next);
        onSelectMusic?.("primary");
      } else {
        const remaining = (timeline.music_tracks ?? []).filter((item) => item.id !== selectedMusicId);
        onCommitTimeline({ ...timeline, music_tracks: remaining });
        onSelectMusic?.(remaining.at(-1)?.id ?? "primary");
      }
      return true;
    }
    const selectedCameraIds = selectedSceneIds.length
      ? new Set(selectedSceneIds)
      : new Set(activeScene ? [activeScene.id] : []);
    if (selectedCameraIds.size) {
      const cuts = cutsRemovingScenes(timeline, cameraScenes.filter((scene) => selectedCameraIds.has(scene.id)));
      if (cuts === timeline.cuts) return false;
      const next = { ...timeline, cuts };
      if (effectiveClipDuration(next) < .5) return false;
      // Land on the footage that now follows the removed chunks, in playback
      // order, and let the highlight follow the playhead there. Keeping a
      // chunk selected made the next Delete remove it wherever the playhead was.
      const landing = chunkAfterDelete(chunkSpans, selectedCameraIds);
      setSelectedSceneIds([]);
      onCommitTimeline(next, timeline);
      const landingSpan = landing ? cameraSceneClipSpan(next, landing.id) : undefined;
      if (landingSpan) onSeek(clipTimeToSourceTime(next, landingSpan.start + .001));
      return true;
    }
    return false;
  }, [activeScene, cameraScenes, chunkSpans, onCommitTimeline, onSeek, onSelectLayer, onSelectMusic, onSelectTag, selectedItemKind, selectedMusicId, selectedOverlayId, selectedSceneIds, selectedTextId, setSelectedSceneIds, timeline]);
  const activeSceneId = activeScene?.id;
  const selectedCameraIds = useMemo(() => selectedSceneIds.length
    ? new Set(selectedSceneIds)
    : new Set(activeSceneId ? [activeSceneId] : []), [activeSceneId, selectedSceneIds]);
  const canDeleteSelectedScenes = useMemo(() => {
    if (!selectedCameraIds.size) return false;
    const cuts = cutsRemovingScenes(timeline, cameraScenes.filter((scene) => selectedCameraIds.has(scene.id)));
    return cuts !== timeline.cuts && effectiveClipDuration({ ...timeline, cuts }) >= .5;
  }, [cameraScenes, selectedCameraIds, timeline]);
  const hasDeletableSelection = (selectedItemKind === "tag" && Boolean(timeline.tag))
    || (selectedItemKind === "text" && Boolean(selectedTextId))
    || (selectedItemKind === "overlay" && Boolean(selectedOverlayId))
    || (selectedItemKind === "music" && Boolean(timeline.music))
    || canDeleteSelectedScenes;
  const deleteSelectionLabel = selectedItemKind ? "Delete selected asset" : selectedCameraIds.size > 1 ? "Delete selected chunks" : "Delete selected chunk";
  const timelineWithSceneBoundary = useCallback((base: EditTimeline, index: number, boundary: number): EditTimeline => {
    const scenes = effectiveCameraScenes(base).map((scene) => ({
      ...scene,
      crop: { ...scene.crop },
      keyframes: scene.keyframes ? [...scene.keyframes] : scene.keyframes,
    }));
    const before = scenes[index - 1];
    const after = scenes[index];
    if (!before || !after) return base;
    const time = clamp(boundary, before.start + minimumCameraSceneDuration, after.end - minimumCameraSceneDuration);
    scenes[index - 1] = {
      ...before,
      end: time,
      keyframes: (before.keyframes ?? []).filter((frame) => frame.time <= time),
      source: "manual",
    };
    scenes[index] = {
      ...after,
      start: time,
      keyframes: (after.keyframes ?? []).filter((frame) => frame.time >= time),
      source: "manual",
    };
    return { ...base, camera_scenes: scenes, crop_keyframes: [] };
  }, [minimumCameraSceneDuration]);

  const stepFrame = useCallback((deltaFrames: number) => {
    if (playing) onTogglePlay();
    const anchorSource = videoRef?.current ? requestedVideoTime(videoRef.current) : currentTime;
    const currentClipTime = sourceTimeToClipTime(timeline, anchorSource);
    const currentFrameIndex = Math.round(currentClipTime * fps);
    const nextClipTime = clamp((currentFrameIndex + deltaFrames) / fps, 0, clipDuration);
    onSeek(clipTimeToSourceTime(timeline, nextClipTime));
  }, [clipDuration, currentTime, fps, onSeek, onTogglePlay, playing, timeline, videoRef]);

  const nudgeNearestBoundary = useCallback((deltaFrames: number) => {
    if (sourceCameraScenes.length <= 1) return false;
    const anchorSource = videoRef?.current ? requestedVideoTime(videoRef.current) : currentTime;
    let bestIndex = -1;
    let bestDistance = Number.POSITIVE_INFINITY;
    for (let index = 1; index < sourceCameraScenes.length; index += 1) {
      const before = sourceCameraScenes[index - 1];
      const after = sourceCameraScenes[index];
      if (Math.abs(before.end - after.start) > .002) continue;
      const dist = Math.abs(after.start - anchorSource);
      if (dist < bestDistance) {
        bestDistance = dist;
        bestIndex = index;
      }
    }
    if (bestIndex < 1) return false;
    const currentBoundary = sourceCameraScenes[bestIndex].start;
    const boundaryClip = sourceTimeToClipTime(timeline, currentBoundary);
    const nextBoundaryClip = clamp((Math.round(boundaryClip * fps) + deltaFrames) / fps, 0, clipDuration);
    const nextBoundarySource = clipTimeToSourceTime(timeline, nextBoundaryClip);
    const next = timelineWithSceneBoundary(timeline, bestIndex, nextBoundarySource);
    const applied = next.camera_scenes?.[bestIndex]?.start;
    if (applied === undefined || Math.abs(applied - currentBoundary) < .0001) return false;
    if (playing) onTogglePlay();
    onCommitTimeline(next, timeline);
    onSeek(applied);
    return true;
  }, [clipDuration, currentTime, fps, onCommitTimeline, onSeek, onTogglePlay, playing, sourceCameraScenes, timeline, timelineWithSceneBoundary, videoRef]);

  const handleKeyDownRef = useRef<(event: KeyboardEvent) => void>(() => undefined);
  handleKeyDownRef.current = (event: KeyboardEvent) => {
    if (event.defaultPrevented) return;
    const target = event.target;
    const isTyping = target instanceof Element && Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
    if (isTyping || document.querySelector("[aria-modal='true']")) return;
    const key = event.key.toLowerCase();
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      if (event.ctrlKey || event.metaKey) return;
      const deltaFrames = (event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey ? 5 : 1);
      if (event.altKey) {
        if (nudgeNearestBoundary(deltaFrames)) event.preventDefault();
        return;
      }
      event.preventDefault();
      stepFrame(deltaFrames);
      return;
    }
    if (event.repeat) return;
    if (event.ctrlKey || event.metaKey || event.altKey) {
      // Ctrl+S, Ctrl+D and friends belong to the app or the browser; a
      // modified key must never fire a single-letter timeline shortcut.
      if (key === "b" && !event.altKey && canSplitScene) { event.preventDefault(); splitAtPlayhead(); }
      return;
    }
    if (key === "s") {
      event.preventDefault();
      setSnapEditing((enabled) => !enabled);
      setSnapGuideTime(null);
    } else if (key === "d") {
      if (!canSplitScene) return;
      event.preventDefault();
      splitAtPlayhead();
    } else if (event.key === "Home" || event.key === "1") {
      event.preventDefault(); onSeek(timeline.clip_start);
    } else if (event.key === "End") {
      event.preventDefault(); onSeek(timeline.clip_end);
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      // Step between chunks: Up goes to the start of this chunk (then the
      // one before), Down to the start of the next.
      const now = sourceTimeToClipTime(timeline, videoRef?.current ? requestedVideoTime(videoRef.current) : currentTime);
      const destination = event.key === "ArrowUp"
        ? [...chunkSpans].reverse().find((span) => span.start < now - .05)
        : chunkSpans.find((span) => span.start > now + .01);
      if (!destination) return;
      event.preventDefault();
      if (playing) onTogglePlay();
      onSeek(clipTimeToSourceTime(timeline, destination.start + .001));
    } else if (event.key === "+" || event.key === "=") {
      event.preventDefault(); zoomAround((current) => current + .1);
    } else if (event.key === "-") {
      event.preventDefault(); zoomAround((current) => current - .1);
    } else if (event.key === "0") {
      event.preventDefault(); zoomAround(0);
    } else if (event.key === "Escape") {
      if (selectedSceneIds.length) {
        event.preventDefault();
        setSelectedSceneIds([]);
      }
    } else if (event.key === "Delete" || event.key === "Backspace") {
      if (deleteSelectedItem()) event.preventDefault();
    }
  };
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => handleKeyDownRef.current(event);
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
  // Join: with several chunks highlighted it joins all of them; with one (or
  // none) it joins the chunk under the playhead to the next one, as before.
  const highlightedJoin = useMemo(
    () => (selectedSceneIds.length > 1 ? joinCameraScenes(timeline, selectedSceneIds, currentTime) : null),
    [currentTime, selectedSceneIds, timeline],
  );
  const joinLabel = selectedSceneIds.length > 1 ? `Join ${selectedSceneIds.length} highlighted chunks` : "Join selected chunk";
  const joinTitle = selectedSceneIds.length <= 1
    ? "Join this chunk to the next one (highlight several chunks to join them all)"
    : highlightedJoin?.joinedIds.length
      ? `Join the ${selectedSceneIds.length} highlighted chunks${highlightedJoin.joinedIds.length === 1 ? " into one" : ` (they are not all next to each other, so they become ${highlightedJoin.joinedIds.length})`}`
      : "The highlighted chunks are not next to each other, so they cannot be joined";
  const joinChunks = useCallback(() => {
    if (selectedSceneIds.length <= 1) {
      onCommitTimeline(mergeCameraScene(timeline, currentTime));
      return;
    }
    if (!highlightedJoin?.joinedIds.length) return;
    onCommitTimeline(highlightedJoin.timeline);
    setSelectedSceneIds(highlightedJoin.joinedIds);
  }, [currentTime, highlightedJoin, onCommitTimeline, selectedSceneIds.length, setSelectedSceneIds, timeline]);

  // A single selected chunk means "the chunk I am on". Once the playhead has
  // clearly left it - scrubbing, clicking a word, playing on - the highlight
  // follows the playhead again, so Delete always removes what is lit up. A
  // deliberate multi-selection stays until it is cleared.
  useEffect(() => {
    if (selectedSceneIds.length !== 1 || draggingSceneIds.length || sceneSelectionMarquee || sceneContextMenu) return;
    const selected = sourceCameraScenes.find((scene) => scene.id === selectedSceneIds[0]);
    if (selected && (currentTime < selected.start - .06 || currentTime > selected.end + .06)) setSelectedSceneIds([]);
  }, [currentTime, draggingSceneIds.length, sceneContextMenu, sceneSelectionMarquee, selectedSceneIds, setSelectedSceneIds, sourceCameraScenes]);
  // Scene boundaries are the everyday editing model. Keep automatic movement
  // contained and hidden instead of covering the filmstrip in keyframe noise.
  const visibleCameraKeyframes = timeline.camera_scenes?.length || cameraScenes.length > 1 ? [] : timeline.crop_keyframes;

  const visiblePeaks = useMemo(() => {
    if (!waveformPeaks.length) return [];
    const peakCount = Math.min(960, waveformPeaks.length);
    const structural = {
      clip_start: timeline.clip_start,
      clip_end: timeline.clip_end,
      cuts: timeline.cuts,
      scene_order: timeline.scene_order,
      camera_scenes: timeline.camera_scenes,
    } as EditTimeline;
    return Array.from({ length: peakCount }, (_, index) => {
      const clipTime = displayDuration * ((index + .5) / peakCount);
      const sourceTime = clipTimeToSourceTime(structural, clipTime);
      const sourceIndex = clamp(Math.floor((sourceTime / Math.max(0.001, sourceDuration)) * waveformPeaks.length), 0, waveformPeaks.length - 1);
      return waveformPeaks[sourceIndex];
    });
  }, [displayDuration, sourceDuration, timeline.camera_scenes, timeline.clip_end, timeline.clip_start, timeline.cuts, timeline.scene_order, waveformPeaks]);

  useEffect(() => {
    if (!candidate.waveformUrl) {
      setWaveformFailed(true);
      setWaveformPeaks([]);
      return;
    }
    const controller = new AbortController();
    setWaveformFailed(false);
    const separator = candidate.waveformUrl.includes("?") ? "&" : "?";
    fetch(`${candidate.waveformUrl}${separator}format=json`, { signal: controller.signal }).then(async (response) => {
      if (!response.ok) throw new Error("waveform unavailable");
      const payload = await response.json() as { peaks?: unknown };
      if (!Array.isArray(payload.peaks)) throw new Error("invalid waveform");
      setWaveformPeaks(payload.peaks.map(Number).filter(Number.isFinite));
    }).catch((error) => {
      if (error instanceof DOMException && error.name === "AbortError") return;
      setWaveformFailed(true);
    });
    return () => controller.abort();
  }, [candidate.waveformUrl]);

  // `reference` is the timeline whose scale the pointer is read against. A
  // clip-edge drag passes the timeline from when the drag began: the live
  // preview has already moved the edge and re-laid the track, so reading the
  // pointer against it added the pointer's whole offset again on every move
  // and the edge ran away from the mouse.
  const nearestSnap = (
    raw: number,
    bounds: DOMRect,
    reference: EditTimeline = timeline,
    mode: "visual" | "media" = "media",
    excludeTimes?: number[],
  ): { time: number; distance: number; snapped: boolean } => {
    const referenceDuration = Math.max(.1, effectiveClipDuration(reference));
    const rawClipTime = sourceTimeToClipTime(reference, raw);
    const pool = mode === "visual" ? visualSnapPoints : [...mediaSnapPoints, currentTime];
    let nearest = raw;
    let distance = Number.POSITIVE_INFINITY;
    for (const boundary of pool) {
      if (excludeTimes?.some((excluded) => Math.abs(boundary - excluded) < .002)) continue;
      const candidateDistance = Math.abs(sourceTimeToClipTime(reference, boundary) - rawClipTime);
      if (candidateDistance < distance) { nearest = boundary; distance = candidateDistance; }
    }
    // Purely pixel-scaled snap radius (~7px on screen, capped at 0.18s) with no
    // fixed 40ms floor: magnetic when zoomed out, surgical when zoomed in.
    const secondsPerPixel = referenceDuration / Math.max(320, bounds.width);
    const threshold = Math.min(.18, secondsPerPixel * 7);
    return { time: distance <= threshold ? nearest : raw, distance, snapped: distance <= threshold };
  };

  const timeAtPointer = (
    event: { clientX: number; altKey?: boolean },
    snap: boolean | "visual" | "media" = false,
    reference: EditTimeline = timeline,
    options?: { excludeTimes?: number[]; quantizeFrame?: boolean },
  ): number => {
    const bounds = trackAreaRef.current?.getBoundingClientRect();
    if (!bounds || bounds.width <= 0) return reference.clip_start;
    const referenceDuration = Math.max(.1, effectiveClipDuration(reference));
    const clipTime = clamp(((event.clientX - bounds.left) / bounds.width) * referenceDuration, 0, referenceDuration);
    const raw = clipTimeToSourceTime(reference, clipTime);
    const quantize = options?.quantizeFrame ?? true;
    const allowSnap = Boolean(snap) && snapEditing && !event.altKey;
    if (allowSnap) {
      const mode: "visual" | "media" = snap === "visual" ? "visual" : "media";
      const result = nearestSnap(raw, bounds, reference, mode, options?.excludeTimes);
      setSnapGuideTime(result.snapped ? result.time : null);
      if (result.snapped) return result.time;
    } else if (snap) {
      setSnapGuideTime(null);
    }
    if (!quantize || (event.altKey && snap === "media")) return raw;
    return quantizeToFrame(raw, reference);
  };

  const updateAddedMediaRange = (drag: AddedMediaDrag, start: number, end: number): EditTimeline => {
    const trimOffset = drag.mode === "start"
      ? sourceTimeToClipTime(drag.base, start) - sourceTimeToClipTime(drag.base, drag.baseStart)
      : 0;
    if (drag.kind === "tag") return { ...drag.base, tag_start: start, tag_end: end };
    if (drag.kind === "overlay") return { ...drag.base, overlays: (drag.base.overlays ?? []).map((item) => item.id !== drag.id ? item : drag.mode === "move" ? {...item,start,end} : trimBroll(item,drag.mode,drag.mode === "start" ? start : end,drag.base.clip_start,drag.base.clip_end,brollDurations)) };
    if (drag.kind === "text") return { ...drag.base, text_overlays: (drag.base.text_overlays ?? []).map((item) => item.id === drag.id ? { ...item, start, end } : item) };
    if (drag.kind === "sfx") return { ...drag.base, sound_effects: (drag.base.sound_effects ?? []).map((item) => item.id === drag.id ? { ...item, start, end, asset_start: Math.max(0, item.asset_start + trimOffset) } : item) };
    if (drag.kind === "music-track") return { ...drag.base, music_tracks: (drag.base.music_tracks ?? []).map((item) => item.id === drag.id ? { ...item, start, end, asset_start: Math.max(0, item.asset_start + trimOffset) } : item) };
    const track = drag.base[drag.kind];
    return track ? { ...drag.base, [drag.kind]: { ...track, start, end, asset_start: Math.max(0, track.asset_start + trimOffset) } } : drag.base;
  };
  const beginAddedMediaDrag = (kind: AddedMediaDrag["kind"], id: string | undefined, mode: AddedMediaDrag["mode"], start: number, end: number) => (event: ReactPointerEvent<HTMLButtonElement | HTMLSpanElement>) => {
    if (event.button !== 0) return;
    event.preventDefault(); event.stopPropagation();
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* test and browser variations */ }
    addedMediaDragRef.current = { pointerId: event.pointerId, kind, id, mode, startClientX: event.clientX, startPointer: timeAtPointer(event), baseStart: start, baseEnd: end, base: timeline, latest: timeline, moved: false };
  };
  const updateAddedMediaAtPointer = (pointerId: number, clientX: number, altKey = false) => {
    const drag = addedMediaDragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    if (!drag.moved && Math.abs(clientX - drag.startClientX) < 4) return;
    drag.moved = true;
    const pointer = timeAtPointer({ clientX, altKey }, drag.mode !== "move" ? "media" : false, timeline, { quantizeFrame: false });
    const delta = pointer - drag.startPointer;
    let start = drag.baseStart;
    let end = drag.baseEnd;
    const minimumDuration = drag.kind === "sfx" ? .05 : .2;
    if (drag.mode === "move") {
      const duration = drag.baseEnd - drag.baseStart;
      const maxStart = Math.max(timeline.clip_start, timeline.clip_end - duration);
      start = clamp(drag.baseStart + delta, timeline.clip_start, maxStart);
      end = start + duration;
      if (snapEditing && !altKey) {
        const bounds = trackAreaRef.current?.getBoundingClientRect();
        if (bounds && bounds.width > 0) {
          const startSnap = nearestSnap(start, bounds, timeline, "media");
          const endSnap = nearestSnap(end, bounds, timeline, "media");
          const chosen = startSnap.snapped && (!endSnap.snapped || startSnap.distance <= endSnap.distance) ? startSnap : endSnap;
          if (chosen.snapped) {
            const adjustment = chosen.time - (chosen === startSnap ? start : end);
            start = clamp(start + adjustment, timeline.clip_start, maxStart);
            end = start + duration;
            setSnapGuideTime(chosen.time);
          } else setSnapGuideTime(null);
        }
      } else setSnapGuideTime(null);
    } else if (drag.mode === "start") start = clamp(pointer, timeline.clip_start, Math.max(timeline.clip_start, drag.baseEnd - minimumDuration));
    else end = clamp(pointer, Math.min(timeline.clip_end, drag.baseStart + minimumDuration), timeline.clip_end);
    drag.moved = drag.moved || Math.abs(delta) > .01;
    drag.latest = updateAddedMediaRange(drag, start, end);
    pendingAddedMediaRef.current = drag.latest;
    if (addedMediaAnimationRef.current !== null) return;
    addedMediaAnimationRef.current = window.requestAnimationFrame(() => {
      addedMediaAnimationRef.current = null;
      const pending = pendingAddedMediaRef.current;
      pendingAddedMediaRef.current = null;
      if (addedMediaDragRef.current && pending) onPreviewTimeline(pending);
    });
  };

  const moveAddedMedia = (event: ReactPointerEvent<HTMLButtonElement | HTMLSpanElement>) => {
    event.preventDefault(); event.stopPropagation();
    updateAddedMediaAtPointer(event.pointerId, event.clientX, event.altKey);
  };

  const finishAddedMediaDrag = (pointerId: number, cancelled = false) => {
    const drag = addedMediaDragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    addedMediaDragRef.current = null;
    if (addedMediaAnimationRef.current !== null) window.cancelAnimationFrame(addedMediaAnimationRef.current);
    addedMediaAnimationRef.current = null;
    pendingAddedMediaRef.current = null;
    setSnapGuideTime(null);
    if (cancelled) {
      if (drag.latest !== drag.base) onPreviewTimeline(drag.base);
      return;
    }
    if (drag.latest !== drag.base) onCommitTimeline(drag.latest, drag.base);
    else {
      if (drag.kind !== "tag") onSeek(drag.kind === "overlay" ? clamp(drag.startPointer, drag.baseStart, drag.baseEnd) : drag.baseStart);
      if (drag.kind === "music") onSelectMusic?.("primary");
      if (drag.kind === "music-track" && drag.id) onSelectMusic?.(drag.id);
      if ((drag.kind === "text" || drag.kind === "overlay") && drag.id) onSelectLayer?.(drag.kind, drag.id);
      if (drag.kind === "tag") onSelectTag?.();
    }
  };

  const endAddedMedia = (event: ReactPointerEvent<HTMLButtonElement | HTMLSpanElement>) => {
    event.preventDefault(); event.stopPropagation();
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    finishAddedMediaDrag(event.pointerId, event.type === "pointercancel");
  };

  const beginHandleDrag = (boundary: Boundary, event: ReactPointerEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* test and browser variations */ }
    dragRef.current = { pointerId: event.pointerId, boundary, base: timeline, latest: timeline };
    onActiveBoundary(boundary);
  };

  const updateHandleAtPointer = (pointerId: number, clientX: number, altKey = false) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    const value = timeAtPointer({ clientX, altKey }, "media", drag.base);
    const present = drag.latest;
    const next = drag.boundary === "start"
      ? { ...present, clip_start: clamp(value, 0, present.clip_end - 0.1) }
      : { ...present, clip_end: clamp(value, present.clip_start + 0.1, sourceDuration) };
    if (effectiveClipDuration(next) < 0.5) return;
    drag.latest = next;
    pendingHandleRef.current = {
      timeline: next,
      seek: drag.boundary === "start" ? next.clip_start : next.clip_end,
    };
    if (handleAnimationRef.current !== null) return;
    handleAnimationRef.current = window.requestAnimationFrame(() => {
      handleAnimationRef.current = null;
      const pending = pendingHandleRef.current;
      pendingHandleRef.current = null;
      if (!dragRef.current || !pending) return;
      onPreviewTimeline(pending.timeline);
      onSeek(pending.seek);
    });
  };

  const moveHandle = (event: ReactPointerEvent<HTMLButtonElement>) => {
    updateHandleAtPointer(event.pointerId, event.clientX, event.altKey);
  };

  const finishHandleDrag = (pointerId: number, cancelled = false) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    dragRef.current = null;
    setSnapGuideTime(null);
    if (handleAnimationRef.current !== null) window.cancelAnimationFrame(handleAnimationRef.current);
    handleAnimationRef.current = null;
    pendingHandleRef.current = null;
    if (cancelled) {
      if (drag.latest !== drag.base) onPreviewTimeline(drag.base);
      return;
    }
    onCommitTimeline(drag.latest, drag.base);
  };

  const endHandleDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    finishHandleDrag(event.pointerId, event.type === "pointercancel");
  };

  const beginSceneBoundaryDrag = (index: number) => (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    onSelectCamera?.();
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* test and browser variations */ }
    const baseBoundary = effectiveCameraScenes(timeline)[index]?.start ?? timeline.clip_start;
    sceneBoundaryDragRef.current = { pointerId: event.pointerId, index, baseBoundary, base: timeline, latest: timeline };
    onSeek(baseBoundary);
  };

  const updateSceneBoundaryAtPointer = (pointerId: number, clientX: number, altKey = false) => {
    const drag = sceneBoundaryDragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    const aimed = timeAtPointer({ clientX, altKey }, "visual", drag.base, { excludeTimes: [drag.baseBoundary] });
    const next = timelineWithSceneBoundary(drag.base, drag.index, aimed);
    const seek = next.camera_scenes?.[drag.index]?.start ?? timeline.clip_start;
    drag.latest = next;
    pendingSceneBoundaryRef.current = { timeline: next, seek };
    if (sceneBoundaryAnimationRef.current !== null) return;
    sceneBoundaryAnimationRef.current = window.requestAnimationFrame(() => {
      sceneBoundaryAnimationRef.current = null;
      const pending = pendingSceneBoundaryRef.current;
      pendingSceneBoundaryRef.current = null;
      if (!sceneBoundaryDragRef.current || !pending) return;
      onPreviewTimeline(pending.timeline);
      onSeek(pending.seek);
    });
  };

  const moveSceneBoundary = (event: ReactPointerEvent<HTMLButtonElement>) => {
    event.preventDefault();
    event.stopPropagation();
    updateSceneBoundaryAtPointer(event.pointerId, event.clientX, event.altKey);
  };

  const finishSceneBoundaryDrag = (pointerId: number, cancelled = false) => {
    const drag = sceneBoundaryDragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    sceneBoundaryDragRef.current = null;
    setSnapGuideTime(null);
    if (sceneBoundaryAnimationRef.current !== null) window.cancelAnimationFrame(sceneBoundaryAnimationRef.current);
    sceneBoundaryAnimationRef.current = null;
    pendingSceneBoundaryRef.current = null;
    if (cancelled) {
      if (drag.latest !== drag.base) onPreviewTimeline(drag.base);
      return;
    }
    onCommitTimeline(drag.latest, drag.base);
  };

  const endSceneBoundaryDrag = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const drag = sceneBoundaryDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    finishSceneBoundaryDrag(event.pointerId, event.type === "pointercancel");
  };

  const pointerDragHandlersRef = useRef({
    updateAddedMediaAtPointer,
    updateHandleAtPointer,
    updateSceneBoundaryAtPointer,
    finishAddedMediaDrag,
    finishHandleDrag,
    finishSceneBoundaryDrag,
  });
  pointerDragHandlersRef.current = {
    updateAddedMediaAtPointer,
    updateHandleAtPointer,
    updateSceneBoundaryAtPointer,
    finishAddedMediaDrag,
    finishHandleDrag,
    finishSceneBoundaryDrag,
  };

  useEffect(() => {
    // Pointer capture is not consistently reported by every embedded Chromium
    // shell. Continue Opus-style trims on the window so narrow handles remain
    // smooth after the cursor naturally leaves their few-pixel hit target.
    const move = (event: PointerEvent) => {
      const h = pointerDragHandlersRef.current;
      h.updateAddedMediaAtPointer(event.pointerId, event.clientX, event.altKey);
      h.updateHandleAtPointer(event.pointerId, event.clientX, event.altKey);
      h.updateSceneBoundaryAtPointer(event.pointerId, event.clientX, event.altKey);
    };
    const end = (event: PointerEvent) => {
      const h = pointerDragHandlersRef.current;
      const cancelled = event.type === "pointercancel";
      h.finishAddedMediaDrag(event.pointerId, cancelled);
      h.finishHandleDrag(event.pointerId, cancelled);
      h.finishSceneBoundaryDrag(event.pointerId, cancelled);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
  }, []);

  // A ghost line and timecode under the cursor show exactly where a click will
  // land before it is made. Painted directly so hovering re-renders nothing.
  const showHoverGuide = (event: ReactPointerEvent<HTMLDivElement>) => {
    const guide = hoverGuideRef.current;
    const bounds = hoverBoundsRef.current ?? (hoverBoundsRef.current = trackAreaRef.current?.getBoundingClientRect() ?? null);
    if (!guide || !bounds || bounds.width <= 0) return;
    if (event.buttons !== 0 || event.clientX < bounds.left || event.clientX > bounds.right) { guide.style.opacity = "0"; return; }
    const rawClipTime = displayDuration * ((event.clientX - bounds.left) / Math.max(1, bounds.width));
    const displayClipTime = event.altKey ? rawClipTime : clamp(Math.round(rawClipTime * fps) / fps, 0, displayDuration);
    const fraction = clamp(displayClipTime / displayDuration, 0, 1);
    guide.style.left = `${fraction * 100}%`;
    guide.style.opacity = "1";
    guide.dataset.time = formatTime(displayClipTime, true, fps);
    guide.classList.toggle("flip", fraction > .94);
  };
  const hideHoverGuide = () => {
    hoverBoundsRef.current = null;
    if (hoverGuideRef.current) hoverGuideRef.current.style.opacity = "0";
  };

  const beginScrub = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    onSelectCamera?.();
    if (playing) onTogglePlay();
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* test and browser variations */ }
    scrubRef.current = true;
    onSeek(timeAtPointer(event, event.altKey ? false : "visual"));
  };

  const moveScrub = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!scrubRef.current) return;
    pendingScrubTimeRef.current = timeAtPointer(event, event.altKey ? false : "visual");
    if (scrubAnimationRef.current !== null) return;
    scrubAnimationRef.current = window.requestAnimationFrame(() => {
      scrubAnimationRef.current = null;
      const time = pendingScrubTimeRef.current;
      pendingScrubTimeRef.current = null;
      if (scrubRef.current && time !== null) onSeek(time);
    });
  };

  const endScrub = (event: ReactPointerEvent<HTMLDivElement>) => {
    // Pointer-up bubbles from scene and media controls inside this surface.
    // Only a scrub that actually began on the timeline may move the playhead;
    // otherwise selecting a layer unexpectedly jumps to the click position.
    if (!scrubRef.current) return;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    scrubRef.current = false;
    setSnapGuideTime(null);
    if (scrubAnimationRef.current !== null) window.cancelAnimationFrame(scrubAnimationRef.current);
    scrubAnimationRef.current = null;
    pendingScrubTimeRef.current = null;
    onSeek(timeAtPointer(event, event.altKey ? false : "visual"));
  };

  useEffect(() => () => {
    if (addedMediaAnimationRef.current !== null) window.cancelAnimationFrame(addedMediaAnimationRef.current);
    if (scrubAnimationRef.current !== null) window.cancelAnimationFrame(scrubAnimationRef.current);
    if (handleAnimationRef.current !== null) window.cancelAnimationFrame(handleAnimationRef.current);
    if (sceneBoundaryAnimationRef.current !== null) window.cancelAnimationFrame(sceneBoundaryAnimationRef.current);
    if (zoomAnimationRef.current !== null) window.cancelAnimationFrame(zoomAnimationRef.current);
    if (zoomSettleTimerRef.current !== null) window.clearTimeout(zoomSettleTimerRef.current);
    if (viewportScrollRafRef.current !== null) window.cancelAnimationFrame(viewportScrollRafRef.current);
  }, []);

  useEffect(() => {
    const viewport = scrollViewportRef.current;
    // An anchored zoom or active drag/scrub is already holding the view in place.
    if (
      !viewport || zoom <= 0 || zoomAnchorRef.current
      || scrubRef.current || dragRef.current || sceneBoundaryDragRef.current || addedMediaDragRef.current
      || viewport.scrollWidth <= viewport.clientWidth
    ) return;
    const playhead = (position(currentTime) / 100) * viewport.scrollWidth;
    const safeEdge = viewport.clientWidth * .14;
    const outsideView = playhead < viewport.scrollLeft + safeEdge
      || playhead > viewport.scrollLeft + viewport.clientWidth - safeEdge;
    if (!outsideView) return;
    const left = clamp(playhead - viewport.clientWidth / 2, 0, viewport.scrollWidth - viewport.clientWidth);
    if (typeof viewport.scrollTo === "function") viewport.scrollTo({ left, behavior: playing ? "auto" : "smooth" });
    else viewport.scrollLeft = left;
  }, [currentTime, playing, position, zoom]);

  useVideoPlayhead(playheadRootRef, videoRef, timeline, displayDuration, playing && expanded);

  const ruler = useMemo(() => {
    const ideal = (displayDuration / timelineScale) / 6;
    const frameDuration = 1 / fps;
    const steps = [
      frameDuration,
      frameDuration * 2,
      frameDuration * 5,
      frameDuration * 10,
      frameDuration * 15,
      1,
      2,
      5,
      10,
      15,
      30,
      60,
    ].sort((a, b) => a - b);
    const step = steps.find((value) => value >= ideal) ?? 120;
    const labels: number[] = [0];
    for (let tick = step; tick <= displayDuration; tick += step) labels.push(tick);

    // When zoomed in enough that individual frames are >= 6px wide, draw a
    // crisp 1-frame ruler grid across the visible viewport so every frame slot
    // is visually tangible without flooding the DOM across the whole clip.
    if (pxPerFrame >= 6) {
      const overscan = Math.max(.5, (visibleWindow.endClipTime - visibleWindow.startClipTime) * .25);
      const startFrame = Math.max(1, Math.floor((visibleWindow.startClipTime - overscan) * fps));
      const endFrame = Math.min(Math.floor(displayDuration * fps), Math.ceil((visibleWindow.endClipTime + overscan) * fps));
      const stepFrames = Math.max(1, Math.round(step * fps));
      const marks: Array<{ time: number; major: boolean; frame?: boolean }> = [];
      for (let frameIdx = startFrame; frameIdx <= endFrame; frameIdx += 1) {
        const rounded = Number((frameIdx / fps).toFixed(4));
        marks.push({
          time: rounded,
          major: frameIdx % stepFrames === 0,
          frame: frameIdx % stepFrames !== 0,
        });
      }
      return { labels, marks, step };
    }

    const stepFrames = Math.max(1, Math.round(step * fps));
    const minorFrameCount = stepFrames >= 5 ? Math.max(1, Math.round(stepFrames / 5)) : 1;
    const minorStep = step < 1 ? minorFrameCount / fps : step / 5;
    const marks: Array<{ time: number; major: boolean; frame?: boolean }> = [];
    for (let tick = minorStep; tick <= displayDuration + .001; tick += minorStep) {
      const rounded = Number(tick.toFixed(4));
      marks.push({ time: rounded, major: Math.abs(rounded / step - Math.round(rounded / step)) < .001 });
    }
    return { labels, marks, step };
  }, [displayDuration, fps, pxPerFrame, timelineScale, visibleWindow.endClipTime, visibleWindow.startClipTime]);

  return (
    <section ref={playheadRootRef} className={`timeline-panel panel-surface ${expanded ? "is-expanded" : "is-collapsed"}${hasMediaLane ? ` asset-rows-${Math.max(1, visibleMediaRows)}` : ""}`} aria-label="Clip timeline">
      <div className="timeline-transport">
        <div className="transport-left">
          {onAddMusic && <button className="timeline-add-music" onClick={onAddMusic} title="Upload a song or choose music for this clip" type="button"><Plus size={14} /><span>Add music</span></button>}
          <button className="timeline-toggle" onClick={() => setExpanded((current) => !current)} type="button">
            {expanded ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
            {expanded ? "Hide timeline" : "Show timeline"}
          </button>
          <div className="scene-actions" aria-label="Chunk controls">
            <button aria-label="Split" disabled={!canSplitScene} onClick={splitAtPlayhead} title={selectedItemKind === "overlay" ? "Split selected B-roll at playhead (D or Ctrl+B)" : "Place camera cut at playhead"} type="button"><Scissors size={15} /></button>
            <button aria-label={joinLabel} disabled={cameraScenes.length <= 1 || (selectedSceneIds.length > 1 && !highlightedJoin?.joinedIds.length)} onClick={joinChunks} title={joinTitle} type="button"><span aria-hidden="true">↔</span></button>
            <button aria-label="Reset selected chunk framing" onClick={() => onCommitTimeline(resetCameraScene(timeline, currentTime))} title="Reset selected chunk framing" type="button"><RotateCcw size={14} /></button>
            <button aria-label={deleteSelectionLabel} disabled={!hasDeletableSelection} onClick={deleteSelectedItem} title={deleteSelectionLabel} type="button"><Trash2 size={14} /></button>
            <button aria-label={timeline.volume <= 0 ? "Unmute clip" : "Mute clip"} aria-pressed={timeline.volume <= 0} className={timeline.volume <= 0 ? "active" : ""} onClick={() => onCommitTimeline({ ...timeline, volume: timeline.volume <= 0 ? lastAudibleVolumeRef.current : 0 })} title={timeline.volume <= 0 ? "Unmute clip" : "Mute clip"} type="button">{timeline.volume <= 0 ? <VolumeX size={14} /> : <Volume2 size={14} />}</button>
            <button aria-label="Snap Editing" aria-pressed={snapEditing} className={snapEditing ? "active" : ""} onClick={() => { setSnapEditing((enabled) => !enabled); setSnapGuideTime(null); }} title="Snap to visual scene cuts, chunks and edges (S · hold Alt to bypass)" type="button"><Magnet size={14} /></button>
            <button aria-label="Box select chunks" aria-pressed={sceneSelectMode} className={sceneSelectMode ? "active chunk-select-tool" : "chunk-select-tool"} onClick={() => setSceneSelectMode((enabled) => !enabled)} title="Draw a box over several chunks (or Shift-drag on the timeline any time)" type="button"><MousePointer2 size={14} /></button>
          </div>
          {expanded && cameraScenes.length > 0 && <div aria-label="Select all chunks by view" className="matching-chunk-selector">
            <span className="matching-chunk-label"><MousePointer2 aria-hidden="true" size={11} />Select all:</span>
            {matchingChunkOptions.map((option) => {
              const allSelected = option.sceneIds.length > 0 && option.sceneIds.every((id) => selectedSceneIds.includes(id));
              return <button
                aria-label={`Select all ${option.label} chunks (${option.sceneIds.length})`}
                aria-pressed={allSelected}
                className={allSelected ? "active" : ""}
                disabled={!option.sceneIds.length}
                key={option.layout}
                onClick={() => selectMatchingChunks(option.sceneIds)}
                title={`Select all ${option.sceneIds.length} ${option.label} ${option.sceneIds.length === 1 ? "chunk" : "chunks"}`}
                type="button"
              >{option.label}</button>;
            })}
          </div>}
          {cameraScenes.length > 1 && (sceneSelectMode
            ? <span className="chunk-selection-status is-selecting"><MousePointer2 aria-hidden="true" size={12} />Drag a box over the chunks</span>
            : selectedSceneIds.length > 1
              ? <span className="chunk-selection-status"><strong>{selectedSceneIds.length} selected</strong><i>Move, frame or join together</i></span>
              : <span className="chunk-reorder-hint"><GripVertical aria-hidden="true" size={12} />{draggingSceneIds.length ? (sceneDropTarget?.kind === "split" ? "Release to drop inside this chunk (it will be split)" : "Release to drop between chunks") : "←/→ frame · Alt+←/→ nudge cut · D split · drag header to move"}</span>)}
        </div>
        <div className="transport-center">
          <button aria-label="Back one frame" className="icon-button subtle" onClick={() => stepFrame(-1)} title="Back one frame (← · Shift+← for 5 frames)" type="button"><SkipBack size={15} /></button>
          <button aria-label={playing ? "Pause" : "Play"} className="transport-play" onClick={onTogglePlay} type="button">
            {playing ? <Pause fill="currentColor" size={15} /> : <Play fill="currentColor" size={15} />}
          </button>
          <button aria-label="Forward one frame" className="icon-button subtle" onClick={() => stepFrame(1)} title="Forward one frame (→ · Shift+→ for 5 frames)" type="button"><SkipForward size={15} /></button>
          <span className="transport-timecode">{formatTime(sourceTimeToClipTime(timeline, currentTime), true, fps)} <i>/</i> {formatTime(clipDuration, true, fps)}</span>
        </div>
        <div className="transport-right">
          <button aria-label="Zoom timeline out" className="timeline-zoom-button" disabled={zoom <= .001} onClick={() => zoomAround((current) => current - .1)} title="Zoom timeline out (-)" type="button"><ZoomOut size={13} /></button>
          <input
            aria-label="Timeline zoom"
            aria-valuetext={`${zoomLabel} zoom`}
            max="1"
            min="0"
            onChange={(event) => zoomAround(Number(event.target.value))}
            step="0.01"
            title={`Timeline zoom: ${zoomLabel} (up to frame-level ${timelineZoomLabel(maxTimelineScale)})`}
            type="range"
            value={zoom}
          />
          <button aria-label="Zoom timeline in" className="timeline-zoom-button" disabled={zoom >= .999} onClick={() => zoomAround((current) => current + .1)} title="Zoom timeline in (+)" type="button"><ZoomIn size={13} /></button>
          <span className="timeline-zoom-level" title="Current timeline zoom">{zoomLabel}</span>
        </div>
      </div>

      {expanded && <div
        className="timeline-content"
        // Box selection must be reachable from anywhere: Shift-drag wins in the
        // capture phase (even when the drag starts on a chunk, whose own
        // handlers would otherwise swallow the pointer), and a plain drag that
        // starts on the panel's empty black background also draws the box —
        // the file-manager gesture.
        onPointerDownCapture={(event) => {
          // Shift-click/drag ON a chunk keeps its additive range-select
          // behaviour; the marquee starts from any other surface.
          const onChunk = event.target instanceof Element && event.target.closest(".camera-scene-strip");
          if (event.shiftKey && event.button === 0 && cameraScenes.length > 1 && !onChunk) {
            beginSceneBoxSelection(event);
          }
        }}
        onPointerDown={(event) => {
          // Any dead space in the timeline panel starts the marquee — margins,
          // lane gaps, the black below the tracks. Interactive surfaces keep
          // their own gestures (track scrubbing, ruler, chunks, buttons).
          if (event.button !== 0 || cameraScenes.length <= 1) return;
          const target = event.target instanceof Element ? event.target : null;
          const claimed = target?.closest("button, input, select, textarea, a, [role='slider'], .timeline-track-area, .timeline-ruler, video, canvas");
          if (!claimed) beginSceneBoxSelection(event);
        }}
      >
        <div className="timeline-track-shell">
          <button aria-label="Extend clip before" className="timeline-extend-control" onClick={onExtendClip} style={{ marginTop: `${77 + Math.max(0, visibleMediaRows - 1) * MEDIA_LANE_ROW_HEIGHT}px` }} title="Extend clip" type="button"><Plus size={18} /></button>
          <div className="timeline-scroll-viewport" onScroll={handleTimelineScroll} ref={scrollViewportRef} title="Scroll sideways · Ctrl + wheel to zoom">
            <div className="timeline-canvas" onPointerLeave={hideHoverGuide} onPointerMove={showHoverGuide} style={{ width: `${timelineScale * 100}%` }}>
              <div
                className="timeline-ruler"
                onPointerDown={beginScrub}
                onPointerMove={moveScrub}
                onPointerCancel={endScrub}
                onPointerUp={endScrub}
                role="presentation"
              >
                <RulerMarks duration={displayDuration} fps={fps} ruler={ruler} />
                <button aria-label="Playhead" className="playhead-grip" style={{ left: playing && videoRef ? undefined : `${position(currentTime)}%` }} type="button" />
              </div>

              <div
                className={`timeline-track-area${hasMediaLane ? " has-media-lane" : ""}`}
                onPointerDown={(event) => (sceneSelectMode || event.shiftKey ? beginSceneBoxSelection(event) : beginScrub(event))}
                onPointerMove={moveScrub}
                onPointerCancel={endScrub}
                onPointerUp={endScrub}
                ref={trackAreaRef}
                role="presentation"
                style={timelineTrackStyle}
              >
                {snapGuideTime !== null && <span aria-label={`Snapped at ${formatTime(sourceTimeToClipTime(timeline, snapGuideTime), true, fps)}`} className="timeline-snap-guide" style={{ left: `${position(snapGuideTime)}%` }} />}
                <span aria-hidden="true" className="timeline-hover-guide" ref={hoverGuideRef} />
                <FilmstripFrames detailFrames={detailOverlayFrames} frames={baseFrames} slotCount={FRAME_SLOTS} />
                {visibleDetectedSceneCuts.map((cutTime) => (
                  <button
                    aria-label={`Detected scene cut at ${formatTime(sourceTimeToClipTime(timeline, cutTime), true, fps)}`}
                    className="timeline-scene-cut-marker"
                    key={`scene-cut-${cutTime}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      if (playing) onTogglePlay();
                      onSeek(cutTime);
                      if (event.shiftKey && canSplitCameraScene(timeline, cutTime, minimumCameraSceneDuration)) {
                        onCommitTimeline(splitCameraScene(timeline, cutTime, minimumCameraSceneDuration));
                      }
                    }}
                    onPointerDown={(event) => event.stopPropagation()}
                    style={{ left: `${position(cutTime)}%` }}
                    title={`Detected scene cut · ${formatTime(sourceTimeToClipTime(timeline, cutTime), true, fps)} (click to jump · Shift+click or D to split)`}
                    type="button"
                  />
                ))}

                <div className={`camera-scene-strip${draggingSceneIds.length ? " is-reordering" : ""}${sceneSelectMode ? " is-selecting" : ""}`} aria-label="Clip chunks" ref={sceneStripRef}>
                  {visibleCameraScenes.map((scene) => {
                    const span = sceneSpan(scene.id);
                    if (!span) return null;
                    const isDragging = draggingSceneIds.includes(scene.id);
                    return <i
                      aria-hidden="true"
                      className={`clip-chunk-filmstrip-frame${isDragging ? " is-dragging" : ""}`}
                      key={`chunk-frame-${scene.id}`}
                      style={{
                        left: `${clipPosition(span.start)}%`,
                        width: `${clipPosition(span.end) - clipPosition(span.start)}%`,
                        ...(isDragging ? { transform: `translate3d(${sceneDragDeltaX}px, -2px, 0)` } : {}),
                      }}
                    />;
                  })}
                  {visibleCameraScenes.map((scene, visibleIndex) => {
                    const span = sceneSpan(scene.id);
                    if (!span) return null;
                    const sceneDuration = span.end - span.start;
                    // Where in the clip a pointer on this chunk is aiming, kept
                    // inside the chunk (a sliver is drawn wider than it is).
                    const clipTimeInChunk = (clientX: number) => {
                      const strip = sceneStripRef.current?.getBoundingClientRect();
                      const aimed = strip && strip.width > 0 ? displayDuration * ((clientX - strip.left) / strip.width) : span.start;
                      const frameAligned = Math.round(aimed * fps) / fps;
                      return clamp(frameAligned, span.start + .001, Math.max(span.start + .001, span.end - .001));
                    };
                    const selectScene = (addToSelection = false, seekClipTime = span.start + .001) => {
                      setSelectedSceneIds((current) => {
                        const base = current.length ? current : addToSelection && activeScene ? [activeScene.id] : [];
                        if (!addToSelection) return [scene.id];
                        if (base.includes(scene.id)) return base.length > 1 ? base.filter((id) => id !== scene.id) : base;
                        return [...base, scene.id];
                      });
                      onSelectCamera?.();
                      if (!addToSelection) {
                        onSeek(clipTimeToSourceTime(timeline, Math.min(displayDuration, seekClipTime)));
                      }
                    };
                    const dropHint = sceneDropTarget?.sceneId === scene.id ? ` drop-${sceneDropTarget.kind}` : "";
                    const isSelected = selectedSceneIds.length ? selectedSceneIds.includes(scene.id) : scene.id === activeScene?.id;
                    return <button
                      aria-label={`Clip chunk ${visibleIndex + 1}, ${sceneLayoutLabel(scene.layout ?? timeline.layout)}, ${sceneDuration.toFixed(1)} seconds. Drag thumbnail to select or header to reorder`}
                      aria-pressed={isSelected}
                      className={`clip-chunk${isSelected ? " active" : ""}${draggingSceneIds.includes(scene.id) ? " is-dragging" : ""}${dropHint}`}
                      key={scene.id}
                      onContextMenu={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                        const sceneIds = selectedSceneIds.includes(scene.id) ? selectedSceneIds : [scene.id];
                        if (!selectedSceneIds.includes(scene.id)) setSelectedSceneIds([scene.id]);
                        setSceneContextMenu({ x: Math.max(8, Math.min(event.clientX, window.innerWidth - 212)), y: Math.max(8, Math.min(event.clientY, window.innerHeight - 250)), sceneIds });
                      }}
                      onPointerDown={(event) => {
                        event.stopPropagation();
                        if (event.button !== 0) return;
                        const additive = event.shiftKey || event.ctrlKey || event.metaKey;
                        const moving = selectedSceneIds.includes(scene.id) ? selectedSceneIds : [scene.id];
                        const bounds = event.currentTarget.getBoundingClientRect();
                        // The label/header remains the movement handle. A drag
                        // over the thumbnail body draws a selection box, so
                        // multi-select works directly without a toolbar mode or
                        // keyboard modifier.
                        const startedOnThumbnail = event.clientY - bounds.top >= 22;
                        const selectionGesture = sceneSelectMode || additive || startedOnThumbnail;
                        if (selectionGesture) {
                          // A click on the picture goes to that exact moment,
                          // not back to the start of the chunk.
                          selectScene(additive, startedOnThumbnail ? clipTimeInChunk(event.clientX) : undefined);
                        } else if (selectedSceneIds.length > 1 && selectedSceneIds.includes(scene.id)) {
                          // Keep the whole group selected when any member is
                          // grabbed. Reducing it to one here made the group move
                          // look as if it had failed even though the old ids were
                          // already queued for the reorder.
                          onSelectCamera?.();
                          onSeek(clipTimeToSourceTime(timeline, Math.min(displayDuration, span.start + .001)));
                        } else {
                          selectScene(false);
                        }
                        event.currentTarget.setPointerCapture?.(event.pointerId);
                        if (selectionGesture) sceneSelectionDragRef.current = { pointerId: event.pointerId, startClientX: event.clientX, startClientY: event.clientY, moved: false, selectedIds: [] };
                        else sceneReorderPointerRef.current = { pointerId: event.pointerId, startClientX: event.clientX, sceneIds: moving, target: null, deltaX: 0, moved: false };
                      }}
                      onPointerCancel={(event) => {
                        finishSceneReorder(event.pointerId, false);
                        if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture?.(event.pointerId);
                        finishSceneSelection(event.pointerId);
                      }}
                      onPointerUp={(event) => {
                        // Commit here as well as on the window listener. Some
                        // Chromium shells stop the captured pointer before the
                        // native window receives its final pointerup event.
                        finishSceneReorder(event.pointerId, true);
                        finishSceneSelection(event.pointerId);
                        if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture?.(event.pointerId);
                      }}
                      onClick={(event) => {
                        event.stopPropagation();
                        // Keyboard activation does not emit the pointer event above.
                        if (event.detail === 0) selectScene(event.shiftKey);
                      }}
                      onDoubleClick={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                        if (selectedSceneIds.length > 1 && selectedSceneIds.includes(scene.id)) {
                          onSelectCamera?.();
                          onSeek(clipTimeToSourceTime(timeline, Math.min(displayDuration, span.start + .001)));
                        } else selectScene(false, clipTimeInChunk(event.clientX));
                        onReframeScene?.();
                      }}
                      style={{
                        // A sliver at the very end keeps its whole grab area
                        // inside the strip instead of hanging off the edge.
                        left: `min(${clipPosition(span.start)}%, calc(100% - 14px))`,
                        width: `${clipPosition(span.end) - clipPosition(span.start)}%`,
                        // A trimmed-down remnant stays grabbable: never narrower
                        // than a fingertip, and above the clip trim handle that
                        // otherwise swallows clicks at the timeline edges.
                        minWidth: "14px",
                        ...(clipPosition(span.end) - clipPosition(span.start) < 0.8 ? { zIndex: 5 } : {}),
                        ...(draggingSceneIds.includes(scene.id) ? { transform: `translate3d(${sceneDragDeltaX}px, -2px, 0)` } : {}),
                      }}
                      title={`Chunk ${visibleIndex + 1} · ${sceneLayoutLabel(scene.layout ?? timeline.layout)} · ${sceneDuration.toFixed(1)}s · click the picture to go to that moment · drag the header to move · double-click to reframe`}
                      type="button"
                    >
                      <span className="clip-chunk-header">
                        <GripVertical aria-hidden="true" className="clip-chunk-grip" size={11} />
                        <span className="clip-chunk-label"><strong>Chunk {visibleIndex + 1}</strong><small>{sceneLayoutLabel(scene.layout ?? timeline.layout)}</small></span>
                      </span>
                    </button>;
                  })}
                  {sceneDropTarget && <span aria-hidden="true" className={`clip-chunk-drop-marker${sceneDropTarget.kind === "split" ? " is-split" : ""}`} style={{ left: `${clipPosition(sceneDropTarget.clipTime)}%` }} />}
                  {sceneSelectionMarquee && <span aria-hidden="true" className="scene-selection-marquee" style={{ left: `${sceneSelectionMarquee.left}%`, top: `${sceneSelectionMarquee.top}px`, width: `${sceneSelectionMarquee.width}%`, height: `${sceneSelectionMarquee.height}px` }} />}
                  {visibleCameraScenes.slice(1).map((scene, index) => {
                    const before = visibleCameraScenes[index];
                    const sourceIndex = sourceCameraScenes.findIndex((item) => item.id === scene.id);
                    const span = sceneSpan(scene.id);
                    if (!span || sourceIndex <= 0 || Math.abs(before.end - scene.start) > .002 || sourceCameraScenes[sourceIndex - 1]?.id !== before.id) return null;
                    return <button
                      aria-label={`Move cut between chunk ${index + 1} and chunk ${index + 2}`}
                      className="camera-scene-boundary"
                      key={`boundary-${scene.id}`}
                      onPointerDown={beginSceneBoundaryDrag(sourceIndex)}
                      onPointerMove={moveSceneBoundary}
                      onPointerCancel={endSceneBoundaryDrag}
                      onPointerUp={endSceneBoundaryDrag}
                      style={{ left: `${clipPosition(span.start)}%` }}
                      title={`Drag cut · chunks ${index + 1} and ${index + 2}`}
                      type="button"
                    />;
                  })}
                  {timeline.transition?.enabled && timeline.transition.style !== "none" && visibleCameraScenes.slice(1).map((scene) => {
                    const span = sceneSpan(scene.id);
                    return span ? <i className="scene-transition-marker" key={`transition-${scene.id}`} style={{ left: `${clipPosition(span.start)}%` }} title={timeline.transition?.style.replaceAll("_", " ")} /> : null;
                  })}
                </div>

                {hasMediaLane && <div className="added-media-tracks" aria-label="Added media" data-row-count={mediaLaneLayout.rowCount} style={{ height: `${mediaLaneHeight}px` }}>
                  <span aria-hidden="true" className="asset-lane-spacer" style={{ height: `${mediaLaneLayout.rowCount * MEDIA_LANE_ROW_HEIGHT}px` }} />
                  {timeline.tag && <button
                    aria-label={`Brand ${timeline.tag}`}
                    aria-pressed={tagSelected}
                    className={`brand-lane-item${tagSelected ? " selected" : ""}`}
                    data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("tag")) ?? 0}
                    onPointerDown={beginAddedMediaDrag("tag", undefined, "move", tagStart, tagEnd)}
                    onPointerMove={moveAddedMedia}
                    onPointerCancel={endAddedMedia}
                    onPointerUp={endAddedMedia}
                    style={mediaLaneStyle(mediaLaneKey("tag"), tagStart, tagEnd)}
                    title={`${timeline.tag} · drag to move · drag either white edge to resize`}
                    type="button"
                  >
                    <span aria-label="Trim brand start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("tag", undefined, "start", tagStart, tagEnd)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />
                    <i aria-hidden="true">T</i>{timeline.tag}
                    <span aria-label="Trim brand end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("tag", undefined, "end", tagStart, tagEnd)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />
                  </button>}
                  {(timeline.text_overlays ?? []).map((item) => <button aria-label={`Text ${item.text}`} aria-pressed={selectedTextId === item.id} className={`text-lane-item${selectedTextId === item.id ? " selected" : ""}`} data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("text", item.id)) ?? 0} key={item.id} onPointerDown={beginAddedMediaDrag("text", item.id, "move", item.start, item.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("text", item.id), item.start, item.end)} title={`${item.text} · drag to move · drag either white edge to resize`} type="button"><span aria-label="Trim text start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("text", item.id, "start", item.start, item.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />Text<span aria-label="Trim text end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("text", item.id, "end", item.start, item.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>)}
                  {(timeline.overlays ?? []).map((overlay) => <button aria-label={`B-roll ${overlay.asset.split(/[\\/]/).at(-1)}`} aria-pressed={selectedOverlayId === overlay.id} className={`broll-lane-item${selectedOverlayId === overlay.id ? " selected" : ""}`} data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("overlay", overlay.id)) ?? 0} key={overlay.id} onClick={(event) => { event.stopPropagation(); if (event.detail === 0) onSelectLayer?.("overlay", overlay.id); }} onPointerDown={beginAddedMediaDrag("overlay", overlay.id, "move", overlay.start, overlay.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("overlay", overlay.id), overlay.start, overlay.end)} title={`${overlay.asset.split(/[\\/]/).at(-1)} · click to select and place playhead · Split or D to cut · drag to move · drag edges to resize`} type="button"><span aria-label="Trim B-roll start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("overlay", overlay.id, "start", overlay.start, overlay.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />B-roll<span aria-label="Trim B-roll end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("overlay", overlay.id, "end", overlay.start, overlay.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>)}
                  {timeline.music && <button aria-label={`Music ${timeline.music.name}`} aria-pressed={selectedMusicId === "primary"} className={`audio-lane-item music${selectedMusicId === "primary" ? " selected" : ""}`} data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("music")) ?? 0} onPointerDown={beginAddedMediaDrag("music", undefined, "move", timeline.music.start, timeline.music.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("music"), timeline.music.start, timeline.music.end)} title={`${timeline.music.name} · drag to move · drag either white edge to resize`} type="button"><span aria-label="Trim music start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("music", undefined, "start", timeline.music.start, timeline.music.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />Music<span aria-label="Trim music end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("music", undefined, "end", timeline.music.start, timeline.music.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>}
                  {(timeline.music_tracks ?? []).map((track, index) => <button aria-label={`Music segment ${index + 2} ${track.name}`} aria-pressed={selectedMusicId === track.id} className={`audio-lane-item music${selectedMusicId === track.id ? " selected" : ""}`} data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("music-track", track.id)) ?? 0} key={track.id} onPointerDown={beginAddedMediaDrag("music-track", track.id, "move", track.start, track.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("music-track", track.id), track.start, track.end)} title={`${track.name} · drag to move · drag either white edge to resize`} type="button"><span aria-label={`Trim music segment ${index + 2} start`} className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("music-track", track.id, "start", track.start, track.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />Music {index + 2}<span aria-label={`Trim music segment ${index + 2} end`} className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("music-track", track.id, "end", track.start, track.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>)}
                  {timeline.voiceover && <button aria-label={`Voiceover ${timeline.voiceover.name}`} className="audio-lane-item voiceover" data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("voiceover")) ?? 0} onPointerDown={beginAddedMediaDrag("voiceover", undefined, "move", timeline.voiceover.start, timeline.voiceover.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("voiceover"), timeline.voiceover.start, timeline.voiceover.end)} title={`${timeline.voiceover.name} · drag to move · drag either white edge to resize`} type="button"><span aria-label="Trim voiceover start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("voiceover", undefined, "start", timeline.voiceover.start, timeline.voiceover.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />Voice<span aria-label="Trim voiceover end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("voiceover", undefined, "end", timeline.voiceover.start, timeline.voiceover.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>}
                  {(timeline.sound_effects ?? []).map((effect) => <button aria-label={`Sound effect ${effect.style}`} className="audio-lane-item sfx" data-lane-row={mediaLaneLayout.rowByKey.get(mediaLaneKey("sfx", effect.id)) ?? 0} key={effect.id} onPointerDown={beginAddedMediaDrag("sfx", effect.id, "move", effect.start, effect.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} style={mediaLaneStyle(mediaLaneKey("sfx", effect.id), effect.start, effect.end)} title={`${effect.style} · drag to move · drag either white edge to resize`} type="button"><span aria-label="Trim sound effect start" className="media-lane-handle start" onPointerDown={beginAddedMediaDrag("sfx", effect.id, "start", effect.start, effect.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} />SFX<span aria-label="Trim sound effect end" className="media-lane-handle end" onPointerDown={beginAddedMediaDrag("sfx", effect.id, "end", effect.start, effect.end)} onPointerMove={moveAddedMedia} onPointerCancel={endAddedMedia} onPointerUp={endAddedMedia} /></button>)}
                </div>}

                <WaveformBars failed={waveformFailed} peaks={visiblePeaks} />

                {visibleCameraKeyframes.map((frame) => (
                  <button
                    aria-label={`Seek to crop keyframe at ${formatTime(frame.time, true, fps)}`}
                    className="timeline-keyframe"
                    key={frame.id}
                    onClick={(event) => { event.stopPropagation(); onSeek(frame.time); }}
                    style={{ left: `${position(frame.time)}%` }}
                    title={`Crop keyframe · ${formatTime(frame.time, true, fps)}`}
                    type="button"
                  />
                ))}

                <span className="playhead" style={{ left: playing && videoRef ? undefined : `${position(currentTime)}%` }} />
                <button
                  aria-label="Drag clip start"
                  className={`trim-handle trim-start ${activeBoundary === "start" ? "active" : ""}`}
                  onPointerDown={(event) => beginHandleDrag("start", event)}
                  onPointerMove={moveHandle}
                  onPointerCancel={endHandleDrag}
                  onPointerUp={endHandleDrag}
                  style={{ left: "0%" }}
                  type="button"
                ><i /></button>
              </div>
            </div>
          </div>
          <button aria-label="Extend clip after" className="timeline-extend-control" onClick={onExtendClip} style={{ marginTop: `${77 + Math.max(0, visibleMediaRows - 1) * MEDIA_LANE_ROW_HEIGHT}px` }} title="Extend clip" type="button"><Plus size={18} /></button>
        </div>
      </div>}
      {sceneContextMenu && createPortal(<div
        aria-label={`Change layout for ${sceneContextMenu.sceneIds.length} ${sceneContextMenu.sceneIds.length === 1 ? "chunk" : "chunks"}`}
        className="scene-layout-context-menu"
        ref={sceneContextMenuRef}
        role="menu"
        style={{ left: sceneContextMenu.x, top: sceneContextMenu.y }}
      >
        <header><strong>Layout</strong><span>{sceneContextMenu.sceneIds.length} {sceneContextMenu.sceneIds.length === 1 ? "chunk" : "chunks"} selected</span></header>
        {([
          ["center", "Fill", "Crop to fill the canvas"],
          ["background", "Fit", "Fit the whole source"],
          ["split_50_50", "Split", "Two equal camera views"],
          ["three", "Three", "Three independent camera views"],
          ["four", "Four", "Four independent camera views"],
          ["top_bottom", "Screenshare", "Speaker above shared content"],
          ["lotr_story", "Story split", "Fitted extras above muted movie footage"],
          ["show_stack", "Stacked", "Speaker above the full source"],
        ] as const).map(([value, label, detail]) => <button key={value} onClick={() => applyLayoutToScenes(value)} role="menuitem" type="button"><span><strong>{label}</strong><small>{detail}</small></span></button>)}
      </div>, document.body)}
    </section>
  );
});
