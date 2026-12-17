import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFilmstrip } from "./useFilmstrip";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); sessionStorage.clear(); });

function mockDecoder() {
  const videos: HTMLVideoElement[] = [];
  const create = document.createElement.bind(document);
  vi.spyOn(document, "createElement").mockImplementation(((tag: string, options?: ElementCreationOptions) => {
    const element = create(tag, options);
    if (tag === "video") videos.push(element as HTMLVideoElement);
    return element;
  }) as typeof document.createElement);
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ drawImage: vi.fn() } as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/jpeg;base64,fixture");
  return videos;
}

describe("filmstrip decoder lifecycle", () => {
  it("does not start another video decoder while the preview is playing", () => {
    const videos = mockDecoder();
    const { unmount } = renderHook(() => useFilmstrip("/fixture.mp4", [1, 2], true));
    expect(videos).toHaveLength(0);
    unmount();
  });

  it("releases a preloaded decoder even when closed before the debounce fires", () => {
    vi.useFakeTimers();
    const videos = mockDecoder();
    const { unmount } = renderHook(() => useFilmstrip("/fixture.mp4", [1, 2], false));
    expect(videos[0].getAttribute("src")).toBe("/fixture.mp4");
    unmount();
    expect(videos[0].hasAttribute("src")).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("aborts pending media waits and releases the decoder when playback begins", async () => {
    vi.useFakeTimers();
    const videos = mockDecoder();
    const { rerender, unmount } = renderHook(({ playing }) => useFilmstrip("/fixture.mp4", [1, 2], playing), { initialProps: { playing: false } });
    await act(() => vi.advanceTimersByTimeAsync(60));
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    await act(async () => { rerender({ playing: true }); });
    expect(videos).toHaveLength(1);
    expect(videos[0].hasAttribute("src")).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
    unmount();
  });

  it("captures a frame already at the requested time without waiting forever for seeked", async () => {
    vi.useFakeTimers();
    const videos = mockDecoder();
    const { result, unmount } = renderHook(() => useFilmstrip("/fixture.mp4", [0], false));
    Object.defineProperties(videos[0], {
      readyState: { value: 2 }, duration: { value: 10 }, videoWidth: { value: 1280 }, videoHeight: { value: 720 },
    });
    await act(() => vi.advanceTimersByTimeAsync(60));
    expect(result.current).toHaveLength(1);
    expect(videos[0].hasAttribute("src")).toBe(false);
    unmount();
  });

  it("remaps cached frames after edits without decoding during playback or showing stale slots", async () => {
    vi.useFakeTimers();
    const videos = mockDecoder();
    const { result, rerender, unmount } = renderHook(({ times, playing }) => useFilmstrip("/fixture-remap.mp4", times, playing), { initialProps: { times: [0], playing: false } });
    Object.defineProperties(videos[0], {
      readyState: { value: 2 }, duration: { value: 10 }, videoWidth: { value: 1280 }, videoHeight: { value: 720 },
    });
    await act(() => vi.advanceTimersByTimeAsync(60));
    rerender({ times: [5, 0], playing: true });
    expect(videos).toHaveLength(1);
    expect(result.current.map(({ slot, time }) => ({ slot, time }))).toEqual([{ slot: 1, time: 0 }]);
    unmount();
  });
});
