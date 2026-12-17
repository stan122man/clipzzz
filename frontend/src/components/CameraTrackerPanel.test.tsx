import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { createDefaultTimeline } from "../lib/timeline";
import type { CameraTrackingResult, CandidateDetail, SubjectTrackingResult } from "../types";
import { CameraTrackerPanel } from "./CameraTrackerPanel";

const timeline = createDefaultTimeline(10, 20, []);
const styledTimeline = { ...timeline, layout: "show_stack" as const };
const sceneTimeline = {
  ...styledTimeline,
  camera_scenes: [
    { id: "scene-a", start: 10, end: 15, crop: { x: 0.3, y: 0.5, zoom: 1 }, keyframes: [{ id: "auto-a", time: 10, x: 0.3, y: 0.5, zoom: 1 }] },
    { id: "scene-b", start: 15, end: 20, crop: { x: 0.7, y: 0.5, zoom: 1 }, keyframes: [{ id: "auto-b", time: 15, x: 0.7, y: 0.5, zoom: 1 }] },
  ],
};
const candidate: CandidateDetail = {
  id: "clip-camera",
  sourceId: "source",
  sourceName: "show.mp4",
  title: "Camera test",
  start: 10,
  end: 20,
  duration: 10,
  transcriptPreview: "",
  status: "reviewing",
  scores: { overall: 80 },
  mediaUrl: "/media.mp4",
  sourceDuration: 30,
  sourceWidth: 1920,
  sourceHeight: 1080,
  words: [],
  segments: [],
  timeline,
};

const analysis: CameraTrackingResult = {
  analyzerVersion: "test",
  mediaKind: "proxy",
  focus: "face",
  movementSpeed: "smooth",
  confidence: "high",
  sampleCount: 20,
  subjectSamples: 18,
  faceSamples: 18,
  bodySamples: 0,
  sceneChanges: 1,
  scenes: [
    { id: "scene-a", index: 0, start: 10, end: 15, previewTime: 10.2, focus: "face", confidence: "high", coverage: 0.9, subjectCount: 2, keyframeCount: 2, crop: { x: 0.3, y: 0.5, zoom: 1 } },
    { id: "scene-b", index: 1, start: 15, end: 20, previewTime: 15.2, focus: "face", confidence: "medium", coverage: 0.7, subjectCount: 2, keyframeCount: 2, crop: { x: 0.7, y: 0.5, zoom: 1 } },
  ],
  keyframes: [
    { id: "auto-a", time: 10, x: 0.3, y: 0.5, zoom: 1 },
    { id: "auto-b", time: 20, x: 0.7, y: 0.5, zoom: 1 },
  ],
  keyframeCount: 2,
  existingKeyframeCount: 0,
  replacesExistingKeyframes: false,
  usable: true,
  warnings: [],
  message: "Two scenes directed.",
};

const sceneTrack: SubjectTrackingResult = {
  analyzerVersion: "test",
  tracker: "vittrack",
  sceneStart: 15,
  sceneEnd: 20,
  movementSpeed: "smooth",
  sampleCount: 10,
  trackedSamples: 10,
  coverage: 1,
  confidence: "high",
  keyframes: [
    { id: "manual-a", time: 15, x: 0.8, y: 0.5, zoom: 1 },
    { id: "manual-b", time: 20, x: 0.75, y: 0.5, zoom: 1 },
  ],
  keyframeCount: 2,
  usable: true,
  warnings: [],
  message: "Tracked the selected subject.",
};

const wholeTrack: SubjectTrackingResult = {
  ...sceneTrack,
  sceneStart: 10,
  keyframes: [
    { id: "whole-a", time: 10, x: 0.2, y: 0.5, zoom: 1 },
    { id: "whole-b", time: 15, x: 0.5, y: 0.5, zoom: 1 },
    { id: "whole-c", time: 20, x: 0.8, y: 0.5, zoom: 1 },
  ],
  keyframeCount: 3,
};

afterEach(() => vi.restoreAllMocks());

function mockPickerGeometry() {
  return vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100,
    toJSON: () => ({}),
  });
}

