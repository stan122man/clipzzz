import { hasContinuousPlayback, hasPlaybackMedia, setPlaybackMedia, videoSourceTime, type PreparedPlayback } from "../lib/playbackMedia";
import { drawVideoCropToCanvas } from "../lib/videoCanvas";
import { audioAssetUrl } from "../lib/audioAsset";
import { setMediaLevel } from "../lib/audioBoost";
import { audioLevelAt, peakSourceLevel } from "../lib/audioLevels";
import { groupMoneyCaptions } from "../lib/moneyCaptions";
import { PlaybackHealth } from "./PlaybackHealth";
import { api } from "../api";
import { FaceTrackerControls, FaceTrackPicker } from "./FaceTracker";
import { applyTrackingToScenes, previewPointToSourcePoint } from "../lib/faceTracking";
import { SlowZoomControls, SlowZoomFootage, SlowZoomPicker } from "./SlowZoom";
import { STACK_TOP_MAX, STACK_TOP_MIN, fullPictureStackTop, setSceneSlowZoom, setStackTop, slowZoomPanels, slowZoomTarget, stackTopOf } from "../lib/slowZoom";
import { activeCaptionWordId } from "../lib/captionMotion";
import { useCaptionMotion } from "../lib/useCaptionMotion";
import { captionLayoutWindow } from "../lib/timeline";
import { SyncedOverlayVideo } from "./SyncedOverlayVideo";
import { MAX_MEDIA_SIZE, RESIZE_HANDLES, mediaPosition, resizeMedia, type MediaRect, type ResizeHandle } from "../lib/brollGeometry";
import { cancelVideoSeek, hasPendingVideoSeek, isFinalVideoSeek, requestedVideoTime, seekVideo } from "../lib/videoSeek";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type RefObject } from "react";
import { createPortal } from "react-dom";
import { ChevronDown, Crop, ImagePlus, Move, Ratio, RotateCcw, ScanFace } from "lucide-react";
import type { CameraMovement, CandidateDetail, EditTimeline, TimelineMusic } from "../types";
import { activeCaptionWindow, cameraSceneAtTime, captionPositionAtTime, clamp, cropAtTime, cutAt, delayPostGapCaptionStarts, effectiveCameraScenes, extraCropAtTime, fitCropAtTime, layoutAtTime, orderedCameraScenes, playbackResumeTime, secondaryCropAtTime, setCaptionPositionForScenes, setCropForScenes, setFitCropForScenes, setLayoutForScenes, sourceTimeToClipTime, visibleSourceSegments } from "../lib/timeline";

type CameraLane = "primary" | "secondary" | "tertiary" | "quaternary";

interface PreviewStageProps {
  /** Studio review uses the editor's picture and sound, without edit controls. */
  readOnly?: boolean;
  muted?: boolean;
  onMediaError?: () => void;
  playback?: PreparedPlayback;
  preparing?: boolean;
  updating?: boolean;
  prepareProgress?: number;
  prepareError?: string;
  onRetryPreview?: () => void;
  candidate: CandidateDetail;
  timeline: EditTimeline;
  currentTime: number;
  videoRef: RefObject<HTMLVideoElement | null>;
  playing: boolean;
  onPlayingChange: (playing: boolean) => void;
  onTimeChange: (time: number) => void;
  onPreviewTimeline: (timeline: EditTimeline) => void;
  onCommitTimeline: (timeline: EditTimeline, base?: EditTimeline) => void;
  onMediaReady?: (url: string) => void;
  onOpenCamera?: () => void;
  onOpenMedia?: () => void;
  reframeRequest?: number;
  onSelectCamera?: () => void;
  onCanvasDrag?: (dragging: boolean) => void;
  onSelectCanvasAsset?: (kind: "captions" | "text" | "overlay" | "tag", id?: string) => void;
  selectedCanvasAssetKind?: "captions" | "text" | "overlay" | "tag" | null;
  selectedCanvasAssetId?: string | null;
  selectedSceneIds?: string[];
  onSelectedSceneIdsChange?: (sceneIds: string[]) => void;
}

interface DragState {
  pointerId: number;
  startX: number;
  startY: number;
  initialX: number;
  initialY: number;
  laneWidth: number;
  laneHeight: number;
  base: EditTimeline;
  latest: EditTimeline;
  lane: CameraLane;
  fitCanvasWidth?: number;
  fitCanvasHeight?: number;
  fitTravelX?: number;
  fitTravelY?: number;
}

interface ResizeState {
  pointerId: number;
  centerX: number;
  centerY: number;
  initialRadius: number;
  initialZoom: number;
  base: EditTimeline;
  latest: EditTimeline;
  lane: CameraLane;
  fit: boolean;
}

interface ReframeResizeState {
  pointerId: number;
  axis: "x" | "y" | "radial";
  centerX: number;
  centerY: number;
  initialDistance: number;
  initialZoom: number;
  fit: boolean;
}

interface ReframeDragState {
  pointerId: number;
  startX: number;
  startY: number;
  initialX: number;
  initialY: number;
  width: number;
  height: number;
  travelX: number;
  travelY: number;
}

const OUTPUT_FORMATS: Record<Exclude<EditTimeline["output"]["format"], "source">, { label: string; width: number; height: number }> = {
  portrait_9_16: { label: "9:16", width: 1080, height: 1920 },
  portrait_4_5: { label: "4:5", width: 1080, height: 1350 },
  square_1_1: { label: "1:1", width: 1080, height: 1080 },
  landscape_16_9: { label: "16:9", width: 1920, height: 1080 },
};

type ResolutionTier = "720p" | "1080p" | "4k";

const RESOLUTION_SCALE: Record<ResolutionTier, number> = {
  "720p": 720 / 1080,
  "1080p": 1,
  "4k": 2,
};

function resolutionTierOf(output: EditTimeline["output"]): ResolutionTier {
  const shortSide = Math.min(output.width, output.height);
  if (shortSide > 0 && shortSide <= 720) return "720p";
  if (shortSide >= 2160) return "4k";
  return "1080p";
}

function dimensionsForFormat(format: Exclude<EditTimeline["output"]["format"], "source">, tier: ResolutionTier): { width: number; height: number } {
  const base = OUTPUT_FORMATS[format];
  const scale = RESOLUTION_SCALE[tier];
  return { width: Math.round(base.width * scale), height: Math.round(base.height * scale) };
}

function fittedFrameGeometry(sourceRatio: number, outputRatio: number, crop: EditTimeline["crop"]) {
  // Fit uses a real, selectable 16:9 layer over the blurred canvas. These are
  // the same 94% × 75% maximum bounds used by FFmpeg; the source ratio decides
  // which side reaches its limit first.
  const baseWidth = Math.min(.94, .75 * sourceRatio / Math.max(.001, outputRatio));
  const baseHeight = baseWidth * outputRatio / Math.max(.001, sourceRatio);
  const width = baseWidth * crop.zoom;
  const height = baseHeight * crop.zoom;
  return {
    width,
    height,
    left: (1 - width) * crop.x,
    top: (1 - height) * crop.y,
  };
}

function fittedFrameStyle(sourceRatio: number, outputRatio: number, crop: EditTimeline["crop"]): CSSProperties {
  const frame = fittedFrameGeometry(sourceRatio, outputRatio, crop);
  return {
    inset: "auto",
    left: `${frame.left * 100}%`,
    top: `${frame.top * 100}%`,
    width: `${frame.width * 100}%`,
    height: `${frame.height * 100}%`,
  };
}

function fittedControlBoundsStyle(sourceRatio: number, outputRatio: number, crop: EditTimeline["crop"]): CSSProperties {
  const frame = fittedFrameGeometry(sourceRatio, outputRatio, crop);
  // A zoomed Fit layer may extend beyond the portrait canvas. Its real corners
  // are then correctly clipped with the video, but the editing handles must not
  // disappear with them. Outline the visible intersection so every handle
  // remains reachable while the exported frame keeps its true geometry.
  const left = clamp(frame.left, 0, 1);
  const top = clamp(frame.top, 0, 1);
  const right = clamp(frame.left + frame.width, 0, 1);
  const bottom = clamp(frame.top + frame.height, 0, 1);
  return {
    inset: "auto",
    left: `${left * 100}%`,
    top: `${top * 100}%`,
    width: `${Math.max(.001, right - left) * 100}%`,
    height: `${Math.max(.001, bottom - top) * 100}%`,
  };
}
const SPEAKER_CAPTION_COLORS = ["#ffffff", "#ffd166", "#77d9ff", "#ff8fab", "#b8ff3d", "#c8a7ff"];
function speakerCaptionColor(speaker?: string): string {
  if (!speaker) return SPEAKER_CAPTION_COLORS[0];
  const value = [...speaker].reduce((total, character) => total + character.charCodeAt(0), 0);
  return SPEAKER_CAPTION_COLORS[value % SPEAKER_CAPTION_COLORS.length];
}

function canvasFontFamily(fontFamily: string): string {
  // Montserrat is not bundled with Clipzzz. Arial is the shared browser/FFmpeg
  // fallback, while installed Windows faces keep their requested family.
  return `"${fontFamily.replace(/"/g, "")}", Arial, sans-serif`;
}

function buildSpeechSpans(timeline: EditTimeline): Array<{ start: number; end: number }> {
  const spans: Array<{ start: number; end: number }> = [];
  const words = [...timeline.captions.words]
    .filter((word) => word.end >= timeline.clip_start && word.start <= timeline.clip_end)
    .filter((word) => !cutAt(timeline.cuts, (word.start + word.end) / 2))
    .sort((left, right) => left.start - right.start);
  for (const word of words) {
    const start = Math.max(timeline.clip_start, word.start);
    const end = Math.min(timeline.clip_end, word.end);
    const previous = spans.at(-1);
    if (previous && start <= previous.end + .22) previous.end = Math.max(previous.end, end);
    else if (end > start) spans.push({ start, end });
  }
  return spans;
}

function musicDuckingGain(spans: Array<{ start: number; end: number }>, currentTime: number, amount: number) {
  const strength = clamp(amount, 0, 1);
  if (strength <= 0) return 1;
  const ducked = 1 - strength;
  for (const span of spans) {
    const attackStart = span.start - .08;
    const releaseEnd = span.end + .3;
    if (currentTime >= span.start && currentTime <= span.end) return ducked;
    if (currentTime >= attackStart && currentTime < span.start) {
      return 1 - strength * ((currentTime - attackStart) / .08);
    }
    if (currentTime > span.end && currentTime <= releaseEnd) {
      return ducked + strength * ((currentTime - span.end) / .3);
    }
  }
  return 1;
}

