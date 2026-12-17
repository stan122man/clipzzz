import { describe, expect, it } from "vitest";
import { createDefaultTimeline, activeCaptionWindow } from "./timeline";
import { editCaptionText, ensureCaptionScript, insertCaptionWords } from "./captionEditing";
const source = [{ id: "a", text: "Hello", start: 1, end: 2 }, { id: "b", text: "friend", start: 4, end: 5 }];
const make = () => ensureCaptionScript(createDefaultTimeline(0, 6, source), source);
describe("caption editing", () => {
  it("splits a sentence pasted into Edit word into individual timed captions", () => {
    const t = make(); t.captions.style.maxWordsPerCard = 1;
    t.captions.words[0].lineBreakAfter = true;
    const next = editCaptionText(t, "a", "I mean I don't mind");
    const added = next.captions.words.filter(w => w.start < 2);
    expect(added.map(w => w.text)).toEqual(["I", "mean", "I", "don't", "mind"]);
    expect(added[0].id).toBe("a");
    expect(added.at(-1)!.end).toBe(2);
    expect(added.at(-1)!.lineBreakAfter).toBe(true);
    expect(added.slice(0, -1).every(w => !w.lineBreakAfter)).toBe(true);
    expect(new Set(added.map(w => w.id)).size).toBe(5);
    for (const word of added) expect(activeCaptionWindow(next.captions.words, (word.start + word.end) / 2, 1).map(w => w.text)).toEqual([word.text]);
    expect(next.captions.style).toEqual(t.captions.style);
    expect(next.cuts).toBe(t.cuts);
    expect(t.captions.words[0].text).toBe("Hello");
  });
  it("keeps a phrase edit of a hidden word hidden but restorable", () => {
    const t = make(); t.captions.words = t.captions.words.filter(w => w.id !== "b");
    const next = editCaptionText(t, "b", "old friend");
    expect(next.captions.words).toEqual(t.captions.words);
    expect(next.captions.scriptWords!.filter(w => w.start >= 4).map(w => w.text)).toEqual(["old", "friend"]);
  });
  it("inserts the missing Jordan sentence without changing one-word display", () => {
    const t = createDefaultTimeline(2247, 2254, [
      { id: "carin", text: "Carin,", start: 2247.53, end: 2249.028 },
      { id: "selected", text: "selected", start: 2251.98, end: 2252.815 },
    ]);
    t.captions.style.maxWordsPerCard = 1;
    const phrase = "I mean I don't mind, I'm just wondering why you";
    const next = insertCaptionWords(t, "selected", "before", phrase);
    const added = next.captions.words.filter(w => w.id.startsWith("manual-"));
    expect(added.map(w => w.text).join(" ")).toBe(phrase);
    expect(added[0].start).toBeCloseTo(2249.028);
    expect(added.at(-1)!.end).toBeCloseTo(2251.98);
    for (const w of added) expect(activeCaptionWindow(next.captions.words, (w.start + w.end) / 2, next.captions.style.maxWordsPerCard).map(x => x.text)).toEqual([w.text]);
  });

  it.each(["before", "after"] as const)("inserts a phrase %s, with ordered non-overlapping timings", side => {
    const original = make();
    const next = insertCaptionWords(original, side === "before" ? "b" : "a", side, "my good");
    const added = next.captions.words.filter(w => w.id.startsWith("manual-"));
    expect(added.map(w => w.text)).toEqual(["my", "good"]);
    expect(added[0].start).toBeGreaterThanOrEqual(2);
    expect(added[1].end).toBeLessThanOrEqual(4);
    expect(added[0].end).toBe(added[1].start);
    expect(new Set(next.captions.words.map(w => w.id)).size).toBe(4);
    expect(next.captions.scriptWords).toEqual(next.captions.words);
    expect(activeCaptionWindow(next.captions.words, (added[0].start + added[0].end) / 2, 4).map(w => w.text)).toContain("my");
    expect(next.cuts).toBe(original.cuts);
    expect(original.captions.words).toHaveLength(2);
  });
  it.each(["before", "after"] as const)("shares the anchor slot when no gap exists %s", side => {
    const original = createDefaultTimeline(1, 2, [source[0]]);
    const next = insertCaptionWords(original, "a", side, "oh yes");
    expect(next.captions.words.map(w => w.text)).toEqual(side === "before" ? ["oh", "yes", "Hello"] : ["Hello", "oh", "yes"]);
    expect(next.captions.words[0].start).toBe(1);
    expect(next.captions.words.at(-1)!.end).toBe(2);
    expect(next.captions.words.every((w, i, all) => w.end > w.start && (!i || w.start >= all[i - 1].end))).toBe(true);
  });
  it("stays outside deleted footage and preserves unrelated cuts", () => {
    const t = make(); t.cuts = [{ id: "cut", start: 2, end: 3.9 }];
    const next = insertCaptionWords(t, "b", "before", "yes");
    expect(next.captions.words.find(w => w.id.startsWith("manual-"))!.start).toBeGreaterThanOrEqual(3.9);
    expect(next.cuts).toEqual(t.cuts);
    expect(() => insertCaptionWords({ ...t, cuts: [{ id: "cut", start: 4, end: 5 }] }, "b", "before", "yes")).toThrow(/Restore/);
  });
  it("preserves hidden words and spelling edits in the saved script", () => {
    const t = make(); t.captions.words = t.captions.words.filter(w => w.id !== "b");
    const next = editCaptionText(t, "b", "mate");
    expect(next.captions.words).toHaveLength(1);
    expect(next.captions.scriptWords!.find(w => w.id === "b")!.text).toBe("mate");
    expect(next.captions.scriptWords!.find(w => w.id === "b")!.originalText).toBe("friend");
  });
  it("keeps line breaks after the inserted phrase and handles repeated insertion", () => {
    const t = make(); t.captions.words[0].lineBreakAfter = true;
    const next = insertCaptionWords(t, "a", "after", "dear");
    const inserted = next.captions.words.find(w => w.id.startsWith("manual-"))!;
    expect(inserted.lineBreakAfter).toBe(true);
    expect(next.captions.words[0].lineBreakAfter).toBe(false);
    expect(insertCaptionWords(next, inserted.id, "after", "old").captions.words).toHaveLength(4);
  });
  it("rejects impossible timing and ignores empty input", () => {
    const t = createDefaultTimeline(1, 1.02, [{ ...source[0], end: 1.02 }]);
    expect(() => insertCaptionWords(t, "a", "after", "long phrase")).toThrow(/Not enough time/);
    expect(insertCaptionWords(t, "a", "after", " ")).toBe(t);
    expect(editCaptionText(t, "a", " ")).toBe(t);
  });
});
