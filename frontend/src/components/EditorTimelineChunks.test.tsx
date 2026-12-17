import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail, EditTimeline } from "../types";
import { EditorTimeline } from "./EditorTimeline";

const crop = { x: .5, y: .5, zoom: 1 };
const base = createDefaultTimeline(0, 60, []);
const scenes = [
  { id: "one", start: 0, end: 20, crop },
  { id: "two", start: 20, end: 40, crop },
  { id: "three", start: 40, end: 60, crop },
];
const timeline: EditTimeline = { ...base, camera_scenes: scenes };
const candidate = {
  id: "clip", sourceId: "source", sourceName: "episode.mp4", title: "Clip", start: 0, end: 60, duration: 60,
  transcriptPreview: "", status: "reviewing", scores: { overall: 80 }, mediaUrl: "/proxy.mp4", sourceDuration: 100,
  words: [], segments: [], timeline,
} as unknown as CandidateDetail;

const rect = (left: number, top: number, width: number, height: number) => ({ x: left, y: top, left, top, width, height, right: left + width, bottom: top + height, toJSON: () => ({}) });

function mount(props: Partial<Parameters<typeof EditorTimeline>[0]> = {}) {
  const onSeek = vi.fn();
  const onCommitTimeline = vi.fn();
  const onSelectedSceneIdsChange = vi.fn();
  const defaults = {
    activeBoundary: "start" as const, candidate, currentTime: 0, onActiveBoundary: vi.fn(), onCommitTimeline, onExtendClip: vi.fn(),
    onPreviewTimeline: vi.fn(), onSeek, onSelectedSceneIdsChange, onTogglePlay: vi.fn(), playing: false, timeline,
  };
  const view = render(<EditorTimeline {...defaults} {...props} />);
  // The strip is 600px wide for a 60 second clip: 10px per second.
  const strip = screen.getByLabelText("Clip chunks");
  strip.getBoundingClientRect = vi.fn(() => rect(0, 0, 600, 94));
  for (const chunk of screen.getAllByRole("button", { name: /Clip chunk/ })) {
    chunk.setPointerCapture = vi.fn();
    const left = parseFloat(chunk.style.left.replace("min(", "")) * 6;
    chunk.getBoundingClientRect = vi.fn(() => rect(left, 0, parseFloat(chunk.style.width) * 6, 94));
  }
  return { ...view, onSeek, onCommitTimeline, onSelectedSceneIdsChange, defaults, strip };
}

const chunk = (number: number) => screen.getByRole("button", { name: new RegExp(`Clip chunk ${number},`) });

afterEach(() => vi.restoreAllMocks());

