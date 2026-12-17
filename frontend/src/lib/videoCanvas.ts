import type { EditTimeline } from "../types";
import { clamp } from "./timeline";
import { hasPendingVideoSeek } from "./videoSeek";

/**
 * `landedFrame`: the video has just finished a jump and is showing that frame,
 * so draw it even though a newer jump is already waiting (scrubbing). Without
 * it a drawn half only caught up once the scrubbing stopped.
 */
export function drawVideoCropToCanvas(canvas: HTMLCanvasElement, video: HTMLVideoElement, crop: EditTimeline["crop"], landedFrame = false): boolean {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const sourceWidth = video.videoWidth;
  const sourceHeight = video.videoHeight;
  if (width <= 0 || height <= 0 || sourceWidth <= 0 || sourceHeight <= 0 || video.readyState < 2 || video.seeking || (!landedFrame && hasPendingVideoSeek(video))) return false;
  const pixelRatio = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
  const canvasWidth = Math.max(1, Math.round(width * pixelRatio));
  const canvasHeight = Math.max(1, Math.round(height * pixelRatio));
  if (canvas.width !== canvasWidth) canvas.width = canvasWidth;
  if (canvas.height !== canvasHeight) canvas.height = canvasHeight;
  const context = canvas.getContext("2d", { alpha: false });
  if (!context) return false;

  // Match FFmpeg's export filter: enlarge the source to cover the zoomed lane,
  // then place the remaining horizontal/vertical crop using the saved 0–1
  // position. Both halves therefore use the exact same decoded master frame.
  const zoom = clamp(crop.zoom, 1, 5);
  const scale = Math.max(width * zoom / sourceWidth, height * zoom / sourceHeight);
  const scaledWidth = sourceWidth * scale;
  const scaledHeight = sourceHeight * scale;
  const sourceX = clamp((scaledWidth - width) * clamp(crop.x, 0, 1) / scale, 0, Math.max(0, sourceWidth - width / scale));
  const sourceY = clamp((scaledHeight - height) * clamp(crop.y, 0, 1) / scale, 0, Math.max(0, sourceHeight - height / scale));
  const sourceCropWidth = Math.min(sourceWidth - sourceX, width / scale);
  const sourceCropHeight = Math.min(sourceHeight - sourceY, height / scale);
  try {
    context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    context.drawImage(video, sourceX, sourceY, sourceCropWidth, sourceCropHeight, 0, 0, width, height);
    if (canvas.dataset.ready !== "true") canvas.dataset.ready = "true";
    return true;
  } catch {
    // Media replacement can invalidate a decoded frame between the ready
    // check and drawImage. Keep the frame loop alive and reveal the video.
    delete canvas.dataset.ready;
    return false;
  }
}

