import type { AudioLevel, EditTimeline, MontagePiece } from "../types";

export const MAX_AUDIO_GAIN = 4;

export interface AudioLevelSuggestion {
  targetLufs: number;
  summary: string;
  levels: AudioLevel[];
  parts: Array<{ label: string; start: number; end: number; loudness?: number; gain: number; note: string }>;
}

/** One adjustable stretch of the clip shown in the Audio panel. */
export interface AudioLevelPart {
  key: string;
  label: string;
  start: number;
  end: number;
  gain: number;
}

const clampGain = (gain: number) => Math.min(MAX_AUDIO_GAIN, Math.max(0, gain));

/** The level applied to the clip's own sound at a source time (1 = unchanged). */
export function audioLevelAt(timeline: Pick<EditTimeline, "audio_levels">, time: number): number {
  for (const level of timeline.audio_levels ?? []) {
    if (time >= level.start && time < level.end) return level.gain;
  }
  return 1;
}

/** Loudest the clip's own sound gets, as a multiple of the untouched source. */
export function peakSourceLevel(timeline: Pick<EditTimeline, "audio_levels" | "volume">): number {
  return timeline.volume * Math.max(1, ...(timeline.audio_levels ?? []).map((level) => level.gain));
}

/**
 * Set one range's level, trimming whatever it overlaps so ranges never
 * collide. A gain of 1 simply clears the range.
 */
export function setAudioLevel(levels: AudioLevel[] | undefined, start: number, end: number, gain: number): AudioLevel[] {
  const next: AudioLevel[] = [];
  for (const level of levels ?? []) {
    if (level.end <= start + .001 || level.start >= end - .001) { next.push(level); continue; }
    if (level.start < start - .02) next.push({ ...level, id: `${level.id}-a`, end: start });
    if (level.end > end + .02) next.push({ ...level, id: `${level.id}-b`, start: end });
  }
  const wanted = clampGain(gain);
  if (end - start >= .02 && Math.abs(wanted - 1) >= .005) {
    next.push({ id: `level-${Math.round(start * 1000)}`, start, end, gain: Math.round(wanted * 1000) / 1000 });
  }
  return next.sort((a, b) => a.start - b.start || a.end - b.end);
}

const clipTimeLabel = (timeline: Pick<EditTimeline, "clip_start">, start: number, end: number) =>
  `${Math.max(0, start - timeline.clip_start).toFixed(1)}s – ${Math.max(0, end - timeline.clip_start).toFixed(1)}s`;

/**
 * The stretches a human adjusts: each montage part (neighbouring stretches of
 * one episode count as one), otherwise the saved levels plus the chunk under
 * the playhead.
 */
export function audioLevelParts(timeline: EditTimeline, pieces: MontagePiece[] | undefined, currentTime: number): AudioLevelPart[] {
  const groups: Array<{ start: number; end: number; label: string; sourceId: string }> = [];
  for (const piece of pieces ?? []) {
    const start = Math.max(timeline.clip_start, piece.start);
    const end = Math.min(timeline.clip_end, piece.end);
    if (end - start <= 0) continue;
    const last = groups.at(-1);
    const sourceId = piece.sourceId ?? "";
    if (last && sourceId && last.sourceId === sourceId && Math.abs(last.end - start) < .01) { last.end = end; continue; }
    groups.push({ start, end, label: piece.title || `Part ${groups.length + 1}`, sourceId });
  }
  const parts = groups.filter((group) => group.end - group.start >= .4);
  if (parts.length >= 2) {
    return parts.map((part, index) => ({
      key: `part-${index}`, label: `${index + 1}. ${part.label}`, start: part.start, end: part.end,
      gain: audioLevelAt(timeline, (part.start + part.end) / 2),
    }));
  }
  const rows: AudioLevelPart[] = (timeline.audio_levels ?? []).map((level) => ({
    key: level.id, label: clipTimeLabel(timeline, level.start, level.end), start: level.start, end: level.end, gain: level.gain,
  }));
  const scenes = timeline.camera_scenes ?? [];
  const scene = scenes.length > 1 ? scenes.find((item) => currentTime >= item.start && currentTime < item.end) : undefined;
  if (scene && !rows.some((row) => Math.abs(row.start - scene.start) < .02 && Math.abs(row.end - scene.end) < .02)) {
    rows.push({
      key: `scene-${scene.id}`, label: `Chunk at playhead · ${clipTimeLabel(timeline, scene.start, scene.end)}`,
      start: scene.start, end: scene.end, gain: audioLevelAt(timeline, (scene.start + scene.end) / 2),
    });
  }
  return rows.sort((a, b) => a.start - b.start);
}