function SyncedAudioTrack({ track, currentTime, playing, label, mixScale = 1, masterRef }: { track: TimelineMusic; currentTime: number; playing: boolean; label?: string; mixScale?: number; masterRef?: RefObject<HTMLVideoElement | null> }) {
  const ref = useRef<HTMLAudioElement>(null);
  const stateRef = useRef({ track, currentTime, playing, mixScale });
  stateRef.current = { track, currentTime, playing, mixScale };
  const sync = useCallback((timeOverride?: number) => {
    const audio = ref.current;
    if (!audio) return;
    const { track: activeTrack, currentTime: fallbackTime, playing: isPlaying, mixScale: scale } = stateRef.current;
    const nowTime = timeOverride ?? fallbackTime;
    if (!Number.isFinite(nowTime) || nowTime < activeTrack.start || nowTime > activeTrack.end) { audio.pause(); return; }
    const elapsed = nowTime - activeTrack.start;
    const remaining = activeTrack.end - nowTime;
    const fadeInGain = (activeTrack.fade_in ?? 0) > 0 ? Math.min(1, elapsed / (activeTrack.fade_in ?? 0)) : 1;
    const fadeOutGain = (activeTrack.fade_out ?? 0) > 0 ? Math.min(1, remaining / (activeTrack.fade_out ?? 0)) : 1;
    audio.volume = clamp(activeTrack.volume * Math.min(fadeInGain, fadeOutGain) * scale, 0, 1);
    const wanted = activeTrack.asset_start + elapsed;
    if (Number.isFinite(audio.duration) && audio.duration > 0 && wanted >= audio.duration) {
      audio.pause();
      return;
    }
    if (Math.abs(audio.currentTime - wanted) > .15) {
      try { audio.currentTime = wanted; } catch { /* generated audio may still be loading */ }
    }
    if (isPlaying) {
      if (audio.paused) void audio.play().catch(() => undefined);
    } else {
      audio.pause();
    }
  }, []);
  useEffect(() => {
    sync();
  }, [currentTime, mixScale, playing, sync, track]);
  useEffect(() => {
    const audio = ref.current;
    if (!audio) return;
    const onMeta = () => sync(masterRef?.current ? videoSourceTime(masterRef.current) : undefined);
    audio.addEventListener("loadedmetadata", onMeta);
    let raf = 0;
    const tick = () => {
      const master = masterRef?.current;
      sync(master ? videoSourceTime(master) : undefined);
      if (stateRef.current.playing) raf = window.requestAnimationFrame(tick);
    };
    if (playing && masterRef) raf = window.requestAnimationFrame(tick);
    return () => {
      audio.removeEventListener("loadedmetadata", onMeta);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, [masterRef, playing, sync, track.asset]);
  return <audio aria-label={label} ref={ref} src={audioAssetUrl(track.asset)} />;
}

function SyncedMusicTrack({ track, timeline, currentTime, playing, index, mixScale = 1, masterRef }: { track: TimelineMusic; timeline: EditTimeline; currentTime: number; playing: boolean; index: number; mixScale?: number; masterRef?: RefObject<HTMLVideoElement | null> }) {
  const ref = useRef<HTMLAudioElement>(null);
  const speechSpans = useMemo(
    () => buildSpeechSpans(timeline),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [timeline.captions.words, timeline.cuts, timeline.clip_start, timeline.clip_end],
  );
  const stateRef = useRef({ track, timeline, currentTime, playing, mixScale, speechSpans });
  stateRef.current = { track, timeline, currentTime, playing, mixScale, speechSpans };
  const sync = useCallback((timeOverride?: number) => {
    const audio = ref.current;
    if (!audio) return;
    const { track: activeTrack, timeline: activeTimeline, currentTime: fallbackTime, playing: isPlaying, mixScale: scale, speechSpans: spans } = stateRef.current;
    const nowTime = timeOverride ?? fallbackTime;
    const active = Number.isFinite(nowTime) && nowTime >= activeTrack.start && nowTime <= activeTrack.end;
    if (!active) { audio.pause(); return; }
    const visibleStart = sourceTimeToClipTime(activeTimeline, activeTrack.start);
    const visibleEnd = sourceTimeToClipTime(activeTimeline, activeTrack.end);
    const elapsedInClip = Math.max(0, sourceTimeToClipTime(activeTimeline, nowTime) - visibleStart);
    const remainingInClip = Math.max(0, visibleEnd - visibleStart - elapsedInClip);
    const fadeInGain = (activeTrack.fade_in ?? 0) > 0 ? Math.min(1, elapsedInClip / (activeTrack.fade_in ?? 0)) : 1;
    const fadeOutGain = (activeTrack.fade_out ?? 0) > 0 ? Math.min(1, remainingInClip / (activeTrack.fade_out ?? 0)) : 1;
    const duckingGain = musicDuckingGain(spans, nowTime, activeTrack.ducking ?? 0);
    audio.volume = clamp(activeTrack.volume * Math.min(fadeInGain, fadeOutGain) * duckingGain * scale, 0, 1);
    const elapsed = activeTrack.asset_start + elapsedInClip;
    const wanted = Number.isFinite(audio.duration) && audio.duration > 0 ? elapsed % audio.duration : elapsed;
    if (Math.abs(audio.currentTime - wanted) > .25) {
      try { audio.currentTime = wanted; } catch { /* media may still be loading */ }
    }
    if (isPlaying) {
      if (audio.paused) void audio.play().catch(() => undefined);
    } else {
      audio.pause();
    }
  }, []);
  useEffect(() => {
    sync();
  }, [currentTime, mixScale, playing, speechSpans, sync, timeline, track]);
  useEffect(() => {
    const audio = ref.current;
    if (!audio) return;
    const onMeta = () => sync(masterRef?.current ? videoSourceTime(masterRef.current) : undefined);
    audio.addEventListener("loadedmetadata", onMeta);
    let raf = 0;
    const tick = () => {
      const master = masterRef?.current;
      sync(master ? videoSourceTime(master) : undefined);
      if (stateRef.current.playing) raf = window.requestAnimationFrame(tick);
    };
    if (playing && masterRef) raf = window.requestAnimationFrame(tick);
    return () => {
      audio.removeEventListener("loadedmetadata", onMeta);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, [masterRef, playing, sync, track.asset]);
  return <audio aria-label={index === 0 ? "Music preview" : `Music preview ${index + 1}`} loop ref={ref} src={audioAssetUrl(track.asset, true)} />;
}

function syncVideoTime(video: HTMLVideoElement, currentTime: number, tolerance: number) {
  if (!Number.isFinite(currentTime) || Math.abs(video.currentTime - currentTime) <= tolerance) return;
  try { video.currentTime = Math.max(0, currentTime); } catch { /* media metadata may still be loading */ }
}

/** Extra camera views share the master decoder instead of playing the episode again. */
function SharedVideoLayer({ className, videoRef, cropAt, currentTime, mediaUrl, playing }: { className: string; videoRef: RefObject<HTMLVideoElement | null>; cropAt: (time: number) => EditTimeline["crop"]; currentTime: number; mediaUrl: string; playing: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const latestCrop = useRef(cropAt);
  latestCrop.current = cropAt;
  useEffect(() => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas) return;
    let frame: number | undefined;
    let raf: number | undefined;
    let lastTime = -1;
    const paint = (time: number) => {
      if (video.readyState >= 2) drawVideoCropToCanvas(canvas, video, latestCrop.current(time));
    };
    const refresh = () => paint(videoSourceTime(video));
    const next = () => {
      if (typeof video.requestVideoFrameCallback === "function") {
        frame = video.requestVideoFrameCallback((_now, meta) => { paint(videoSourceTime(video, meta.mediaTime)); next(); });
      } else {
        raf = requestAnimationFrame(() => { if (lastTime !== video.currentTime) { lastTime = video.currentTime; refresh(); } next(); });
      }
    };
    video.addEventListener("loadeddata", refresh); video.addEventListener("seeked", refresh);
    const resize = typeof ResizeObserver === "function" ? new ResizeObserver(refresh) : undefined;
    resize?.observe(canvas);
    refresh();
    if (playing) next();
    return () => { video.removeEventListener("loadeddata", refresh); video.removeEventListener("seeked", refresh); resize?.disconnect(); if (frame !== undefined) video.cancelVideoFrameCallback?.(frame); if (raf !== undefined) cancelAnimationFrame(raf); };
  }, [mediaUrl, playing, videoRef]);
  useEffect(() => { const video = videoRef.current; if (!playing && video && canvasRef.current && video.readyState >= 2) drawVideoCropToCanvas(canvasRef.current, video, cropAt(currentTime)); }, [currentTime, cropAt, playing, videoRef]);
  return <canvas aria-hidden="true" className={className} ref={canvasRef} />;
}

export function PreviewStage({
  readOnly = false, muted = false, onMediaError,
  playback, preparing, updating, prepareProgress, prepareError, onRetryPreview,
  candidate,
  timeline,
  currentTime,
  videoRef,
  playing,
  onPlayingChange,
  onTimeChange,
  onPreviewTimeline,
  onCommitTimeline,
  onMediaReady,
  onOpenCamera,
  onOpenMedia,
  reframeRequest,
  onSelectCamera,
  onSelectCanvasAsset,
  onCanvasDrag,
  selectedCanvasAssetKind,
  selectedCanvasAssetId,
  selectedSceneIds = [],
  onSelectedSceneIdsChange,
}: PreviewStageProps) {
  const mediaUrl = playback?.media_url ?? candidate.mediaUrl;
  useLayoutEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    cancelVideoSeek(video); setPlaybackMedia(video, playback);
    return () => { cancelVideoSeek(video); setPlaybackMedia(video); };
  }, [playback, videoRef]);
  const reframeVideoRef = useRef<HTMLVideoElement>(null);
  const reframeBackgroundRef = useRef<HTMLVideoElement>(null);
  const playbackSegmentRef = useRef(0);
  const cameraEditToolbarRef = useRef<HTMLDivElement>(null);
  const splitLowerRef = useRef<HTMLCanvasElement>(null);
  const playbackCanvasRef = useRef<HTMLCanvasElement>(null);
  const dragRef = useRef<DragState | null>(null);
  const resizeRef = useRef<ResizeState | null>(null);
  const previewAnimationRef = useRef<number | null>(null);
  const pendingPreviewRef = useRef<EditTimeline | null>(null);
  const reframePointerRef = useRef<ReframeDragState | null>(null);
  const reframeResizeRef = useRef<ReframeResizeState | null>(null);
  const mediaUrlRef = useRef(mediaUrl);
  const reloadPositionRef = useRef<number | null>(null);
  if (mediaUrlRef.current !== mediaUrl) {
    mediaUrlRef.current = mediaUrl;
    reloadPositionRef.current = currentTime;
  }
  const [mediaError, setMediaError] = useState(false);
  useEffect(() => setMediaError(false), [mediaUrl]);
  const [activeLane, setActiveLane] = useState<CameraLane>("primary");
  const [reframeDraft, setReframeDraft] = useState<EditTimeline | null>(null);
  const [zoomPickSceneId, setZoomPickSceneId] = useState<string | null>(null);
  const [trackPickState, setTrackPickState] = useState<{ sceneId: string; movement: CameraMovement } | null>(null);
  const [trackPickBusy, setTrackPickBusy] = useState(false);
  const [trackPickError, setTrackPickError] = useState("");
  useEffect(() => {
    setZoomPickSceneId(null);
    setTrackPickState(null);
    setTrackPickError("");
  }, [candidate.id, selectedSceneIds.join(",")]);
  const [cameraEditMenuOpen, setCameraEditMenuOpen] = useState(false);
  const [interactionDraft, setInteractionDraft] = useState<EditTimeline | null>(null);
  useEffect(() => {
    setReframeDraft(null);
    setInteractionDraft(null);
    setCameraEditMenuOpen(false);
    reframePointerRef.current = null;
    reframeResizeRef.current = null;
    pendingPreviewRef.current = null;
  }, [candidate.id]);
  const [presentedTime, setPresentedTime] = useState(currentTime);
  const presentedTimeRef = useRef(currentTime);
  const presentedKeyRef = useRef("");

  // `timeupdate` normally fires only a few times per second. Using it as the
  // preview clock leaves scene layouts, captions and overlays on the previous
  // edit while the video has already displayed frames from the next one. Read
  // the timestamp of each frame Chromium actually presents instead, matching
  // the timestamp-driven export renderer.
  useEffect(() => {
    if (!playing) {
      presentedTimeRef.current = currentTime;
      setPresentedTime(currentTime);
    }
  }, [currentTime, playing]);

  const previewTime = playing ? presentedTime : currentTime;

  useEffect(() => {
    if (!cameraEditMenuOpen && !reframeDraft) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setCameraEditMenuOpen(false);
      setReframeDraft(null);
    };
    const closeOutside = (event: PointerEvent) => {
      if (cameraEditMenuOpen && event.target instanceof Node && !cameraEditToolbarRef.current?.contains(event.target)) {
        setCameraEditMenuOpen(false);
      }
    };
    window.addEventListener("keydown", closeOnEscape);
    window.addEventListener("pointerdown", closeOutside);
    return () => {
      window.removeEventListener("keydown", closeOnEscape);
      window.removeEventListener("pointerdown", closeOutside);
    };
  }, [cameraEditMenuOpen, reframeDraft]);

  const scheduleTimelinePreview = (next: EditTimeline) => {
    pendingPreviewRef.current = next;
    if (previewAnimationRef.current !== null) return;
    previewAnimationRef.current = window.requestAnimationFrame(() => {
      previewAnimationRef.current = null;
      const pending = pendingPreviewRef.current;
      pendingPreviewRef.current = null;
      if (pending) setInteractionDraft(pending);
    });
  };
  const cancelTimelinePreview = () => {
    if (previewAnimationRef.current !== null) window.cancelAnimationFrame(previewAnimationRef.current);
    previewAnimationRef.current = null;
    pendingPreviewRef.current = null;
    setInteractionDraft(null);
  };

  useEffect(() => () => {
    if (previewAnimationRef.current !== null) window.cancelAnimationFrame(previewAnimationRef.current);
  }, []);

  const renderTimeline = interactionDraft ?? timeline;
  const renderTimelineRef = useRef(renderTimeline);
  renderTimelineRef.current = renderTimeline;
  const candidateIdRef = useRef(candidate.id);
  candidateIdRef.current = candidate.id;
  const latestCommitRef = useRef({ timeline, onCommitTimeline });
  latestCommitRef.current = { timeline, onCommitTimeline };
  const backgroundCropAt = useCallback(() => ({ x: .5, y: .5, zoom: 1 }), []);
  const stripCropAt = useCallback(() => ({ x: .5, y: .3, zoom: 1 }), []);
  const secondaryLayerCropAt = useCallback((time: number) => secondaryCropAtTime(renderTimeline, time), [renderTimeline]);
  const tertiaryLayerCropAt = useCallback((time: number) => extraCropAtTime(renderTimeline, time, 0), [renderTimeline]);
  const quaternaryLayerCropAt = useCallback((time: number) => extraCropAtTime(renderTimeline, time, 1), [renderTimeline]);
  // Below 1 only while boosted parts cannot play at their true level, so
  // music and effects are turned down with the clip and stay in balance.
  const [mixScale, setMixScale] = useState(1);
  const mixScaleRef = useRef(1);
  const interpolatedCrop = useMemo(() => cropAtTime(renderTimeline, previewTime), [previewTime, renderTimeline]);
  const visibleCrop = interpolatedCrop;
  const lowerCrop = useMemo(() => secondaryCropAtTime(renderTimeline, previewTime), [previewTime, renderTimeline]);
  const tertiaryCrop = useMemo(() => extraCropAtTime(renderTimeline, previewTime, 0), [previewTime, renderTimeline]);
  const quaternaryCrop = useMemo(() => extraCropAtTime(renderTimeline, previewTime, 1), [previewTime, renderTimeline]);
  const cameraScenes = useMemo(() => orderedCameraScenes(renderTimeline), [renderTimeline]);
  const activeScene = cameraSceneAtTime(renderTimeline, previewTime) ?? cameraScenes[0];
  const activeSceneIndex = Math.max(0, cameraScenes.findIndex((scene) => scene.id === activeScene?.id));
  const transition = renderTimeline.transition;
  const transitionWindow = Boolean(transition?.enabled && transition.style !== "none" && activeScene && (
    transition.style === "fade_out"
      ? activeSceneIndex < cameraScenes.length - 1 && previewTime >= activeScene.end - transition.duration
      : activeSceneIndex > 0 && previewTime <= activeScene.start + transition.duration
  ));
  const activeLayout = layoutAtTime(renderTimeline, previewTime);
  // The layout picker speaks for the highlighted chunks, not just the one under
  // the playhead. A list box does nothing when the choice it already shows is
  // picked again, so with Fill and Split chunks highlighted and "Fill" showing,
  // choosing Fill changed nothing. Highlighted chunks that differ show "Mixed",
  // which makes every layout a real choice.
  const highlightedLayouts = useMemo(() => {
    const picked = new Set(selectedSceneIds);
    const layouts = cameraScenes.filter((scene) => picked.has(scene.id)).map((scene) => scene.layout ?? renderTimeline.layout);
    return layouts.length ? { count: layouts.length, layouts: [...new Set(layouts)] } : null;
  }, [cameraScenes, renderTimeline.layout, selectedSceneIds]);
  const pickerLayout = !highlightedLayouts ? activeLayout : highlightedLayouts.layouts.length === 1 ? highlightedLayouts.layouts[0] : "";
  const multiLaneLayout = ["split_50_50", "three", "four"].includes(activeLayout);
  const editableLane = multiLaneLayout ? activeLane : "primary";
  const cropForLane = (lane: CameraLane) => lane === "secondary" ? lowerCrop : lane === "tertiary" ? tertiaryCrop : lane === "quaternary" ? quaternaryCrop : visibleCrop;
  const visibleFitCrop = useMemo(() => fitCropAtTime(renderTimeline, previewTime), [previewTime, renderTimeline]);
  const controlledCrop = activeLayout === "background" ? visibleFitCrop : cropForLane(editableLane);
  const applyCropToSelection = useCallback((base: EditTimeline, next: Partial<EditTimeline["crop"]>, lane: CameraLane) => (
    activeLayout === "background"
      ? setFitCropForScenes(base, selectedSceneIds, currentTime, next)
      : setCropForScenes(base, selectedSceneIds, currentTime, next, lane)
  ), [activeLayout, currentTime, selectedSceneIds]);
  const captionStyle = renderTimeline.captions.style;
  const captionPosition = captionPositionAtTime(renderTimeline, previewTime);
  const visibleCaptionWords = useMemo(
    () => delayPostGapCaptionStarts(
      groupMoneyCaptions(renderTimeline.captions.words, renderTimeline.cuts).filter((word) => word.start >= renderTimeline.clip_start - 0.25 && word.end <= renderTimeline.clip_end + 0.25
        && !cutAt(renderTimeline.cuts, (word.start + word.end) / 2)),
      renderTimeline.cuts,
      renderTimeline.clip_start,
    ),
    [renderTimeline.captions.words, renderTimeline.cuts, renderTimeline.clip_start, renderTimeline.clip_end],
  );
  const captionWords = useMemo(
    () => activeCaptionWindow(visibleCaptionWords, previewTime, captionStyle.maxWordsPerCard),
    [captionStyle.maxWordsPerCard, previewTime, visibleCaptionWords],
  );
  const captionMotionRef = useRef<HTMLDivElement>(null);
  const captionNextStarts = useMemo(() => new Map(visibleCaptionWords.slice(0, -1).map((word, index) => [word.id, visibleCaptionWords[index + 1].start])), [visibleCaptionWords]);
  const captionLayoutWords = useMemo(() => captionLayoutWindow(visibleCaptionWords, previewTime, captionStyle.maxWordsPerCard), [visibleCaptionWords, previewTime, captionStyle.maxWordsPerCard]);
  const captionMotionEnds = useMemo(() => new Map(visibleCaptionWords.map((word, index) => [word.id,
    Math.min(word.end, visibleCaptionWords[index + 1]?.start ?? Infinity, renderTimeline.clip_end)])), [visibleCaptionWords, renderTimeline.clip_end]);
  const activeCaptionId = activeCaptionWordId(captionWords, previewTime, captionNextStarts);
  const captionMotionClock = useMemo(() => {
    const first = captionLayoutWords[0];
    return first ? { cardStart: Math.max(renderTimeline.clip_start, first.start), outputTime: (t: number) => sourceTimeToClipTime(renderTimeline, t), fps: renderTimeline.output?.fps ?? 30 } : undefined;
  }, [captionLayoutWords, renderTimeline]);
  useCaptionMotion(captionMotionRef, videoRef, captionStyle, previewTime, playing, captionWords.map(word => `${word.id}:${word.start}:${captionMotionEnds.get(word.id)}`).join(","), captionMotionClock);
  const previewPresentationKey = useCallback((time: number) => {
    const scene = cameraSceneAtTime(renderTimeline, time);
    const words = activeCaptionWindow(visibleCaptionWords, time, captionStyle.maxWordsPerCard);
    const activeId = activeCaptionWordId(words, time, captionNextStarts);
    const captionKey = words.map((word) => `${word.id}:${word.id === activeId ? 1 : 0}`).join(",");
    const overlayKey = (renderTimeline.overlays ?? []).filter((item) => time >= item.start && time <= item.end).map((item) => item.id).join(",");
    const textKey = (renderTimeline.text_overlays ?? []).filter((item) => time >= item.start && time <= item.end).map((item) => item.id).join(",");
    const tagVisible = Boolean(renderTimeline.tag
      && time >= (renderTimeline.tag_start ?? renderTimeline.clip_start)
      && time <= (renderTimeline.tag_end ?? renderTimeline.clip_end));
    const sceneIndex = scene ? cameraScenes.findIndex((item) => item.id === scene.id) : -1;
    const transitionVisible = Boolean(transition?.enabled && transition.style !== "none" && scene && (
      transition.style === "fade_out"
        ? sceneIndex < cameraScenes.length - 1 && time >= scene.end - transition.duration
        : sceneIndex > 0 && time <= scene.start + transition.duration
    ));
    return `${scene?.id ?? "none"}|${captionKey}|${overlayKey}|${textKey}|${tagVisible ? 1 : 0}|${transitionVisible ? 1 : 0}`;
  }, [cameraScenes, captionStyle.maxWordsPerCard, renderTimeline, transition, visibleCaptionWords, captionNextStarts]);

  // Check every displayed frame, but only ask React to render when something
  // visible actually changes (a scene, spoken word, overlay or transition).
  // Camera tracking itself stays imperative below, so smooth pans do not force
  // the entire preview component to rebuild 25–30 times per second.
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !playing) return;
    let cancelled = false;
    let frameRequest: number | null = null;
    let animationFrame: number | null = null;
    presentedKeyRef.current = previewPresentationKey(presentedTimeRef.current);
    const publishTime = (time: number) => {
      if (cancelled || !Number.isFinite(time)) return;
      const key = previewPresentationKey(time);
      if (key === presentedKeyRef.current) return;
      presentedKeyRef.current = key;
      presentedTimeRef.current = time;
      setPresentedTime(time);
    };
    const requestNextVideoFrame = () => {
      frameRequest = video.requestVideoFrameCallback((_now, metadata) => {
        publishTime(videoSourceTime(video, metadata.mediaTime));
        if (!cancelled) requestNextVideoFrame();
      });
    };
    const requestNextAnimationFrame = () => {
      animationFrame = window.requestAnimationFrame(() => {
        publishTime(videoSourceTime(video));
        if (!cancelled) requestNextAnimationFrame();
      });
    };
    if (typeof video.requestVideoFrameCallback === "function") requestNextVideoFrame();
    else requestNextAnimationFrame();
    return () => {
      cancelled = true;
      if (frameRequest !== null && typeof video.cancelVideoFrameCallback === "function") video.cancelVideoFrameCallback(frameRequest);
      if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
    };
  }, [mediaUrl, playing, previewPresentationKey, videoRef]);
  const outputFormat = renderTimeline.output.format === "source"
    ? { label: "Original", width: renderTimeline.output.width, height: renderTimeline.output.height }
    : OUTPUT_FORMATS[renderTimeline.output.format];
  const outputRatio = Math.max(1, outputFormat.width) / Math.max(1, outputFormat.height);
  const sourceRatio = (candidate.sourceWidth ?? 16) / Math.max(1, candidate.sourceHeight ?? 9);
  // stacked layout: how much of the height the top frame (the full picture) takes.
  const stackTop = stackTopOf(renderTimeline);
  const storyRatio = candidate.sourceDisplayRatio ?? sourceRatio;
  const storyWidth = Math.min(1, .32 / outputRatio * storyRatio);
  const storyHeight = storyWidth * outputRatio / storyRatio;
  const storyVideoStyle = activeLayout === "lotr_story" ? { width: `${storyWidth * 100}%`, height: `${storyHeight * 100}%`, left: `${(1 - storyWidth) * 50}%`, top: `${(0.20 + (.32 - storyHeight) / 2) * 100}%`, objectFit: "fill" as const } : undefined;
  const layoutDisplay = activeLayout === "lotr_story" ? "Story split" : activeLayout === "center"
    ? "Fill"
    : activeLayout === "background"
      ? "Fit"
      : activeLayout === "three"
        ? "Three"
        : activeLayout === "four"
          ? "Four"
      : activeLayout === "show_stack"
        ? "Stacked"
        : activeLayout === "split_50_50"
          ? "Split"
          : "Screenshare";
  const needsSplitPreview = renderTimeline.layout === "split_50_50"
    || cameraScenes.some((scene) => scene.layout === "split_50_50");
  const censorAtTime = (time: number) => (renderTimeline.censor_ranges ?? []).some((range) => time >= range.start && time <= range.end);
  // Clips without part levels keep the plain element volume; levels that boost
  // a part play through a gain so the preview matches the export.
  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  const sourcePeak = peakSourceLevel(timeline);
  const applySourceLevel = (video: HTMLVideoElement, time: number) => {
    const level = mutedRef.current || censorAtTime(time) ? 0 : timeline.volume * audioLevelAt(timeline, time);
    const scale = setMediaLevel(video, sourcePeak > 1 ? level : Math.min(1, level), sourcePeak);
    if (scale !== mixScaleRef.current) {
      mixScaleRef.current = scale;
      setMixScale(scale);
    }
  };
  const applySourceLevelRef = useRef(applySourceLevel);
  applySourceLevelRef.current = applySourceLevel;

  const syncReframeVideo = useCallback((video: HTMLVideoElement) => {
    syncVideoTime(video, currentTime, 0);
    video.pause();
  }, [currentTime]);

  useEffect(() => {
    const reframeVideo = reframeVideoRef.current;
    const reframeBackground = reframeBackgroundRef.current;
    if (!reframeDraft) return;
    if (reframeVideo) syncReframeVideo(reframeVideo);
    if (reframeBackground) syncReframeVideo(reframeBackground);
  }, [reframeDraft, syncReframeVideo]);

  useEffect(() => {
    const laneIsVisible = activeLane === "primary"
      || (activeLane === "secondary" && ["split_50_50", "three", "four"].includes(activeLayout))
      || (activeLane === "tertiary" && ["three", "four"].includes(activeLayout))
      || (activeLane === "quaternary" && activeLayout === "four");
    if (!laneIsVisible) setActiveLane("primary");
  }, [activeLane, activeLayout]);

  useEffect(() => {
    if (videoRef.current) applySourceLevel(videoRef.current, videoSourceTime(videoRef.current));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeline.volume, timeline.audio_levels, timeline.censor_ranges, videoRef, muted]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !playing) return;
    let cancelled = false;
    let animationFrame: number | null = null;
    let videoFrame: number | null = null;
    let lastFallbackFrame = -1;
    const renderTrackedCamera = (presentedTime: number) => {
      const activeTimeline = renderTimelineRef.current;
      const layout = layoutAtTime(activeTimeline, presentedTime);
      if (!["center", "background", "show_stack", "split_50_50", "three", "four"].includes(layout)) {
        applySourceLevelRef.current(video, presentedTime);
        return;
      }
      const crop = cropAtTime(activeTimeline, presentedTime);
      const playbackCanvas = playbackCanvasRef.current;
      const painted = playbackCanvas && ["center", "show_stack", "split_50_50"].includes(layout)
        ? drawVideoCropToCanvas(playbackCanvas, video, crop) : false;
      const lower = splitLowerRef.current;
      if (lower && layout === "split_50_50") {
        drawVideoCropToCanvas(lower, video, secondaryCropAtTime(activeTimeline, presentedTime));
      }
      if (!painted) {
        if (layout === "background") {
          video.style.objectPosition = "50% 50%";
          video.style.transform = "none";
          video.style.transformOrigin = "50% 50%";
        } else {
          video.style.objectPosition = `${crop.x * 100}% ${crop.y * 100}%`;
          video.style.transform = `scale(${crop.zoom})`;
          video.style.transformOrigin = `${crop.x * 100}% ${crop.y * 100}%`;
        }
      }
      applySourceLevelRef.current(video, presentedTime);
    };
    const requestNextVideoFrame = () => {
      videoFrame = video.requestVideoFrameCallback((_now, metadata) => {
        renderTrackedCamera(videoSourceTime(video, metadata.mediaTime));
        if (!cancelled) requestNextVideoFrame();
      });
    };
    const requestNextAnimationFrame = () => {
      animationFrame = window.requestAnimationFrame(() => {
        const fps = Math.max(1, candidate.sourceFps ?? renderTimelineRef.current.output.fps ?? 30);
        const frame = Math.floor(video.currentTime * fps);
        if (frame !== lastFallbackFrame) {
          lastFallbackFrame = frame;
          renderTrackedCamera(videoSourceTime(video));
        }
        if (!cancelled) requestNextAnimationFrame();
      });
    };
    if (typeof video.requestVideoFrameCallback === "function") requestNextVideoFrame();
    else requestNextAnimationFrame();
    return () => {
      cancelled = true;
      if (videoFrame !== null && typeof video.cancelVideoFrameCallback === "function") video.cancelVideoFrameCallback(videoFrame);
      if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
    };
  }, [candidate.sourceFps, mediaError, mediaUrl, playing, videoRef]);

  // Paint the canvas immediately when playback starts so there is no blank
  // frame before the first requestVideoFrameCallback arrives.
  useEffect(() => {
    const canvas = playbackCanvasRef.current;
    const video = videoRef.current;
    if (!canvas || !video || !playing || !["center", "show_stack", "split_50_50"].includes(activeLayout)) return;
    drawVideoCropToCanvas(canvas, video, cropAtTime(renderTimeline, videoSourceTime(video)));
  }, [activeLayout, playing, renderTimeline, videoRef]);

  // The lower half is a canvas, so it shows whatever was drawn last. A draw is
  // refused while the video is still seeking - and the video's own "seeked"
  // handler runs before the seek is marked finished - so one attempt per seek
  // left the lower half on the frame from before the jump. Draw the frame each
  // jump lands on (`landedFrame`), and otherwise keep trying until the frame
  // the video settled on has been drawn.
  const splitRetryRef = useRef<number | null>(null);
  const drawPausedSplitFrame = useCallback((landedFrame = false) => {
    if (splitRetryRef.current !== null) {
      window.cancelAnimationFrame(splitRetryRef.current);
      splitRetryRef.current = null;
    }
    const canvas = splitLowerRef.current;
    const video = videoRef.current;
    if (activeLayout !== "split_50_50" || !canvas || !video) return;
    let tries = 0;
    const paint = () => {
      splitRetryRef.current = null;
      // While playing, the per-frame loop draws this half.
      if (drawVideoCropToCanvas(canvas, video, lowerCrop, landedFrame && tries === 0) || !video.paused || (tries += 1) > 240) return;
      splitRetryRef.current = window.requestAnimationFrame(paint);
    };
    paint();
  }, [activeLayout, lowerCrop, videoRef]);

  useEffect(() => {
    if (!playing) drawPausedSplitFrame();
  }, [drawPausedSplitFrame, playing, previewTime]);

  useEffect(() => () => {
    if (splitRetryRef.current !== null) window.cancelAnimationFrame(splitRetryRef.current);
  }, []);

  const changeOutputFormat = (format: EditTimeline["output"]["format"]) => {
    if (format === "source") {
      const evenDim = (raw: number) => Math.max(2, Math.min(7680, Math.round(raw / 2) * 2));
      onCommitTimeline({
        ...timeline,
        output: {
          ...timeline.output,
          format,
          width: evenDim(candidate.sourceWidth ?? timeline.output.width),
          height: evenDim(candidate.sourceHeight ?? timeline.output.height),
          fps: Math.max(24, Math.min(60, Math.round(candidate.sourceFps ?? timeline.output.fps))),
        },
      });
      return;
    }
    const tier = timeline.output.format === "source" ? "1080p" : resolutionTierOf(timeline.output);
    const dims = dimensionsForFormat(format, tier);
    onCommitTimeline({
      ...timeline,
      output: { ...timeline.output, format, width: dims.width, height: dims.height },
    });
  };

  const changeOutputResolution = (tier: ResolutionTier) => {
    if (timeline.output.format === "source") return;
    const dims = dimensionsForFormat(timeline.output.format, tier);
    onCommitTimeline({
      ...timeline,
      output: { ...timeline.output, width: dims.width, height: dims.height },
    });
  };

  const togglePlayback = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      seekVideo(video, playbackResumeTime(timeline, requestedVideoTime(video)));
      void video.play();
    } else {
      video.pause();
    }
  };
  useEffect(() => { const video = videoRef.current; return () => { if (video) cancelVideoSeek(video); }; }, [mediaUrl, videoRef]);
  const playbackSegments = useMemo(() => visibleSourceSegments(timeline), [timeline]);
  const alignPlaybackSegment = useCallback((time: number) => {
    const index = playbackSegments.findIndex((segment) => time >= segment.sourceStart - .001 && time < segment.sourceEnd - .001);
    if (index >= 0) playbackSegmentRef.current = index;
    else playbackSegmentRef.current = Math.min(playbackSegmentRef.current, Math.max(0, playbackSegments.length - 1));
  }, [playbackSegments]);
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    let time = requestedVideoTime(video);
    if (playback?.dynamicCuts && playbackSegments.length
      && !playbackSegments.some(segment => time >= segment.sourceStart && time < segment.sourceEnd)
      && Math.abs(time - playbackSegments.at(-1)!.sourceEnd) > .001) {
      time = playbackResumeTime(timeline, time);
      seekVideo(video, time);
      onTimeChange(time);
    }
    alignPlaybackSegment(time);
  }, [alignPlaybackSegment, videoRef, playback?.dynamicCuts, playbackSegments, timeline, onTimeChange]);

  const matchingSceneOptions = useMemo(() => ([
    { label: "Fill", layout: "center" as const },
    { label: "Split", layout: "split_50_50" as const },
    { label: "Fit", layout: "background" as const },
  ]).map((option) => ({
    ...option,
    sceneIds: orderedCameraScenes(timeline)
      .filter((scene) => playbackSegments.some((segment) => (
        Math.min(scene.end, segment.sourceEnd) - Math.max(scene.start, segment.sourceStart) >= .04
      )))
      .filter((scene) => (scene.layout ?? timeline.layout) === option.layout)
      .map((scene) => scene.id),
  })), [playbackSegments, timeline]);
  const selectMatchingScenes = (sceneIds: string[]) => {
    if (!sceneIds.length) return;
    onSelectedSceneIdsChange?.(sceneIds);
    setActiveLane("primary");
    onSelectCamera?.();
    const firstScene = orderedCameraScenes(timeline).find((scene) => scene.id === sceneIds[0]);
    if (firstScene) onTimeChange(Math.min(firstScene.end, firstScene.start + .001));
  };

  const advancePlaybackBoundary = useCallback((video: HTMLVideoElement, time: number): boolean => {
    // While a decoder seek is pending its clock may still describe the old
    // chunk. Do not launch another seek from that stale timestamp.
    if (hasContinuousPlayback(video) || !playbackSegments.length || video.seeking || hasPendingVideoSeek(video)) return false;
    let index = Math.min(playbackSegmentRef.current, playbackSegments.length - 1);
    let segment = playbackSegments[index];

    // timeupdate can arrive several frames late. Walk across every source-
    // adjacent camera scene without seeking backwards; a seek here replayed
    // the first words of each new scene. Only jump when the finished edit
    // genuinely moves to a different part of the source.
    while (time >= segment.sourceEnd - .002) {
      const next = playbackSegments[index + 1];
      if (!next) {
        video.pause();
        seekVideo(video, segment.sourceEnd);
        onTimeChange(segment.sourceEnd);
        onPlayingChange(false);
        return true;
      }
      index += 1;
      playbackSegmentRef.current = index;
      if (Math.abs(next.sourceStart - segment.sourceEnd) > .01) {
        // The loaded preview already skips its original cuts. Only seek for
        // NEW edits, not backwards over an already-presented baked seam.
        if (hasPlaybackMedia(video) && time >= next.sourceStart && time < next.sourceEnd) {
          segment = next;
          continue;
        }
        seekVideo(video, next.sourceStart);
        onTimeChange(next.sourceStart);
        return true;
      }
      segment = next;
    }
    return false;
  }, [onPlayingChange, onTimeChange, playbackSegments]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !playing || !playbackSegments.length) return;
    let animationFrame = 0;
    const monitorEditBoundary = () => {
      const time = videoSourceTime(video);
      applySourceLevel(video, time);
      advancePlaybackBoundary(video, time);
      if (!video.paused) animationFrame = window.requestAnimationFrame(monitorEditBoundary);
    };
    animationFrame = window.requestAnimationFrame(monitorEditBoundary);
    return () => window.cancelAnimationFrame(animationFrame);
  }, [advancePlaybackBoundary, playbackSegments.length, playing, timeline, videoRef]);

  const beginDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !["center", "background", "show_stack", "split_50_50", "three", "four"].includes(activeLayout)) return;
    onSelectCamera?.();
    const target = event.currentTarget;
    // Keep the selected camera operable without making the user return to the
    // timeline. Pointer users can drag; keyboard users can immediately nudge
    // the same scene with the arrow keys after selecting it.
    target.focus({ preventScroll: true });
    const bounds = target.getBoundingClientRect();
    const localX = (event.clientX - bounds.left) / Math.max(1, bounds.width);
    const localY = (event.clientY - bounds.top) / Math.max(1, bounds.height);
    const lane: CameraLane = activeLayout === "split_50_50"
      ? (localY >= .5 ? "secondary" : "primary")
      : activeLayout === "three"
        ? (localY >= 2 / 3 ? "tertiary" : localY >= 1 / 3 ? "secondary" : "primary")
        : activeLayout === "four"
          ? (localY >= .5 ? (localX >= .5 ? "quaternary" : "tertiary") : (localX >= .5 ? "secondary" : "primary"))
          : "primary";
    const laneCrop = activeLayout === "background" ? controlledCrop : cropForLane(lane);
    const laneHeight = activeLayout === "split_50_50" ? bounds.height / 2 : activeLayout === "three" ? bounds.height / 3 : activeLayout === "four" ? bounds.height / 2 : bounds.height;
    const laneWidth = activeLayout === "four" ? bounds.width / 2 : bounds.width;
    const canvasBounds = target.closest(".portrait-preview")?.getBoundingClientRect();
    const fitFrame = activeLayout === "background" ? fittedFrameGeometry(sourceRatio, outputRatio, laneCrop) : null;
    setActiveLane(lane);
    try { target.setPointerCapture(event.pointerId); } catch { /* synthetic or detached pointer */ }
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      initialX: laneCrop.x,
      initialY: laneCrop.y,
      laneWidth,
      laneHeight,
      base: timeline,
      latest: timeline,
      lane,
      fitCanvasWidth: fitFrame ? Math.max(1, canvasBounds?.width ?? bounds.width) : undefined,
      fitCanvasHeight: fitFrame ? Math.max(1, canvasBounds?.height ?? bounds.height) : undefined,
      fitTravelX: fitFrame ? 1 - fitFrame.width : undefined,
      fitTravelY: fitFrame ? 1 - fitFrame.height : undefined,
    };
  };

  const updateCameraDrag = (pointerId: number, clientX: number, clientY: number) => {
    const drag = dragRef.current;
    // Pointer capture is an optimisation, not a prerequisite. Embedded browser
    // shells and pen/touch drivers can report capture late even while they are
    // still delivering the active pointer. Ownership by pointer id keeps the
    // drag responsive without allowing a second pointer to move the camera.
    if (!drag || drag.pointerId !== pointerId) return;
    const fitDrag = drag.fitCanvasWidth !== undefined && drag.fitCanvasHeight !== undefined;
    const x = fitDrag
      ? Math.abs(drag.fitTravelX ?? 0) < .001
        ? drag.initialX
        : clamp(drag.initialX + ((clientX - drag.startX) / drag.fitCanvasWidth!) / drag.fitTravelX!, 0, 1)
      : clamp(drag.initialX - (clientX - drag.startX) / Math.max(1, drag.laneWidth), 0, 1);
    const y = fitDrag
      ? Math.abs(drag.fitTravelY ?? 0) < .001
        ? drag.initialY
        : clamp(drag.initialY + ((clientY - drag.startY) / drag.fitCanvasHeight!) / drag.fitTravelY!, 0, 1)
      : clamp(drag.initialY - (clientY - drag.startY) / Math.max(1, drag.laneHeight), 0, 1);
    const next = applyCropToSelection(drag.base, { x, y }, drag.lane);
    drag.latest = next;
    scheduleTimelinePreview(next);
  };

  const dragCrop = (event: ReactPointerEvent<HTMLDivElement>) => {
    updateCameraDrag(event.pointerId, event.clientX, event.clientY);
  };

  const finishCameraDrag = (pointerId: number, cancelled = false) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== pointerId) return;
    dragRef.current = null;
    cancelTimelinePreview();
    if (!cancelled) onCommitTimeline(drag.latest, drag.base);
  };

  const endDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    finishCameraDrag(event.pointerId, event.type === "pointercancel");
  };

  const handleCameraKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const nudge = event.shiftKey ? .05 : .01;
    let next: Partial<EditTimeline["crop"]> | null = null;
    if (event.key === "ArrowLeft") next = { x: clamp(controlledCrop.x - nudge, 0, 1) };
    else if (event.key === "ArrowRight") next = { x: clamp(controlledCrop.x + nudge, 0, 1) };
    else if (event.key === "ArrowUp") next = { y: clamp(controlledCrop.y - nudge, 0, 1) };
    else if (event.key === "ArrowDown") next = { y: clamp(controlledCrop.y + nudge, 0, 1) };
    else if (["+", "="].includes(event.key)) next = { zoom: Math.round(clamp(controlledCrop.zoom + (event.shiftKey ? .1 : .05), 1, 3) * 100) / 100 };
    else if (["-", "_"].includes(event.key)) next = { zoom: Math.round(clamp(controlledCrop.zoom - (event.shiftKey ? .1 : .05), 1, 3) * 100) / 100 };
    if (!next) return;
    event.preventDefault();
    event.stopPropagation();
    onSelectCamera?.();
    onCommitTimeline(applyCropToSelection(timeline, next, editableLane), timeline);
  };

  const beginResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.stopPropagation();
    const frame = event.currentTarget.closest(".crop-frame");
    if (!frame) return;
    const bounds = frame.getBoundingClientRect();
    const centerX = bounds.left + bounds.width / 2;
    const centerY = bounds.top + bounds.height / 2;
    const lane = editableLane;
    const crop = activeLayout === "background" ? visibleFitCrop : cropForLane(lane);
    try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch { /* synthetic or detached pointer */ }
    resizeRef.current = {
      pointerId: event.pointerId,
      centerX,
      centerY,
      initialRadius: Math.max(20, Math.hypot(event.clientX - centerX, event.clientY - centerY)),
      initialZoom: crop.zoom,
      base: timeline,
      latest: timeline,
      lane,
      fit: activeLayout === "background",
    };
  };

  const updateCropResize = (pointerId: number, clientX: number, clientY: number) => {
    const resize = resizeRef.current;
    if (!resize || resize.pointerId !== pointerId) return;
    const radius = Math.max(20, Math.hypot(clientX - resize.centerX, clientY - resize.centerY));
    const zoom = Math.round(clamp(
      resize.fit
        ? resize.initialZoom * (radius / resize.initialRadius)
        : resize.initialZoom * (resize.initialRadius / radius),
      1,
      3,
    ) * 100) / 100;
    const next = applyCropToSelection(resize.base, { zoom }, resize.lane);
    resize.latest = next;
    scheduleTimelinePreview(next);
  };

  const resizeCrop = (event: ReactPointerEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    updateCropResize(event.pointerId, event.clientX, event.clientY);
  };

  const finishCropResize = (pointerId: number, cancelled = false) => {
    const resize = resizeRef.current;
    if (!resize || resize.pointerId !== pointerId) return;
    resizeRef.current = null;
    cancelTimelinePreview();
    if (!cancelled) onCommitTimeline(resize.latest, resize.base);
  };

  const endResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const resize = resizeRef.current;
    if (!resize || resize.pointerId !== event.pointerId) return;
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    finishCropResize(event.pointerId, event.type === "pointercancel");
  };

  const cameraDragHandlersRef = useRef({
    updateCameraDrag,
    updateCropResize,
    finishCameraDrag,
    finishCropResize,
  });
  cameraDragHandlersRef.current = {
    updateCameraDrag,
    updateCropResize,
    finishCameraDrag,
    finishCropResize,
  };

  useEffect(() => {
    if (readOnly) return;
    // Keep Opus-style camera drags alive if an embedded Chromium shell, pen or
    // touch driver drops pointer capture while the cursor leaves a resize
    // handle. The refs own the active pointer, so these global fallbacks cannot
    // move a camera that the user did not explicitly grab first.
    const move = (event: PointerEvent) => {
      cameraDragHandlersRef.current.updateCameraDrag(event.pointerId, event.clientX, event.clientY);
      cameraDragHandlersRef.current.updateCropResize(event.pointerId, event.clientX, event.clientY);
    };
    const end = (event: PointerEvent) => {
      const cancelled = event.type === "pointercancel";
      cameraDragHandlersRef.current.finishCameraDrag(event.pointerId, cancelled);
      cameraDragHandlersRef.current.finishCropResize(event.pointerId, cancelled);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
  }, [readOnly]);

  const cropDriven = activeLayout === "center" || activeLayout === "background" || activeLayout === "show_stack" || activeLayout === "split_50_50" || activeLayout === "three" || activeLayout === "four";
  const sourceCropDriven = activeLayout !== "background" && cropDriven;

  // The camera crop has exactly ONE writer at a time. While playing, the
  // requestVideoFrameCallback loop applies it per presented frame; React kept
  // rewriting the style from throttled state on every word/scene re-render,
  // which visibly yanked the camera at cuts and during tracked pans. When not
  // playing (scrubbing, layout changes, crop drags) this effect applies it.
  useLayoutEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const playingLoopOwnsCrop = playing
      && ["center", "background", "show_stack", "split_50_50", "three", "four"].includes(activeLayout);
    if (playingLoopOwnsCrop) return;
    if (sourceCropDriven) {
      const pausedTime = hasPendingVideoSeek(video) || !Number.isFinite(video.currentTime) || video.readyState < 1
        ? previewTime
        : videoSourceTime(video);
      const crop = cropAtTime(renderTimeline, pausedTime);
      video.style.objectPosition = `${crop.x * 100}% ${crop.y * 100}%`;
      video.style.transform = `scale(${crop.zoom})`;
      video.style.transformOrigin = `${crop.x * 100}% ${crop.y * 100}%`;
    } else {
      video.style.objectPosition = "50% 50%";
      video.style.transform = "none";
      video.style.transformOrigin = "50% 50%";
    }
  }, [activeLayout, playing, previewTime, renderTimeline, sourceCropDriven, videoRef, visibleCrop]);
  const fitFrameStyle = activeLayout === "background" ? fittedFrameStyle(sourceRatio, outputRatio, visibleFitCrop) : undefined;
  const fitControlFrameStyle = activeLayout === "background" ? fittedControlBoundsStyle(sourceRatio, outputRatio, visibleFitCrop) : undefined;
  const handlePickFaceOnVideo = async (u: number, v: number) => {
    if (!trackPickState) return;
    const { sceneId, movement } = trackPickState;
    const scene = effectiveCameraScenes(timeline).find((item) => item.id === sceneId);
    setTrackPickState(null);
    if (!scene) return;
    const seedTime = clamp(currentTime, scene.start, Math.max(scene.start, scene.end - 0.001));
    const sceneLayout = scene.layout ?? timeline.layout;
    const scenePanelRatio = sceneLayout === "show_stack"
      ? outputRatio / (1 - stackTop)
      : sceneLayout === "split_50_50"
        ? outputRatio * 2
        : sceneLayout === "three"
          ? outputRatio * 3
          : outputRatio;
    const activeCrop = cropAtTime(timeline, seedTime);
    const sourcePoint = previewPointToSourcePoint(
      u,
      v,
      activeCrop,
      sourceRatio,
      scenePanelRatio,
      sceneLayout === "background",
    );
    const startedCandidateId = candidate.id;
    setTrackPickBusy(true);
    setTrackPickError("");
    try {
      const result = await api.trackCameraSubject(
        startedCandidateId,
        timeline,
        scene.start,
        scene.end,
        { x: sourcePoint.x, y: sourcePoint.y, width: 0.2, height: 0.42 },
        movement,
        seedTime,
      );
      if (candidateIdRef.current !== startedCandidateId) return;
      if (!result.usable || !result.keyframes.length) {
        setTrackPickError(result.message || "Could not lock onto that face. Try Pick in full frame.");
        return;
      }
      latestCommitRef.current.onCommitTimeline(
        applyTrackingToScenes(latestCommitRef.current.timeline, new Set([scene.id]), { [scene.id]: result.keyframes }, {
          anchorTime: seedTime,
          trackingTarget: result.trackingTarget,
        }),
      );
    } catch (reason) {
      if (candidateIdRef.current !== startedCandidateId) return;
      setTrackPickError(reason instanceof Error ? reason.message : "Could not track the selected face.");
    } finally {
      setTrackPickBusy(false);
    }
  };
  const reframeCrop = reframeDraft
    ? (activeLayout === "background" ? fitCropAtTime(reframeDraft, currentTime) : editableLane === "secondary" ? secondaryCropAtTime(reframeDraft, currentTime) : editableLane === "tertiary" ? extraCropAtTime(reframeDraft, currentTime, 0) : editableLane === "quaternary" ? extraCropAtTime(reframeDraft, currentTime, 1) : cropAtTime(reframeDraft, currentTime))
    : controlledCrop;
  const cropTargetRatio = activeLayout === "background"
    ? sourceRatio
    : activeLayout === "split_50_50"
    ? outputRatio * 2
    : activeLayout === "three"
      ? outputRatio * 3
      : activeLayout === "four"
        ? outputRatio
    : activeLayout === "show_stack"
      ? outputRatio / (1 - stackTop)
      : outputRatio;
  const cropWindowWidth = sourceRatio >= cropTargetRatio
    ? Math.min(100, (cropTargetRatio / sourceRatio) * 100 / reframeCrop.zoom)
    : Math.min(100, 100 / reframeCrop.zoom);
  const cropWindowHeight = sourceRatio >= cropTargetRatio
    ? Math.min(100, 100 / reframeCrop.zoom)
    : Math.min(100, (sourceRatio / cropTargetRatio) * 100 / reframeCrop.zoom);
  const reframeFitGeometry = fittedFrameGeometry(sourceRatio, outputRatio, reframeCrop);
  const reframeWindowWidth = activeLayout === "background" ? reframeFitGeometry.width * 100 : cropWindowWidth;
  const reframeWindowHeight = activeLayout === "background" ? reframeFitGeometry.height * 100 : cropWindowHeight;
  const reframeWindowStyle = activeLayout === "background"
    ? fittedFrameStyle(sourceRatio, outputRatio, reframeCrop)
    : {
        left: `${reframeCrop.x * (100 - cropWindowWidth)}%`,
        top: `${reframeCrop.y * (100 - cropWindowHeight)}%`,
        width: `${cropWindowWidth}%`,
        height: `${cropWindowHeight}%`,
      };
  const updateReframeFromPointer = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = reframePointerRef.current;
    if (!reframeDraft || !drag || drag.pointerId !== event.pointerId) return;
    const deltaX = (event.clientX - drag.startX) / Math.max(1, drag.width);
    const deltaY = (event.clientY - drag.startY) / Math.max(1, drag.height);
    const x = Math.abs(drag.travelX) < .001 ? drag.initialX : clamp(drag.initialX + deltaX / drag.travelX, 0, 1);
    const y = Math.abs(drag.travelY) < .001 ? drag.initialY : clamp(drag.initialY + deltaY / drag.travelY, 0, 1);
    setReframeDraft((draft) => draft ? applyCropToSelection(draft, { x, y }, editableLane) : draft);
  };
  const beginReframe = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    reframePointerRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      initialX: reframeCrop.x,
      initialY: reframeCrop.y,
      width: bounds.width,
      height: bounds.height,
      travelX: 1 - reframeWindowWidth / 100,
      travelY: 1 - reframeWindowHeight / 100,
    };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or detached pointer */ }
  };
  const moveReframe = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (reframePointerRef.current?.pointerId !== event.pointerId) return;
    updateReframeFromPointer(event);
  };
  const endReframe = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (reframePointerRef.current?.pointerId !== event.pointerId) return;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    updateReframeFromPointer(event);
    reframePointerRef.current = null;
  };
  const beginReframeResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const frame = event.currentTarget.closest(".scene-reframe-window");
    if (!frame) return;
    const bounds = frame.getBoundingClientRect();
    const centerX = bounds.left + bounds.width / 2;
    const centerY = bounds.top + bounds.height / 2;
    const axis = (event.currentTarget.dataset.axis as ReframeResizeState["axis"] | undefined) ?? "radial";
    const initialDistance = axis === "x"
      ? Math.abs(event.clientX - centerX)
      : axis === "y"
        ? Math.abs(event.clientY - centerY)
        : Math.hypot(event.clientX - centerX, event.clientY - centerY);
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or detached pointer */ }
    reframeResizeRef.current = {
      pointerId: event.pointerId,
      axis,
      centerX,
      centerY,
      initialDistance: Math.max(10, initialDistance),
      initialZoom: reframeCrop.zoom,
      fit: activeLayout === "background",
    };
  };
  const updateReframeResize = (clientX: number, clientY: number) => {
    const resize = reframeResizeRef.current;
    if (!resize) return;
    const distance = resize.axis === "x"
      ? Math.abs(clientX - resize.centerX)
      : resize.axis === "y"
        ? Math.abs(clientY - resize.centerY)
        : Math.hypot(clientX - resize.centerX, clientY - resize.centerY);
    const zoom = Math.round(clamp(
      resize.fit
        ? resize.initialZoom * Math.max(10, distance) / resize.initialDistance
        : resize.initialZoom * resize.initialDistance / Math.max(10, distance),
      1,
      3,
    ) * 100) / 100;
    setReframeDraft((draft) => draft ? applyCropToSelection(draft, { zoom }, editableLane) : draft);
  };
  const resizeReframe = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const resize = reframeResizeRef.current;
    if (!resize || resize.pointerId !== event.pointerId) return;
    event.preventDefault();
    event.stopPropagation();
    updateReframeResize(event.clientX, event.clientY);
  };
  const endReframeResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const resize = reframeResizeRef.current;
    if (!resize || resize.pointerId !== event.pointerId) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture?.(event.pointerId);
    reframeResizeRef.current = null;
  };
  const reframeResizeHandlerRef = useRef(updateReframeResize);
  reframeResizeHandlerRef.current = updateReframeResize;
  const hasReframeDraft = Boolean(reframeDraft);
  useEffect(() => {
    if (readOnly || !hasReframeDraft) return;
    const move = (event: PointerEvent) => {
      const resize = reframeResizeRef.current;
      if (!resize || resize.pointerId !== event.pointerId) return;
      reframeResizeHandlerRef.current(event.clientX, event.clientY);
    };
    const end = (event: PointerEvent) => {
      const resize = reframeResizeRef.current;
      if (!resize || resize.pointerId !== event.pointerId) return;
      reframeResizeRef.current = null;
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
  }, [readOnly, hasReframeDraft]);
  const assetDragRef = useRef<{ kind: "tag" | "captions" | "text" | "overlay"; id?: string; pointerId: number; moved: boolean;
    startX: number; startY: number; width: number; height: number; mediaHeight: number; x: number; y: number; base: EditTimeline; latest: EditTimeline; sceneIds: string[]; time: number } | null>(null);
  const overlayResizeRef = useRef<{ id: string; handle: ResizeHandle; pointerId: number; startX: number; startY: number;
    canvas: DOMRect; initial: MediaRect; base: EditTimeline; moved: boolean } | null>(null);

  const beginAssetDrag = (kind: "tag" | "captions" | "text" | "overlay", id?: string) => (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.stopPropagation();
    event.preventDefault();
    const bounds = event.currentTarget.closest(".portrait-preview")?.getBoundingClientRect();
    if (!bounds) return;
    videoRef.current?.pause();
    const item = kind === "text" ? timeline.text_overlays?.find(item => item.id === id) : timeline.overlays?.find(item => item.id === id);
    const position = kind === "captions" ? { x: 0, y: captionPositionAtTime(timeline, currentTime) }
      : kind === "tag" ? timeline.tag_position ?? {x:3.3,y:13.5} : {x:item?.x ?? 12.5,y:item?.y ?? 15};
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or detached pointer */ }
    assetDragRef.current = {kind,id,pointerId:event.pointerId,moved:false,startX:event.clientX,startY:event.clientY,
      width:bounds.width,height:bounds.height,mediaHeight:kind === "overlay" ? event.currentTarget.getBoundingClientRect().height / Math.max(1, bounds.height) * 100 : 0,
      ...position,base:timeline,latest:timeline,sceneIds:[...selectedSceneIds],time:currentTime};
  };

  const updateAssetDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = assetDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const dx = event.clientX - drag.startX, dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    if (!drag.moved) { drag.moved = true; onCanvasDrag?.(true); }
    const base = drag.base;
    const overlay = drag.kind === "overlay" ? base.overlays?.find(item => item.id === drag.id) : undefined;
    const targetX = drag.x + dx / Math.max(1, drag.width) * 100;
    const targetY = drag.y + dy / Math.max(1, drag.height) * 100;
    const x = overlay ? mediaPosition(targetX, overlay.width ?? 75) : clamp(targetX, 0, 95);
    const y = overlay ? mediaPosition(targetY, overlay.height ?? drag.mediaHeight) : clamp(targetY, 0, 95);
    drag.latest = drag.kind === "captions" ? setCaptionPositionForScenes(base, drag.sceneIds, drag.time, y)
      : drag.kind === "tag" ? {...base,tag_position:{x,y}}
      : drag.kind === "text" ? {...base,text_overlays:base.text_overlays?.map(item => item.id === drag.id ? {...item,x,y} : item)}
      : {...base,overlays:base.overlays?.map(item => item.id === drag.id ? {...item,x,y} : item)};
  };
  const moveAssetDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!assetDragRef.current || assetDragRef.current.pointerId !== event.pointerId) return;
    event.stopPropagation();
    updateAssetDrag(event);
    if (assetDragRef.current.moved) scheduleTimelinePreview(assetDragRef.current.latest);
  };
  const endAssetDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = assetDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    event.stopPropagation();
    if (event.type !== "pointercancel") updateAssetDrag(event);
    assetDragRef.current = null;
    if (event.currentTarget.hasPointerCapture(drag.pointerId)) event.currentTarget.releasePointerCapture(drag.pointerId);
    cancelTimelinePreview();
    onCanvasDrag?.(false);
    if (event.type === "pointercancel") return;
    if (drag.moved) onCommitTimeline(drag.latest, drag.base);
    if (!drag.moved || drag.kind === "overlay") onSelectCanvasAsset?.(drag.kind, drag.id);
  };

  const cancelAssetDrag = () => {
    if (!assetDragRef.current) return;
    assetDragRef.current = null;
    cancelTimelinePreview();
    onCanvasDrag?.(false);
  };

  const resizeOverlayTimeline = (state: NonNullable<typeof overlayResizeRef.current>, event: ReactPointerEvent<HTMLButtonElement>) => {
    const rect = resizeMedia(state.initial, state.handle, (event.clientX - state.startX) * 100 / state.canvas.width,
      (event.clientY - state.startY) * 100 / state.canvas.height);
    return { ...state.base, overlays: state.base.overlays?.map(item => item.id === state.id ? { ...item, ...rect } : item) };
  };
  const beginOverlayResize = (id: string, handle: ResizeHandle) => (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.preventDefault(); event.stopPropagation();
    const item = timeline.overlays?.find(overlay => overlay.id === id);
    const canvas = event.currentTarget.closest(".portrait-preview")?.getBoundingClientRect();
    const layer = event.currentTarget.parentElement?.getBoundingClientRect();
    if (!item || !canvas?.width || !canvas.height || !layer?.height) return;
    videoRef.current?.pause();
    const initial = { x: item.x ?? 12.5, y: item.y ?? 15, width: item.width ?? 75,
      height: item.height ?? clamp(layer.height * 100 / canvas.height, 1, MAX_MEDIA_SIZE) };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* synthetic or detached pointer */ }
    overlayResizeRef.current = { id, handle, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
      canvas, initial, base: timeline, moved: false };
  };
  const moveOverlayResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const state = overlayResizeRef.current;
    if (!state || state.pointerId !== event.pointerId) return;
    event.preventDefault(); event.stopPropagation();
    if (!state.moved && Math.hypot(event.clientX - state.startX, event.clientY - state.startY) < 2) return;
    if (!state.moved) onCanvasDrag?.(true);
    state.moved = true;
    scheduleTimelinePreview(resizeOverlayTimeline(state, event));
  };
  const endOverlayResize = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const state = overlayResizeRef.current;
    if (!state || state.pointerId !== event.pointerId) return;
    event.preventDefault(); event.stopPropagation();
    overlayResizeRef.current = null;
    if (event.currentTarget.hasPointerCapture(state.pointerId)) event.currentTarget.releasePointerCapture(state.pointerId);
    cancelTimelinePreview();
    onCanvasDrag?.(false);
    if (event.type !== "pointerup") return;
    if (state.moved || Math.hypot(event.clientX - state.startX, event.clientY - state.startY) >= 2)
      onCommitTimeline(resizeOverlayTimeline(state, event), state.base);
    onSelectCanvasAsset?.("overlay", state.id);
  };

  const activeOverlays = (renderTimeline.overlays ?? []).filter((overlay) => previewTime >= overlay.start && previewTime < overlay.end);
  const canvasAssetSelected = (kind: "captions" | "text" | "overlay" | "tag", id?: string) => selectedCanvasAssetKind === kind && (!id || selectedCanvasAssetId === id);

  const openSceneReframe = useCallback(() => {
    videoRef.current?.pause();
    setReframeDraft(timeline);
  }, [timeline, videoRef]);
  const previousReframeRequestRef = useRef(reframeRequest);
  useEffect(() => {
    if (reframeRequest === undefined || previousReframeRequestRef.current === reframeRequest) return;
    previousReframeRequestRef.current = reframeRequest;
    openSceneReframe();
  }, [openSceneReframe, reframeRequest]);
  useEffect(() => {
    if (readOnly) return;
    const openWithShortcut = (event: KeyboardEvent) => {
      const target = event.target;
      const isTyping = target instanceof Element && Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
      if (isTyping || event.repeat || event.ctrlKey || event.metaKey || event.altKey || event.key.toLowerCase() !== "x" || reframeDraft || document.querySelector("[aria-modal='true']")) return;
      event.preventDefault();
      openSceneReframe();
    };
    window.addEventListener("keydown", openWithShortcut);
    return () => window.removeEventListener("keydown", openWithShortcut);
  }, [openSceneReframe, reframeDraft, readOnly]);
  const resetSceneView = () => {
    onCommitTimeline(applyCropToSelection(timeline, { x: .5, y: .5, zoom: 1 }, editableLane));
  };

  return (
    <section className="preview-workspace" aria-label="Vertical clip preview">
      {!readOnly && <>
      {(preparing || updating || prepareError || playback) && <div className="smooth-preview-status" role="status">{preparing ? `Source preview available · smoothing in background ${Math.round((prepareProgress ?? 0)*100)}%` : updating ? "Ready to play · smoothing cuts in background" : prepareError ? <>Using source/working preview · {prepareError} <button onClick={onRetryPreview}>Retry</button></> : "Smooth playback ready"}</div>}
      {onMediaReady && <PlaybackHealth key={candidate.sourceId + mediaUrl} sourceId={candidate.sourceId} mediaUrl={mediaUrl} videoRef={videoRef} onMediaReady={onMediaReady} preparedActive={Boolean(playback)} />}
      <div className="preview-quickbar">
        <div className="canvas-command-group">
          <label className="canvas-ratio"><Ratio size={13} /><select aria-label="Video size" onChange={(event) => changeOutputFormat(event.target.value as EditTimeline["output"]["format"])} value={timeline.output.format}>
            <option value="source">Original ({candidate.sourceWidth ?? timeline.output.width}×{candidate.sourceHeight ?? timeline.output.height})</option>
            {Object.entries(OUTPUT_FORMATS).map(([format, output]) => <option key={format} value={format}>{output.label}</option>)}
          </select></label>
          {timeline.output.format !== "source" && (
            <label className="canvas-ratio" title="Export resolution (standard scaling, not AI upscaling)">
              <select aria-label="Export resolution" onChange={(event) => changeOutputResolution(event.target.value as ResolutionTier)} value={resolutionTierOf(timeline.output)}>
                <option value="720p">720p</option>
                <option value="1080p">1080p</option>
                <option value="4k">4K</option>
              </select>
            </label>
          )}
          <label className="canvas-layout-picker"><select aria-label="Scene layout" onChange={(event) => { if (!event.target.value) return; setActiveLane("primary"); onCommitTimeline(setLayoutForScenes(timeline, selectedSceneIds, currentTime, event.target.value as EditTimeline["layout"])); }} title={pickerLayout ? undefined : `The ${highlightedLayouts?.count} highlighted chunks use different layouts - choose one to give it to all of them`} value={pickerLayout}>{!pickerLayout && <option disabled hidden value="">Layout: Mixed</option>}<option value="center">Layout: Fill</option><option value="background">Layout: Fit</option><option value="split_50_50">Layout: Split</option><option value="three">Layout: Three</option><option value="four">Layout: Four</option><option value="top_bottom">Layout: Screenshare</option><option value="lotr_story">Layout: Story split</option><option value="show_stack">Layout: Stacked</option></select></label>
          {activeLayout === "show_stack" && <div className="canvas-stack-size" title="How much of the picture's height the top frame (the full picture) takes. Applies to the whole clip.">
            <label><span>Top frame <strong>{Math.round(stackTop * 100)}%</strong></span><input aria-label="Stacked top frame size" max={STACK_TOP_MAX * 100} min={STACK_TOP_MIN * 100} onChange={(event) => onCommitTimeline(setStackTop(timeline, Number(event.target.value) / 100))} step={1} type="range" value={Math.round(stackTop * 100)} /></label>
            <button onClick={() => onCommitTimeline(setStackTop(timeline, fullPictureStackTop(sourceRatio, outputRatio)))} title="Size the top frame so the whole picture shows with nothing cropped" type="button">Whole picture</button>
            <button disabled={timeline.stack_top === undefined} onClick={() => onCommitTimeline(setStackTop(timeline, .24))} title="Back to the standard stacked size (24%)" type="button">Reset</button>
          </div>}
          <div aria-label="Auto-select chunks by view" className="preview-matching-selector">
            <span>Auto-select chunks</span>
            {matchingSceneOptions.map((option) => {
              const allSelected = option.sceneIds.length > 0 && option.sceneIds.every((id) => selectedSceneIds.includes(id));
              return <button
                aria-label={`Auto-select all ${option.label} chunks (${option.sceneIds.length})`}
                aria-pressed={allSelected}
                className={allSelected ? "active" : ""}
                disabled={!option.sceneIds.length}
                key={option.layout}
                onClick={() => selectMatchingScenes(option.sceneIds)}
                title={`Select every ${option.label} chunk`}
                type="button"
              >{option.label}</button>;
            })}
          </div>
          <FaceTrackerControls
            busyExternal={trackPickBusy}
            candidate={candidate}
            externalError={trackPickError}
            onCancelPick={() => setTrackPickState(null)}
            onCommit={onCommitTimeline}
            onOpenFullFrame={onOpenCamera}
            onPickOnVideo={(sceneId, movement) => {
              setZoomPickSceneId(null);
              videoRef.current?.pause();
              setTrackPickState((current) => current?.sceneId === sceneId ? null : { sceneId, movement });
            }}
            picking={Boolean(trackPickState)}
            selectedIds={selectedSceneIds}
            time={currentTime}
            timeline={timeline}
          />
          <SlowZoomControls timeline={timeline} time={currentTime} selectedIds={selectedSceneIds} onCommit={onCommitTimeline}
            picking={!!zoomPickSceneId} onCancel={() => setZoomPickSceneId(null)}
            onPick={(id, start) => { setTrackPickState(null); videoRef.current?.pause(); if (videoRef.current) seekVideo(videoRef.current, start); onTimeChange(start); setZoomPickSceneId(id); }} />
        </div>
      </div>
      </>}
      <div className="preview-canvas-wrap" inert={readOnly}>
        <div className={`preview-selection-stage${transitionWindow ? ` scene-transition ${transition?.style}` : ""}`} style={{ aspectRatio: `${outputFormat.width} / ${outputFormat.height}`, "--output-ratio": outputRatio, "--scene-transition-duration": `${transition?.duration ?? .3}s` } as CSSProperties}>
          {!readOnly && cropDriven && !selectedCanvasAssetKind && !zoomPickSceneId && !trackPickState && <div className="camera-edit-toolbar" aria-label="Selected camera view controls" ref={cameraEditToolbarRef}>
            {selectedSceneIds.length > 1 && <span className="multi-scene-edit-status"><strong>{selectedSceneIds.length} chunks</strong><i>editing together</i></span>}
            <button aria-label="Open scene reframe" onClick={openSceneReframe} title="Crop this scene" type="button"><Crop size={15} /></button>
            <button aria-label="Add media" onClick={() => onOpenMedia?.()} title="Add media" type="button"><ImagePlus size={15} /></button>
            <button aria-expanded={cameraEditMenuOpen} aria-label="More camera options" onClick={() => setCameraEditMenuOpen((open) => !open)} title="More camera options" type="button"><ChevronDown size={15} /></button>
            {cameraEditMenuOpen && <div aria-label="More camera options" className="camera-edit-menu" role="menu">
              <button onClick={() => { setCameraEditMenuOpen(false); onOpenCamera?.(); }} role="menuitem" type="button"><ScanFace size={14} /><span><strong>Track this scene</strong><small>Follow a chosen subject</small></span></button>
              <button onClick={() => { setCameraEditMenuOpen(false); resetSceneView(); }} role="menuitem" type="button"><RotateCcw size={14} /><span><strong>Reset camera</strong><small>Restore this scene's frame</small></span></button>
            </div>}
          </div>}
          <div
            className={`portrait-preview canvas-${renderTimeline.output.format} layout-${activeLayout}`}
            onDoubleClick={(event) => { event.preventDefault(); openSceneReframe(); }}
            style={{ aspectRatio: `${outputFormat.width} / ${outputFormat.height}`, "--canvas-ratio": outputRatio, "--stack-top": `${stackTop * 100}%` } as CSSProperties}
          >
          {candidate.mediaUrl && !mediaError ? (
            <SlowZoomFootage timeline={timeline} time={previewTime} videoRef={videoRef} playing={playing} picking={!!zoomPickSceneId}>
              {activeLayout === "background" && (
                <SharedVideoLayer className="background-video" videoRef={videoRef} cropAt={backgroundCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} />
              )}
              {activeLayout === "show_stack" && (
                <div className="slow-zoom-strip-frame"><div className="slow-zoom-panel" data-slow-zoom-panel="secondary"><SharedVideoLayer className="strip-video" videoRef={videoRef} cropAt={stripCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
              )}
              {needsSplitPreview && (
                <div className="split-lower-frame"><div className="slow-zoom-panel" data-slow-zoom-panel="secondary">
                  <canvas
                    aria-hidden="true"
                    className="split-lower-video"
                    ref={splitLowerRef}
                  />
                </div></div>
              )}
              {activeLayout === "three" && <>
                <div className="multi-camera-frame camera-frame-secondary"><div className="slow-zoom-panel" data-slow-zoom-panel="secondary"><SharedVideoLayer className="multi-camera-video" videoRef={videoRef} cropAt={secondaryLayerCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
                <div className="multi-camera-frame camera-frame-tertiary"><div className="slow-zoom-panel" data-slow-zoom-panel="tertiary"><SharedVideoLayer className="multi-camera-video" videoRef={videoRef} cropAt={tertiaryLayerCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
              </>}
              {activeLayout === "four" && <>
                <div className="multi-camera-frame camera-frame-secondary"><div className="slow-zoom-panel" data-slow-zoom-panel="secondary"><SharedVideoLayer className="multi-camera-video" videoRef={videoRef} cropAt={secondaryLayerCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
                <div className="multi-camera-frame camera-frame-tertiary"><div className="slow-zoom-panel" data-slow-zoom-panel="tertiary"><SharedVideoLayer className="multi-camera-video" videoRef={videoRef} cropAt={tertiaryLayerCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
                <div className="multi-camera-frame camera-frame-quaternary"><div className="slow-zoom-panel" data-slow-zoom-panel="quaternary"><SharedVideoLayer className="multi-camera-video" videoRef={videoRef} cropAt={quaternaryLayerCropAt} currentTime={previewTime} mediaUrl={mediaUrl} playing={playing} /></div></div>
              </>}
              <div className="main-video-frame" style={fitFrameStyle}><div className={slowZoomPanels(activeLayout, stackTop).length ? "slow-zoom-panel" : "slow-zoom-single"} data-slow-zoom-panel={slowZoomPanels(activeLayout, stackTop).length ? "primary" : undefined}>
                <video
                  aria-label="Clip preview"
                  className="main-preview-video"
                  muted={muted}
                  style={storyVideoStyle}
                  onEnded={(event) => {
                    if (hasContinuousPlayback(event.currentTarget)) { onTimeChange(videoSourceTime(event.currentTarget)); onPlayingChange(false); return; }
                    const next = playbackSegments[playbackSegmentRef.current + 1];
                    if (!next) {
                      onPlayingChange(false);
                      return;
                    }
                    // A source-end chunk may be moved before earlier footage.
                    // Continue at the next finished-video chunk instead of
                    // treating the physical end of the source as the clip end.
                    playbackSegmentRef.current += 1;
                    seekVideo(event.currentTarget, next.sourceStart);
                    onTimeChange(next.sourceStart);
                    void event.currentTarget.play();
                  }}
                  onError={() => { setMediaError(true); onMediaError?.(); }}
                  onLoadedData={() => drawPausedSplitFrame()}
                  onLoadedMetadata={(event) => {
                    const first = playbackSegments[0]?.sourceStart ?? timeline.clip_start;
                    const position = reloadPositionRef.current ?? currentTime;
                    const wanted = playbackSegments.some(segment => position >= segment.sourceStart && position <= segment.sourceEnd) ? position : first;
                    reloadPositionRef.current = null;
                    if (!hasPendingVideoSeek(event.currentTarget) && Math.abs(videoSourceTime(event.currentTarget) - wanted) > .001) seekVideo(event.currentTarget, wanted);
                    applySourceLevel(event.currentTarget, wanted);
                  }}
                  onSeeked={(event) => {
                    alignPlaybackSegment(requestedVideoTime(event.currentTarget));
                    drawPausedSplitFrame(true);
                    if (isFinalVideoSeek(event.currentTarget)) onTimeChange(videoSourceTime(event.currentTarget));
                  }}
                  onPause={() => onPlayingChange(false)}
                  onPlay={(event) => {
                    const time = requestedVideoTime(event.currentTarget);
                    const exact = playbackSegments.findIndex((segment) => time >= segment.sourceStart && time < segment.sourceEnd - .01);
                    const near = exact >= 0 ? exact : playbackSegments.findIndex((segment) => Math.abs(segment.sourceStart - time) < .04);
                    playbackSegmentRef.current = Math.max(0, near);
                    onPlayingChange(true);
                  }}
                  onTimeUpdate={(event) => {
                    if (reloadPositionRef.current !== null) return;
                    const time = videoSourceTime(event.currentTarget);
                    applySourceLevel(event.currentTarget, time);
                    if (!event.currentTarget.paused && advancePlaybackBoundary(event.currentTarget, time)) return;
                    if (!hasPendingVideoSeek(event.currentTarget)) onTimeChange(time);
                  }}
                  playsInline
                  preload="auto"
                  ref={videoRef}
                  src={mediaUrl}
                />
                {playing && (activeLayout === "center" || activeLayout === "show_stack" || activeLayout === "split_50_50") && (
                  <canvas aria-hidden="true" className="main-playback-canvas" ref={playbackCanvasRef} />
                )}
              </div></div>
            </SlowZoomFootage>
          ) : (
            <div className="media-unavailable">
              <ScanFace size={28} />
              <strong>Preview unavailable</strong>
              <span>{mediaError ? "The proxy could not be loaded." : "A proxy has not been generated yet."}</span>
            </div>
          )}

          {trackPickState && <FaceTrackPicker
            onCancel={() => setTrackPickState(null)}
            onPick={(u, v) => void handlePickFaceOnVideo(u, v)}
            style={(() => {
              const scene = cameraScenes.find((item) => item.id === trackPickState.sceneId);
              const primaryPanel = scene && slowZoomPanels(scene.layout ?? timeline.layout, stackTop).find((panel) => panel.target === "primary");
              return primaryPanel
                ? { inset: "auto", left: `${primaryPanel.left}%`, top: `${primaryPanel.top}%`, width: `${primaryPanel.width}%`, height: `${primaryPanel.height}%` }
                : undefined;
            })()}
          />}
          {zoomPickSceneId && <SlowZoomPicker style={(() => {
            const scene = cameraScenes.find(s => s.id === zoomPickSceneId);
            const panel = scene && slowZoomPanels(scene.layout ?? timeline.layout, stackTop).find(p => p.target === slowZoomTarget(scene, scene.layout ?? timeline.layout));
            return panel ? { inset: "auto", left: `${panel.left}%`, top: `${panel.top}%`, width: `${panel.width}%`, height: `${panel.height}%` } : undefined;
          })()} onCancel={() => setZoomPickSceneId(null)} onPick={(x, y) => {
            onCommitTimeline(setSceneSlowZoom(timeline, zoomPickSceneId, { x, y, enabled: true })); setZoomPickSceneId(null);
          }} />}
          {!readOnly && cropDriven && !activeOverlays.some((overlay) => overlay.placement !== "free") && <div
            aria-label={`Drag camera position for scene ${activeSceneIndex + 1}`}
            aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown + -"
            className={`camera-drag-surface camera-drag-${activeLane}`}
            onKeyDown={handleCameraKeyDown}
            onPointerDown={beginDrag}
            onPointerMove={dragCrop}
            onPointerCancel={endDrag}
            onPointerUp={endDrag}
            role="application"
            tabIndex={0}
            title={multiLaneLayout ? "Drag any view to position that camera · arrow keys nudge" : "Drag to position this scene's camera · arrow keys nudge"}
          ><span className="camera-drag-hint"><Move size={12} /> {multiLaneLayout ? "Drag any view to position" : "Drag to position"}</span></div>}

          {activeOverlays.map((overlay) => {
            const filename = overlay.asset.split(/[\\/]/).pop() ?? "media";
            const overlayIsImage = /\.(png|jpe?g|webp)$/i.test(overlay.asset);
            const overlayUrl = `/api/broll/${encodeURIComponent(filename)}`;
            if (overlay.placement !== "free") {
              return overlayIsImage
                ? <img alt="B-roll" aria-label={`Select B-roll ${filename}`} className={`preview-broll${overlay.placement === "story_bottom" ? " story-bottom" : ""}${canvasAssetSelected("overlay", overlay.id) ? " is-selected" : ""}`} key={overlay.id} onPointerDown={(event) => { event.stopPropagation(); onSelectCanvasAsset?.("overlay", overlay.id); }} src={overlayUrl} />
                : <SyncedOverlayVideo masterRef={videoRef} currentTime={currentTime} playing={playing} start={overlay.start} assetStart={overlay.asset_start} aria-label={`Select B-roll ${filename}`} className={`preview-broll${overlay.placement === "story_bottom" ? " story-bottom" : ""}${canvasAssetSelected("overlay", overlay.id) ? " is-selected" : ""}`} key={overlay.id} muted onPointerDown={(event) => { event.stopPropagation(); onSelectCanvasAsset?.("overlay", overlay.id); }} playsInline src={overlayUrl} />;
            }
            return <div
              aria-label={`Reposition B-roll ${filename}`}
              className={`preview-broll-free draggable-asset${overlay.height !== undefined ? " has-height" : ""}${canvasAssetSelected("overlay", overlay.id) ? " is-selected" : ""}`}
              key={overlay.id}
              onPointerDown={beginAssetDrag("overlay", overlay.id)}
              onPointerMove={moveAssetDrag}
              onLostPointerCapture={cancelAssetDrag}
              onPointerCancel={endAssetDrag}
              onPointerUp={endAssetDrag}
              style={{ left: `${overlay.x ?? 12.5}%`, top: `${overlay.y ?? 15}%`, width: `${overlay.width ?? 75}%`, height: overlay.height === undefined ? undefined : `${overlay.height}%` }}
            >
              {overlayIsImage ? <img alt="B-roll" src={overlayUrl} /> : <SyncedOverlayVideo masterRef={videoRef} currentTime={currentTime} playing={playing} start={overlay.start} assetStart={overlay.asset_start} src={overlayUrl} />}
              {RESIZE_HANDLES.map(handle => <button key={handle} aria-label={`Resize B-roll ${handle}`} className="preview-broll-resize" data-handle={handle}
                onPointerDown={beginOverlayResize(overlay.id, handle)} onPointerMove={moveOverlayResize} onPointerCancel={endOverlayResize}
                onLostPointerCapture={endOverlayResize} onPointerUp={endOverlayResize} type="button" />)}
            </div>;
          })}
          {renderTimeline.brand_logo?.enabled && renderTimeline.brand_logo.url && (
            <img
              alt="Brand logo"
              className="preview-brand-logo"
              draggable={false}
              src={renderTimeline.brand_logo.url}
              style={{
                left: `${renderTimeline.brand_logo.x}%`,
                top: `${renderTimeline.brand_logo.y}%`,
                width: `${renderTimeline.brand_logo.width}%`,
                opacity: renderTimeline.brand_logo.opacity,
              }}
            />
          )}
          {[...(timeline.music ? [timeline.music] : []), ...(timeline.music_tracks ?? [])].map((track, index) => <SyncedMusicTrack currentTime={currentTime} index={index} key={("id" in track && typeof track.id === "string" && track.id) || (index === 0 && timeline.music === track ? "music-primary" : `music-${index}-${track.asset}`)} masterRef={videoRef} mixScale={mixScale} playing={playing && !muted} timeline={timeline} track={track} />)}
          {timeline.voiceover && <SyncedAudioTrack currentTime={currentTime} label="Voiceover preview" masterRef={videoRef} mixScale={mixScale} playing={playing && !muted} track={timeline.voiceover} />}
          {(timeline.sound_effects ?? []).map((track) => <SyncedAudioTrack currentTime={currentTime} key={track.id} label={`Sound effect preview ${track.id}`} masterRef={videoRef} mixScale={mixScale} playing={playing && !muted} track={track} />)}
              {renderTimeline.tag
                && previewTime >= (renderTimeline.tag_start ?? renderTimeline.clip_start)
                && previewTime <= (renderTimeline.tag_end ?? renderTimeline.clip_end)
                && (
            <div
              className={`preview-tag draggable-asset${canvasAssetSelected("tag") ? " is-selected" : ""}`}
              onPointerDown={beginAssetDrag("tag")}
              onPointerMove={moveAssetDrag}
              onLostPointerCapture={cancelAssetDrag}
              onPointerCancel={endAssetDrag}
              onPointerUp={endAssetDrag}
              style={{
                left: `${renderTimeline.tag_position?.x ?? 3.3}%`,
                top: `${renderTimeline.tag_position?.y ?? 13.5}%`,
                width: `${renderTimeline.text_style?.width ?? 75}%`,
                color: renderTimeline.text_style?.color ?? "#ffffff",
                WebkitTextStroke: `${2 * (renderTimeline.text_style?.outlineWidth ?? 0) / 10.8}cqw black`,
                paintOrder: "stroke fill",
                background: renderTimeline.text_style?.backgroundEnabled ? `${renderTimeline.text_style.backgroundColor}cc` : "transparent",
                // FFmpeg's drawtext filter exports square text backgrounds.
                // Keep the preview honest instead of showing unsupported rounded corners.
                borderRadius: "0",
                fontFamily: canvasFontFamily(renderTimeline.text_style?.fontFamily ?? "Montserrat"),
                fontSize: `${((renderTimeline.text_style?.fontSize ?? 64) / 10.8).toFixed(3)}cqw`,
                fontWeight: renderTimeline.text_style?.fontWeight ?? 900,
                fontStyle: renderTimeline.text_style?.italic ? "italic" : "normal",
                textDecoration: renderTimeline.text_style?.underline ? "underline" : "none",
                textAlign: renderTimeline.text_style?.align ?? "center",
              }}
              title="Drag to move the episode tag"
            >
              {renderTimeline.tag}
            </div>
          )}

          {(renderTimeline.text_overlays ?? []).filter((item) => previewTime >= item.start && previewTime <= item.end).map((item) => (
            <div
              aria-label={`Text layer ${item.text}`}
              className={`preview-text-layer draggable-asset${canvasAssetSelected("text", item.id) ? " is-selected" : ""}`}
              key={item.id}
              onPointerDown={beginAssetDrag("text", item.id)}
              onPointerMove={moveAssetDrag}
              onLostPointerCapture={cancelAssetDrag}
              onPointerCancel={endAssetDrag}
              onPointerUp={endAssetDrag}
              style={{
                left: `${item.x}%`,
                top: `${item.y}%`,
                width: `${item.style.width}%`,
                color: item.style.color,
                WebkitTextStroke: `${2 * (item.style.outlineWidth ?? 0) / 10.8}cqw black`,
                paintOrder: "stroke fill",
                background: item.style.backgroundEnabled ? `${item.style.backgroundColor}cc` : "transparent",
                borderRadius: "0",
                fontFamily: canvasFontFamily(item.style.fontFamily),
                fontSize: `${(item.style.fontSize / 10.8).toFixed(3)}cqw`,
                fontWeight: item.style.fontWeight,
                fontStyle: item.style.italic ? "italic" : "normal",
                textDecoration: item.style.underline ? "underline" : "none",
                textAlign: item.style.align,
              }}
              title="Drag to position this text layer"
            >{item.text}</div>
          ))}

          {!readOnly && <div className="preview-safe-zone" aria-hidden="true" />}
          {captionStyle.enabled && <div
            ref={captionMotionRef}
            className={`caption-overlay draggable-asset${canvasAssetSelected("captions") ? " is-selected" : ""}`}
            onPointerDown={beginAssetDrag("captions")}
            onPointerMove={moveAssetDrag}
            onLostPointerCapture={cancelAssetDrag}
              onPointerCancel={endAssetDrag}
            onPointerUp={endAssetDrag}
            title="Drag up or down to move the captions"
            style={{
              color: captionStyle.color,
              fontFamily: canvasFontFamily(captionStyle.fontFamily),
              fontWeight: captionStyle.fontWeight,
              fontStyle: captionStyle.italic ? "italic" : "normal",
              textDecoration: captionStyle.underline ? "underline" : "none",
              // Mirror the export math: ASS renders at 1080x1920, so size and
              // outline scale with the preview container, not fixed pixels.
              fontSize: `${(captionStyle.fontSize / 19.2).toFixed(3)}cqh`,
              top: `${captionPosition}%`,
              WebkitTextStroke: `${((captionStyle.outlineWidth ?? 6) / 10.8).toFixed(3)}cqw ${captionStyle.outlineColor}`,
              textShadow: captionStyle.shadowEnabled
                ? `${(captionStyle.shadowX / 10.8).toFixed(3)}cqw ${(captionStyle.shadowY / 19.2).toFixed(3)}cqh ${(captionStyle.shadowBlur / 10.8).toFixed(3)}cqw ${captionStyle.shadowColor}`
                : "none",
              textTransform: captionStyle.uppercase ? "uppercase" : "none",
              "--caption-animation-duration": `${captionStyle.animationDurationMs}ms`,
              "--caption-animation-intensity": captionStyle.animationIntensity,
            } as CSSProperties}
          >
            {captionLayoutWords.map((word) => (
              <span key={word.id} aria-hidden={previewTime < word.start ? true : undefined} style={{ visibility: previewTime < word.start ? "hidden" : undefined }}>
                <span
                  className={`caption-preview-word animation-${captionStyle.animation}${word.id === activeCaptionId ? " is-active" : ""}`}
                  data-caption-start={word.start}
                  data-caption-end={captionMotionEnds.get(word.id)}
                  style={{ color: word.id === activeCaptionId && captionStyle.animation !== "none" ? captionStyle.highlightColor : captionStyle.speakerColors ? speakerCaptionColor(word.speaker) : captionStyle.color }}
                >
                  {(renderTimeline.censor_ranges ?? []).some((range) => (word.start + word.end) / 2 >= range.start && (word.start + word.end) / 2 <= range.end) ? word.text.replace(/[A-Za-z0-9]/g, "*") : word.text}
                </span>{word.lineBreakAfter ? <br /> : " "}
              </span>
            ))}
          </div>}

          {!readOnly && cropDriven && !selectedCanvasAssetKind && !zoomPickSceneId && !trackPickState && (
            <div className={`crop-frame crop-frame-${activeLane}`} style={fitControlFrameStyle}>
              <button aria-label="Resize camera from top left" className="corner tl" onPointerDown={beginResize} onPointerMove={resizeCrop} onPointerCancel={endResize} onPointerUp={endResize} type="button" />
              <button aria-label="Resize camera from top right" className="corner tr" onPointerDown={beginResize} onPointerMove={resizeCrop} onPointerCancel={endResize} onPointerUp={endResize} type="button" />
              <button aria-label="Resize camera from bottom left" className="corner bl" onPointerDown={beginResize} onPointerMove={resizeCrop} onPointerCancel={endResize} onPointerUp={endResize} type="button" />
              <button aria-label="Resize camera from bottom right" className="corner br" onPointerDown={beginResize} onPointerMove={resizeCrop} onPointerCancel={endResize} onPointerUp={endResize} type="button" />
            </div>
          )}
            {!readOnly && <div aria-label={`Scene ${activeSceneIndex + 1}, ${layoutDisplay}`} className="preview-layout-label" title={`Scene ${activeSceneIndex + 1}`}>
              <span>{layoutDisplay}</span>
            </div>}
          </div>
        </div>
      </div>
      {reframeDraft && createPortal(<div className="modal-backdrop scene-reframe-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setReframeDraft(null); }}>
        <div aria-labelledby="scene-reframe-title" aria-modal="true" className="scene-reframe-dialog" role="dialog">
          <header>
            <div><span>{selectedSceneIds.length > 1 ? `${selectedSceneIds.length} selected chunks` : `Scene ${activeSceneIndex + 1} only`} · {layoutDisplay}</span><h2 id="scene-reframe-title">{selectedSceneIds.length > 1 ? "Reframe selected chunks" : "Reframe this camera scene"}</h2></div>
            <p>Drag the bright frame or pull its handles. {selectedSceneIds.length > 1 ? "Every selected chunk will match." : "Other scenes will not move."}</p>
          </header>
          {multiLaneLayout && <div className="reframe-lane-picker" role="group" aria-label={`${layoutDisplay} view to reframe`}>
            {(activeLayout === "split_50_50"
              ? [["primary", "Top view"], ["secondary", "Bottom view"]]
              : activeLayout === "three"
                ? [["primary", "View 1"], ["secondary", "View 2"], ["tertiary", "View 3"]]
                : [["primary", "View 1"], ["secondary", "View 2"], ["tertiary", "View 3"], ["quaternary", "View 4"]]
            ).map(([lane, label]) => <button className={activeLane === lane ? "active" : ""} key={lane} onClick={() => setActiveLane(lane as CameraLane)} type="button">{label}</button>)}
          </div>}
          <div
            aria-label="Original widescreen frame"
            className={`scene-reframe-source${activeLayout === "background" ? " fit-layout" : ""}`}
            onPointerDown={beginReframe}
            onPointerMove={moveReframe}
            onPointerCancel={endReframe}
            onPointerUp={endReframe}
            role="presentation"
            style={{ aspectRatio: `${activeLayout === "background" ? outputRatio : sourceRatio}` }}
          >
            {activeLayout === "background"
              ? <video aria-hidden="true" className="reframe-fit-background" muted onLoadedData={(event) => syncReframeVideo(event.currentTarget)} onLoadedMetadata={(event) => syncReframeVideo(event.currentTarget)} playsInline preload="metadata" ref={reframeBackgroundRef} src={candidate.mediaUrl} />
              : <video muted onLoadedData={(event) => syncReframeVideo(event.currentTarget)} onLoadedMetadata={(event) => syncReframeVideo(event.currentTarget)} playsInline preload="metadata" ref={reframeVideoRef} src={candidate.mediaUrl} />}
            <div className="scene-reframe-window" style={reframeWindowStyle}>
              {activeLayout === "background" && <video className="reframe-fit-foreground" muted onLoadedData={(event) => syncReframeVideo(event.currentTarget)} onLoadedMetadata={(event) => syncReframeVideo(event.currentTarget)} playsInline preload="metadata" ref={reframeVideoRef} src={candidate.mediaUrl} />}
              <span>Scene {activeSceneIndex + 1} · {layoutDisplay}{multiLaneLayout ? ` · view ${["primary", "secondary", "tertiary", "quaternary"].indexOf(activeLane) + 1}` : ""}</span>
              {([
                ["top left", "tl", "radial"], ["top", "top", "y"], ["top right", "tr", "radial"],
                ["right", "right", "x"], ["bottom right", "br", "radial"], ["bottom", "bottom", "y"],
                ["bottom left", "bl", "radial"], ["left", "left", "x"],
              ] as const).map(([label, className, axis]) => <button
                aria-label={`Resize reframe from ${label}`}
                className={`reframe-resize-handle ${className}`}
                data-axis={axis}
                key={className}
                onPointerDown={beginReframeResize}
                onPointerMove={resizeReframe}
                onPointerCancel={endReframeResize}
                onPointerUp={endReframeResize}
                type="button"
              />)}
            </div>
          </div>
          <div className="scene-reframe-controls">
            <label><span>{activeLayout === "background" ? "Size" : "Zoom"}</span><input aria-label="Reframe zoom" max="3" min="1" onChange={(event) => setReframeDraft((draft) => draft ? applyCropToSelection(draft, { zoom: Number(event.target.value) }, editableLane) : draft)} step=".05" type="range" value={reframeCrop.zoom} /><strong>{Math.round(reframeCrop.zoom * 100)}%</strong></label>
            <button className="secondary-button" onClick={() => setReframeDraft((draft) => draft ? applyCropToSelection(draft, { x: .5, y: .5, zoom: 1 }, editableLane) : draft)} type="button">Reset view</button>
          </div>
          <div className="dialog-actions">
            <button className="secondary-button" onClick={() => setReframeDraft(null)} type="button">Cancel</button>
            <button className="primary-button" onClick={() => { onCommitTimeline(reframeDraft, timeline); setReframeDraft(null); }} type="button">{selectedSceneIds.length > 1 ? `Apply to ${selectedSceneIds.length} chunks` : "Apply to this scene"}</button>
          </div>
        </div>
      </div>, document.body)}
    </section>
  );
}
