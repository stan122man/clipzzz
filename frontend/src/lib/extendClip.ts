import type { CameraScene, ClipCut, EditTimeline, TranscriptWord } from "../types";
import {
  clamp,
  completeCaptionScript,
  effectiveCameraScenes,
  normalizeCameraScenes,
  orderedCameraScenes,
  wordsToCaptions,
} from "./timeline";

export type ExtendPlacement = "before" | "after";

export interface ExtendBitAddition {
  id: string;
  start: number;
  end: number;
  placement: ExtendPlacement;
}

const MIN_SPAN = 0.05;
const BOUNDARY_EPS = 0.002;

function uniqueId(base: string, taken: Set<string>): string {
  let id = base;
  for (let suffix = 2; taken.has(id); suffix += 1) {
    id = `${base}-${suffix}`;
  }
  taken.add(id);
  return id;
}

function normalizeCuts(cuts: ClipCut[], clipStart: number, clipEnd: number): ClipCut[] {
  const clipped = cuts
    .map((cut) => ({
      ...cut,
      start: clamp(cut.start, clipStart, clipEnd),
      end: clamp(cut.end, clipStart, clipEnd),
    }))
    .filter((cut) => cut.end - cut.start >= MIN_SPAN)
    .sort((left, right) => left.start - right.start);

  const merged: ClipCut[] = [];
  for (const cut of clipped) {
    const previous = merged.at(-1);
    if (previous && cut.start <= previous.end + BOUNDARY_EPS) {
      previous.end = Math.max(previous.end, cut.end);
      // Keep "system" only if both merged pieces are system splice gaps.
      if (previous.source !== cut.source) {
        previous.source = previous.source === "manual" || cut.source === "manual" ? "manual" : previous.source ?? cut.source;
      }
    } else {
      merged.push({ ...cut });
    }
  }
  return merged;
}

function subtractRangeFromCuts(cuts: ClipCut[], start: number, end: number): ClipCut[] {
  const next: ClipCut[] = [];
  for (const cut of cuts) {
    if (cut.end <= start + BOUNDARY_EPS || cut.start >= end - BOUNDARY_EPS) {
      next.push(cut);
      continue;
    }
    if (cut.start < start - MIN_SPAN) {
      next.push({ ...cut, id: `${cut.id}-l`, end: start });
    }
    if (cut.end > end + MIN_SPAN) {
      next.push({ ...cut, id: `${cut.id}-r`, start: end });
    }
  }
  return next;
}

function splitSceneListAt(
  scenes: CameraScene[],
  order: string[],
  time: number,
  takenIds: Set<string>,
): { scenes: CameraScene[]; order: string[] } {
  const index = scenes.findIndex(
    (scene) => time > scene.start + BOUNDARY_EPS && time < scene.end - BOUNDARY_EPS,
  );
  if (index < 0) return { scenes, order };

  const target = scenes[index];
  const left: CameraScene = {
    ...target,
    crop: { ...target.crop },
    end: time,
    keyframes: (target.keyframes ?? []).filter((frame) => frame.time <= time + 0.001),
  };
  const rightId = uniqueId(`scene-${Math.round(time * 1000)}`, takenIds);
  const right: CameraScene = {
    ...target,
    id: rightId,
    crop: { ...target.crop },
    start: time,
    keyframes: (target.keyframes ?? []).filter((frame) => frame.time >= time - 0.001),
  };

  const nextScenes = [...scenes.slice(0, index), left, right, ...scenes.slice(index + 1)];
  const orderIndex = order.indexOf(target.id);
  const nextOrder = orderIndex >= 0
    ? [...order.slice(0, orderIndex + 1), rightId, ...order.slice(orderIndex + 1)]
    : [...order, rightId];
  return { scenes: nextScenes, order: nextOrder };
}

