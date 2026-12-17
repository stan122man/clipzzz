import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";
import type { CaptionStyle } from "../types";
import { captionWordMotion, captionSlideLeft } from "./captionMotion";
import { videoSourceTime } from "./playbackMedia";

/** Source seconds -> clip-output seconds (cuts removed), plus the export frame rate. */
export type CaptionMotionClock = { cardStart: number; outputTime: (t: number) => number; fps: number };

/** Update just a few glyph layers per video frame, not the whole editor. */
export function useCaptionMotion(ref: RefObject<HTMLDivElement | null>, videoRef: RefObject<HTMLVideoElement | null>, style: CaptionStyle, time: number, playing: boolean, cardKey: string, clock?: CaptionMotionClock) {
  const clockRef = useRef(clock);
  clockRef.current = clock;
  const styleRef = useRef(style);
  styleRef.current = style;
  const paint = (at: number) => {
    const activeStyle = styleRef.current;
    const activeClock = clockRef.current;
    const output = activeClock?.outputTime ?? ((t: number) => t);
    const fps = activeClock?.fps ?? 30;
    const now = output(at);
    if (ref.current) {
      const offset = activeStyle.animation === "slide_left" && activeClock ? captionSlideLeft(activeStyle.animationDurationMs, output(activeClock.cardStart), now, fps) : 0;
      ref.current.style.transform = `translateY(-100%) translateX(${offset}cqw)`;
    }
    ref.current?.querySelectorAll<HTMLElement>("[data-caption-start]").forEach(node => {
      const motion = captionWordMotion(activeStyle, output(Number(node.dataset.captionStart)), output(Number(node.dataset.captionEnd)), now, fps);
      node.style.transform = `scale(${motion.scale})`;
      node.style.opacity = String(motion.opacity);
    });
  };
  useLayoutEffect(() => { paint(playing && videoRef.current ? videoSourceTime(videoRef.current) : time); }, [style, time, playing, cardKey]);
  const animates = ["pop", "fade", "slide_left"].includes(style.animation);
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !playing || !animates) return;
    let frame: number | undefined, raf: number | undefined, cancelled = false;
    const next = () => {
      if (cancelled) return;
      if (typeof video.requestVideoFrameCallback === "function") frame = video.requestVideoFrameCallback((_now, metadata) => { paint(videoSourceTime(video, metadata.mediaTime)); next(); });
      else raf = requestAnimationFrame(() => { paint(videoSourceTime(video)); next(); });
    };
    next();
    return () => { cancelled = true; if (frame !== undefined) video.cancelVideoFrameCallback?.(frame); if (raf !== undefined) cancelAnimationFrame(raf); };
  }, [animates, playing, videoRef]);
}
