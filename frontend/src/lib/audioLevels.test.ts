import { afterEach, describe, expect, it, vi } from "vitest";
import { audioLevelAt, audioLevelParts, peakSourceLevel, setAudioLevel } from "./audioLevels";
import type { EditTimeline, MontagePiece } from "../types";

const timeline = (extra: Partial<EditTimeline> = {}) => ({
  clip_start: 10, clip_end: 30, volume: 1, camera_scenes: undefined, audio_levels: undefined, ...extra,
}) as unknown as EditTimeline;

const piece = (index: number, start: number, end: number, sourceId: string, title: string): MontagePiece => ({
  index, title, sourceId, start, end, originStart: 0, originEnd: end - start, maxBefore: 0, maxAfter: 0,
});

describe("audio levels", () => {
  it("reads the level at a source time and treats unlevelled sound as unchanged", () => {
    const value = timeline({ audio_levels: [{ id: "a", start: 12, end: 18, gain: 2.5 }] });
    expect(audioLevelAt(value, 11)).toBe(1);
    expect(audioLevelAt(value, 12)).toBe(2.5);
    expect(audioLevelAt(value, 18)).toBe(1);
    expect(peakSourceLevel(value)).toBe(2.5);
    expect(peakSourceLevel(timeline({ volume: .5, audio_levels: [{ id: "a", start: 12, end: 18, gain: .2 }] }))).toBe(.5);
  });

  it("sets a range by trimming whatever it overlaps, and clears it at 100%", () => {
    const base = [{ id: "a", start: 10, end: 20, gain: 2 }, { id: "b", start: 20, end: 30, gain: .5 }];
    expect(setAudioLevel(base, 15, 25, 3)).toEqual([
      { id: "a-a", start: 10, end: 15, gain: 2 },
      { id: "level-15000", start: 15, end: 25, gain: 3 },
      { id: "b-b", start: 25, end: 30, gain: .5 },
    ]);
    expect(setAudioLevel(base, 10, 20, 1)).toEqual([{ id: "b", start: 20, end: 30, gain: .5 }]);
    expect(setAudioLevel(undefined, 10, 20, 9)[0].gain).toBe(4);
  });

  it("lists one row per montage part, joining neighbouring stretches of one episode", () => {
    const pieces = [piece(0, 0, 10, "ep-1", "Roomba"), piece(1, 10, 14, "ep-1", "Roomba tail"), piece(2, 14, 30, "ep-2", "Basketball")];
    const value = timeline({ clip_start: 0, audio_levels: [{ id: "x", start: 14, end: 30, gain: 3 }] });
    expect(audioLevelParts(value, pieces, 0)).toEqual([
      { key: "part-0", label: "1. Roomba", start: 0, end: 14, gain: 1 },
      { key: "part-1", label: "2. Basketball", start: 14, end: 30, gain: 3 },
    ]);
  });

  it("offers saved levels and the chunk under the playhead on ordinary clips", () => {
    const scenes = [{ id: "one", start: 10, end: 20 }, { id: "two", start: 20, end: 30 }] as EditTimeline["camera_scenes"];
    const value = timeline({ camera_scenes: scenes, audio_levels: [{ id: "x", start: 10, end: 20, gain: 2 }] });
    expect(audioLevelParts(value, undefined, 12).map((row) => row.key)).toEqual(["x"]);
    expect(audioLevelParts(value, undefined, 25).map((row) => [row.key, row.gain])).toEqual([["x", 2], ["scene-two", 1]]);
    expect(audioLevelParts(timeline(), undefined, 12)).toEqual([]);
  });
});

describe("preview boost", () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });

  it("plays unboosted clips with the plain element volume", async () => {
    const { setMediaLevel } = await import("./audioBoost");
    const media = { volume: 1 } as HTMLMediaElement;
    expect(setMediaLevel(media, .4, 1)).toBe(1);
    expect(media.volume).toBe(.4);
  });

  it("turns the whole mix down in balance when Web Audio is unavailable", async () => {
    vi.stubGlobal("AudioContext", undefined);
    const { setMediaLevel } = await import("./audioBoost");
    const media = { volume: 1 } as HTMLMediaElement;
    expect(setMediaLevel(media, 4, 4)).toBe(.25);
    expect(media.volume).toBe(1);
    expect(setMediaLevel(media, 1, 4)).toBe(.25);
    expect(media.volume).toBe(.25);
  });

  it("plays boosted parts at their true level through a gain once audio is running", async () => {
    const gain = { gain: { value: 1 }, connect: vi.fn(() => gain) };
    const source = { connect: vi.fn(() => gain) };
    const context = {
      state: "running", destination: {}, addEventListener: vi.fn(), resume: vi.fn(async () => undefined),
      createGain: vi.fn(() => gain), createMediaElementSource: vi.fn(() => source),
    };
    vi.stubGlobal("AudioContext", function AudioContext() { return context; });
    const { setMediaLevel } = await import("./audioBoost");
    const media = { volume: .3 } as HTMLMediaElement;
    expect(setMediaLevel(media, 3, 3)).toBe(1);
    expect(media.volume).toBe(1);
    expect(gain.gain.value).toBe(3);
    setMediaLevel(media, .5, 3);
    expect(gain.gain.value).toBe(.5);
    expect(context.createMediaElementSource).toHaveBeenCalledTimes(1);
  });

  it("waits for a suspended audio context instead of routing into silence", async () => {
    const context = {
      state: "suspended", destination: {}, addEventListener: vi.fn(), resume: vi.fn(async () => undefined),
      createGain: vi.fn(), createMediaElementSource: vi.fn(),
    };
    vi.stubGlobal("AudioContext", function AudioContext() { return context; });
    const { setMediaLevel } = await import("./audioBoost");
    const media = { volume: 1 } as HTMLMediaElement;
    expect(setMediaLevel(media, 2, 2)).toBe(.5);
    expect(media.volume).toBe(1);
    expect(context.resume).toHaveBeenCalled();
    expect(context.createMediaElementSource).not.toHaveBeenCalled();
  });
});
