import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { Crosshair, ZoomIn } from "lucide-react";
import type { EditTimeline } from "../types";
import { cameraSceneAtTime, effectiveCameraScenes } from "../lib/timeline";
import { DEFAULT_SLOW_ZOOM, SLOW_ZOOM_SPEEDS, describeSlowZoomSpeed, setSceneSlowZoom, slowZoomAtTime, slowZoomSpeed, stackTopOf, supportsSlowZoom, slowZoomPanels, slowZoomTarget, type SlowZoomTarget } from "../lib/slowZoom";
import { videoSourceTime } from "../lib/playbackMedia";
import "./SlowZoom.css";

export function SlowZoomControls({ timeline, time, selectedIds, onCommit, onPick, picking, onCancel }: {
  timeline: EditTimeline; time: number; selectedIds: string[]; onCommit: (t: EditTimeline) => void;
  onPick: (id: string, start: number) => void; picking: boolean; onCancel: () => void;
}) {
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLDivElement>(null);
  const [menuStyle, setMenuStyle] = useState<CSSProperties>({});
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const r = anchor.current?.getBoundingClientRect();
      if (!r) return;
      const below = window.innerHeight - r.bottom - 20;
      const above = r.top - 20;
      const upwards = below < 240 && above > below;
      setMenuStyle({ position: "fixed", right: "auto", width: Math.min(300, window.innerWidth - 24),
        left: Math.max(12, Math.min(r.right - 300, window.innerWidth - 312)),
        top: upwards ? "auto" : r.bottom + 8, bottom: upwards ? window.innerHeight - r.top + 8 : "auto",
        maxHeight: Math.max(120, upwards ? above : below) });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open]);
  const scene = selectedIds.length === 1 ? effectiveCameraScenes(timeline).find(s => s.id === selectedIds[0]) : cameraSceneAtTime(timeline, time);
  const eligible = !!scene && selectedIds.length <= 1 && supportsSlowZoom(scene.layout ?? timeline.layout);
  const panels = slowZoomPanels(scene?.layout ?? timeline.layout, stackTopOf(timeline));
  const target = scene ? slowZoomTarget(scene, scene.layout ?? timeline.layout) : "all";
  const zoom = { ...DEFAULT_SLOW_ZOOM, ...scene?.slow_zoom };
  const speed = slowZoomSpeed(zoom);
  // The slider steps through a fixed list so each stop is a speed worth having.
  const speedStep = SLOW_ZOOM_SPEEDS.reduce((best, value, index) => Math.abs(value - speed) < Math.abs(SLOW_ZOOM_SPEEDS[best] - speed) ? index : best, 0);
  const update = (change: Partial<NonNullable<NonNullable<typeof scene>["slow_zoom"]>>) => { if (scene && eligible) onCommit(setSceneSlowZoom(timeline, scene.id, change)); };
  const zoomLabel = zoom.enabled && eligible ? "Slow zoom: ON" : "Slow zoom";
  return <div className="slow-zoom-control" ref={anchor}>
    <button
      aria-expanded={open}
      aria-label={zoomLabel}
      className={zoom.enabled && eligible ? "is-on" : ""}
      onClick={() => { setOpen(!open); onCancel(); }}
      title={zoomLabel}
      type="button"
    ><ZoomIn size={14}/><span>{zoomLabel}</span></button>
    {open && createPortal(<div style={menuStyle} className="slow-zoom-menu" role="dialog" aria-label="Chunk slow zoom">
      <strong>Slow zoom · this chunk only</strong>
      {!eligible ? <p>{selectedIds.length > 1 ? "Select just one chunk to set its zoom." : "Use Fill, Fit or a camera layout for this effect. Story split and original-format exports keep their layout unchanged."}</p> : <>
        <button type="button" role="switch" aria-checked={zoom.enabled} onClick={() => { update({ enabled: !zoom.enabled }); onCancel(); }}>{zoom.enabled ? "Turn off slow zoom" : "Turn on slow zoom"}</button>
        {panels.length > 0 && <label>Zoom this part<select aria-label="Zoom this part" value={target} onChange={e => { update({ target: e.target.value as SlowZoomTarget, x: .5, y: .5 }); onCancel(); }}>
          {panels.map(panel => <option key={panel.target} value={panel.target}>{panel.label}</option>)}
          <option value="all">Whole picture (all panels)</option>
        </select></label>}
        {scene?.tracking_target && ["all", "primary"].includes(target) && <button type="button" role="switch" aria-checked={zoom.follow_tracking !== false} onClick={() => update({follow_tracking: zoom.follow_tracking === false})}>Follow tracked face / point: {zoom.follow_tracking === false ? "OFF" : "ON"}</button>}
        <label>Zoom strength <strong>{Math.round((zoom.amount - 1) * 100)}%</strong><input aria-label="Slow zoom strength" type="range" min="5" max="60" step="5" value={Math.round((zoom.amount - 1) * 100)} onChange={e => update({ amount: 1 + Number(e.target.value) / 100 })}/></label>
        <label>Zoom speed <strong>{speed}×</strong><input aria-label="Slow zoom speed" type="range" min="0" max={SLOW_ZOOM_SPEEDS.length - 1} step="1" value={speedStep} onChange={e => update({ speed: SLOW_ZOOM_SPEEDS[Number(e.target.value)] })}/><small>{describeSlowZoomSpeed(speed)}</small></label>
        <button type="button" onClick={() => { if (picking) onCancel(); else { update({follow_tracking: false}); setOpen(false); onPick(scene!.id, scene!.start); } }}><Crosshair size={14}/>{picking ? "Cancel target selection" : "Pick face / point"}</button>
        <button type="button" onClick={() => update({ x: .5, y: .5, follow_tracking: false })}>Reset target to centre</button>
        <p>Choose a part, then pick a face or point inside it. Tracked subjects stay the zoom target by default. Picking a point switches to a fixed target. Text stays the same size.</p>
      </>}
      <button type="button" onClick={() => { setOpen(false); onCancel(); }}>Close zoom controls</button>
    </div>, document.body)}
  </div>;
}