describe("CameraTrackerPanel", () => {
  it("draws an exact detail box and auto-applies tracked zoom target in one click", async () => {
    mockPickerGeometry();
    const trackingTarget = { source_width: 1920, source_height: 1080, keyframes: [{ time: 10, x: 0.3, y: 0.3 }] };
    const track = vi.spyOn(api, "trackCameraSubject").mockResolvedValue({ ...sceneTrack, trackingTarget });
    const edit = { ...timeline, camera_scenes: [{ id: "short", start: 10, end: 10.04, crop: { x: 0.5, y: 0.5, zoom: 1 }, motion_enabled: false }] };
    const onTimeline = vi.fn();

    render(<CameraTrackerPanel candidate={candidate} currentTime={10} onTimeline={onTimeline} timeline={edit} />);
    const picker = screen.getByRole("application");
    fireEvent.pointerDown(picker, { button: 0, pointerId: 1, clientX: 20, clientY: 20 });
    fireEvent.pointerMove(picker, { pointerId: 1, clientX: 40, clientY: 40 });
    fireEvent.pointerUp(picker, { pointerId: 1 });
    fireEvent.click(picker, { clientX: 40, clientY: 40 });
    fireEvent.click(screen.getByRole("button", { name: /Track & apply to chunk/i }));

    await waitFor(() => expect(track).toHaveBeenCalledWith(
      candidate.id,
      edit,
      10,
      10.04,
      expect.objectContaining({ width: 0.2, height: 0.2 }),
      "smooth",
      10,
    ));
    expect(track.mock.calls[0][4].x).toBeCloseTo(0.3);
    expect(track.mock.calls[0][4].y).toBeCloseTo(0.3);
    await waitFor(() => expect(onTimeline).toHaveBeenCalledTimes(1));
    expect(onTimeline.mock.calls[0][0].camera_scenes[0]).toMatchObject({ tracking_target: trackingTarget, motion_enabled: true });
  });

  it("auto-tracks only the selected saved chunk in one click while keeping sibling scenes and layouts intact", async () => {
    const analyse = vi.spyOn(api, "analyseCameraTracking").mockResolvedValue(analysis);
    const onTimeline = vi.fn();
    const edit = {
      ...sceneTimeline,
      camera_scenes: sceneTimeline.camera_scenes.map((scene, index) => ({
        ...scene,
        layout: index === 0 ? "split_50_50" as const : "center" as const,
        caption_position: 38,
        secondary_crop: { x: 0.2, y: 0.4, zoom: 1.5 },
        slow_zoom: { enabled: true, amount: 0.2, x: 0.5, y: 0.5 },
      })),
    };

    render(<CameraTrackerPanel candidate={candidate} currentTime={11} onTimeline={onTimeline} selectedSceneIds={["scene-b"]} timeline={edit} />);
    expect(screen.getByRole("combobox", { name: "Chunk to track" })).toHaveValue("scene-b");
    fireEvent.click(screen.getByRole("tab", { name: /Auto-detect/i }));
    fireEvent.click(screen.getByRole("button", { name: /Auto-track this chunk/i }));

    await waitFor(() => expect(onTimeline).toHaveBeenCalledTimes(1));
    expect(analyse).toHaveBeenCalledTimes(1);
    expect(analyse.mock.calls[0][1]).toMatchObject({ clip_start: 15, clip_end: 20, layout: "center", output: { width: 1080, height: 1920 } });
    const applied = onTimeline.mock.calls[0][0];
    expect(applied.camera_scenes).toHaveLength(2);
    expect(applied.camera_scenes[0]).toBe(edit.camera_scenes[0]);
    const { keyframes: _keys, ...original } = edit.camera_scenes[1];
    expect(applied.camera_scenes[1]).toMatchObject(original);
  });

  it("links a clicked target to only the current chunk and applies automatically", async () => {
    const geometry = mockPickerGeometry();
    const track = vi.spyOn(api, "trackCameraSubject").mockResolvedValue(sceneTrack);
    const onTimeline = vi.fn();
    render(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} timeline={sceneTimeline} />);

    fireEvent.click(screen.getByRole("application"), { clientX: 80, clientY: 40 });
    fireEvent.click(screen.getByRole("button", { name: /Track & apply to chunk/i }));

    await waitFor(() => expect(onTimeline).toHaveBeenCalledTimes(1));
    expect(track).toHaveBeenCalledWith(candidate.id, sceneTimeline, 15, 20, { x: 0.8, y: 0.4, width: 0.22, height: 0.46 }, "smooth", 16);
    const applied = onTimeline.mock.calls[0][0];
    expect(applied.layout).toBe("show_stack");
    expect(applied.camera_scenes[0]).toEqual(sceneTimeline.camera_scenes[0]);
    expect(applied.camera_scenes[1].keyframes[0].x).toBeCloseTo(0.71);
    expect(applied.camera_scenes[1].keyframes[1].x).toBeCloseTo(0.66);
    geometry.mockRestore();
  });

  it("applies one selected subject across the whole clip", async () => {
    const geometry = mockPickerGeometry();
    const track = vi.spyOn(api, "trackCameraSubject").mockResolvedValue(wholeTrack);
    const onTimeline = vi.fn();
    render(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} timeline={sceneTimeline} />);

    fireEvent.click(screen.getByRole("button", { name: "Whole clip" }));
    fireEvent.click(screen.getByRole("application"), { clientX: 25, clientY: 45 });
    fireEvent.click(screen.getByRole("button", { name: /Track & apply to whole clip/i }));

    await waitFor(() => expect(onTimeline).toHaveBeenCalledTimes(1));
    expect(track).toHaveBeenCalledWith(candidate.id, sceneTimeline, 10, 20, { x: 0.25, y: 0.45, width: 0.22, height: 0.46 }, "smooth", 16);
    const applied = onTimeline.mock.calls[0][0];
    expect(applied.camera_scenes).toHaveLength(2);
    expect(applied.camera_scenes[0].keyframes.at(-1).time).toBe(15);
    expect(applied.camera_scenes[1].keyframes[0].time).toBe(15);
    geometry.mockRestore();
  });

  it("discards late tracking if the selected chunk changes while running", async () => {
    mockPickerGeometry();
    let finish!: (value: SubjectTrackingResult) => void;
    vi.spyOn(api, "trackCameraSubject").mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const onTimeline = vi.fn();

    const view = render(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} selectedSceneIds={["scene-b"]} timeline={sceneTimeline} />);
    fireEvent.click(screen.getByRole("application"), { clientX: 80, clientY: 40 });
    fireEvent.click(screen.getByRole("button", { name: /Track & apply to chunk/i }));
    view.rerender(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} selectedSceneIds={["scene-a"]} timeline={sceneTimeline} />);
    await act(async () => finish(sceneTrack));

    expect(screen.getByRole("combobox", { name: "Chunk to track" })).toHaveValue("scene-a");
    expect(onTimeline).not.toHaveBeenCalled();
  });

  it("rejects applying if the target chunk framing changed while tracking ran", async () => {
    mockPickerGeometry();
    let finish!: (value: SubjectTrackingResult) => void;
    vi.spyOn(api, "trackCameraSubject").mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const onTimeline = vi.fn();

    const view = render(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} timeline={sceneTimeline} />);
    fireEvent.click(screen.getByRole("application"), { clientX: 80, clientY: 40 });
    fireEvent.click(screen.getByRole("button", { name: /Track & apply to chunk/i }));

    const reframed = {
      ...sceneTimeline,
      camera_scenes: sceneTimeline.camera_scenes.map((scene) => ({ ...scene, crop: { ...scene.crop, zoom: 2 } })),
    };
    view.rerender(<CameraTrackerPanel candidate={candidate} currentTime={16} onTimeline={onTimeline} timeline={reframed} />);
    await act(async () => finish(sceneTrack));

    expect(screen.getByRole("alert")).toHaveTextContent("framing or boundaries changed");
    expect(onTimeline).not.toHaveBeenCalled();
  });

  it("keeps separate automatic paths at shared chunk boundaries", async () => {
    const analyse = vi.spyOn(api, "analyseCameraTracking")
      .mockResolvedValueOnce({ ...analysis, keyframes: [{ id: "a", time: 10, x: 0.1, y: 0.5, zoom: 1 }, { id: "b", time: 15, x: 0.2, y: 0.5, zoom: 1 }] })
      .mockResolvedValueOnce({ ...analysis, keyframes: [{ id: "c", time: 15, x: 0.8, y: 0.5, zoom: 1 }, { id: "d", time: 20, x: 0.9, y: 0.5, zoom: 1 }] });
    const onTimeline = vi.fn();
    render(<CameraTrackerPanel candidate={candidate} currentTime={10} onTimeline={onTimeline} timeline={sceneTimeline} />);

    fireEvent.click(screen.getByRole("tab", { name: /Auto-detect/i }));
    fireEvent.click(screen.getByRole("button", { name: "Whole clip" }));
    fireEvent.click(screen.getByRole("button", { name: /Auto-track whole clip/i }));

    await waitFor(() => expect(onTimeline).toHaveBeenCalledTimes(1));
    expect(analyse).toHaveBeenCalledTimes(2);
    const scenes = onTimeline.mock.calls[0][0].camera_scenes;
    expect(scenes[0].keyframes.at(-1).x).toBeCloseTo(0.4);
    expect(scenes[1].keyframes[0].x).toBeCloseTo(0.7);
    expect(scenes[1].keyframes.at(-1).x).toBeCloseTo(0.8);
  });
});
