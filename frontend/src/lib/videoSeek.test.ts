import { describe, expect, it } from "vitest";
import { cancelVideoSeek, hasPendingVideoSeek, seekVideo } from "./videoSeek";

function decoder() {
  const video = document.createElement("video");
  const writes: number[] = [];
  let time = 0; let seeking = false;
  Object.defineProperties(video, {
    readyState: { configurable: true, value: 2 }, duration: { value: 100 },
    seeking: { get: () => seeking },
    currentTime: { get: () => time, set: value => { writes.push(value); time = value; seeking = true; } },
  });
  return { video, writes, finish: (drift = 0) => { time += drift; seeking = false; video.dispatchEvent(new Event("seeked")); } };
}
describe("decoder-aware seeks", () => {
  it("coalesces a 100-position scrub into the in-flight seek and latest destination", () => {
    const { video, writes, finish } = decoder();
    for (let t = 1; t <= 100; t++) seekVideo(video, t);
    expect(writes).toEqual([1]);
    finish(); expect(writes).toEqual([1, 100]);
    finish(); expect(hasPendingVideoSeek(video)).toBe(false);
  });
  it.each([.04, -.008, .25])("finishes without replaying the destination when the clock differs by %s", drift => {
    const { video, writes, finish } = decoder();
    seekVideo(video, 12);
    finish(drift);
    expect(writes).toEqual([12]);
    expect(hasPendingVideoSeek(video)).toBe(false);
  });
  it("only follows a newer scrub target after a drifting seek completes", () => {
    const { video, writes, finish } = decoder();
    seekVideo(video, 12); seekVideo(video, 34);
    finish(.04); finish(.04);
    expect(writes).toEqual([12, 34]);
    expect(hasPendingVideoSeek(video)).toBe(false);
  });
  it("waits for metadata and clamps the destination", () => {
    const { video, writes } = decoder();
    Object.defineProperty(video, "readyState", { value: 0 });
    seekVideo(video, 120); expect(writes).toEqual([]);
    Object.defineProperty(video, "readyState", { value: 2 });
    video.dispatchEvent(new Event("loadedmetadata"));
    expect(writes).toEqual([100]); cancelVideoSeek(video);
  });
  it("discards stale destinations on media replacement and cancellation", () => {
    const { video, writes, finish } = decoder();
    seekVideo(video, 2); seekVideo(video, 50);
    video.dispatchEvent(new Event("emptied")); finish();
    expect(writes).toEqual([2]); expect(hasPendingVideoSeek(video)).toBe(false);
    seekVideo(video, 4); cancelVideoSeek(video); finish();
    expect(writes).toEqual([2, 4]);
  });
  it("ignores invalid positions and same-frame no-op seeks", () => {
    const { video, writes } = decoder();
    seekVideo(video, NaN); seekVideo(video, Infinity); seekVideo(video, -10);
    expect(writes).toEqual([]); expect(hasPendingVideoSeek(video)).toBe(false);
  });
});
