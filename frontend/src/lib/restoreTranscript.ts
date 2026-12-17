import type { EditTimeline, TranscriptWord } from "../types";

/** Restore only the requested interval, never an entire merged cut by accident. */
export function restoreTranscriptRange(timeline: EditTimeline, start: number, end: number, selected: TranscriptWord[]): EditTimeline {
  const from = Math.max(timeline.clip_start, start);
  const to = Math.min(timeline.clip_end, end);
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return timeline;
  const cuts = timeline.cuts.flatMap(cut => {
    if (cut.end <= from || cut.start >= to) return [cut];
    return [
      ...(cut.start < from ? [{ ...cut, end: from }] : []),
      ...(cut.end > to ? [{ ...cut, id: cut.start < from ? `${cut.id}-after-${to}` : cut.id, start: to }] : []),
    ];
  });
  const words = [...timeline.captions.words];
  for (const word of selected) {
    if (word.end <= from || word.start >= to) continue;
    const exists = words.some(caption => caption.id === word.id || Math.abs(caption.start - word.start) + Math.abs(caption.end - word.end) <= .12);
    if (exists) continue;
    const saved = timeline.captions.scriptWords?.find(caption => caption.id === word.id);
    words.push(saved ? { ...saved } : { ...word, originalText: word.text, lineBreakAfter: false });
  }
  words.sort((a, b) => a.start - b.start);
  return { ...timeline, cuts, captions: { ...timeline.captions, words } };
}
