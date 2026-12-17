import { render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SyncedOverlayVideo } from "./SyncedOverlayVideo";

afterEach(() => vi.restoreAllMocks());

it("does not restart or rewind a movie when captions and editor time redraw", () => {
  vi.spyOn(HTMLMediaElement.prototype, "readyState", "get").mockReturnValue(4);
  vi.spyOn(HTMLMediaElement.prototype, "paused", "get").mockReturnValue(false);
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  const master = document.createElement("video"); master.currentTime = 10;
  const props = { masterRef: { current: master }, src: "/movie.mp4", start: 10, currentTime: 10, playing: true };
  const { container, rerender, unmount } = render(<SyncedOverlayVideo {...props} />);
  const movie = container.querySelector("video")!;
  master.currentTime = 12; movie.currentTime = 2;
  rerender(<SyncedOverlayVideo {...props} currentTime={11.8} className="selected" />);
  rerender(<SyncedOverlayVideo {...props} currentTime={12} className="selected" />);
  expect(movie.currentTime).toBe(2);
  expect(pause).not.toHaveBeenCalled(); expect(play).not.toHaveBeenCalled();
  expect(movie.preload).toBe("auto"); expect(movie.muted).toBe(true);
  unmount(); expect(pause).toHaveBeenCalled();
});
