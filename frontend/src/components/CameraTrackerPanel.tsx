import { Check, Crosshair, LoaderCircle, Pause, Play, RotateCcw, ScanFace, Sparkles } from "lucide-react";
import { type MouseEvent, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import "./CameraTrackerPanel.css";
import type {
  CameraFocus,
  CameraMovement,
  CandidateDetail,
  CropKeyframe,
  EditTimeline,
  SubjectTrackingResult,
} from "../types";
import { clamp, effectiveCameraScenes, orderedCameraScenes, setMotionForScenes } from "../lib/timeline";
import {
  applyTrackingToScenes,
  clearTrackingForScenes,
  MOVEMENT_OPTIONS,
  sceneAnalysisTimeline,
} from "../lib/faceTracking";

interface CameraTrackerPanelProps {
  candidate: CandidateDetail;
  currentTime: number;
  selectedSceneIds?: string[];
  timeline: EditTimeline;
  onSeek?: (time: number) => void;
  onTimeline: (timeline: EditTimeline) => void;
}

type TrackerTab = "pick" | "auto";
type TrackingScope = "scene" | "clip";

interface SceneRange {
  id: string;
  index: number;
  start: number;
  end: number;
  previewTime: number;
  label: string;
}

interface TrackIntent {
  scope: TrackingScope;
  start: number;
  end: number;
  sceneId?: string;
  seedTime?: number;
  fingerprint: string;
}

const DEFAULT_BOX = { width: 0.22, height: 0.46 };

function percent(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

function scopeFingerprint(timeline: EditTimeline, scope: TrackingScope, sceneId?: string): string {
  return JSON.stringify({
    output: timeline.output,
    layout: timeline.layout,
    start: timeline.clip_start,
    end: timeline.clip_end,
    scenes: effectiveCameraScenes(timeline)
      .filter((scene) => scope === "clip" || scene.id === sceneId)
      .map((scene) => ({
        id: scene.id,
        start: scene.start,
        end: scene.end,
        layout: scene.layout,
        crop: scene.crop,
        keyframes: scene.keyframes,
        motion_enabled: scene.motion_enabled,
      })),
  });
}

export function CameraTrackerPanel({
  candidate,
  currentTime,
  selectedSceneIds = [],
  timeline,
  onSeek,
  onTimeline,
}: CameraTrackerPanelProps) {
  const [tab, setTab] = useState<TrackerTab>("pick");
  const [focus, setFocus] = useState<CameraFocus>("face");
  const [movement, setMovement] = useState<CameraMovement>("smooth");
  const [selectedSceneId, setSelectedSceneId] = useState<string | null>(null);
  const [seed, setSeed] = useState({ x: 0.5, y: 0.5, ...DEFAULT_BOX });
  const [seedSelected, setSeedSelected] = useState(false);
  const [seedTime, setSeedTime] = useState(() => {
    const selected = effectiveCameraScenes(timeline).find((scene) => scene.id === selectedSceneIds[0]);
    return selected
      ? clamp(currentTime, selected.start, Math.max(selected.start, selected.end - 0.001))
      : clamp(currentTime, timeline.clip_start, timeline.clip_end - 0.001);
  });
  const [trackingScope, setTrackingScope] = useState<TrackingScope>("scene");
  const [busy, setBusy] = useState<"analyse" | "subject" | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState("");
  const pickerVideo = useRef<HTMLVideoElement>(null);
  const boxDrag = useRef<{ x: number; y: number; pointerId: number } | null>(null);
  const ignoreClick = useRef(false);
  const generation = useRef(0);
  const latest = useRef(timeline);
  latest.current = timeline;

  useEffect(() => () => { generation.current += 1; }, []);

  const availableScenes = useMemo<SceneRange[]>(
    () => orderedCameraScenes(timeline).map((scene, index) => ({
      id: scene.id,
      index,
      start: scene.start,
      end: scene.end,
      previewTime: scene.start,
      label: `Chunk ${index + 1}`,
    })),
    [timeline],
  );

  const activeScene = availableScenes.find((scene) => scene.id === selectedSceneId)
    ?? availableScenes.find((scene) => scene.id === selectedSceneIds[0])
    ?? availableScenes.find((scene) => seedTime >= scene.start && seedTime < scene.end)
    ?? availableScenes.at(-1)
    ?? null;

  const activeSceneData = useMemo(
    () => effectiveCameraScenes(timeline).find((scene) => scene.id === activeScene?.id),
    [activeScene?.id, timeline],
  );
  const activeHasMotion = Boolean((activeSceneData?.keyframes?.length ?? 0) > 0);
  const activeMotionOn = activeHasMotion && activeSceneData?.motion_enabled !== false;

  const requestedRange = trackingScope === "scene" && activeScene
    ? { scope: "scene" as const, start: activeScene.start, end: activeScene.end, sceneId: activeScene.id }
    : { scope: "clip" as const, start: timeline.clip_start, end: timeline.clip_end };

  const selectionKey = selectedSceneIds.join("|");
  const seededFor = useRef<{ candidateId: string; key: string } | null>(null);

  useEffect(() => {
    const previous = seededFor.current;
    seededFor.current = { candidateId: candidate.id, key: selectionKey };
    if (previous?.candidateId === candidate.id && previous.key && !selectionKey) return;
    const selected = effectiveCameraScenes(latest.current).find((scene) => scene.id === selectedSceneIds[0]);
    setSelectedSceneId(selected?.id ?? null);
    setTrackingScope("scene");
    setSeedTime(
      selected
        ? clamp(currentTime, selected.start, Math.max(selected.start, selected.end - 0.001))
        : clamp(currentTime, latest.current.clip_start, latest.current.clip_end - 0.001),
    );
    setSeedSelected(false);
    resetFeedback();
  }, [candidate.id, selectionKey]);

  useEffect(() => {
    const video = pickerVideo.current;
    if (!video) return;
    const moveToSelection = () => {
      video.currentTime = seedTime;
      video.pause();
    };
    if (video.readyState >= 1) moveToSelection();
    else video.addEventListener("loadedmetadata", moveToSelection, { once: true });
    return () => video.removeEventListener("loadedmetadata", moveToSelection);
  }, [candidate.mediaUrl, seedTime, tab]);

  function resetFeedback() {
    generation.current += 1;
    setBusy(null);
    setStatusMessage("");
    setWarnings([]);
    setError("");
  }

  function commitTrackedResult(
    intent: TrackIntent,
    frames: CropKeyframe[],
    target?: SubjectTrackingResult["trackingTarget"],
    byScene?: Record<string, CropKeyframe[]>,
  ): boolean {
    const current = latest.current;
    if (scopeFingerprint(current, intent.scope, intent.sceneId) !== intent.fingerprint) {
      setError("This chunk's framing or boundaries changed while tracking. Run it again so your newer edit stays safe.");
      return false;
    }
    const targetIds = new Set(
      effectiveCameraScenes(current)
        .filter((scene) => intent.scope === "clip" || scene.id === intent.sceneId)
        .map((scene) => scene.id),
    );
    const updated = applyTrackingToScenes(current, targetIds, byScene ?? {}, {
      anchorTime: intent.seedTime,
      trackingTarget: target,
      fallbackFrames: frames,
    });
    onTimeline(updated);
    return true;
  }

  async function runSubjectTrack() {
    if (!seedSelected || (trackingScope === "scene" && (!activeScene || selectedSceneIds.length > 1))) return;
    resetFeedback();
    setBusy("subject");
    const token = generation.current;
    const intent: TrackIntent = {
      ...requestedRange,
      seedTime,
      fingerprint: scopeFingerprint(latest.current, requestedRange.scope, requestedRange.sceneId),
    };
    try {
      const result = await api.trackCameraSubject(
        candidate.id,
        latest.current,
        intent.start,
        intent.end,
        seed,
        movement,
        seedTime,
      );
      if (token !== generation.current) return;
      setWarnings(result.warnings);
      if (!result.usable || !result.keyframes.length) {
        setError(result.message || "Could not lock onto that subject. Try dragging a tighter box around the face.");
        return;
      }
      if (commitTrackedResult(intent, result.keyframes, result.trackingTarget)) {
        setStatusMessage(
          `Applied (${percent(result.coverage)} locked) to ${intent.scope === "scene" ? "this chunk" : "whole clip"}.`,
        );
      }
    } catch (reason) {
      if (token === generation.current) {
        setError(reason instanceof Error ? reason.message : "The selected subject could not be tracked.");
      }
    } finally {
      if (token === generation.current) setBusy(null);
    }
  }

  async function runAutoTrack() {
    if (trackingScope === "scene" && (!activeScene || selectedSceneIds.length > 1)) return;
    resetFeedback();
    setBusy("analyse");
    const token = generation.current;
    const intent: TrackIntent = {
      ...requestedRange,
      seedTime,
      fingerprint: scopeFingerprint(latest.current, requestedRange.scope, requestedRange.sceneId),
    };
    try {
      const selected = effectiveCameraScenes(latest.current).filter(
        (scene) => intent.scope === "clip" || scene.id === intent.sceneId,
      );
      const byScene: Record<string, CropKeyframe[]> = {};
      const collectedWarnings: string[] = [];
      let totalSamples = 0;
      let totalSubjectSamples = 0;

      for (const scene of selected) {
        if (token !== generation.current) return;
        if (scene.end - scene.start < 0.1) {
          throw new Error("This chunk is too short for auto-detect. Switch to Pick face / object and click the face.");
        }
        const probe = sceneAnalysisTimeline(latest.current, scene);
        const result = await api.analyseCameraTracking(candidate.id, probe, focus, movement);
        if (!result.usable || !result.keyframes.length) {
          throw new Error(result.message || "No subject was clear enough to auto-track. Try Pick face / object.");
        }
        byScene[scene.id] = result.keyframes;
        totalSamples += result.sampleCount;
        totalSubjectSamples += result.subjectSamples;
        collectedWarnings.push(...result.warnings);
      }

      if (token !== generation.current) return;
      setWarnings([...new Set(collectedWarnings)]);
      if (commitTrackedResult(intent, [], undefined, byScene)) {
        const coverage = totalSamples > 0 ? percent(totalSubjectSamples / totalSamples) : "100%";
        setStatusMessage(
          `Auto-tracking applied (${coverage} coverage) to ${intent.scope === "scene" ? "this chunk" : "whole clip"}.`,
        );
      }
    } catch (reason) {
      if (token === generation.current) {
        setError(reason instanceof Error ? reason.message : "Automatic face tracking could not finish.");
      }
    } finally {
      if (token === generation.current) setBusy(null);
    }
  }

  function selectScene(sceneId: string) {
    const scene = availableScenes.find((entry) => entry.id === sceneId);
    setSelectedSceneId(sceneId);
    resetFeedback();
    setSeedSelected(false);
    setSeed({ x: 0.5, y: 0.5, ...DEFAULT_BOX });
    setTrackingScope("scene");
    if (scene) {
      setSeedTime(scene.previewTime);
      onSeek?.(scene.previewTime);
    }
  }

  function chooseTarget(event: MouseEvent<HTMLDivElement>) {
    if (ignoreClick.current) {
      ignoreClick.current = false;
      return;
    }
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    setSeed({
      x: clamp((event.clientX - bounds.left) / bounds.width, 0, 1),
      y: clamp((event.clientY - bounds.top) / bounds.height, 0, 1),
      ...DEFAULT_BOX,
    });
    setSeedSelected(true);
    setStatusMessage("");
    setError("");
  }

  function changeSeedTime(time: number) {
    const next = clamp(time, requestedRange.start, Math.max(requestedRange.start, requestedRange.end - 0.001));
    setSeedTime(next);
    setSeedSelected(false);
    setSeed({ x: 0.5, y: 0.5, ...DEFAULT_BOX });
    resetFeedback();
    onSeek?.(next);
  }

  function changeScope(scope: TrackingScope) {
    setTrackingScope(scope);
    if (scope === "scene" && activeScene) {
      setSeedTime(clamp(seedTime, activeScene.start, Math.max(activeScene.start, activeScene.end - 0.001)));
    }
    resetFeedback();
  }

  const pickerRatio = candidate.sourceWidth && candidate.sourceHeight
    ? `${candidate.sourceWidth} / ${candidate.sourceHeight}`
    : "16 / 9";
  const sceneScopeAvailable = Boolean(activeScene) && selectedSceneIds.length <= 1;

  return (
    <section className="camera-tracker-panel">
      <div className="camera-tracker-topbar">
        <div className="camera-mode-tabs" role="tablist" aria-label="Tracking mode">
          <button
            aria-selected={tab === "pick"}
            className={tab === "pick" ? "active" : ""}
            onClick={() => { setTab("pick"); setError(""); }}
            role="tab"
            type="button"
          >
            <Crosshair size={14} /> Pick face / object
          </button>
          <button
            aria-selected={tab === "auto"}
            className={tab === "auto" ? "active" : ""}
            onClick={() => { setTab("auto"); setError(""); }}
            role="tab"
            type="button"
          >
            <ScanFace size={14} /> Auto-detect
          </button>
        </div>

        {activeHasMotion && activeScene && (
          <div className="camera-motion-quickbar">
            <button
              onClick={() => onTimeline(setMotionForScenes(timeline, [activeScene.id], activeScene.start, !activeMotionOn))}
              type="button"
            >
              {activeMotionOn ? <Pause size={13} /> : <Play size={13} />}
              {activeMotionOn ? "Hold still" : "Resume"}
            </button>
            <button
              onClick={() => {
                onTimeline(clearTrackingForScenes(timeline, new Set([activeScene.id])));
                setStatusMessage("Cleared tracking on this chunk.");
              }}
              title="Remove tracking on this chunk while keeping its framing"
              type="button"
            >
              <RotateCcw size={13} /> Clear
            </button>
          </div>
        )}
      </div>

      {selectedSceneIds.length > 1 && (
        <p className="camera-inline-note" role="alert">Multiple chunks are selected. Switch to Whole clip, or select one chunk in the timeline.</p>
      )}

      {availableScenes.length > 1 && (
        <label className="camera-chunk-selector">
          Chunk
          <select
            aria-label="Chunk to track"
            disabled={busy !== null}
            onChange={(event) => selectScene(event.target.value)}
            value={activeScene?.id ?? ""}
          >
            {availableScenes.map((scene) => (
              <option key={scene.id} value={scene.id}>
                {scene.label} · {scene.start.toFixed(1)}s–{scene.end.toFixed(1)}s
              </option>
            ))}
          </select>
        </label>
      )}

      {tab === "pick" ? (
        <div className="camera-scene-editor camera-manual-tracker">
          <div
            className={`camera-target-picker${seedSelected ? " has-target" : ""}`}
            onClick={chooseTarget}
            onPointerCancel={(event) => {
              if (boxDrag.current && event.pointerId === boxDrag.current.pointerId) {
                boxDrag.current = null;
                try { event.currentTarget.releasePointerCapture?.(event.pointerId); } catch { /* already released */ }
              }
            }}
            onPointerDown={(event) => {
              if (event.button !== 0) return;
              const rect = event.currentTarget.getBoundingClientRect();
              if (rect.width <= 0 || rect.height <= 0) return;
              boxDrag.current = { x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height, pointerId: event.pointerId };
              ignoreClick.current = false;
              try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch { /* synthetic pointers */ }
            }}
            onPointerMove={(event) => {
              const start = boxDrag.current;
              if (!start || event.pointerId !== start.pointerId) return;
              const rect = event.currentTarget.getBoundingClientRect();
              if (rect.width <= 0 || rect.height <= 0) return;
              const x = clamp((event.clientX - rect.left) / rect.width, 0, 1);
              const y = clamp((event.clientY - rect.top) / rect.height, 0, 1);
              if (Math.abs(x - start.x) * rect.width < 5 && Math.abs(y - start.y) * rect.height < 5) return;
              ignoreClick.current = true;
              setSeed({
                x: (start.x + x) / 2,
                y: (start.y + y) / 2,
                width: clamp(Math.abs(x - start.x), 0.03, 0.9),
                height: clamp(Math.abs(y - start.y), 0.03, 0.9),
              });
              setSeedSelected(true);
              setStatusMessage("");
              setError("");
            }}
            onPointerUp={(event) => {
              if (boxDrag.current && event.pointerId === boxDrag.current.pointerId) {
                boxDrag.current = null;
                try { event.currentTarget.releasePointerCapture?.(event.pointerId); } catch { /* already released */ }
              }
            }}
            role="application"
            style={{ aspectRatio: pickerRatio, touchAction: "none" }}
          >
            <video aria-label="Choose a tracking target" muted playsInline ref={pickerVideo} src={candidate.mediaUrl} />
            {!seedSelected && (
              <span className="camera-target-hint">
                <Crosshair size={17} /> Click or drag a box on the face to follow
              </span>
            )}
            {seedSelected && (
              <span
                aria-label="Selected tracking target"
                className="camera-target-box"
                style={{
                  height: `${seed.height * 100}%`,
                  left: `${seed.x * 100}%`,
                  top: `${seed.y * 100}%`,
                  width: `${seed.width * 100}%`,
                }}
              >
                <Crosshair size={14} />
              </span>
            )}
          </div>

          <label className="camera-frame-scrubber">
            <span>{seedTime.toFixed(2)}s</span>
            <input
              aria-label="Tracking selection frame"
              max={Math.max(requestedRange.start, requestedRange.end - 0.001)}
              min={requestedRange.start}
              onChange={(event) => changeSeedTime(Number(event.target.value))}
              step={1 / (candidate.sourceFps || 30)}
              type="range"
              value={seedTime}
            />
            <span>{requestedRange.end.toFixed(1)}s</span>
          </label>
        </div>
      ) : (
        <fieldset className="camera-control-group">
          <legend>What should the camera follow?</legend>
          <div className="camera-segmented">
            {(["face", "auto", "body"] as CameraFocus[]).map((value) => (
              <button
                aria-pressed={focus === value}
                className={focus === value ? "active" : ""}
                key={value}
                onClick={() => { setFocus(value); setStatusMessage(""); setError(""); }}
                type="button"
              >
                {value === "face" ? "Face" : value === "auto" ? "Best subject" : "Body"}
              </button>
            ))}
          </div>
        </fieldset>
      )}

      <div className="camera-settings-row">
        <fieldset className="camera-control-group">
          <legend>Apply to</legend>
          <div className="camera-segmented camera-scope-segmented">
            <button
              aria-pressed={trackingScope === "scene"}
              className={trackingScope === "scene" ? "active" : ""}
              disabled={!sceneScopeAvailable}
              onClick={() => changeScope("scene")}
              type="button"
            >
              This chunk
            </button>
            <button
              aria-pressed={trackingScope === "clip"}
              className={trackingScope === "clip" ? "active" : ""}
              onClick={() => changeScope("clip")}
              type="button"
            >
              Whole clip
            </button>
          </div>
        </fieldset>

        <fieldset className="camera-control-group">
          <legend>Camera feel</legend>
          <div className="camera-segmented">
            {MOVEMENT_OPTIONS.map((option) => (
              <button
                aria-pressed={movement === option.value}
                className={movement === option.value ? "active" : ""}
                key={option.value}
                onClick={() => { setMovement(option.value); setStatusMessage(""); }}
                title={option.hint}
                type="button"
              >
                {option.label}
              </button>
            ))}
          </div>
        </fieldset>
      </div>

      {tab === "pick" ? (
        <button
          className="camera-primary-action"
          disabled={busy !== null || !seedSelected || (trackingScope === "scene" && !sceneScopeAvailable)}
          onClick={() => void runSubjectTrack()}
          type="button"
        >
          {busy === "subject" ? <LoaderCircle className="spin" size={15} /> : <Crosshair size={15} />}
          {busy === "subject"
            ? "Tracking & applying…"
            : trackingScope === "scene"
              ? "Track & apply to chunk"
              : "Track & apply to whole clip"}
        </button>
      ) : (
        <button
          className="camera-primary-action"
          disabled={busy !== null || (trackingScope === "scene" && !sceneScopeAvailable)}
          onClick={() => void runAutoTrack()}
          type="button"
        >
          {busy === "analyse" ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={15} />}
          {busy === "analyse"
            ? "Auto-tracking…"
            : trackingScope === "scene"
              ? "Auto-track this chunk"
              : "Auto-track whole clip"}
        </button>
      )}

      {statusMessage && (
        <div className="camera-applied-row" role="status">
          <Check size={14} /> <span>{statusMessage}</span>
        </div>
      )}

      {warnings.map((warning) => (
        <div className="camera-warning" key={warning}>{warning}</div>
      ))}

      {error && <div className="camera-error" role="alert">{error}</div>}
    </section>
  );
}