function replaceRangeWithDetected(
  scenes: CameraScene[],
  order: string[],
  rangeStart: number,
  rangeEnd: number,
  detected: CameraScene[],
  fallbackCrop: EditTimeline["crop"],
  takenIds: Set<string>,
): { scenes: CameraScene[]; order: string[] } {
  const clipped = detected
    .filter((scene) => scene.end > rangeStart + BOUNDARY_EPS && scene.start < rangeEnd - BOUNDARY_EPS)
    .map((scene) => ({
      ...scene,
      start: Math.max(rangeStart, scene.start),
      end: Math.min(rangeEnd, scene.end),
      crop: { ...scene.crop },
      keyframes: (scene.keyframes ?? []).filter(
        (frame) => frame.time >= rangeStart - 0.001 && frame.time <= rangeEnd + 0.001,
      ),
      source: "detected" as const,
    }))
    .filter((scene) => scene.end - scene.start >= 0.02)
    .sort((left, right) => left.start - right.start);

  if (!clipped.length) return { scenes, order };

  const matchingIndices: number[] = [];
  scenes.forEach((scene, index) => {
    const mid = (scene.start + scene.end) / 2;
    if (mid >= rangeStart && mid <= rangeEnd) matchingIndices.push(index);
  });
  if (!matchingIndices.length) return { scenes, order };

  const firstIndex = matchingIndices[0];
  const lastIndex = matchingIndices[matchingIndices.length - 1];
  const removedIds = new Set(matchingIndices.map((index) => scenes[index].id));

  const replacement: CameraScene[] = clipped.map((scene, index) => ({
    ...scene,
    id: uniqueId(`scene-ext-${Math.round(scene.start * 1000)}`, takenIds),
    start: index === 0 ? rangeStart : clipped[index - 1].end,
    end: index === clipped.length - 1 ? rangeEnd : scene.end,
    crop: { ...(scene.crop ?? fallbackCrop) },
  }));

  const nextScenes = [
    ...scenes.slice(0, firstIndex),
    ...replacement,
    ...scenes.slice(lastIndex + 1),
  ];

  const firstOrderIndex = order.findIndex((id) => removedIds.has(id));
  const filteredOrder = order.filter((id) => !removedIds.has(id));
  const replacementIds = replacement.map((scene) => scene.id);
  const nextOrder = firstOrderIndex >= 0
    ? [...filteredOrder.slice(0, firstOrderIndex), ...replacementIds, ...filteredOrder.slice(firstOrderIndex)]
    : [...filteredOrder, ...replacementIds];

  return { scenes: nextScenes, order: nextOrder };
}

function newlyRevealedSubranges(
  base: EditTimeline,
  start: number,
  end: number,
): Array<{ start: number; end: number }> {
  const pieces: Array<{ start: number; end: number }> = [];
  if (start < base.clip_start - BOUNDARY_EPS) {
    pieces.push({ start, end: Math.min(end, base.clip_start) });
  }
  if (end > base.clip_end + BOUNDARY_EPS) {
    pieces.push({ start: Math.max(start, base.clip_end), end });
  }
  for (const cut of base.cuts) {
    const overlapStart = Math.max(start, cut.start);
    const overlapEnd = Math.min(end, cut.end);
    if (overlapEnd - overlapStart >= MIN_SPAN) {
      pieces.push({ start: overlapStart, end: overlapEnd });
    }
  }
  return pieces.filter((piece) => piece.end - piece.start >= MIN_SPAN);
}

/**
 * Splice one or more source transcript ranges before the start or after the end
 * of a clip, regardless of where those ranges sit in the episode.
 *
 * - Chronological additions close to the clip keep natural scene order.
 * - Out-of-order additions (e.g., pulling a 40:00 hook before a 4:01 clip, or
 *   pulling an earlier 1:20 reaction after 6:03) use Clipzzz's native
 *   `camera_scenes` + `scene_order` + `cuts` model so preview, captions,
 *   transcript, and FFmpeg export all play them in the exact requested spot.
 * - Only words belonging to newly added ranges are copied into captions so
 *   jumping across a long episode never bloats captions with skipped gap words.
 */
