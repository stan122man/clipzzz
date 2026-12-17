import { act, render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "./timeline";
import { useVideoPlayhead } from "./useVideoPlayhead";

afterEach(() => vi.restoreAllMocks());
it("moves playhead markers from the video clock without re-rendering React", () => {
  let callback: FrameRequestCallback = () => {};
  vi.spyOn(window,"requestAnimationFrame").mockImplementation(fn => { callback=fn; return 7; });
  const cancel=vi.spyOn(window,"cancelAnimationFrame").mockImplementation(() => {});
  const video=document.createElement("video");
  Object.defineProperty(video,"paused",{value:false});
  let renders=0;
  const timeline={...createDefaultTimeline(10,30,[]), cuts:[{id:"cut",start:15,end:20}]};
  function Test() { renders++; const ref=useRef<HTMLDivElement>(null); useVideoPlayhead(ref,{current:video},timeline,15,true); return <div ref={ref}><i className="playhead"/><button className="playhead-grip"/></div>; }
  const {container,unmount}=render(<Test/>);
  video.currentTime=22.5; act(() => callback(0));
  expect((container.querySelector(".playhead") as HTMLElement).style.left).toBe("50%");
  expect((container.querySelector(".playhead-grip") as HTMLElement).style.left).toBe("50%");
  expect(renders).toBe(1); unmount(); expect(cancel).toHaveBeenCalledWith(7);
});
