import { describe, expect, it } from "vitest";
import type { CameraScene, EditTimeline, TranscriptWord } from "../types";
import { activeCaptionWindow, cameraSceneClipSpan, captionPositionAtTime, clipTimeToSourceTime, createDefaultTimeline, cropAtTime, effectiveCameraScenes, effectiveClipDuration, extendClipBounds, extraCropAtTime, findPauses, fitCropAtTime, formatTime, hasReorderedCameraScenes, joinCameraScenes, layoutAtTime, mergeExtendedCameraScenes, normalizeCameraScenes, orderedCameraScenes, playbackResumeTime, secondaryCropAtTime, setCaptionPositionForScenes, setCropAtTime, setCropForScenes, setFitCropForScenes, setLayoutAtTime, setLayoutForScenes, sourceTimeToClipTime, splitCameraScene, upsertCropKeyframe, visibleSourceSegments } from "./timeline";

const words: TranscriptWord[] = [
  { id: "one", text: "That", start: 10, end: 10.3 },
  { id: "two", text: "was", start: 10.35, end: 10.55 },
  { id: "three", text: "wild", start: 11.2, end: 11.55 },
];

describe("timeline utilities", () => {
  it("creates a non-destructive timeline with editable caption copies", () => {
    const timeline = createDefaultTimeline(10, 12, words);
    expect(timeline.clip_start).toBe(10);
    expect(timeline.captions.words[0]).toMatchObject({ text: "That", originalText: "That" });
    timeline.captions.words[0].text = "This";
    expect(words[0].text).toBe("That");
  });

  it("detects only meaningful gaps", () => {
    expect(findPauses(words)).toEqual([{ start: 10.55, end: 11.2 }]);
  });

  it("projects source edits onto one continuous finished-clip timeline", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 30, words),
      cuts: [
        { id: "a", start: 12, end: 15 },
        { id: "b", start: 14, end: 20 },
        { id: "c", start: 25, end: 27 },
      ],
    };

    expect(effectiveClipDuration(timeline)).toBe(10);
    expect(sourceTimeToClipTime(timeline, 18)).toBe(2);
    expect(sourceTimeToClipTime(timeline, 23)).toBe(5);
    expect(clipTimeToSourceTime(timeline, 2)).toBe(20);
    expect(clipTimeToSourceTime(timeline, 7)).toBe(27);
    expect(visibleSourceSegments(timeline)).toEqual([
      { sourceStart: 10, sourceEnd: 12, clipStart: 0, clipEnd: 2 },
      { sourceStart: 20, sourceEnd: 25, clipStart: 2, clipEnd: 7 },
      { sourceStart: 27, sourceEnd: 30, clipStart: 7, clipEnd: 10 },
    ]);
  });

  it("maps reordered scenes onto one continuous finished timeline", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "a", start: 0, end: 2, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "b", start: 2, end: 5, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "c", start: 5, end: 6, crop: { x: .8, y: .5, zoom: 1 } },
      ],
      scene_order: ["c", "a", "b"],
      cuts: [{ id: "pause", start: 2.5, end: 3 }],
    };

    expect(orderedCameraScenes(timeline).map((scene) => scene.id)).toEqual(["c", "a", "b"]);
    expect(visibleSourceSegments(timeline)).toEqual([
      { sourceStart: 5, sourceEnd: 6, clipStart: 0, clipEnd: 1 },
      { sourceStart: 0, sourceEnd: 2, clipStart: 1, clipEnd: 3 },
      { sourceStart: 2, sourceEnd: 2.5, clipStart: 3, clipEnd: 3.5 },
      { sourceStart: 3, sourceEnd: 5, clipStart: 3.5, clipEnd: 5.5 },
    ]);
    expect(sourceTimeToClipTime(timeline, 5.5)).toBe(.5);
    expect(sourceTimeToClipTime(timeline, 1)).toBe(2);
    expect(clipTimeToSourceTime(timeline, .25)).toBe(5.25);
    expect(cameraSceneClipSpan(timeline, "b")).toEqual({ start: 3, end: 5.5 });
  });

  it("does not split continuous playback for a redundant source-order scene list", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "a", start: 0, end: 2, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "b", start: 2, end: 5, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "c", start: 5, end: 6, crop: { x: .8, y: .5, zoom: 1 } },
      ],
      scene_order: ["a", "b", "c"],
      cuts: [{ id: "pause", start: 2.5, end: 3 }],
    };

    expect(hasReorderedCameraScenes(timeline)).toBe(false);
    expect(visibleSourceSegments(timeline)).toEqual([
      { sourceStart: 0, sourceEnd: 2.5, clipStart: 0, clipEnd: 2.5 },
      { sourceStart: 3, sourceEnd: 6, clipStart: 2.5, clipEnd: 5.5 },
    ]);
  });

  it("adds captions for newly extended source words without restoring a deliberately hidden old word", () => {
    const allWords: TranscriptWord[] = [
      ...words,
      { id: "four", text: "after", start: 12.2, end: 12.5 },
      { id: "five", text: "this", start: 12.6, end: 12.9 },
    ];
    const timeline = createDefaultTimeline(10, 12, words);
    timeline.captions.words = timeline.captions.words.filter((word) => word.id !== "two");

    const extended = extendClipBounds(timeline, allWords, 10, 13);

    expect(extended.clip_end).toBe(13);
    expect(extended.captions.words.map((word) => word.id)).toEqual(["one", "three", "four", "five"]);
    expect(extended.captions.words.find((word) => word.id === "four")).toMatchObject({
      text: "after",
      originalText: "after",
    });
  });

  it("auto-frames newly added transcript ranges without replacing existing camera work", () => {
    const original: EditTimeline = {
      ...createDefaultTimeline(10, 20, []),
      camera_scenes: [
        { id: "kept-left", start: 10, end: 15, crop: { x: .2, y: .5, zoom: 1 }, keyframes: [{ id: "old-start", time: 10, x: .2, y: .5, zoom: 1 }], source: "manual" },
        { id: "kept-right", start: 15, end: 20, crop: { x: .8, y: .5, zoom: 1 }, keyframes: [{ id: "old-end", time: 20, x: .8, y: .5, zoom: 1 }], source: "manual" },
      ],
    };
    const extended = { ...original, clip_start: 5, clip_end: 25 };
    const detected: CameraScene[] = [
      { id: "auto-1", start: 5, end: 8, crop: { x: .3, y: .5, zoom: 1 }, source: "detected" },
      { id: "auto-2", start: 8, end: 12, crop: { x: .6, y: .5, zoom: 1 }, keyframes: [{ id: "detected-old-start", time: 10, x: .6, y: .5, zoom: 1 }], source: "detected" },
      { id: "auto-3", start: 12, end: 18, crop: { x: .4, y: .5, zoom: 1 }, source: "detected" },
      { id: "auto-4", start: 18, end: 22, crop: { x: .7, y: .5, zoom: 1 }, keyframes: [{ id: "detected-old-end", time: 20, x: .7, y: .5, zoom: 1 }], source: "detected" },
      { id: "auto-5", start: 22, end: 25, crop: { x: .5, y: .5, zoom: 1 }, source: "detected" },
    ];

    const scenes = mergeExtendedCameraScenes(original, extended, detected);

    expect(scenes.map((scene) => [scene.start, scene.end])).toEqual([
      [5, 8], [8, 10], [10, 15], [15, 20], [20, 22], [22, 25],
    ]);
    expect(scenes[2]).toMatchObject(original.camera_scenes?.[0] ?? {});
    expect(scenes[3]).toMatchObject(original.camera_scenes?.[1] ?? {});
    expect(scenes.filter((scene) => scene.start < 10 || scene.end > 20).every((scene) => scene.source === "detected")).toBe(true);
    const keyframeTimes = scenes.flatMap((scene) => scene.keyframes ?? []).map((frame) => frame.time);
    expect(keyframeTimes).toEqual([10, 20]);
  });

  it("interpolates position while keeping export-compatible static zoom", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 12, words),
      crop_keyframes: [
        { id: "a", time: 10, x: 0.2, y: 0.4, zoom: 1 },
        { id: "b", time: 12, x: 0.8, y: 0.6, zoom: 2 },
      ],
    };
    expect(cropAtTime(timeline, 11)).toEqual({ x: 0.5, y: 0.5, zoom: 1 });
  });

  it("edits the crop at the playhead once position keyframes exist", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 12, words),
      crop: { x: 0.5, y: 0.5, zoom: 1.25 },
      crop_keyframes: [
        { id: "a", time: 10, x: 0.2, y: 0.4, zoom: 1 },
        { id: "b", time: 12, x: 0.8, y: 0.6, zoom: 2 },
      ],
    };
    const edited = setCropAtTime(timeline, 11, { x: 0.7 });
    expect(edited.crop_keyframes).toHaveLength(3);
    expect(cropAtTime(edited, 11)).toEqual({ x: 0.7, y: 0.5, zoom: 1.25 });
    expect(edited.crop_keyframes.every((frame) => frame.zoom === 1.25)).toBe(true);
  });

  it("updates a nearby crop keyframe instead of duplicating it", () => {
    const frames = upsertCropKeyframe([{ id: "same", time: 5, x: 0.5, y: 0.5, zoom: 1 }], 5.02, { x: 0.7, y: 0.3, zoom: 1.4 });
    expect(frames).toHaveLength(1);
    expect(frames[0]).toMatchObject({ id: "same", x: 0.7, zoom: 1.4 });
  });

  it("isolates a manual reframe to the camera scene under the playhead", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 12, words),
      camera_scenes: [
        { id: "scene-1", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 }, keyframes: [{ id: "move", time: 10.5, x: .3, y: .5, zoom: 1 }] },
        { id: "scene-2", start: 11, end: 12, crop: { x: .8, y: .4, zoom: 1.3 } },
      ],
    };

    const edited = setCropAtTime(timeline, 10.5, { x: .42, zoom: 1.2 });

    expect(edited.camera_scenes?.[0]).toMatchObject({ crop: { x: .42, y: .5, zoom: 1.2 }, keyframes: [] });
    expect(edited.camera_scenes?.[1]).toEqual(timeline.camera_scenes?.[1]);
    expect(cropAtTime(edited, 11.5)).toEqual({ x: .8, y: .4, zoom: 1.3 });
  });

  it("applies one camera view to every selected scene and leaves the rest alone", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 13, words),
      camera_scenes: [
        { id: "one", start: 10, end: 11, crop: { x: .2, y: .4, zoom: 1 }, keyframes: [{ id: "move", time: 10.5, x: .3, y: .4, zoom: 1 }] },
        { id: "two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1.2 } },
        { id: "three", start: 12, end: 13, crop: { x: .8, y: .6, zoom: 1.4 } },
      ],
    };

    const edited = setCropForScenes(timeline, ["one", "three"], 10.5, { x: .64, zoom: 1.3 });

    expect(edited.camera_scenes?.[0]).toMatchObject({ crop: { x: .64, y: .4, zoom: 1.3 }, keyframes: [], source: "manual" });
    expect(edited.camera_scenes?.[1]).toEqual(timeline.camera_scenes?.[1]);
    expect(edited.camera_scenes?.[2]).toMatchObject({ crop: { x: .64, y: .4, zoom: 1.3 }, keyframes: [], source: "manual" });
  });

  it("stores subtitle height on only the selected camera chunks", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 13, words),
      camera_scenes: [
        { id: "one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };

    const edited = setCaptionPositionForScenes(timeline, ["two"], 11.5, 31);

    expect(edited.captions.style.verticalPosition).toBe(72);
    expect(edited.camera_scenes?.[0].caption_position).toBeUndefined();
    expect(edited.camera_scenes?.[1]).toMatchObject({ caption_position: 31, source: "manual" });
    expect(edited.camera_scenes?.[2].caption_position).toBeUndefined();
    expect(captionPositionAtTime(edited, 10.5)).toBe(72);
    expect(captionPositionAtTime(edited, 11.5)).toBe(31);
    expect(captionPositionAtTime(edited, 12.5)).toBe(72);
  });

  it("keeps Fit layer placement separate from the scene's Fill crop", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 12, words),
      camera_scenes: [
        { id: "one", start: 10, end: 11, layout: "background", crop: { x: .1, y: .9, zoom: 2 } },
        { id: "two", start: 11, end: 12, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };

    expect(fitCropAtTime(timeline, 10.5)).toEqual({ x: .5, y: .5, zoom: 1 });
    const edited = setFitCropForScenes(timeline, ["one"], 10.5, { x: .25, y: .7, zoom: 1.4 });

    expect(edited.camera_scenes?.[0]).toMatchObject({
      crop: { x: .1, y: .9, zoom: 2 },
      fit_crop: { x: .25, y: .7, zoom: 1.4 },
    });
    expect(edited.camera_scenes?.[1]).toEqual(timeline.camera_scenes?.[1]);
  });

  it("applies a split-screen lane and layout to every selected scene", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(10, 13, words),
      camera_scenes: [
        { id: "one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };

    const reframed = setCropForScenes(timeline, ["one", "three"], 10.5, { x: .3, zoom: 1.4 }, "secondary");
    const edited = setLayoutForScenes(reframed, ["one", "three"], 10.5, "split_50_50");

    expect(edited.camera_scenes?.[0]).toMatchObject({ secondary_crop: { x: .3, y: .5, zoom: 1.4 }, layout: "split_50_50" });
    expect(edited.camera_scenes?.[1]).toEqual(timeline.camera_scenes?.[1]);
    expect(edited.camera_scenes?.[2]).toMatchObject({ secondary_crop: { x: .3, y: .5, zoom: 1.4 }, layout: "split_50_50" });
  });

  it("upgrades a legacy moving crop into editable scenes on the first touch-up", () => {
    const timeline: EditTimeline = {
      ...createDefaultTimeline(0, 8, []),
      crop_keyframes: [
        { id: "a", time: 0, x: .2, y: .5, zoom: 1 },
        { id: "b", time: 2, x: .2, y: .5, zoom: 1 },
        { id: "c", time: 2.15, x: .28, y: .5, zoom: 1 },
        { id: "d", time: 2.3, x: .48, y: .5, zoom: 1 },
        { id: "e", time: 2.45, x: .7, y: .5, zoom: 1 },
        { id: "f", time: 6, x: .7, y: .5, zoom: 1 },
        { id: "g", time: 6.15, x: .62, y: .5, zoom: 1 },
        { id: "h", time: 6.3, x: .4, y: .5, zoom: 1 },
        { id: "i", time: 8, x: .4, y: .5, zoom: 1 },
      ],
    };

    expect(effectiveCameraScenes(timeline).map((scene) => [scene.start, scene.end])).toEqual([[0, 2], [2, 6], [6, 8]]);
    const edited = setCropAtTime(timeline, 3, { x: .55 });

    expect(edited.crop_keyframes).toEqual([]);
    expect(edited.camera_scenes?.[1]).toMatchObject({ crop: { x: .55 }, keyframes: [], source: "manual" });
    expect(edited.camera_scenes?.[0].keyframes).toHaveLength(1);
    expect(edited.camera_scenes?.[2].keyframes).toHaveLength(4);
  });

  it("creates a hard scene boundary and supports an independent 50/50 lower view", () => {
    const base = createDefaultTimeline(10, 12, words);
    const split = splitCameraScene(base, 11);
    const edited = setCropAtTime(split, 11.5, { x: .25, zoom: 1.4 }, "secondary");

    expect(split.camera_scenes?.map((scene) => [scene.start, scene.end])).toEqual([[10, 11], [11, 12]]);
    expect(secondaryCropAtTime(edited, 11.5)).toMatchObject({ x: .25, zoom: 1.4 });
    expect(secondaryCropAtTime(edited, 10.5).x).toBe(.5);
  });

  describe("joining the highlighted chunks", () => {
    const scene = (id: string, start: number, end: number, x: number): CameraScene => ({ id, start, end, crop: { x, y: .5, zoom: 1 }, keyframes: [{ id: `${id}-frame`, time: start, x, y: .5, zoom: 1 }] });
    const five: EditTimeline = {
      ...createDefaultTimeline(10, 20, words),
      camera_scenes: [scene("a", 10, 12, .1), scene("b", 12, 14, .2), scene("c", 14, 16, .3), scene("d", 16, 18, .4), scene("e", 18, 20, .5)],
    };

    it("joins every highlighted chunk into one, not just the first to its right-hand neighbour", () => {
      const { timeline: joined, joinedIds } = joinCameraScenes(five, ["b", "c", "d"], 10.5);
      expect(joined.camera_scenes?.map((item) => [item.start, item.end])).toEqual([[10, 12], [12, 18], [18, 20]]);
      expect(joinedIds).toEqual([joined.camera_scenes![1].id]);
      // The playhead is outside the run, so the first highlighted chunk's framing is kept.
      expect(joined.camera_scenes![1]).toMatchObject({ crop: { x: .2 }, keyframes: [], source: "manual" });
      expect(joined.camera_scenes![0]).toMatchObject({ id: "a", crop: { x: .1 } });
      expect(joined.camera_scenes![2]).toMatchObject({ id: "e", crop: { x: .5 } });
      expect(new Set(joined.camera_scenes!.map((item) => item.id)).size).toBe(3);
    });

    it("keeps the framing of the chunk the playhead is on", () => {
      const { timeline: joined } = joinCameraScenes(five, ["a", "b", "c"], 15);
      expect(joined.camera_scenes![0]).toMatchObject({ start: 10, end: 16, crop: { x: .3 } });
    });

    it("joins separate runs separately and never swallows a chunk that is not highlighted", () => {
      const { timeline: joined, joinedIds } = joinCameraScenes(five, ["e", "a", "b", "d"], 10.5);
      expect(joined.camera_scenes?.map((item) => [item.start, item.end])).toEqual([[10, 14], [14, 16], [16, 20]]);
      expect(joined.camera_scenes![1]).toMatchObject({ id: "c", crop: { x: .3 } });
      expect(joinedIds).toHaveLength(2);
    });

    it("leaves the clip alone when no two highlighted chunks touch", () => {
      expect(joinCameraScenes(five, ["a", "c", "e"], 10.5)).toEqual({ timeline: five, joinedIds: [] });
      expect(joinCameraScenes(five, ["b"], 10.5).timeline).toBe(five);
    });

    it("puts the joined chunk where its first piece was in a re-ordered clip", () => {
      const reordered = { ...five, scene_order: ["e", "c", "d", "a", "b"] };
      const { timeline: joined, joinedIds } = joinCameraScenes(reordered, ["c", "d"], 10.5);
      expect(joined.scene_order).toEqual(["e", joinedIds[0], "a", "b"]);
      expect(orderedCameraScenes(joined).map((item) => [item.start, item.end])).toEqual([[18, 20], [14, 18], [10, 12], [12, 14]]);
    });
  });

  it("allows a camera split on the final usable frame but not inside that frame", () => {
    const base = createDefaultTimeline(10, 12, words);
    const oneFrameFromEnd = 12 - (1 / 30);
    const split = splitCameraScene(base, oneFrameFromEnd, 1 / 30);

    expect(split.camera_scenes).toHaveLength(2);
    const finalFrameScene = split.camera_scenes?.[1];
    expect(finalFrameScene).toBeDefined();
    expect(finalFrameScene!.end - finalFrameScene!.start).toBeCloseTo(1 / 30, 5);
    expect(normalizeCameraScenes(split, 10, 12, 1 / 30)).toHaveLength(2);
    expect(splitCameraScene(base, 11.99, 1 / 30)).toBe(base);
  });

  it("moves a nearby automatic camera boundary to the requested cut frame", () => {
    const base: EditTimeline = {
      ...createDefaultTimeline(10, 13, words),
      camera_scenes: [
        { id: "one", start: 10, end: 11.5, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "two", start: 11.5, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    const corrected = splitCameraScene(base, 11.51, 1 / 30);

    expect(corrected.camera_scenes).toHaveLength(2);
    expect(corrected.camera_scenes?.[0]).toMatchObject({ id: "one", end: 11.51, crop: { x: .2 } });
    expect(corrected.camera_scenes?.[1]).toMatchObject({ id: "two", start: 11.51, crop: { x: .8 } });
  });

  it("keeps all four grid cameras independent inside only the active scene", () => {
    const base = splitCameraScene(createDefaultTimeline(10, 12, words), 11);
    const tertiary = setCropAtTime(base, 11.5, { x: .22, y: .33, zoom: 1.4 }, "tertiary");
    const edited = setCropAtTime(tertiary, 11.5, { x: .88, y: .66, zoom: 1.6 }, "quaternary");

    expect(extraCropAtTime(edited, 11.5, 0)).toEqual({ x: .22, y: .33, zoom: 1.4 });
    expect(extraCropAtTime(edited, 11.5, 1)).toEqual({ x: .88, y: .66, zoom: 1.6 });
    expect(edited.camera_scenes?.[0].extra_crops).toBeUndefined();
    expect(edited.camera_scenes?.[1].extra_crops).toEqual([
      { x: .22, y: .33, zoom: 1.4 },
      { x: .88, y: .66, zoom: 1.6 },
    ]);
  });

  it("materializes the third-camera default when the fourth camera is edited first", () => {
    const base = createDefaultTimeline(10, 12, words);
    const edited = setCropAtTime(base, 11, { x: .9, zoom: 1.5 }, "quaternary");

    expect(edited.camera_scenes?.[0].extra_crops).toEqual([
      { x: .5, y: .5, zoom: 1 },
      { x: .9, y: .5, zoom: 1.5 },
    ]);
    expect(JSON.stringify(edited)).not.toContain("null");
  });

  it("changes the layout of only the scene under the playhead", () => {
    const scenes = splitCameraScene(createDefaultTimeline(10, 12, words), 11);
    const edited = setLayoutAtTime(scenes, 11.5, "split_50_50");

    expect(layoutAtTime(edited, 10.5)).toBe("center");
    expect(layoutAtTime(edited, 11.5)).toBe("split_50_50");
    expect(edited.camera_scenes?.[0].layout).toBeUndefined();
    expect(edited.camera_scenes?.[1]).toMatchObject({ layout: "split_50_50", source: "manual" });
    expect(edited.layout).toBe("center");
  });

  it("formats edit timecodes and chooses a caption window", () => {
    const timeline = createDefaultTimeline(10, 12, words);
    expect(formatTime(65.5, true)).toBe("1:05.15");
    expect(activeCaptionWindow(timeline.captions.words, 11.3).map((word) => word.text)).toContain("wild");
    expect(activeCaptionWindow(timeline.captions.words, 9.5)).toEqual([]);
  });

  it("uses the saved words-per-card setting in the caption preview", () => {
    const captions = [
      { id: "one", text: "Guys,", originalText: "Guys,", start: 0, end: .3, confidence: 1 },
      { id: "two", text: "just", originalText: "just", start: .3, end: .5, confidence: 1 },
      { id: "three", text: "so", originalText: "so", start: .5, end: .7, confidence: 1 },
      { id: "four", text: "you", originalText: "you", start: .7, end: .9, confidence: 1 },
      { id: "five", text: "know,", originalText: "know,", start: .9, end: 1.1, confidence: 1 },
      { id: "six", text: "I'm", originalText: "I'm", start: 1.1, end: 1.3, confidence: 1 },
    ];

    expect(activeCaptionWindow(captions, .2, 3).map((word) => word.text)).toEqual(["Guys,"]);
    expect(activeCaptionWindow(captions, .2, 6).map((word) => word.text)).toEqual(["Guys,"]);
    expect(activeCaptionWindow(captions, .5, 3).map((word) => word.text)).toEqual(["Guys,", "just", "so"]);
  });

  it("switches caption cards without displaying both during the tail hold", () => {
    const captions = [
      { id: "one", text: "one", originalText: "one", start: 0, end: .2, confidence: 1 },
      { id: "two", text: "two", originalText: "two", start: .2, end: .4, confidence: 1 },
      { id: "three", text: "three", originalText: "three", start: .4, end: .6, confidence: 1 },
      { id: "four", text: "four", originalText: "four", start: .6, end: .8, confidence: 1 },
    ];

    expect(activeCaptionWindow(captions, .59, 3).map((word) => word.text)).toEqual(["one", "two", "three"]);
    expect(activeCaptionWindow(captions, .6, 3).map((word) => word.text)).toEqual(["four"]);
  });

  it("keeps an explicit line break inside the active caption card", () => {
    const captions = createDefaultTimeline(10, 12, words).captions.words;
    captions[0].lineBreakAfter = true;
    captions[2].start = 10.6; // Continuous speech, not the fixture's long pause.
    expect(activeCaptionWindow(captions, 10.65).map((word) => word.text)).toEqual(["That", "was", "wild"]);
  });

  it("starts words on their speech timestamp and clears captions after a 150ms reading tail", () => {
    const captions = [
      { id: "one", text: "Wait", originalText: "Wait", start: 1, end: 1.4, confidence: 1 },
      { id: "two", text: "for", originalText: "for", start: 1.5, end: 1.8, confidence: 1 },
      { id: "three", text: "it", originalText: "it", start: 4.5, end: 4.8, confidence: 1 },
    ];

    expect(activeCaptionWindow(captions, .99).map((word) => word.text)).toEqual([]);
    expect(activeCaptionWindow(captions, 1).map((word) => word.text)).toEqual(["Wait"]);
    expect(activeCaptionWindow(captions, 1.49).map((word) => word.text)).toEqual(["Wait"]);
    expect(activeCaptionWindow(captions, 1.94).map((word) => word.text)).toEqual(["Wait", "for"]);
    expect(activeCaptionWindow(captions, 1.96).map((word) => word.text)).toEqual([]);
    expect(activeCaptionWindow(captions, 4.5).map((word) => word.text)).toEqual(["it"]);
  });

  it("formats and nudges against the real source frame rate", () => {
    expect(formatTime(1.5, true, 60)).toBe("0:01.30");
    expect(formatTime(1.5, true, 120)).toBe("0:01.060");
  });
});

describe("scene id uniqueness", () => {
  it("splitting twice at the same rounded millisecond never duplicates ids", () => {
    let timeline = createDefaultTimeline(10, 20, words);
    timeline = splitCameraScene(timeline, 15);
    // Merge back, then split at the same spot: the regenerated id must not
    // collide with anything already in the timeline.
    timeline = splitCameraScene(timeline, 15.0004);
    const ids = (timeline.camera_scenes ?? []).map((scene) => scene.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("normalize heals duplicate ids so the next save is accepted", () => {
    const base = createDefaultTimeline(10, 20, words);
    const scenes: CameraScene[] = [
      { id: "scene-1", start: 10, end: 14, crop: { x: .5, y: .5, zoom: 1 } },
      { id: "scene-1", start: 14, end: 17, crop: { x: .4, y: .5, zoom: 1 } },
      { id: "scene-1", start: 17, end: 20, crop: { x: .6, y: .5, zoom: 1 } },
    ];
    const healed = normalizeCameraScenes({ ...base, camera_scenes: scenes }) ?? [];
    expect(healed.map((scene) => scene.id)).toEqual(["scene-1", "scene-1-2", "scene-1-3"]);
    expect(healed).toHaveLength(3);
  });
});


describe("playback resume position", () => {
  it("resumes after removed transcript text instead of restarting the clip", () => {
    const edit = { ...createDefaultTimeline(10, 30, []), cuts: [{ id: "cut", start: 12, end: 20 }] };
    expect(playbackResumeTime(edit, 16)).toBe(20);
    expect(playbackResumeTime(edit, 12)).toBe(20);
    expect(playbackResumeTime(edit, 23)).toBe(23);
    expect(playbackResumeTime(edit, 30)).toBe(10);
  });
  it("respects kept positions in reordered chunks and restarts at the finished end", () => {
    const edit = { ...createDefaultTimeline(0, 9, []),
      camera_scenes: [0, 3, 6].map(start => ({ id: `s${start}`, start, end: start + 3, crop: { x: .5, y: .5, zoom: 1 } })),
      scene_order: ["s6", "s0", "s3"], cuts: [{ id: "cut", start: 1, end: 2 }] };
    expect(playbackResumeTime(edit, 7)).toBe(7);
    expect(playbackResumeTime(edit, 1.5)).toBe(2);
    expect(playbackResumeTime(edit, 9)).toBe(6);
    // 6 is also the first chunk's valid start, not an implicit restart signal.
    expect(playbackResumeTime(edit, 6)).toBe(6);
    expect(playbackResumeTime(edit, NaN)).toBe(6);
  });
});

it("does not reveal an audio-aligned pause word until speech resumes", async () => {
  const { delayPostGapCaptionStarts } = await import("./timeline");
  const start = 1734.28;
  const words = [
    { id: "a", text: "product.", originalText: "product.", start: start + 12.96, end: start + 14.28, lineBreakAfter: false },
    { id: "b", text: "To", originalText: "To", start: start + 18.421, end: start + 18.542, lineBreakAfter: false },
    { id: "c", text: "taste,", originalText: "taste,", start: start + 18.582, end: start + 18.9, lineBreakAfter: false },
  ];
  const displayed = delayPostGapCaptionStarts(words, [], start);
  expect(activeCaptionWindow(displayed, start + 16, 3).map(w => w.text)).not.toContain("To");
  expect(activeCaptionWindow(displayed, start + 18, 3)).toEqual([]);
  expect(activeCaptionWindow(displayed, start + 18.421, 3).map(w => w.text)).toEqual(["To"]);
  expect(activeCaptionWindow(displayed, start + 18.7, 3).map(w => w.text)).toEqual(["To", "taste,"]);
});


it.each([1, 3])("bridges tiny gaps without early words or lingering across real silence, card size %s", (size) => {
  const words = [
    { id: "a", text: "Not", originalText: "Not", start: 0, end: .2 },
    { id: "b", text: "flickering", originalText: "flickering", start: .42, end: .8 },
    { id: "c", text: "Later", originalText: "Later", start: 2, end: 2.3 },
  ];
  expect(activeCaptionWindow(words, .39, size).map(w => w.id)).toEqual(["a"]);
  expect(activeCaptionWindow(words, .419, size).some(w => w.id === "b")).toBe(false);
  expect(activeCaptionWindow(words, .42, size).at(-1)?.id).toBe("b");
  expect(activeCaptionWindow(words, .96, size)).toEqual([]);
  expect(activeCaptionWindow(words, 1.99, size)).toEqual([]);
});

it("leaves the gap before With blank and clears the last word quickly", async () => {
  const { delayPostGapCaptionStarts } = await import("./timeline");
  const words = [{ id:"with",text:"With",originalText:"With",start:11.96056,end:12.14056 }];
  const displayed = delayPostGapCaptionStarts(words,[],0);
  expect(displayed).toBe(words);
  expect(activeCaptionWindow(displayed,9,1)).toEqual([]);
  expect(activeCaptionWindow(displayed,11.9605,1)).toEqual([]);
  expect(activeCaptionWindow(displayed,11.96056,1)).toEqual(words);
  expect(activeCaptionWindow(displayed,12.28,1)).toEqual(words);
  expect(activeCaptionWindow(displayed,12.30,1)).toEqual([]);
});