export function SlowZoomFootage({ timeline, time, videoRef, playing, picking, children }: {
  timeline: EditTimeline; time: number; videoRef: RefObject<HTMLVideoElement | null>; playing: boolean; picking: boolean; children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const hasAnySlowZoom = Boolean(timeline.camera_scenes?.some((s) => s.slow_zoom?.enabled));
  const paint = (t: number) => {
    if (!ref.current) return;
    if (!hasAnySlowZoom) {
      if (ref.current.style.transform) {
        ref.current.style.transform = "";
        ref.current.style.transformOrigin = "";
      }
      for (const panel of ref.current.querySelectorAll<HTMLElement>("[data-slow-zoom-panel]")) {
        if (panel.style.transform) {
          panel.style.transform = "";
          panel.style.transformOrigin = "";
        }
      }
      return;
    }
    const zoom = picking ? { scale: 1, x: .5, y: .5 } : slowZoomAtTime(timeline, t);
    const scene = cameraSceneAtTime(timeline, t);
    const target = scene ? slowZoomTarget(scene, scene.layout ?? timeline.layout) : "all";
    ref.current.style.transform = `scale(${target === "all" ? zoom.scale : 1})`;
    ref.current.style.transformOrigin = `${zoom.x * 100}% ${zoom.y * 100}%`;
    for (const panel of ref.current.querySelectorAll<HTMLElement>("[data-slow-zoom-panel]")) {
      panel.style.transform = `scale(${target === panel.dataset.slowZoomPanel ? zoom.scale : 1})`;
      panel.style.transformOrigin = `${zoom.x * 100}% ${zoom.y * 100}%`;
    }
  };
  useLayoutEffect(() => { if (!playing || !hasAnySlowZoom) paint(time); }, [timeline, time, playing, picking, hasAnySlowZoom]);
  useEffect(() => {
    const video = videoRef.current;
    if (!playing || !video || !hasAnySlowZoom) return;
    let frame: number | undefined, raf: number | undefined;
    const next = () => {
      if (typeof video.requestVideoFrameCallback === "function") frame = video.requestVideoFrameCallback((_now, meta) => { paint(videoSourceTime(video, meta.mediaTime)); next(); });
      else raf = requestAnimationFrame(() => { paint(videoSourceTime(video)); next(); });
    };
    next();
    return () => { if (frame !== undefined) video.cancelVideoFrameCallback?.(frame); if (raf !== undefined) cancelAnimationFrame(raf); };
  }, [timeline, videoRef, playing, picking, hasAnySlowZoom]);
  return <div className="slow-zoom-footage" ref={ref}>{children}</div>;
}

export function SlowZoomPicker({ onPick, onCancel, style }: { style?: CSSProperties; onPick: (x: number, y: number) => void; onCancel: () => void }) {
  return <button style={style} className="slow-zoom-picker" type="button" autoFocus aria-label="Choose slow zoom target in picture" onDoubleClick={e => e.stopPropagation()}
    onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onCancel(); } }}
    onClick={e => {
      const r = e.currentTarget.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0 || e.detail === 0) { onPick(.5, .5); return; }
      onPick(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)));
    }}>
    <span><Crosshair size={18}/>Click a face or point<br/><small>Esc cancels · Enter selects centre</small></span>
  </button>;
}
