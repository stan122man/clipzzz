import { clamp } from "./timeline";

export const MAX_MEDIA_SIZE = 300;
export const RESIZE_HANDLES = ["top left", "top", "top right", "right", "bottom right", "bottom", "bottom left", "left"] as const;
export type ResizeHandle = (typeof RESIZE_HANDLES)[number];
export interface MediaRect { x: number; y: number; width: number; height: number }

// Keep a sliver of the layer reachable on each axis, including when it is larger than the canvas.
export function mediaPosition(value: number, size: number) {
  return clamp(value, 1 - clamp(size, 1, MAX_MEDIA_SIZE), 99);
}

function resizeAxis(start: number, size: number, delta: number, leading: boolean, trailing: boolean) {
  if (leading) {
    const end = start + size;
    const nextSize = clamp(size - delta, Math.max(1, end - 99), MAX_MEDIA_SIZE);
    return [end - nextSize, nextSize];
  }
  return [start, trailing ? clamp(size + delta, Math.max(1, 1 - start), MAX_MEDIA_SIZE) : size];
}

export function resizeMedia(rect: MediaRect, handle: ResizeHandle, dx: number, dy: number): MediaRect {
  const [x, width] = resizeAxis(rect.x, rect.width, dx, handle.includes("left"), handle.includes("right"));
  const [y, height] = resizeAxis(rect.y, rect.height, dy, handle.includes("top"), handle.includes("bottom"));
  return { x, y, width, height };
}
