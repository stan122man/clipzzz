import { useEffect, useRef, useState, type RefObject } from "react";
import { Activity, LoaderCircle, VolumeX, Zap } from "lucide-react";
import { api } from "../api";
import type { ProcessingJob } from "../types";
import "./PlaybackHealth.css";

type PlaybackInfo = { optimized: boolean; proxy_ready: boolean; audio_playable?: boolean; audio_codec?: string; media_url: string; message: string };

/** The original's sound cannot play here (e.g. Dolby EAC3) and no preview copy with sound exists yet. */
function silentOriginal(info?: PlaybackInfo) { return Boolean(info && !info.proxy_ready && info.audio_playable === false); }

export function PlaybackHealth({ sourceId, mediaUrl, videoRef, onMediaReady, preparedActive = false }: { sourceId: string; mediaUrl: string; videoRef: RefObject<HTMLVideoElement | null>; onMediaReady?: (url: string) => void; preparedActive?: boolean }) {
  const [info, setInfo] = useState<PlaybackInfo>();
  const [job, setJob] = useState<ProcessingJob>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stats, setStats] = useState({ seek: 0, dropped: 0, frames: 0, waiting: false, available: false, seeks: 0, maxSeek: 0, waits: 0, maxWait: 0, longTasks: 0, maxTask: 0 });
  const [details, setDetails] = useState(false);
  const ready = useRef(onMediaReady);
  ready.current = onMediaReady;
  const detailsRef = useRef(details);
  detailsRef.current = details;
  const autoStarted = useRef(false);
  const pauseSwapRef = useRef<{ video: HTMLVideoElement; handler: () => void } | null>(null);
  const clearPauseSwap = () => {
    const swap = pauseSwapRef.current;
    if (!swap) return;
    pauseSwapRef.current = null;
    swap.video.removeEventListener("pause", swap.handler);
  };
  useEffect(() => () => clearPauseSwap(), [sourceId]);
  useEffect(() => {
    let live = true;
    api.playbackInfo(sourceId).then(value => { if (live) setInfo(value); }).catch(() => { /* status is optional; playback still works */ });
    return () => { live = false; };
  }, [sourceId, mediaUrl]);

  // Without a preview copy a Dolby-sound episode plays as silent picture, so
  // build the copy as soon as it is opened. An already running build for this
  // source is returned rather than duplicated; if it cannot start (another job
  // owns the source) the manual button below stays available.
  useEffect(() => {
    if (!silentOriginal(info) || autoStarted.current) return;
    autoStarted.current = true;
    let live = true;
    api.createSourceProxy(sourceId).then(next => { if (live) setJob(next); }).catch(() => undefined);
    return () => { live = false; };
  }, [info, sourceId]);

  useEffect(() => {
    if (!job || !["queued", "running", "paused"].includes(job.status)) return;
    let live = true;
    let timer = 0;
    const poll = async () => {
      try {
        const next = await api.job(job.id);
        if (!live) return;
        if (next.status === "completed") {
          const value = await api.playbackInfo(sourceId);
          if (!live) return;
          setInfo(value); setJob(next);
          // Swap to the new copy without cutting off what is playing.
          const video = videoRef.current;
          if (!video || video.paused) ready.current?.(value.media_url);
          else {
            clearPauseSwap();
            const handler = () => { pauseSwapRef.current = null; ready.current?.(value.media_url); };
            pauseSwapRef.current = { video, handler };
            video.addEventListener("pause", handler, { once: true });
          }
          return;
        }
        if (["failed", "cancelled"].includes(next.status)) { setError(next.error || "Preview preparation stopped. Your existing preview is unchanged."); setJob(next); return; }
        setJob(next);
      } catch (e) { if (live) setError(e instanceof Error ? e.message : "Could not check preview preparation."); }
      if (live) timer = window.setTimeout(poll, document.hidden ? 10000 : 2000);
    };
    timer = window.setTimeout(poll, 1000);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [job?.id, job?.status, sourceId, videoRef]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    let start: number | null = null;
    let seeks = 0; let maxSeek = 0; let waits = 0; let waitStart: number | null = null; let maxWait = 0;
    let longTasks = 0; let maxTask = 0;
    const observer = typeof PerformanceObserver !== "undefined" && PerformanceObserver.supportedEntryTypes?.includes("longtask")
      ? new PerformanceObserver(list => { for (const entry of list.getEntries()) { longTasks++; maxTask = Math.max(maxTask, Math.round(entry.duration)); } }) : undefined;
    observer?.observe({ type: "longtask" });
    let seek = 0;
    let waiting = false;
    const initial = video.getVideoPlaybackQuality?.();
    const seeking = () => { start = performance.now(); seeks++; };
    const seeked = () => { if (start !== null) seek = Math.round(performance.now() - start); maxSeek = Math.max(maxSeek, seek); start = null; };
    const stalled = () => { if (waitStart === null) { waits++; waitStart = performance.now(); } waiting = true; };
    const playing = () => { if (waitStart !== null) maxWait = Math.max(maxWait, Math.round(performance.now() - waitStart)); waitStart = null; waiting = false; };
    const update = () => {
      if (document.hidden) return;
      const quality = video.getVideoPlaybackQuality?.();
      const next = { seek, waiting, seeks, maxSeek, waits, longTasks, maxTask, maxWait: Math.max(maxWait, waitStart === null ? 0 : Math.round(performance.now() - waitStart)), available: Boolean(quality), dropped: Math.max(0, (quality?.droppedVideoFrames ?? 0) - (initial?.droppedVideoFrames ?? 0)), frames: Math.max(0, (quality?.totalVideoFrames ?? 0) - (initial?.totalVideoFrames ?? 0)) };
      setStats((prev) => {
        if (!detailsRef.current && prev.waiting === next.waiting) return prev;
        return next;
      });
    };
    video.addEventListener("seeking", seeking); video.addEventListener("seeked", seeked);
    video.addEventListener("waiting", stalled); video.addEventListener("playing", playing); video.addEventListener("pause", playing);
    const timer = window.setInterval(update, 1000);
    return () => { observer?.disconnect(); clearInterval(timer); video.removeEventListener("seeking", seeking); video.removeEventListener("seeked", seeked); video.removeEventListener("waiting", stalled); video.removeEventListener("playing", playing); video.removeEventListener("pause", playing); };
  }, [mediaUrl, videoRef]);

  const active = busy || Boolean(job && ["queued", "running", "paused"].includes(job.status));
  const optimize = async () => {
    videoRef.current?.pause();
    setBusy(true); setError("");
    try { setJob(await api.createSourceProxy(sourceId)); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not prepare preview."); }
    finally { setBusy(false); }
  };
  return <div className="playback-health">
    <div className="playback-health-row">
      <button aria-expanded={details} className="playback-diagnostics" onClick={() => setDetails(value => !value)} title="Playback diagnostics"><Activity size={13} />{stats.waiting ? "Buffering" : info?.optimized ? "Editing preview" : "Playback"}</button>
      {active ? <span className="playback-preparing"><LoaderCircle size={12} />{job?.message || job?.label || "Preparing preview"}<button onClick={() => job && void api.jobAction(job.id, "cancel").then(next => setJob(next ?? job)).catch(e => setError(String(e.message)))}>Cancel</button></span>
        : info && !info.optimized && <button className="playback-optimize" onClick={() => void optimize()} title="Prepare this episode’s seek-friendly 720p preview. Original footage and exports stay unchanged."><Zap size={12} />Optimise playback</button>}
    </div>
    {silentOriginal(info) && !preparedActive && <p className="playback-sound-notice" role="status"><VolumeX size={13} /><span><strong>No sound yet.</strong> This episode's {info?.audio_codec ? info.audio_codec.toUpperCase() : "original"} sound can't play in the editor. {active ? `Building a preview copy with sound${job?.progress ? ` · ${Math.round(job.progress * 100)}%` : ""}…` : "Use Optimise playback to build a preview copy with sound."}</span></p>}
    {details && <div className="playback-details"><span>{info?.message ?? "Measuring browser playback"}</span><span>Last seek: {stats.seek || "—"} ms · {stats.available ? `Decoder dropped: ${stats.dropped}/${stats.frames} frames` : "Decoder counters unavailable"}</span><span>Seeks: {stats.seeks} · Longest seek: {stats.maxSeek} ms · Buffer waits: {stats.waits} · Longest wait: {stats.maxWait} ms</span><span>UI long tasks: {stats.longTasks} · Longest UI task: {stats.maxTask} ms</span><small>Decoder counters are not a full smoothness score. Preparation uses local CPU/GPU; let it finish before judging playback.</small></div>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
