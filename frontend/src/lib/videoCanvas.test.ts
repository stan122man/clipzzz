import { afterEach, describe, expect, it, vi } from "vitest";
import { drawVideoCropToCanvas } from "./videoCanvas";
const crop = { x: .5, y: .5, zoom: 1 };
function surfaces() {
  const canvas = document.createElement("canvas");
  const video = document.createElement("video");
  const context = { setTransform: vi.fn(), drawImage: vi.fn() };
  Object.defineProperties(canvas, { clientWidth: { value: 360 }, clientHeight: { value: 640 } });
  Object.defineProperties(video, { videoWidth: { value: 1920 }, videoHeight: { value: 1080 }, readyState: { configurable: true, value: 2 }, seeking: { configurable: true, value: false } });
  vi.spyOn(canvas, "getContext").mockReturnValue(context as unknown as CanvasRenderingContext2D);
  return { canvas, video, context };
}
afterEach(() => vi.restoreAllMocks());
describe("preview canvas readiness", () => {
  it("only reveals the canvas after a decoded frame was painted", () => {
    const { canvas, video } = surfaces();
    Object.defineProperty(video, "readyState", { value: 1 });
    expect(drawVideoCropToCanvas(canvas, video, crop)).toBe(false);
    expect(canvas.dataset.ready).toBeUndefined();
    Object.defineProperty(video, "readyState", { value: 2 });
    expect(drawVideoCropToCanvas(canvas, video, crop)).toBe(true);
    expect(canvas.dataset.ready).toBe("true");
  });
  it("holds the last painted frame during a decoder seek without clearing it", () => {
    const { canvas, video, context } = surfaces();
    drawVideoCropToCanvas(canvas, video, crop);
    Object.defineProperty(video, "seeking", { value: true });
    expect(drawVideoCropToCanvas(canvas, video, crop)).toBe(false);
    expect(context.drawImage).toHaveBeenCalledOnce();
    expect(canvas.dataset.ready).toBe("true");
  });
  it("does not kill the frame loop when the decoder invalidates a frame", () => {
    const { canvas, video, context } = surfaces();
    context.drawImage.mockImplementationOnce(() => { throw new DOMException("No decoded frame", "InvalidStateError"); });
    expect(drawVideoCropToCanvas(canvas, video, crop)).toBe(false);
    expect(canvas.dataset.ready).toBeUndefined();
    expect(drawVideoCropToCanvas(canvas, video, crop)).toBe(true);
  });
});
