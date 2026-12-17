import { cleanup, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { normalizeCandidateDetail } from "../api";
import { editCaptionText, ensureCaptionScript } from "../lib/captionEditing";
import { completeCaptionScript, createDefaultTimeline, extendClipBounds } from "../lib/timeline";
import type { CandidateDetail, EditTimeline, TranscriptWord } from "../types";
import { TranscriptPanel } from "./TranscriptPanel";

// An episode, and a clip that starts as its middle three words.
const episode: TranscriptWord[] = [
  { id: "w0", text: "Earlier", start: 8, end: 8.4 },
  { id: "w1", text: "More", start: 10, end: 10.4 },
  { id: "w2", text: "setup", start: 10.5, end: 11 },
  { id: "w3", text: "payoff", start: 12, end: 12.5 },
  { id: "w4", text: "then", start: 13.2, end: 13.5 },
  { id: "w5", text: "another", start: 13.6, end: 14 },
  { id: "w6", text: "bit", start: 14.1, end: 14.4 },
];
const inClip = episode.slice(1, 4);

/** The clip after one subtitle was corrected: from here on it carries its own script. */
const edited = (): EditTimeline => editCaptionText(ensureCaptionScript(createDefaultTimeline(10, 13, inClip), episode), "w2", "set-up");

const shown = (timeline: EditTimeline) => {
  const candidate: CandidateDetail = {
    id: "clip", sourceId: "source", sourceName: "episode.mp4", title: "Clip", start: 10, end: 13, duration: 3, transcriptPreview: "",
    status: "reviewing", scores: { overall: 80 }, mediaUrl: "/proxy.mp4", sourceDuration: 100, words: episode, segments: [], timeline,
  };
  render(<TranscriptPanel candidate={candidate} captionWords={timeline.captions.words} clipEnd={timeline.clip_end} clipStart={timeline.clip_start} currentTime={10.2}
    onEditWord={vi.fn()} onExtendClip={vi.fn()} onSeek={vi.fn()} onSelectRange={vi.fn()} onTrimBoundary={vi.fn()} scriptWords={timeline.captions.scriptWords} />);
  return ["Earlier", "More", "set-up", "payoff", "then", "another", "bit"].filter((word) => screen.queryByRole("button", { name: new RegExp(`^${word}\\b`) }) ?? screen.queryByText(word));
};

describe("footage added to a clip whose subtitles were edited", () => {
  it("has a script that stops where the clip used to end - the starting point", () => {
    expect(edited().captions.scriptWords?.map((word) => word.text)).toEqual(["More", "set-up", "payoff"]);
  });

  it("adds the new words to the script as well as to the subtitles", () => {
    const extended = extendClipBounds(edited(), episode, 8, 14.5);
    expect(extended.captions.words.map((word) => word.text)).toEqual(["Earlier", "More", "set-up", "payoff", "then", "another", "bit"]);
    expect(extended.captions.scriptWords?.map((word) => word.text)).toEqual(["Earlier", "More", "set-up", "payoff", "then", "another", "bit"]);
  });

  it("shows the added words in the transcript panel", () => {
    expect(shown(extendClipBounds(edited(), episode, 10, 14.5))).toEqual(["More", "set-up", "payoff", "then", "another", "bit"]);
  });

  it("keeps a subtitle that was deleted on purpose out of the subtitles while the script still lists it", () => {
    const base = edited();
    const withoutPayoff = { ...base, captions: { ...base.captions, words: base.captions.words.filter((word) => word.id !== "w3") } };
    const extended = extendClipBounds(withoutPayoff, episode, 10, 14.5);
    expect(extended.captions.words.map((word) => word.text)).toEqual(["More", "set-up", "then", "another", "bit"]);
    expect(extended.captions.scriptWords?.map((word) => word.text)).toEqual(["More", "set-up", "payoff", "then", "another", "bit"]);
  });

  it("leaves a clip without its own script exactly as it was", () => {
    const plain = createDefaultTimeline(10, 13, inClip);
    expect(completeCaptionScript(plain)).toBe(plain);
    expect(extendClipBounds(plain, episode, 10, 14.5).captions).not.toHaveProperty("scriptWords");
    const complete = extendClipBounds(edited(), episode, 10, 14.5);
    expect(completeCaptionScript(complete)).toBe(complete);
  });

  it("does not list a word twice when the script holds it under another id", () => {
    const base = edited();
    const renamed = { ...base, captions: { ...base.captions, scriptWords: base.captions.scriptWords!.map((word) => word.id === "w3" ? { ...word, id: "template-3" } : word) } };
    expect(completeCaptionScript(renamed)).toBe(renamed);
  });

  it("repairs a clip that was extended before this fix when it is opened", () => {
    // What the old code saved: subtitles for the added part, script without it.
    const base = edited();
    const added = extendClipBounds({ ...base, captions: { ...base.captions, scriptWords: undefined } }, episode, 10, 14.5);
    const broken = { ...added, captions: { ...added.captions, scriptWords: base.captions.scriptWords } };
    expect(broken.captions.scriptWords?.map((word) => word.text)).toEqual(["More", "set-up", "payoff"]);
    // ...and what the panel showed for it: nothing past the old end.
    expect(shown(broken)).toEqual(["More", "set-up", "payoff"]);
    cleanup();

    const opened = normalizeCandidateDetail({ id: "clip", start: 10, end: 14.5, words: episode, timeline: broken });
    expect(opened.timeline.captions.scriptWords?.map((word) => word.text)).toEqual(["More", "set-up", "payoff", "then", "another", "bit"]);
    expect(shown(opened.timeline)).toEqual(["More", "set-up", "payoff", "then", "another", "bit"]);
    // The words the rest of the editor works from cover the added part too.
    expect(opened.words.filter((word) => word.start >= 10).map((word) => word.text)).toEqual(["More", "set-up", "payoff", "then", "another", "bit"]);
  });
});
