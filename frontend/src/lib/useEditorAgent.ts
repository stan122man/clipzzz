import { useCallback, useEffect, useRef, useState } from "react";
import type { CandidateDetail, EditTimeline } from "../types";

export interface EditorChatContext {
  candidate_id: string;
  expected_revision: number;
  source_time: number;
  clip_time: number;
  selected_scene_ids: string[];
}

export interface EditorAgentSnapshot {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  sourceTime: number;
  clipTime: number;
  sceneIds: string[];
}

export type EditorAgentTarget = "preview" | "transcript" | "timeline" | "export";

export interface EditorAgentActivity {
  tool: string;
  label: string;
  target: EditorAgentTarget;
  phase: "working" | "applied";
  seq: number;
}

const TOOL_ACTIVITY: Record<string, { target: EditorAgentTarget; label: string }> = {
  queue_visual_framing: { target: "preview", label: "Reframing camera…" },
  get_visual_framing_status: { target: "preview", label: "Checking visual framing…" },
  queue_astra_framing: { target: "preview", label: "Reframing camera…" },
  get_astra_framing_status: { target: "preview", label: "Checking visual framing…" },
  suggest_camera_tracking: { target: "preview", label: "Tracking faces…" },
  get_transcript: { target: "transcript", label: "Reading transcript…" },
  polish_captions: { target: "transcript", label: "Editing subtitles…" },
  update_clip_timeline: { target: "timeline", label: "Updating timeline…" },
  suggest_audio_levels: { target: "timeline", label: "Balancing audio…" },
  identify_speakers: { target: "timeline", label: "Detecting speakers…" },
  get_candidate: { target: "timeline", label: "Inspecting clip…" },
  queue_draft_export: { target: "export", label: "Rendering draft…" },
  get_export_status: { target: "export", label: "Checking export…" },
};

const LIVE_SYNC_TOOLS = new Set([
  "update_clip_timeline",
  "queue_visual_framing",
  "get_visual_framing_status",
  "queue_astra_framing",
  "get_astra_framing_status",
  "polish_captions",
]);

/** Decide which editor area visually changed most between two timelines. */
export function detectChangedTarget(before: EditTimeline, after: EditTimeline): EditorAgentTarget {
  if (JSON.stringify(before.captions) !== JSON.stringify(after.captions)) {
    // If captions changed alongside no framing change, highlight transcript.
    const framingChanged =
      before.layout !== after.layout
      || JSON.stringify(before.crop) !== JSON.stringify(after.crop)
      || JSON.stringify(before.camera_scenes) !== JSON.stringify(after.camera_scenes);
    if (!framingChanged) return "transcript";
  }
  const framingOrCanvasChanged =
    before.layout !== after.layout
    || JSON.stringify(before.crop) !== JSON.stringify(after.crop)
    || JSON.stringify(before.fit_crop) !== JSON.stringify(after.fit_crop)
    || JSON.stringify(before.overlays) !== JSON.stringify(after.overlays)
    || JSON.stringify(before.text_overlays) !== JSON.stringify(after.text_overlays)
    || before.tag !== after.tag
    || JSON.stringify(before.camera_scenes?.map((s) => ({ c: s.crop, l: s.layout, z: s.slow_zoom, k: s.keyframes?.length })))
      !== JSON.stringify(after.camera_scenes?.map((s) => ({ c: s.crop, l: s.layout, z: s.slow_zoom, k: s.keyframes?.length })));
  if (framingOrCanvasChanged) return "preview";
  return "timeline";
}

export function activityForTool(tool: string): { target: EditorAgentTarget; label: string } {
  return TOOL_ACTIVITY[tool] ?? { target: "preview", label: "Working on clip…" };
}

