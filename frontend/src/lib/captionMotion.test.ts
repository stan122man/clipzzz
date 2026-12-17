import { describe, expect, it } from "vitest";
import { captionSlideLeft, activeCaptionWordId, captionFrameStart, captionMotionProgress, captionWordMotion } from "./captionMotion";
const style = { animation: "pop" as const, animationDurationMs: 120, animationIntensity: 1.1 };
describe("speech-clock caption motion", () => {
  it("slides a card in with Opus's equal frame steps, not a jump then a crawl", () => {
    // Opus at 25fps: 20px of 720 -> 13 -> 6.5 -> 0 on consecutive frames.
    expect([1, 1.04, 1.08, 1.12, 1.5].map(t => +captionSlideLeft(120, 1, t, 25).toFixed(4))).toEqual([2.8, 1.8667, .9333, 0, 0]);
    // Short first words no longer squash the entrance into one frame.
    expect(captionSlideLeft(120, 1, 1.04, 25)).toBeGreaterThan(1.8);
    expect(captionWordMotion({ ...style, animation: "slide_left" }, 1, 2, .999, 25).opacity).toBe(0);
  });
  it("starts every entrance on the first frame that shows it", () => {
    expect(captionFrameStart(1.01, 25)).toBeCloseTo(1.04);
    expect(captionFrameStart(1.04, 25)).toBeCloseTo(1.04);
    // A word starting between frames still shows its full first step.
    expect(captionSlideLeft(120, 1.01, 1.04, 25)).toBeCloseTo(2.8);
    expect([0, 40, 80, 120].map(ms => +captionMotionProgress(1 + ms / 1000, 1, 120, 25).toFixed(4))).toEqual([0, .3333, .6667, 1]);
  });
  it("pops in even steps and finishes after the next word instead of snapping", () => {
    expect(captionWordMotion(style, 1, 2, 1, 25).scale).toBeCloseTo(1.1);
    expect(captionWordMotion(style, 1, 2, 1.04, 25).scale).toBeCloseTo(1.0667);
    expect(captionWordMotion(style, 1, 1.04, 1.08, 25).scale).toBeCloseTo(1.0333);
    expect(captionWordMotion(style, 1, 1.04, .999, 25).opacity).toBe(0);
    expect(captionWordMotion(style, 1, 2, 1.5, 25).scale).toBe(1);
  });
  it("never shows a blank first fade frame and keeps fast words readable", () => {
    const fade = { ...style, animation: "fade" as const };
    expect([1, 1.04, 1.08, 1.12].map(t => +captionWordMotion(fade, 1, 2, t, 25).opacity.toFixed(4))).toEqual([.25, .5, .75, 1]);
    // 160ms word: fade capped at 80ms -> 1/3, 2/3, full.
    expect(captionWordMotion(fade, 1, 1.16, 1, 25).opacity).toBeCloseTo(1 / 3);
    expect(captionWordMotion(fade, 1, 1.16, 1.08, 25).opacity).toBe(1);
  });
  it("only highlights the newest word when source timings overlap", () => {
    const words = [{ id: "a", text: "old", start: 1, end: 1.5, originalText: "old" }, { id: "b", text: "new", start: 1.2, end: 1.3, originalText: "new" }];
    expect(activeCaptionWordId(words, 1.25)).toBe("b");
    expect(activeCaptionWordId(words, 1.35)).toBeUndefined();
  });
  it("holds highlight through micro-gaps but not real silence", () => {
    const word = { id: "a", text: "Hello", originalText: "Hello", start: 1, end: 1.2 };
    expect(activeCaptionWordId([word], 1.39, new Map([["a", 1.42]]))).toBe("a");
    expect(activeCaptionWordId([word], 1.39, new Map([["a", 3]]))).toBeUndefined();
    expect(captionWordMotion({ ...style, animation: "none" }, 1, 1.2, 1.05, 25)).toEqual({ scale: 1, opacity: 1 });
    expect(captionWordMotion({ ...style, animation: "fade", animationDurationMs: 1000 }, 1, 1.08, 1.04, 25).opacity).toBe(1);
  });
});
