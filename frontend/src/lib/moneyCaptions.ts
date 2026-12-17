import type { CaptionWord, ClipCut } from "../types";

const prefix = /^[£$€¥](?:[0-9]{1,3}(?:,[0-9]{3})*)?$/;
const suffix = /^(?:,[0-9]{3}|\.[0-9]{2})[.!?,:;]?$/;
const number = /^[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?[!?,:;]?$/;

/** One display token per explicit price. Source words are never mutated. */
export function groupMoneyCaptions(words: CaptionWord[], cuts: ClipCut[] = []): CaptionWord[] {
  const result: CaptionWord[] = [];
  let index = 0;
  while (index < words.length) {
    const first = words[index++];
    let merged = first;
    let text = first.text.trim();
    while (index < words.length && prefix.test(text)) {
      const following = words[index];
      const tail = following.text.trim();
      const gap = following.start - merged.end;
      if (gap < 0 || gap > .15 || following.end <= merged.end) break;
      if (merged.speaker !== following.speaker) break;
      if (cuts.some(c => c.start < following.end && c.end > first.start)) break;
      if (merged.lineBreakAfter) break;
      let combined: string;
      if (["£", "$", "€", "¥"].includes(text) && number.test(tail)) {
        combined = text + tail;
      } else if (suffix.test(tail)) {
        const original = (first.originalText ?? first.text).trim();
        if (merged.text === first.text && text.split(",").length > original.split(",").length && prefix.test(original)) {
          if (text !== original + tail.replace(/[.!?,:;]+$/, "")) break;
          combined = text;
        } else combined = text + tail;
      } else break;
      merged = { ...merged, text: combined, end: following.end, lineBreakAfter: following.lineBreakAfter ?? false };
      text = combined;
      index++;
    }
    result.push(merged);
  }
  return result;
}
