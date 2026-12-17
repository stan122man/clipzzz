import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { Crosshair, Expand, LoaderCircle, Pause, Play, RotateCcw, ScanFace, Sparkles } from "lucide-react";
import { api } from "../api";
import type { CameraMovement, CandidateDetail, CropKeyframe, EditTimeline } from "../types";
import { cameraSceneAtTime, effectiveCameraScenes, setMotionForScenes } from "../lib/timeline";
import {
  applyTrackingToScenes,
  clearTrackingForScenes,
  MOVEMENT_OPTIONS,
  sceneAnalysisTimeline,
} from "../lib/faceTracking";
import "./FaceTracker.css";

interface FaceTrackerControlsProps {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  time: number;
  selectedIds: string[];
  picking: boolean;
  busyExternal?: boolean;
  externalError?: string;
  onCommit: (timeline: EditTimeline) => void;
  onPickOnVideo: (sceneId: string, movement: CameraMovement) => void;
  onCancelPick: () => void;
  onOpenFullFrame?: () => void;
}

export function FaceTrackerControls({
  candidate,
  timeline,
  time,
  selectedIds,
  picking,
  busyExternal = false,
  externalError = "",
  onCommit,
  onPickOnVideo,
  onCancelPick,
  onOpenFullFrame,
}: FaceTrackerControlsProps) {
  const [open, setOpen] = useState(false);
  const [movement, setMovement] = useState<CameraMovement>("smooth");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const anchorRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuStyle, setMenuStyle] = useState<CSSProperties>({});
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const latestRef = useRef({ candidateId: candidate.id, timeline, onCommit });
  latestRef.current = { candidateId: candidate.id, timeline, onCommit };

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = anchorRef.current?.getBoundingClientRect();
      if (!rect) return;
      const width = Math.min(310, window.innerWidth - 24);
      const below = window.innerHeight - rect.bottom - 20;
      const above = rect.top - 20;
      const upwards = below < 280 && above > below;
      setMenuStyle({
        position: "fixed",
        right: "auto",
        width,
        left: Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12)),
        top: upwards ? "auto" : rect.bottom + 8,
        bottom: upwards ? window.innerHeight - rect.top + 8 : "auto",
        maxHeight: Math.max(140, upwards ? above : below),
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
      }
    };
    const onOutside = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (anchorRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onOutside);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onOutside);
    };
  }, [open]);

  const allScenes = effectiveCameraScenes(timeline);
  const activeScene = cameraSceneAtTime(timeline, time) ?? allScenes[0];
  const targetScenes = selectedIds.length
    ? allScenes.filter((scene) => selectedIds.includes(scene.id))
    : (activeScene ? [activeScene] : []);
  const singleTarget = targetScenes.length === 1 ? targetScenes[0] : undefined;

  const targetHasMotion = targetScenes.some((scene) => (scene.keyframes ?? []).length > 0);
  const targetMotionOn = targetHasMotion && targetScenes.some((scene) => scene.motion_enabled !== false);
  const clipHasTracking = allScenes.some((scene) => (scene.keyframes?.length ?? 0) > 1)
    || (!timeline.camera_scenes?.length && timeline.crop_keyframes.length > 1);

  const isBusy = busy || busyExternal;
  const shownError = error || externalError;
  const activeMovementMeta = MOVEMENT_OPTIONS.find((item) => item.value === movement) ?? MOVEMENT_OPTIONS[1];

  const statusText = isBusy
    ? "Tracking…"
    : targetMotionOn
      ? "Face tracker: ON"
      : targetHasMotion
        ? "Face tracker: Paused"
        : "Face tracker";

  const statusClass = targetMotionOn ? "is-on" : targetHasMotion ? "is-paused" : "";

  const runAutoTrack = async () => {
    if (!targetScenes.length || isBusy) return;
    const startedCandidateId = candidate.id;
    const startedScenes = targetScenes;
    const startedTimeline = timeline;
    setBusy(true);
    setError("");
    try {
      const byScene: Record<string, CropKeyframe[]> = {};
      for (const scene of startedScenes) {
        if (scene.end - scene.start < 0.1) {
          throw new Error("This chunk is too short to auto-track. Use Pick in full frame instead.");
        }
        const probe = sceneAnalysisTimeline(startedTimeline, scene);
        const result = await api.analyseCameraTracking(startedCandidateId, probe, "face", movement);
        if (!mountedRef.current || latestRef.current.candidateId !== startedCandidateId) return;
        if (!result.usable || !result.keyframes.length) {
          throw new Error(result.message || "No face was clear enough to auto-track here. Try Pick face on video.");
        }
        byScene[scene.id] = result.keyframes;
      }
      if (!mountedRef.current || latestRef.current.candidateId !== startedCandidateId) return;
      const next = applyTrackingToScenes(
        latestRef.current.timeline,
        new Set(startedScenes.map((scene) => scene.id)),
        byScene,
      );
      latestRef.current.onCommit(next);
      setOpen(false);
    } catch (reason) {
      if (mountedRef.current && latestRef.current.candidateId === startedCandidateId) {
        setError(reason instanceof Error ? reason.message : "Face tracking could not finish.");
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  };

  return (
    <div className="face-tracker-control" ref={anchorRef}>
      <button
        aria-expanded={open}
        aria-label={statusText}
        className={statusClass}
        onClick={() => {
          setError("");
          setOpen((current) => !current);
          if (picking) onCancelPick();
        }}
        title={
          targetMotionOn
            ? "Face tracking is following movement on this chunk — click to pause or adjust"
            : targetHasMotion
              ? "Face tracking is paused on this chunk — click to resume or re-track"
              : "Follow a face or subject smoothly on this chunk"
        }
        type="button"
      >
        {isBusy ? <LoaderCircle className="spin" size={13} /> : <ScanFace size={13} />}
        <span>{statusText}</span>
      </button>

      {open && createPortal(
        <div
          aria-label="Face tracker controls"
          className="face-tracker-menu"
          ref={menuRef}
          role="dialog"
          style={menuStyle}
        >
          <div className="face-tracker-heading">
            <strong>
              Face tracker · {targetScenes.length > 1 ? `${targetScenes.length} chunks` : "this chunk"}
            </strong>
            {targetHasMotion && (
              <span className={`face-tracker-pill ${targetMotionOn ? "is-on" : "is-paused"}`}>
                {targetMotionOn ? "Following" : "Paused"}
              </span>
            )}
          </div>

          {targetHasMotion && (
            <button
              aria-checked={targetMotionOn}
              className="face-tracker-toggle"
              disabled={isBusy}
              onClick={() => {
                onCommit(setMotionForScenes(timeline, selectedIds, time, !targetMotionOn));
              }}
              role="switch"
              type="button"
            >
              {targetMotionOn ? <Pause size={14} /> : <Play size={14} />}
              <span>
                <strong>{targetMotionOn ? "Hold camera still" : "Resume face movement"}</strong>
                <small>{targetMotionOn ? "Pauses tracking on this chunk without deleting it" : "Re-enables your saved tracking on this chunk"}</small>
              </span>
            </button>
          )}

          <div className="face-tracker-section">
            <span className="face-tracker-label">Camera feel</span>
            <div className="face-tracker-segmented" role="group" aria-label="Camera tracking smoothness">
              {MOVEMENT_OPTIONS.map((option) => (
                <button
                  aria-pressed={movement === option.value}
                  className={movement === option.value ? "active" : ""}
                  disabled={isBusy}
                  key={option.value}
                  onClick={() => setMovement(option.value)}
                  type="button"
                >
                  {option.label}
                </button>
              ))}
            </div>
            <small className="face-tracker-hint">{activeMovementMeta.hint}</small>
          </div>

          <div className="face-tracker-actions">
            {singleTarget && (
              <button
                className="face-tracker-primary"
                disabled={isBusy}
                onClick={() => {
                  setError("");
                  setOpen(false);
                  onPickOnVideo(singleTarget.id, movement);
                }}
                type="button"
              >
                <Crosshair size={14} />
                <span>
                  <strong>{picking ? "Cancel face pick" : "Pick face on video"}</strong>
                  <small>Click directly on the person to follow</small>
                </span>
              </button>
            )}

            <button
              disabled={isBusy || !targetScenes.length}
              onClick={() => void runAutoTrack()}
              type="button"
            >
              {busy ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}
              <span>
                <strong>
                  {busy
                    ? "Auto-tracking…"
                    : targetScenes.length > 1
                      ? `Auto-track ${targetScenes.length} chunks`
                      : "Auto-track this chunk"}
                </strong>
                <small>Finds and follows the speaker automatically</small>
              </span>
            </button>

            {onOpenFullFrame && (
              <button
                disabled={isBusy}
                onClick={() => {
                  setOpen(false);
                  onOpenFullFrame();
                }}
                type="button"
              >
                <Expand size={14} />
                <span>
                  <strong>Pick in full frame…</strong>
                  <small>Track someone off-screen, draw a box, or track whole clip</small>
                </span>
              </button>
            )}
          </div>

          {(targetHasMotion || clipHasTracking) && (
            <div className="face-tracker-clear">
              {targetHasMotion && (
                <button
                  disabled={isBusy}
                  onClick={() => {
                    onCommit(clearTrackingForScenes(timeline, new Set(targetScenes.map((scene) => scene.id))));
                    setOpen(false);
                  }}
                  type="button"
                >
                  <RotateCcw size={13} />
                  <span>Clear tracking on {targetScenes.length > 1 ? "selected chunks" : "this chunk"}</span>
                </button>
              )}
              {clipHasTracking && (
                <button
                  disabled={isBusy}
                  onClick={() => {
                    onCommit(clearTrackingForScenes(timeline, "all"));
                    setOpen(false);
                  }}
                  type="button"
                >
                  <RotateCcw size={13} />
                  <span>Turn off tracking on whole clip</span>
                </button>
              )}
            </div>
          )}

          {shownError && <p className="face-tracker-error" role="alert">{shownError}</p>}

          <button className="face-tracker-close" onClick={() => setOpen(false)} type="button">
            Close
          </button>
        </div>,
        document.body,
      )}
    </div>
  );
}

export function FaceTrackPicker({
  style,
  onPick,
  onCancel,
}: {
  style?: CSSProperties;
  onPick: (u: number, v: number) => void;
  onCancel: () => void;
}) {
  return (
    <button
      aria-label="Click a face or subject on the video to track"
      autoFocus
      className="face-track-picker"
      onClick={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        const u = event.detail === 0 ? 0.5 : Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)));
        const v = event.detail === 0 ? 0.5 : Math.max(0, Math.min(1, (event.clientY - rect.top) / Math.max(1, rect.height)));
        onPick(u, v);
      }}
      onDoubleClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          onCancel();
        }
      }}
      style={style}
      type="button"
    >
      <span>
        <Crosshair size={18} />
        Click the face or person to follow
        <br />
        <small>Esc cancels · tracks this chunk automatically</small>
      </span>
    </button>
  );
}
