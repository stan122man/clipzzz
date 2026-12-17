import type { CaptionStyle, CaptionWord } from "../types";

// Bridge only conversational micro-gaps; real silence still clears in 150ms.
export const CAPTION_MICRO_GAP_SECONDS = .25;
// Opus slides each card in from 20px right of centre on a 720px canvas.
export const CAPTION_SLIDE_DISTANCE = 2.8;
export function captionHighlightEnd(word: CaptionWord, nextStart?: number): number {
  return nextStart !== undefined && nextStart >= word.end && nextStart - word.end <= CAPTION_MICRO_GAP_SECONDS + 1e-6 ? nextStart : word.end;
}
export function captionDisplayEnd(word: CaptionWord, nextStart?: number): number {
  return Math.min(nextStart ?? Infinity, Math.max(word.end + .15, captionHighlightEnd(word, nextStart)));
}

/** First export frame showing a word/card; ASS event times are centiseconds. */
export function captionFrameStart(time: number, fps: number): number {
  return Math.ceil(Math.round(Math.max(0, time) * 100) / 100 * fps - 1e-6) / fps;
}

/**
 * Same linear, frame-aligned steps as the export (caption_motion.py). Eased
 * curves read as a one-frame jump then a crawl at 25-30fps; Opus measures as
 * equal steps from the first frame the caption appears.
 */
export function captionMotionProgress(time: number, start: number, durationMs: number, fps: number): number {
  if (durationMs <= 0) return 1;
  return Math.max(0, Math.min(1, (time - captionFrameStart(start, fps)) * 1000 / durationMs));
}

/** The first visible fade frame already counts as a step, so it is never blank. */
export function captionFadeOpacity(time: number, start: number, durationMs: number, fps: number): number {
  if (durationMs <= 0) return 1;
  const frameMs = 1000 / fps;
  const elapsed = Math.max(0, time - captionFrameStart(start, fps)) * 1000;
  return Math.max(0, Math.min(1, (elapsed + frameMs) / (durationMs + frameMs)));
}

/** Times are clip-output seconds. A word finishes its entrance after the next word starts. */
export function captionWordMotion(style: Pick<CaptionStyle, "animation" | "animationDurationMs" | "animationIntensity">, start: number, end: number, time: number, fps: number) {
  if (time < start) return { scale: 1, opacity: 0 };
  if (style.animation === "pop") {
    return { scale: 1 + (style.animationIntensity - 1) * (1 - captionMotionProgress(time, start, style.animationDurationMs, fps)), opacity: 1 };
  }
  if (style.animation === "fade") {
    // Fades still finish inside half the spoken word so fast speech stays readable.
    const duration = Math.min(style.animationDurationMs, Math.max(0, (end - start) * 500));
    return { scale: 1, opacity: captionFadeOpacity(time, start, duration, fps) };
  }
  return { scale: 1, opacity: 1 };
}

export function activeCaptionWordId(words: CaptionWord[], time: number, nextStarts?: Map<string, number>): string | undefined {
  const last = words.at(-1);
  return last && time >= last.start && time < captionHighlightEnd(last, nextStarts?.get(last.id)) ? last.id : undefined;
}

/** Card entrance in canvas-width percent. Never restarts on each word reveal. */
export function captionSlideLeft(durationMs: number, start: number, time: number, fps: number): number {
  return CAPTION_SLIDE_DISTANCE * (1 - captionMotionProgress(time, start, durationMs, fps));
}