export function spliceTranscriptBits(
  base: EditTimeline,
  words: TranscriptWord[],
  sourceDuration: number,
  additions: ExtendBitAddition[],
  detectedByAdditionId?: Map<string, CameraScene[]>,
): EditTimeline {
  const cleaned = additions
    .map((item) => ({
      ...item,
      start: clamp(item.start, 0, sourceDuration),
      end: clamp(item.end, 0, sourceDuration),
    }))
    .filter((item) => item.end - item.start >= MIN_SPAN);

  if (!cleaned.length) return base;

  const baseStart = base.clip_start;
  const baseEnd = base.clip_end;
  const newStart = Math.min(baseStart, ...cleaned.map((item) => item.start));
  const newEnd = Math.max(baseEnd, ...cleaned.map((item) => item.end));

  const existingScenes = (base.camera_scenes?.length
    ? normalizeCameraScenes(base, baseStart, baseEnd) ?? []
    : effectiveCameraScenes(base)
  ).map((scene) => ({ ...scene, crop: { ...scene.crop } }));

  const takenIds = new Set(existingScenes.map((scene) => scene.id));
  let scenes: CameraScene[] = [...existingScenes];
  let order: string[] = orderedCameraScenes({ ...base, camera_scenes: existingScenes }).map((scene) => scene.id);
  let cuts: ClipCut[] = [...base.cuts];

  // Expand continuous scene coverage to [newStart, newEnd]; newly covered
  // outside territory starts cut out ("system" splice gap) and only the chosen
  // additions are revealed.
  if (newStart < baseStart - BOUNDARY_EPS) {
    const gapId = uniqueId(`scene-gap-${Math.round(newStart * 1000)}`, takenIds);
    const firstCrop = existingScenes[0]?.crop ?? base.crop;
    scenes = [{ id: gapId, start: newStart, end: baseStart, crop: { ...firstCrop }, keyframes: [], source: "system" }, ...scenes];
    order = [gapId, ...order];
    cuts.push({ id: `splice-gap-${newStart.toFixed(3)}`, start: newStart, end: baseStart, source: "system" });
  }
  if (newEnd > baseEnd + BOUNDARY_EPS) {
    const gapId = uniqueId(`scene-gap-${Math.round(baseEnd * 1000)}`, takenIds);
    const lastCrop = existingScenes.at(-1)?.crop ?? base.crop;
    scenes = [...scenes, { id: gapId, start: baseEnd, end: newEnd, crop: { ...lastCrop }, keyframes: [], source: "system" }];
    order = [...order, gapId];
    cuts.push({ id: `splice-gap-${baseEnd.toFixed(3)}`, start: baseEnd, end: newEnd, source: "system" });
  }

  // Reveal each addition from cuts and split scenes cleanly at its boundaries.
  for (const item of cleaned) {
    cuts = subtractRangeFromCuts(cuts, item.start, item.end);
    ({ scenes, order } = splitSceneListAt(scenes, order, item.start, takenIds));
    ({ scenes, order } = splitSceneListAt(scenes, order, item.end, takenIds));

    // Apply auto-framed scenes only to newly revealed portions so any manual
    // framing already visible inside the original clip stays untouched.
    const detected = detectedByAdditionId?.get(item.id);
    if (detected?.length) {
      for (const piece of newlyRevealedSubranges(base, item.start, item.end)) {
        ({ scenes, order } = replaceRangeWithDetected(
          scenes,
          order,
          piece.start,
          piece.end,
          detected,
          base.crop,
          takenIds,
        ));
      }
    }
  }

  // Build final playback order:
  //   [before additions in the order picked] + [original clip & hidden gaps] + [after additions in the order picked]
  const sceneIdsForRange = (start: number, end: number): string[] => scenes
    .filter((scene) => {
      const mid = (scene.start + scene.end) / 2;
      return mid >= start && mid <= end;
    })
    .map((scene) => scene.id);

  const beforeIds: string[] = [];
  const afterIds: string[] = [];
  const placed = new Set<string>();

  for (const item of cleaned) {
    if (item.placement !== "before") continue;
    for (const id of sceneIdsForRange(item.start, item.end)) {
      if (!placed.has(id)) {
        placed.add(id);
        beforeIds.push(id);
      }
    }
  }
  for (const item of cleaned) {
    if (item.placement !== "after") continue;
    for (const id of sceneIdsForRange(item.start, item.end)) {
      if (!placed.has(id)) {
        placed.add(id);
        afterIds.push(id);
      }
    }
  }

  const remainingIds = order.filter((id) => !placed.has(id));
  const candidateOrder = [...beforeIds, ...remainingIds, ...afterIds];
  const chronologicalIds = scenes.map((scene) => scene.id);
  const isReordered = candidateOrder.some((id, index) => chronologicalIds[index] !== id);

  const finalCuts = normalizeCuts(cuts, newStart, newEnd);

  // Copy caption words ONLY for the added ranges (never for skipped episode gaps).
  const existingCaptionIds = new Set(base.captions.words.map((word) => word.id));
  const newlyAddedWords = words.filter((word) => (
    !existingCaptionIds.has(word.id)
    && cleaned.some((item) => word.end >= item.start - 0.05 && word.start <= item.end + 0.05)
  ));

  const nextTimeline: EditTimeline = {
    ...base,
    clip_start: newStart,
    clip_end: newEnd,
    cuts: finalCuts,
    crop_keyframes: [],
    camera_scenes: scenes,
    scene_order: isReordered ? candidateOrder : undefined,
    captions: {
      ...base.captions,
      words: [
        ...base.captions.words,
        ...wordsToCaptions(newlyAddedWords),
      ].sort((left, right) => left.start - right.start),
    },
  };

  return completeCaptionScript(nextTimeline);
}
