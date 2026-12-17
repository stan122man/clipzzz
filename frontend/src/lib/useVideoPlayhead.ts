import { videoSourceTime } from "./playbackMedia";
import { useEffect, type RefObject } from "react";
import type { EditTimeline } from "../types";
import { sourceTimeToClipTime } from "./timeline";

/** Paint only the two playhead markers. React continues at its normal UI rate. */
export function useVideoPlayhead(root: RefObject<HTMLElement | null>, videoRef: RefObject<HTMLVideoElement | null> | undefined, timeline: EditTimeline, duration: number, playing: boolean) {
  useEffect(() => {
    const video = videoRef?.current;
    const element = root.current;
    if (!video || !element || !playing) return;
    const markers = element.querySelectorAll<HTMLElement>(".playhead, .playhead-grip");
    let frame = 0;
    const draw = () => {
      const percent = Math.max(0, Math.min(100, sourceTimeToClipTime(timeline, videoSourceTime(video)) / Math.max(.001, duration) * 100));
      for (const marker of markers) marker.style.left = `${percent}%`;
      if (!video.paused) frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [duration, playing, root, timeline, videoRef]);
}
