import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { normalizeCandidateDetail } from "../api";
import { createDefaultTimeline } from "../lib/timeline";
import {
  SLOW_ZOOM_SPEEDS, describeSlowZoomSpeed, fullPictureStackTop, setSceneSlowZoom, setStackTop, slowZoomAtTime, slowZoomPanels,
  stackTopOf, stackTopPixels,
} from "../lib/slowZoom";
import { SlowZoomControls } from "./SlowZoom";

const clip = { ...createDefaultTimeline(0, 10, []), camera_scenes: [{ id: "a", start: 0, end: 10, crop: { x: .5, y: .5, zoom: 1 } }] };
const zoomed = (change = {}) => setSceneSlowZoom(clip, "a", { enabled: true, amount: 1.4, ...change });

describe("slow zoom speed", () => {
  it("spreads over the whole chunk at the normal speed, exactly as before", () => {
    expect(slowZoomAtTime(zoomed(), 5).scale).toBeCloseTo(1.2);
    expect(slowZoomAtTime(zoomed(), 9.999).scale).toBeCloseTo(1.4, 3);
    expect(slowZoomAtTime(zoomed({ speed: 1 }), 5).scale).toBe(slowZoomAtTime(zoomed(), 5).scale);
  });

  it("reaches full zoom early and holds when faster; is still short of it at the cut when slower", () => {
    const fast = zoomed({ speed: 2 });
    expect(slowZoomAtTime(fast, 2.5).scale).toBeCloseTo(1.2);       // half-way to full after a quarter of the chunk
    expect(slowZoomAtTime(fast, 5).scale).toBeCloseTo(1.4);         // full zoom at the half-way point
    expect(slowZoomAtTime(fast, 9).scale).toBeCloseTo(1.4);         // and it stays there
    const slow = zoomed({ speed: .5 });
    expect(slowZoomAtTime(slow, 5).scale).toBeLessThan(slowZoomAtTime(zoomed(), 5).scale);
    expect(slowZoomAtTime(slow, 9.999).scale).toBeCloseTo(1.2, 3);  // only half the zoom by the end
    expect(slowZoomAtTime(zoomed({ speed: 99 }), 2.5).scale).toBeCloseTo(1.4);   // an out-of-range value is capped at 4x
  });

  it("has a speed slider that saves the chosen speed on that chunk only", () => {
    const commit = vi.fn();
    render(<SlowZoomControls timeline={zoomed()} time={1} selectedIds={["a"]} onCommit={commit} onPick={() => {}} picking={false} onCancel={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /Slow zoom/ }));
    const slider = screen.getByLabelText("Slow zoom speed") as HTMLInputElement;
    expect(SLOW_ZOOM_SPEEDS[Number(slider.value)]).toBe(1);
    expect(screen.getByText(describeSlowZoomSpeed(1))).toBeInTheDocument();
    fireEvent.change(slider, { target: { value: String(SLOW_ZOOM_SPEEDS.indexOf(2)) } });
    expect(commit.mock.calls[0][0].camera_scenes[0].slow_zoom).toMatchObject({ enabled: true, amount: 1.4, speed: 2 });
    expect(describeSlowZoomSpeed(2)).toContain("50%");
    expect(describeSlowZoomSpeed(.5)).toContain("Slower");
  });

  it("survives loading a saved clip", () => {
    const load = (timeline: object) => normalizeCandidateDetail({ id: "clip", start: 0, end: 10, timeline }).timeline;
    const loaded = load({ ...zoomed({ speed: 3 }), stack_top: .3 });
    expect(loaded.camera_scenes?.[0].slow_zoom?.speed).toBe(3);
    expect(loaded.stack_top).toBe(.3);
    const plain = load(zoomed());
    expect(plain.camera_scenes?.[0].slow_zoom).not.toHaveProperty("speed");
    expect(plain).not.toHaveProperty("stack_top");
  });
});

describe("Stacked top frame size", () => {
  it("is 24% unless the clip changed it, and stays inside its limits", () => {
    expect(stackTopOf(clip)).toBe(.24);
    expect(stackTopOf({ stack_top: .3 })).toBe(.3);
    expect(stackTopOf({ stack_top: 2 })).toBe(.45);
    expect(stackTopOf({ stack_top: 0 })).toBe(.12);
    expect(stackTopPixels(clip, 1920)).toBe(460);                    // the export's even pixel height
    expect(stackTopPixels({ stack_top: .3 }, 1920)).toBe(576);
  });

  it("saves a changed size and removes the setting again at the standard size", () => {
    const taller = setStackTop(clip, .316);
    expect(taller.stack_top).toBe(.316);
    expect(setStackTop(taller, .24)).not.toHaveProperty("stack_top");
    expect(setStackTop(clip, 9).stack_top).toBe(.45);
    expect(clip).not.toHaveProperty("stack_top");                   // the original is never changed in place
  });

  it("can size the top frame to show the whole picture", () => {
    const whole = fullPictureStackTop(16 / 9, 1080 / 1920);
    expect(whole).toBeCloseTo(.316, 3);
    // Never taller than the picture itself: nothing is cropped off its sides.
    expect(stackTopPixels({ stack_top: whole }, 1920)).toBeLessThanOrEqual(1080 / (16 / 9));
    expect(fullPictureStackTop(4 / 3, 1080 / 1920)).toBeCloseTo(.421, 3);
    expect(fullPictureStackTop(1, 1080 / 1920)).toBe(.45);          // a square picture hits the limit
  });

  it("moves the zoom panels with the top frame", () => {
    expect(slowZoomPanels("show_stack").map((panel) => [panel.target, panel.top, panel.height])).toEqual([["secondary", 0, 24], ["primary", 24, 76]]);
    const moved = slowZoomPanels("show_stack", .3);
    expect(moved[0]).toMatchObject({ target: "secondary", top: 0, height: 30 });
    expect(moved[1]).toMatchObject({ target: "primary", top: 30, height: 70 });
    expect(slowZoomPanels("split_50_50", .3)[0].height).toBe(50);   // other layouts are untouched
  });
});
