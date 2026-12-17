import { fireEvent, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "../lib/timeline";
import { setSceneSlowZoom } from "../lib/slowZoom";
import { SlowZoomControls, SlowZoomFootage, SlowZoomPicker } from "./SlowZoom";

const t = { ...createDefaultTimeline(0, 10, []), camera_scenes: [{ id: "a", start: 0, end: 10, crop: { x: .5, y: .5, zoom: 1 } }] };
describe("slow zoom controls", () => {
  it("offers Interviews panels and resets the point within the newly selected panel", () => {
    const commit = vi.fn();
    render(<SlowZoomControls timeline={{ ...t, layout: "show_stack" }} time={1} selectedIds={["a"]} onCommit={commit} onPick={()=>{}} picking={false} onCancel={()=>{}}/>);
    fireEvent.click(screen.getByRole("button", { name: "Slow zoom" }));
    expect((screen.getByLabelText("Zoom this part") as HTMLSelectElement).value).toBe("primary");
    fireEvent.change(screen.getByLabelText("Zoom this part"), { target: { value: "secondary" } });
    expect(commit.mock.calls[0][0].camera_scenes[0].slow_zoom).toMatchObject({ target: "secondary", x: .5, y: .5 });
  });
  it("zooms only the chosen panel and resets previous panel transforms", () => {
    let timeline = setSceneSlowZoom({ ...t, layout: "split_50_50" }, "a", { enabled: true, target: "secondary", amount: 1.4, x: .25 });
    const props = { time: 5, videoRef: createRef<HTMLVideoElement>(), playing: false, picking: false };
    const children = <><div data-slow-zoom-panel="primary"/><div data-slow-zoom-panel="secondary"/></>;
    const { container, rerender } = render(<SlowZoomFootage {...props} timeline={timeline}>{children}</SlowZoomFootage>);
    const root = container.firstElementChild as HTMLElement;
    const upper = root.children[0] as HTMLElement, lower = root.children[1] as HTMLElement;
    expect(root.style.transform).toBe("scale(1)");
    expect(upper.style.transform).toBe("scale(1)");
    expect(lower.style.transform).toBe("scale(1.2)");
    expect(lower.style.transformOrigin).toBe("25% 50%");
    timeline = setSceneSlowZoom(timeline, "a", { target: "primary" });
    rerender(<SlowZoomFootage {...props} timeline={timeline}>{children}</SlowZoomFootage>);
    expect(upper.style.transform).toBe("scale(1.2)");
    expect(lower.style.transform).toBe("scale(1)");
    rerender(<SlowZoomFootage {...props} timeline={timeline} picking>{children}</SlowZoomFootage>);
    expect(upper.style.transform).toBe("scale(1)");
  });
  it("enables only the chosen chunk and opens point selection", () => {
    const commit = vi.fn(), pick = vi.fn();
    render(<SlowZoomControls timeline={t} time={1} selectedIds={["a"]} onCommit={commit} onPick={pick} picking={false} onCancel={()=>{}}/>);
    fireEvent.click(screen.getByRole("button", { name: "Slow zoom" }));
    fireEvent.click(screen.getByRole("switch"));
    expect(commit.mock.calls[0][0].camera_scenes[0].slow_zoom.enabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Slow zoom strength"), { target: { value: "35" } });
    expect(commit.mock.calls[1][0].camera_scenes[0].slow_zoom.amount).toBe(1.35);
    fireEvent.click(screen.getByText("Pick face / point"));
    expect(pick).toHaveBeenCalledWith("a", 0);
  });
  it("does not apply a zoom to several selected chunks", () => {
    render(<SlowZoomControls timeline={t} time={1} selectedIds={["a", "b"]} onCommit={()=>{}} onPick={()=>{}} picking={false} onCancel={()=>{}}/>);
    fireEvent.click(screen.getByRole("button", { name: "Slow zoom" }));
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.getByText("Select just one chunk to set its zoom.")).toBeTruthy();
  });
  it("chooses a picture-relative point and supports cancel", () => {
    const pick = vi.fn(), cancel = vi.fn();
    render(<SlowZoomPicker onPick={pick} onCancel={cancel}/>);
    const button = screen.getByRole("button");
    vi.spyOn(button, "getBoundingClientRect").mockReturnValue({ left: 100, top: 20, width: 200, height: 400 } as DOMRect);
    fireEvent.click(button, { detail: 1, clientX: 150, clientY: 120 });
    expect(pick).toHaveBeenCalledWith(.25, .25);
    fireEvent.keyDown(button, { key: "Escape" });
    expect(cancel).toHaveBeenCalledOnce();
  });
  it("transforms only footage and resets to an unzoomed picture for target selection", () => {
    const timeline = setSceneSlowZoom(t, "a", { enabled: true, amount: 1.4, x: .25 });
    const props = { timeline, time: 5, videoRef: createRef<HTMLVideoElement>(), playing: false };
    const { container, rerender } = render(<SlowZoomFootage {...props} picking={false}><video/></SlowZoomFootage>);
    const footage = container.firstElementChild as HTMLElement;
    expect(footage.style.transform).toBe("scale(1.2)");
    expect(footage.style.transformOrigin).toBe("25% 50%");
    rerender(<SlowZoomFootage {...props} picking={true}><video/></SlowZoomFootage>);
    expect(footage.style.transform).toBe("scale(1)");
  });
});
