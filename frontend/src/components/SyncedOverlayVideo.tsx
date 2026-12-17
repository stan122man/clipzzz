import { useEffect, useRef, type RefObject, type VideoHTMLAttributes } from "react";
import { connectOverlayPlayback } from "../lib/overlayPlayback";

export function SyncedOverlayVideo({ masterRef, currentTime, playing, start, assetStart = 0, ...props }:
  VideoHTMLAttributes<HTMLVideoElement> & {
    masterRef: RefObject<HTMLVideoElement | null>; currentTime: number; playing: boolean; start: number; assetStart?: number;
  }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const pausedTime = useRef(currentTime);
  pausedTime.current = currentTime;
  const controller = useRef<ReturnType<typeof connectOverlayPlayback> | null>(null);
  useEffect(() => {
    const video = videoRef.current;
    const master = masterRef.current;
    if (!video || !master) return;
    const playback = connectOverlayPlayback(video, master, { start, assetStart, playing, pausedTime: () => pausedTime.current });
    controller.current = playback;
    return () => { playback.dispose(); controller.current = null; };
  }, [masterRef, props.src, start, assetStart, playing]);
  useEffect(() => { if (!playing) controller.current?.sync(); }, [currentTime, playing]);
  return <video {...props} muted playsInline preload="auto" ref={videoRef} />;
}