/** Save first; never replace a timeline which changed locally during an AI turn. */
export function useEditorAgent(options: {
  snapshot: () => EditorAgentSnapshot | null;
  save: () => Promise<number | undefined>;
  read: (id: string) => Promise<CandidateDetail>;
  readLive?: (id: string) => Promise<CandidateDetail>;
  apply: (detail: CandidateDetail, undoBase?: EditTimeline) => void;
  applyLive?: (detail: CandidateDetail) => void;
}) {
  const optionsRef = useRef(options);
  optionsRef.current = options;
  const locked = useRef(false);
  const baseline = useRef("");
  const preTurnTimeline = useRef<EditTimeline | undefined>(undefined);
  const lastLiveTimeline = useRef<EditTimeline | undefined>(undefined);
  const hadLiveSync = useRef(false);
  const seqRef = useRef(0);
  const liveInFlight = useRef(false);
  const fadeTimer = useRef<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activity, setActivity] = useState<EditorAgentActivity | null>(null);
  const [pulseTarget, setPulseTarget] = useState<{ target: EditorAgentTarget; seq: number } | null>(null);
  const pendingContext = useRef<EditorChatContext | undefined>(undefined);

  useEffect(() => () => {
    if (fadeTimer.current !== null) window.clearTimeout(fadeTimer.current);
  }, []);

  const clearFadeTimer = () => {
    if (fadeTimer.current !== null) {
      window.clearTimeout(fadeTimer.current);
      fadeTimer.current = null;
    }
  };

  const beforeSend = useCallback(async (profileId: string): Promise<EditorChatContext | undefined> => {
    const first = optionsRef.current.snapshot();
    if (!first) return undefined;
    if (locked.current) throw new Error("Wait for the current AI edit to finish first.");
    if (first.candidate.profileId !== profileId) throw new Error("Choose a chat for this clip’s show before sending an edit.");
    if (pendingContext.current) throw new Error("Load the saved AI changes before starting another edit.");
    clearFadeTimer();
    // Prevent manual edits immediately, including during the initial save.
    locked.current = true;
    setBusy(true);
    setError(null);
    try {
      const savedRevision = await optionsRef.current.save();
      const saved = optionsRef.current.snapshot();
      if (!saved || saved.candidate.id !== first.candidate.id) throw new Error("The open clip changed. Send again from the clip you want to edit.");
      const detail = await optionsRef.current.read(saved.candidate.id);
      if (!detail.timelineRevision) throw new Error("Could not read the saved clip revision. Try again.");
      if (detail.timelineRevision !== savedRevision) throw new Error("This clip changed elsewhere. Reopen its latest saved version before asking the AI to edit it.");
      const latest = optionsRef.current.snapshot();
      if (latest?.candidate.id !== saved.candidate.id || JSON.stringify(latest.timeline) !== JSON.stringify(saved.timeline)) throw new Error("The clip changed while preparing the AI edit. Your changes were kept; try again.");
      baseline.current = JSON.stringify(saved.timeline);
      preTurnTimeline.current = saved.timeline;
      lastLiveTimeline.current = saved.timeline;
      hadLiveSync.current = false;
      const context = {
        candidate_id: saved.candidate.id,
        expected_revision: detail.timelineRevision,
        source_time: saved.sourceTime,
        clip_time: saved.clipTime,
        selected_scene_ids: saved.sceneIds,
      };
      pendingContext.current = context;
      setActivity({
        tool: "thinking",
        label: "Reading your clip…",
        target: "preview",
        phase: "working",
        seq: ++seqRef.current,
      });
      return context;
    } catch (reason) {
      locked.current = false;
      setBusy(false);
      setActivity(null);
      throw reason;
    }
  }, []);

  const syncLive = useCallback(async (context?: EditorChatContext, toolName = "update_clip_timeline") => {
    if (!context || context !== pendingContext.current || !locked.current || liveInFlight.current) return;
    const reader = optionsRef.current.readLive ?? optionsRef.current.read;
    const liveApply = optionsRef.current.applyLive;
    if (!liveApply) return;
    liveInFlight.current = true;
    try {
      const detail = await reader(context.candidate_id);
      if (context !== pendingContext.current) return;
      const current = optionsRef.current.snapshot();
      if (!current || current.candidate.id !== context.candidate_id) return;
      if (JSON.stringify(current.timeline) !== baseline.current) return;
      const nextSerialized = JSON.stringify(detail.timeline);
      if (nextSerialized === baseline.current) return;
      const prevTimeline = lastLiveTimeline.current ?? current.timeline;
      const changedTarget = detectChangedTarget(prevTimeline, detail.timeline);
      baseline.current = nextSerialized;
      lastLiveTimeline.current = detail.timeline;
      hadLiveSync.current = true;
      liveApply(detail);
      const seq = ++seqRef.current;
      setPulseTarget({ target: changedTarget, seq });
      setActivity({
        tool: toolName,
        label: changedTarget === "preview"
          ? "Updated framing"
          : changedTarget === "transcript"
            ? "Updated captions"
            : "Updated timeline",
        target: changedTarget,
        phase: "applied",
        seq,
      });
    } catch {
      // Live mid-turn preview refresh is best-effort; final complete() guarantees consistency.
    } finally {
      liveInFlight.current = false;
    }
  }, []);

  const reportTool = useCallback((toolName: string, phase: "start" | "done", context?: EditorChatContext) => {
    if (!context || context !== pendingContext.current) return;
    clearFadeTimer();
    const mapped = activityForTool(toolName);
    if (phase === "start") {
      setActivity({
        tool: toolName,
        label: mapped.label,
        target: mapped.target,
        phase: "working",
        seq: ++seqRef.current,
      });
      return;
    }
    if (LIVE_SYNC_TOOLS.has(toolName)) {
      void syncLive(context, toolName);
    }
  }, [syncLive]);

  const complete = useCallback(async (context?: EditorChatContext) => {
    if (!context || context !== pendingContext.current) return;
    try {
      const detail = await optionsRef.current.read(context.candidate_id);
      const current = optionsRef.current.snapshot();
      if (current?.candidate.id === context.candidate_id) {
        if (JSON.stringify(current.timeline) !== baseline.current) {
          throw new Error("Your local edit changed while AI was working. It has been kept—do not refresh. Review Versions before replacing either edit.");
        }
        const before = preTurnTimeline.current;
        const hadLiveOrFinalChange = before && JSON.stringify(before) !== JSON.stringify(detail.timeline);
        if (hadLiveOrFinalChange && lastLiveTimeline.current && JSON.stringify(lastLiveTimeline.current) !== JSON.stringify(detail.timeline)) {
          const changedTarget = detectChangedTarget(lastLiveTimeline.current, detail.timeline);
          setPulseTarget({ target: changedTarget, seq: ++seqRef.current });
        }
        if (hadLiveSync.current && before) {
          optionsRef.current.apply(detail, before);
        } else {
          optionsRef.current.apply(detail);
        }
        if (hadLiveOrFinalChange) {
          const finalTarget = detectChangedTarget(before, detail.timeline);
          setActivity({
            tool: "done",
            label: "Edits applied",
            target: finalTarget,
            phase: "applied",
            seq: ++seqRef.current,
          });
          clearFadeTimer();
          fadeTimer.current = window.setTimeout(() => {
            setActivity(null);
            setPulseTarget(null);
          }, 1200);
        } else {
          setActivity(null);
          setPulseTarget(null);
        }
      } else {
        setActivity(null);
        setPulseTarget(null);
      }
      pendingContext.current = undefined;
      preTurnTimeline.current = undefined;
      lastLiveTimeline.current = undefined;
      hadLiveSync.current = false;
      setError(null);
      locked.current = false;
      setBusy(false);
    } catch (reason) {
      // Stay read-only until a successful retry: writing against the old
      // revision after a disconnected stream would hide a saved agent edit.
      setError(reason instanceof Error ? reason.message : "Could not load the AI changes. Retry loading them.");
      setBusy(false);
      setActivity(null);
    }
  }, []);

  const retry = useCallback(() => complete(pendingContext.current), [complete]);
  return { beforeSend, complete, retry, reportTool, syncLive, locked, busy, error, activity, pulseTarget };
}
