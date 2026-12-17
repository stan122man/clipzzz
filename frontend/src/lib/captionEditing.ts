import type { CaptionWord, EditTimeline, TranscriptWord } from "../types";

export type WordSide = "before" | "after";

/** Preserve the complete editable script, including currently hidden words. */
export function ensureCaptionScript(timeline: EditTimeline, source: TranscriptWord[]): EditTimeline {
  if (timeline.captions.scriptWords) return timeline;
  const captions = timeline.captions.words;
  const matched = new Set<string>();
  const script = source.filter(w => w.end >= timeline.clip_start - .05 && w.start <= timeline.clip_end + .05).map(word => {
    const caption = captions.find(c => c.id === word.id) ?? captions.find(c => !c.id.startsWith("manual-") && Math.abs(c.start - word.start) + Math.abs(c.end - word.end) <= .12);
    if (caption) { matched.add(caption.id); return { ...caption }; }
    return { ...word, originalText: word.text, lineBreakAfter: false };
  });
  return { ...timeline, captions: { ...timeline.captions, scriptWords: [...script, ...captions.filter(w => !matched.has(w.id))].sort((a, b) => a.start - b.start) } };
}

/** Caption-only changes: source transcript, footage and cuts stay untouched. */
export function editCaptionText(timeline: EditTimeline, id: string, text: string): EditTimeline {
  const clean = text.trim();
  if (!clean) return timeline;
  const script = [...new Map([...(timeline.captions.scriptWords ?? []), ...timeline.captions.words].map(w => [w.id, w])).values()];
  const anchor = script.find(word => word.id === id);
  if (!anchor) return timeline;
  // A pasted sentence is not one caption token. Give each word its own slot so
  // one-word templates still show one word, in both preview and burned exports.
  const tokens = clean.split(/\s+/);
  const step = (anchor.end - anchor.start) / tokens.length;
  const replacement: CaptionWord[] = tokens.map((token, index) => ({
    ...anchor, id: index === 0 ? id : `manual-${crypto.randomUUID()}`,
    text: token, originalText: index === 0 ? anchor.originalText : "",
    start: anchor.start + index * step,
    end: index === tokens.length - 1 ? anchor.end : anchor.start + (index + 1) * step,
    lineBreakAfter: index === tokens.length - 1 ? anchor.lineBreakAfter : false,
  }));
  const update = (words: CaptionWord[]) => words.flatMap(word => word.id === id ? replacement : [word]);
  return { ...timeline, captions: { ...timeline.captions,
    words: update(timeline.captions.words),
    scriptWords: update(script),
  } };
}

export function insertCaptionWords(timeline: EditTimeline, anchorId: string, side: WordSide, text: string): EditTimeline {
  const tokens = text.trim().split(/\s+/).filter(Boolean);
  if (!tokens.length) return timeline;
  const words = [...timeline.captions.words].sort((a, b) => a.start - b.start);
  const index = words.findIndex(w => w.id === anchorId);
  const anchor = words[index];
  if (!anchor) throw new Error("Restore this word's subtitle before adding words beside it.");
  if (timeline.cuts.some(c => c.start < anchor.end && c.end > anchor.start)) throw new Error("Restore this word's video before adding words beside it.");
  // Use the neighbouring gap, bounded by cuts and clip edges. Never insert into
  // deleted footage or stretch the clip to manufacture more time.
  const before = side === "before";
  const left = Math.max(timeline.clip_start, words[index - 1]?.end ?? timeline.clip_start,
    ...timeline.cuts.filter(c => c.end <= anchor.start).map(c => c.end));
  const right = Math.min(timeline.clip_end, words[index + 1]?.start ?? timeline.clip_end,
    ...timeline.cuts.filter(c => c.start >= anchor.end).map(c => c.start));
  let start = before ? Math.max(left, anchor.start - tokens.length * .35) : anchor.end;
  let end = before ? anchor.start : Math.min(right, anchor.end + tokens.length * .35);
  let adjusted = anchor;
  if (end - start < tokens.length * .08) {
    // No gap: share the anchor's existing slot rather than overlapping captions.
    const from = Math.max(timeline.clip_start, anchor.start);
    const to = Math.min(timeline.clip_end, anchor.end);
    const step = (to - from) / (tokens.length + 1);
    if (step < .04) throw new Error("Not enough time here. Choose a nearby word with a longer gap, or adjust its Timing first.");
    start = before ? from : from + step;
    end = before ? to - step : to;
    adjusted = before ? { ...anchor, start: end } : { ...anchor, end: start };
  }
  const step = (end - start) / tokens.length;
  const added: CaptionWord[] = tokens.map((token, i) => ({
    id: `manual-${crypto.randomUUID()}`, text: token, originalText: "",
    start: start + step * i, end: start + step * (i + 1),
    speaker: anchor.speaker, lineBreakAfter: false,
  }));
  if (!before && anchor.lineBreakAfter) {
    adjusted = { ...adjusted, lineBreakAfter: false };
    added[added.length - 1].lineBreakAfter = true;
  }
  const updated = [...words.map(w => w.id === anchorId ? adjusted : w), ...added].sort((a, b) => a.start - b.start);
  return { ...timeline, captions: { ...timeline.captions, words: updated,
    style: { ...timeline.captions.style, enabled: true },
    scriptWords: [...new Map([...(timeline.captions.scriptWords ?? []), ...updated].map(w => [w.id, w])).values()].sort((a, b) => a.start - b.start),
  } };
}