describe("chunk timeline", () => {
  it("goes to the clicked moment on a chunk's picture, not back to its start", () => {
    const view = mount();
    fireEvent.pointerDown(chunk(2), { button: 0, clientX: 330, clientY: 50, pointerId: 1 });
    fireEvent.pointerUp(chunk(2), { clientX: 330, clientY: 50, pointerId: 1 });
    expect(view.onSeek).toHaveBeenCalledTimes(1);
    expect(view.onSeek).toHaveBeenCalledWith(33);
    // The editor moves the playhead there in the same update.
    view.rerender(<EditorTimeline {...view.defaults} currentTime={33} />);
    expect(chunk(2)).toHaveAttribute("aria-pressed", "true");
  });

  it("still goes to the start of the chunk from its header", () => {
    const { onSeek } = mount();
    fireEvent.pointerDown(chunk(2), { button: 0, clientX: 330, clientY: 8, pointerId: 2 });
    fireEvent.pointerUp(chunk(2), { clientX: 330, clientY: 8, pointerId: 2 });
    expect(onSeek).toHaveBeenCalledWith(20.001);
  });

  it("lets the highlight follow the playhead so Delete removes what is lit up", () => {
    const view = mount();
    fireEvent.pointerDown(chunk(1), { button: 0, clientX: 50, clientY: 50, pointerId: 3 });
    fireEvent.pointerUp(chunk(1), { clientX: 50, clientY: 50, pointerId: 3 });
    expect(chunk(1)).toHaveAttribute("aria-pressed", "true");

    // The playhead moves on (scrub, word click, playback) into chunk three.
    view.rerender(<EditorTimeline {...view.defaults} currentTime={50} />);
    expect(chunk(1)).toHaveAttribute("aria-pressed", "false");
    expect(chunk(3)).toHaveAttribute("aria-pressed", "true");

    fireEvent.keyDown(window, { key: "Delete" });
    expect(view.onCommitTimeline).toHaveBeenCalledTimes(1);
    expect(view.onCommitTimeline.mock.calls[0][0].cuts).toEqual([expect.objectContaining({ start: 40, end: 60 })]);
  });

  it("keeps a deliberate multi-selection while the playhead moves", () => {
    const view = mount();
    fireEvent.pointerDown(chunk(1), { button: 0, clientX: 50, clientY: 50, pointerId: 4 });
    fireEvent.pointerUp(chunk(1), { clientX: 50, clientY: 50, pointerId: 4 });
    fireEvent.pointerDown(chunk(2), { button: 0, clientX: 250, clientY: 50, ctrlKey: true, pointerId: 5 });
    fireEvent.pointerUp(chunk(2), { clientX: 250, clientY: 50, pointerId: 5 });
    view.rerender(<EditorTimeline {...view.defaults} currentTime={50} />);
    expect(chunk(1)).toHaveAttribute("aria-pressed", "true");
    expect(chunk(2)).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("2 selected")).not.toBeInTheDocument();
  });

  it("after a delete, lands on the next chunk without leaving it armed for another delete", () => {
    const view = mount({ currentTime: 25 });
    fireEvent.keyDown(window, { key: "Delete" });
    expect(view.onCommitTimeline.mock.calls[0][0].cuts).toEqual([expect.objectContaining({ start: 20, end: 40 })]);
    expect(view.onSeek.mock.calls.at(-1)![0]).toBeCloseTo(40.001, 5);
    expect(view.onSelectedSceneIdsChange).not.toHaveBeenCalledWith(["three"]);
  });

  it("moves a chunk whole when dropped near another chunk's edge", () => {
    const view = mount();
    fireEvent.pointerDown(chunk(1), { button: 0, clientX: 50, clientY: 8, pointerId: 6 });
    // 2 seconds (20px) into chunk three: inside its magnetic edge.
    fireEvent.pointerMove(window, { clientX: 420, pointerId: 6 });
    expect(view.strip.querySelector(".clip-chunk-drop-marker")).toHaveStyle({ left: `${(40 / 60) * 100}%` });
    expect(view.strip.querySelector(".clip-chunk-drop-marker")).not.toHaveClass("is-split");
    fireEvent.pointerUp(chunk(1), { clientX: 420, pointerId: 6 });
    const committed = view.onCommitTimeline.mock.calls[0][0];
    expect(committed.scene_order).toEqual(["two", "one", "three"]);
    expect(committed.camera_scenes).toEqual(scenes);
  });

  it("marks a drop in the middle of a wide chunk as a split before it happens", () => {
    const view = mount();
    fireEvent.pointerDown(chunk(1), { button: 0, clientX: 50, clientY: 8, pointerId: 7 });
    fireEvent.pointerMove(window, { clientX: 500, pointerId: 7 });
    expect(view.strip.querySelector(".clip-chunk-drop-marker")).toHaveClass("is-split");
    expect(chunk(3)).toHaveClass("drop-split");
    expect(screen.getByText("Release to drop inside this chunk (it will be split)")).toBeInTheDocument();
    fireEvent.pointerUp(chunk(1), { clientX: 500, pointerId: 7 });
    const committed = view.onCommitTimeline.mock.calls[0][0];
    expect(committed.camera_scenes).toHaveLength(4);
    expect(committed.scene_order).toEqual(["two", "three", "one", "scene-50000"]);
  });

  it("deletes a sliver chunk that sits against a cut", () => {
    const sliver: EditTimeline = {
      ...base,
      camera_scenes: [{ id: "one", start: 0, end: 30, crop }, { id: "sliver", start: 30, end: 30.04, crop }, { id: "gone", start: 30.04, end: 60, crop }],
      cuts: [{ id: "cut-end", start: 30.04, end: 60 }],
    };
    const view = mount({ timeline: sliver, currentTime: 30.02 });
    expect(screen.getByRole("button", { name: "Delete selected chunk" })).toBeEnabled();
    fireEvent.keyDown(window, { key: "Delete" });
    expect(view.onCommitTimeline.mock.calls[0][0].cuts).toEqual([expect.objectContaining({ start: 30, end: 60 })]);
  });

  it("steps between chunks with the up and down arrows", () => {
    const view = mount({ currentTime: 25 });
    fireEvent.keyDown(window, { key: "ArrowDown" });
    expect(view.onSeek).toHaveBeenLastCalledWith(40.001);
    fireEvent.keyDown(window, { key: "ArrowUp" });
    expect(view.onSeek).toHaveBeenLastCalledWith(20.001);
  });

  it("keeps the playhead where it is on screen while zooming", () => {
    vi.useFakeTimers();
    try {
      mount({ currentTime: 30 });
      const viewport = document.querySelector<HTMLElement>(".timeline-scroll-viewport")!;
      const canvas = document.querySelector<HTMLElement>(".timeline-canvas")!;
      let scrollLeft = 0;
      Object.defineProperty(viewport, "clientWidth", { configurable: true, get: () => 1000 });
      Object.defineProperty(viewport, "scrollWidth", { configurable: true, get: () => Math.round(parseFloat(canvas.style.width) * 10) });
      Object.defineProperty(viewport, "scrollLeft", { configurable: true, get: () => scrollLeft, set: (value: number) => { scrollLeft = value; } });
      // Fit: the playhead (half way through) sits 500px into a 1,000px view.
      fireEvent.click(screen.getByRole("button", { name: "Zoom timeline in" }));
      act(() => { vi.advanceTimersByTime(400); });
      const zoomedWidth = viewport.scrollWidth;
      expect(zoomedWidth).toBeGreaterThan(1400);
      expect(scrollLeft).toBeCloseTo(zoomedWidth / 2 - 500, 0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves Ctrl+S to saving instead of toggling snap or splitting", () => {
    const view = mount({ currentTime: 25 });
    const snap = screen.getByRole("button", { name: "Snap Editing" });
    expect(snap).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    fireEvent.keyDown(window, { key: "d", ctrlKey: true });
    expect(snap).toHaveAttribute("aria-pressed", "true");
    expect(view.onCommitTimeline).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "s" });
    expect(snap).toHaveAttribute("aria-pressed", "false");
  });

  it("steps exact video frames with Left/Right arrows and Shift for 5-frame jumps", () => {
    const view = mount({ currentTime: 10 });
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(view.onSeek).toHaveBeenLastCalledWith(expect.closeTo(10 + 1 / 30, 5));
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(view.onSeek).toHaveBeenLastCalledWith(expect.closeTo(10 - 1 / 30, 5));
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    expect(view.onSeek).toHaveBeenLastCalledWith(expect.closeTo(10 + 5 / 30, 5));
  });

  it("nudges the nearest chunk cut boundary by one exact frame with Alt+Left/Right", () => {
    const view = mount({ currentTime: 20.1 });
    fireEvent.keyDown(window, { key: "ArrowRight", altKey: true });
    expect(view.onCommitTimeline).toHaveBeenCalledTimes(1);
    const committed = view.onCommitTimeline.mock.calls[0][0] as EditTimeline;
    expect(committed.camera_scenes?.[0].end).toBeCloseTo(20 + 1 / 30, 5);
    expect(committed.camera_scenes?.[1].start).toBeCloseTo(20 + 1 / 30, 5);
    expect(view.onSeek).toHaveBeenLastCalledWith(expect.closeTo(20 + 1 / 30, 5));
  });

  it("renders detected visual scene-cut markers and jumps or splits on them", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).includes("/scene-cuts")) {
        return new Response(JSON.stringify({ cuts: [12.4, 20.01], cached: false }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const view = mount({ currentTime: 5 });
    // 20.01 is within 0.06s of existing chunk boundary 20, so only 12.4 renders a marker.
    const marker = await screen.findByRole("button", { name: /Detected scene cut at 0:12/i });
    fireEvent.click(marker);
    expect(view.onSeek).toHaveBeenLastCalledWith(12.4);

    fireEvent.click(marker, { shiftKey: true });
    expect(view.onCommitTimeline).toHaveBeenCalledTimes(1);
    const committed = view.onCommitTimeline.mock.calls[0][0] as EditTimeline;
    expect(committed.camera_scenes?.some((scene) => Math.abs(scene.start - 12.4) < .002)).toBe(true);
  });
});
