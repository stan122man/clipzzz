import { useEffect, useState } from "react";
import { isVideoBroll } from "../lib/brollEditing";
import { MAX_MEDIA_SIZE, mediaPosition } from "../lib/brollGeometry";
import { clamp } from "../lib/timeline";
import type { TimelineOverlay } from "../types";

export function BrollGeometryControls({ overlay, canvasRatio, onChange }: {
  overlay: TimelineOverlay;
  canvasRatio: number;
  onChange: (patch: Partial<TimelineOverlay>) => void;
}) {
  const [natural, setNatural] = useState<{ asset: string; ratio: number }>();
  const { asset, height } = overlay;
  const automatic = height === undefined;
  const video = isVideoBroll(overlay);
  useEffect(() => {
    if (!automatic) return;
    const media = video ? document.createElement("video") : new Image();
    const readSize = () => {
      const ratio = media instanceof HTMLVideoElement ? media.videoWidth / media.videoHeight : media.naturalWidth / media.naturalHeight;
      if (Number.isFinite(ratio) && ratio > 0) setNatural({ asset, ratio });
    };
    const ready = video ? "loadedmetadata" : "load";
    media.addEventListener(ready, readSize);
    if (media instanceof HTMLVideoElement) media.preload = "metadata";
    media.src = `/api/broll/${encodeURIComponent(asset.split(/[\\/]/).at(-1) ?? asset)}`;
    return () => {
      media.removeEventListener(ready, readSize);
      media.removeAttribute("src");
      if (media instanceof HTMLVideoElement) media.load();
    };
  }, [asset, automatic, video]);

  const width = overlay.width ?? 75;
  const autoHeight = natural?.asset === asset ? clamp(width * canvasRatio / natural.ratio, 1, MAX_MEDIA_SIZE) : undefined;
  const currentHeight = height ?? autoHeight;
  const x = overlay.x ?? 12.5;
  const y = overlay.y ?? 15;
  const slider = (label: string, value: number, min: number, max: number, update: (value: number) => void, display = `${Math.round(value)}%`) =>
    <label className="media-geometry-control"><small>{label}</small>
      <input aria-label={`${label} ${asset}`} type="range" min={min} max={max} step="1" value={value} onChange={event => update(Number(event.target.value))} />
      <output>{display}</output>
    </label>;
  return <>
    <small className="media-geometry-help">Drag the media to move it. Drag an edge or corner to stretch it.</small>
    {slider("Width", width, 1, MAX_MEDIA_SIZE, newWidth => onChange({
      width: newWidth, height: currentHeight, x: mediaPosition(x, newWidth), y: mediaPosition(y, currentHeight ?? MAX_MEDIA_SIZE),
    }))}
    {slider("Height", currentHeight ?? 75, 1, MAX_MEDIA_SIZE, newHeight => onChange({ height: newHeight, y: mediaPosition(y, newHeight) }),
      currentHeight === undefined ? "Auto" : undefined)}
    {slider("Horizontal", x, 1 - width, 99, next => onChange({ x: next }))}
    {slider("Vertical", y, 1 - (currentHeight ?? MAX_MEDIA_SIZE), 99, next => onChange({ y: next }))}
  </>;
}
