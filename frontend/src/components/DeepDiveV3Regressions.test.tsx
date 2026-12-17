import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditorImageMaker } from "./EditorImageMaker";
import { SlowZoomFootage } from "./SlowZoom";
import { mediaTimeToSource, sourceTimeToMedia } from "../lib/playbackMedia";
import { trackedZoomPoint } from "../lib/slowZoom";
import type { CandidateDetail, EditTimeline } from "../types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function sampleTimeline(): EditTimeline {
  return {
    clip_start: 0,
    clip_end: 10,
    layout: "center",
    crop: { x: 0.5, y: 0.5, zoom: 1 },
    crop_keyframes: [],
    camera_scenes: [
      {
        id: "sc-1",
        start: 0,
        end: 10,
        crop: { x: 0.5, y: 0.5, zoom: 1 },
        slow_zoom: { enabled: true, amount: 1.35, x: 0.5, y: 0.5 },
      },
    ],
    cuts: [],
    keep_pauses: false,
    volume: 1,
    output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
    captions: {
      words: [],
      style: {
        enabled: true,
        fontFamily: "Montserrat",
        fontSize: 64,
        fontWeight: 900,
        italic: false,
        underline: false,
        color: "#ffffff",
        highlightColor: "#ffe14a",
        outlineColor: "#000000",
        outlineWidth: 4,
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowX: 1,
        shadowY: 1,
        shadowBlur: 4,
        verticalPosition: 75,
        uppercase: false,
        maxWordsPerCard: 3,
        animation: "highlight",
        animationDurationMs: 140,
        animationIntensity: 0.5,
        speakerColors: false,
      },
    },
    export: { quality: 19, folderTemplate: "{profile}", filenameTemplate: "{candidate}.mp4" },
  };
}

describe("DeepDiveV3Regressions", () => {
  it("clears SlowZoomViewport transform immediately when slow zoom is disabled while playing", () => {
    const tlZoomed = sampleTimeline();
    const videoRef = { current: null };
    const { container, rerender } = render(
      <SlowZoomFootage picking={false} playing={false} time={5} timeline={tlZoomed} videoRef={videoRef}>
        <div>footage</div>
      </SlowZoomFootage>,
    );
    const root = container.querySelector(".slow-zoom-footage") as HTMLElement;
    expect(root.style.transform).toContain("scale(");
    expect(root.style.transform).not.toBe("scale(1)");

    const tlDisabled: EditTimeline = {
      ...tlZoomed,
      camera_scenes: [{ ...tlZoomed.camera_scenes![0], slow_zoom: { enabled: false, amount: 1.35, x: 0.5, y: 0.5 } }],
    };
    rerender(
      <SlowZoomFootage picking={false} playing={true} time={5} timeline={tlDisabled} videoRef={videoRef}>
        <div>footage</div>
      </SlowZoomFootage>,
    );
    expect(root.style.transform).toBe("");
  });

  it("handles blocked sessionStorage gracefully in EditorImageMaker", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("blocked", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("quota", "QuotaExceededError"); });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify([]), { status: 200 }));

    const candidate = {
      id: "cand-img-1",
      sourceId: "src-1",
      profileId: "p1",
      title: "Test",
      start: 0,
      end: 10,
      sourceDuration: 60,
      mediaUrl: "/api/sources/src-1/media",
      words: [],
      timeline: sampleTimeline(),
      timelineRevision: 1,
    } as unknown as CandidateDetail;

    render(
      <EditorImageMaker
        candidate={candidate}
        currentTime={2}
        onTimeline={vi.fn()}
        timeline={sampleTimeline()}
      />,
    );
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "A moody neon city" } });
    expect((input as HTMLTextAreaElement).value).toBe("A moody neon city");
  });

  it("guards zero-length playback segments and zero source dimensions from producing NaN", () => {
    const zeroSeg = [{ sourceStart: 5, sourceEnd: 5, mediaStart: 2, mediaEnd: 2 }];
    expect(Number.isFinite(mediaTimeToSource(zeroSeg, 2))).toBe(true);
    expect(Number.isFinite(sourceTimeToMedia(zeroSeg, 5))).toBe(true);

    const tl = sampleTimeline();
    const scene = {
      ...tl.camera_scenes![0],
      tracking_target: {
        source_width: 0,
        source_height: 0,
        keyframes: [{ time: 2, x: 0.5, y: 0.5 }],
      },
    };
    expect(trackedZoomPoint(tl, scene as NonNullable<EditTimeline["camera_scenes"]>[0], 2)).toBeNull();
  });
});
