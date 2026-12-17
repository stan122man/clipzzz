import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TranscriptPanel } from "./TranscriptPanel";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail, TranscriptWord } from "../types";

const words: TranscriptWord[] = [
  { id: "w1", text: "More", start: 10, end: 10.4, speaker: "Jamie" },
  { id: "w2", text: "setup", start: 10.5, end: 11, speaker: "Jamie" },
  { id: "w3", text: "payoff", start: 12, end: 12.5, speaker: "Tony" },
];

const candidate: CandidateDetail = {
  id: "clip",
  sourceId: "source",
  sourceName: "episode.mp4",
  title: "Clip",
  start: 10,
  end: 13,
  duration: 3,
  transcriptPreview: "More setup payoff",
  status: "reviewing",
  scores: { overall: 80 },
  mediaUrl: "/proxy.mp4",
  sourceDuration: 100,
  words,
  segments: [],
  timeline: createDefaultTimeline(10, 13, words),
};

function renderPanel(overrides: Partial<Parameters<typeof TranscriptPanel>[0]> = {}) {
  const props = {
    candidate,
    clipEnd: 13,
    clipStart: 10,
    currentTime: 10.2,
    onSeek: vi.fn(),
    onSelectRange: vi.fn(),
    onTrimBoundary: vi.fn(),
    onEditWord: vi.fn(),
    onExtendClip: vi.fn(),
    ...overrides,
  };
  render(<TranscriptPanel {...props} />);
  return props;
}

function dragAcrossWords(from: HTMLElement, to: HTMLElement) {
  fireEvent.pointerDown(from, { button: 0, pointerId: 1 });
  fireEvent.pointerMove(to, { pointerId: 1 });
  fireEvent.pointerUp(to, { pointerId: 1 });
}

describe("TranscriptPanel", () => {
  it.each([
    { pane: 600, wordTop: 20, top: 52 },
    { pane: 600, wordTop: 530, top: 202 },
    { pane: 400, wordTop: 180, top: 72 },
    { pane: 200, wordTop: 90, top: 8 },
  ])("fits the complete menu or a scrollable menu in a $pane px pane", ({ pane, wordTop, top }) => {
    const rect = (y: number, height: number) => ({ top: y, bottom: y + height, height, left: 0, right: 380, width: 380, x: 0, y, toJSON: () => ({}) });
    const measure = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return rect(this.classList.contains("transcript-word") ? wordTop : 0, this.classList.contains("word-action-menu") ? 320 : this.classList.contains("transcript-body") ? pane : 24);
    });
    try {
      renderPanel({ onInsertWords: vi.fn(), onAdjustTiming: vi.fn() });
      const body = document.querySelector(".transcript-body") as HTMLElement;
      Object.defineProperty(body, "clientHeight", { configurable: true, value: pane });
      const word = screen.getByRole("button", { name: "setup" });
      fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
      fireEvent.pointerUp(word, { pointerId: 1 });
      const layer = screen.getByRole("toolbar", { name: "Actions for setup" }).parentElement!;
      expect(layer.style.top).toBe(`${top}px`);
      expect(layer.style.maxHeight).toBe(`${pane - 16}px`);
      // Interacting with the menu scrollbar must not dismiss the actions.
      fireEvent.pointerDown(layer);
      expect(screen.getByRole("button", { name: /Set as end of clip/ })).toBeInTheDocument();
      body.scrollTop = 500;
      fireEvent.scroll(body);
      expect(parseFloat(layer.style.top)).toBeGreaterThanOrEqual(508);
      // Recalculate after a panel/window resize, even without another word click.
      Object.defineProperty(body, "clientHeight", { configurable: true, value: 150 });
      fireEvent.resize(window);
      expect(layer.style.top).toBe("508px");
      expect(layer.style.maxHeight).toBe("134px");
    } finally {
      cleanup();
      measure.mockRestore();
    }
  });

  it("edits on two real pointer clicks even when native dblclick is captured", () => {
    const { onEditWord } = renderPanel();
    const word = screen.getByRole("button", { name: "setup" });
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
      fireEvent.pointerUp(document.body, { pointerId: 1 });
    }
    const input = screen.getByRole("textbox", { name: /Edit caption word/ });
    fireEvent.change(input, { target: { value: "corrected" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onEditWord).toHaveBeenCalledWith("w2", "corrected");
  });

  it.each(["before", "after"])("adds a missing phrase %s using the word menu", side => {
    const onInsertWords = vi.fn();
    renderPanel({ onInsertWords });
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: new RegExp(`Add word ${side}`) }));
    const input = screen.getByRole("textbox", { name: "Missing words or phrase" });
    fireEvent.change(input, { target: { value: "a missing phrase" } });
    fireEvent.submit(screen.getByRole("form", { name: `Add words ${side}` }));
    expect(onInsertWords).toHaveBeenCalledWith("w2", side, "a missing phrase");
  });

  it("shows inserted words after reload, and keeps hidden insertions restorable", () => {
    const manual = { id: "manual-test", text: "missing", originalText: "missing", start: 11.3, end: 11.7 };
    renderPanel({ scriptWords: [...candidate.timeline.captions.words, manual], captionWords: candidate.timeline.captions.words });
    const word = screen.getByRole("button", { name: "missing" });
    expect(word).toHaveClass("subtitle-hidden");
    fireEvent.doubleClick(word);
    expect(screen.getByRole("textbox", { name: /Edit caption word/ })).toHaveValue("missing");
  });

  it("keeps the insertion form open with a clear error when timing is impossible", () => {
    renderPanel({ onInsertWords: () => { throw new Error("Not enough time here."); } });
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 }); fireEvent.pointerUp(word, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: /Add word after/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "Missing words or phrase" }), { target: { value: "test" } });
    fireEvent.submit(screen.getByRole("form", { name: "Add words after" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Not enough time");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("restores only a single selected word from a larger removed section", () => {
    const onRestoreRange = vi.fn();
    renderPanel({ onRestoreRange, cuts: [{ id: "merged", start: 10, end: 13 }] });
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: /Add subtitle \+ video back/ }));
    expect(onRestoreRange).toHaveBeenCalledWith(10.48, 11.02, [words[1]]);
  });

  it("restores a pause without restoring adjacent words in the same cut", () => {
    const onRestoreRange = vi.fn();
    renderPanel({ onRestoreRange, cuts: [{ id: "merged", start: 10, end: 13 }] });
    fireEvent.click(screen.getByRole("button", { name: "Restore 1.00 second pause" }));
    expect(onRestoreRange).toHaveBeenCalledWith(11, 12, []);
  });

  it("selects the same range when dragging backwards", () => {
    const { onSelectRange } = renderPanel();
    dragAcrossWords(screen.getByRole("button", { name: "payoff" }), screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("button", { name: "Clip to selection" }));
    expect(onSelectRange).toHaveBeenCalledWith(10, 12.5);
  });

  it("offers restore, not removal again, for a selection of cut words", () => {
    const onRestoreRange = vi.fn(), onRemoveRange = vi.fn();
    renderPanel({ onRestoreRange, onRemoveRange, onSetWordSubtitles: vi.fn(), captionWords: candidate.timeline.captions.words, cuts: [{ id: "deleted", start: 10.48, end: 12.52 }] });
    dragAcrossWords(screen.getByRole("button", { name: "setup" }), screen.getByRole("button", { name: "payoff" }));
    expect(screen.queryByRole("button", { name: "Remove subtitle + video" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove captions only" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add subtitles + video back" }));
    expect(onRestoreRange).toHaveBeenCalledWith(10.48, 12.52, [words[1], words[2]]);
    expect(onRemoveRange).not.toHaveBeenCalled();
  });

  it("removes the selected words with Delete and keeps the key away from the timeline", () => {
    const onRemoveRange = vi.fn(), timelineDelete = vi.fn();
    const listener = (event: KeyboardEvent) => { if (event.key === "Delete") timelineDelete(); };
    window.addEventListener("keydown", listener);
    try {
      renderPanel({ onRemoveRange });
      // One clicked word is navigation, not a selection to delete.
      const single = screen.getByRole("button", { name: "setup" });
      fireEvent.pointerDown(single, { button: 0, pointerId: 1 });
      fireEvent.pointerUp(single, { pointerId: 1 });
      fireEvent.keyDown(document.body, { key: "Delete" });
      expect(onRemoveRange).not.toHaveBeenCalled();
      expect(timelineDelete).toHaveBeenCalledTimes(1);

      dragAcrossWords(screen.getByRole("button", { name: "setup" }), screen.getByRole("button", { name: "payoff" }));
      fireEvent.keyDown(document.body, { key: "Delete" });
      expect(onRemoveRange).toHaveBeenCalledWith(10.48, 12.52);
      expect(timelineDelete).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("button", { name: "Remove subtitle + video" })).not.toBeInTheDocument();
    } finally {
      window.removeEventListener("keydown", listener);
    }
  });

  it("offers restoration when a selection mixes kept and removed footage", () => {
    const onRestoreRange = vi.fn();
    renderPanel({ onRestoreRange, onRemoveRange: vi.fn(), cuts: [{ id: "deleted", start: 12, end: 12.5 }] });
    dragAcrossWords(screen.getByRole("button", { name: "setup" }), screen.getByRole("button", { name: "payoff" }));
    expect(screen.getByRole("button", { name: "Add subtitles + video back" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove subtitle + video" })).toBeInTheDocument();
  });

  it("keeps the floating menu out of the way until the drag finishes", () => {
    const { onSeek } = renderPanel();
    const first = screen.getByRole("button", { name: "More" });
    const last = screen.getByRole("button", { name: "payoff" });
    fireEvent.pointerDown(first, { button: 0, pointerId: 1 });
    fireEvent.pointerMove(last, { pointerId: 1 });
    expect(last).toHaveClass("selected");
    expect(screen.queryByRole("toolbar", { name: "Selected words" })).not.toBeInTheDocument();
    fireEvent.pointerUp(document.body, { pointerId: 1 });
    expect(screen.getByRole("toolbar", { name: "Selected words" })).toBeInTheDocument();
    expect(onSeek).not.toHaveBeenCalled();
    fireEvent.pointerMove(first, { pointerId: 1 });
    expect(last).toHaveClass("selected");
  });

  it("does not snap selection back when pointer-up is delivered to the captured starting word", () => {
    const { onSelectRange } = renderPanel();
    const first = screen.getByRole("button", { name: "More" });
    fireEvent.pointerDown(first, { button: 0, pointerId: 1 });
    fireEvent.pointerMove(screen.getByRole("button", { name: "payoff" }), { pointerId: 1 });
    fireEvent.pointerUp(first, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Clip to selection" }));
    expect(onSelectRange).toHaveBeenCalledWith(10, 12.5);
  });

  it("cancels selection cleanly and does not keep dragging after pointer cancellation", () => {
    renderPanel();
    const first = screen.getByRole("button", { name: "More" });
    const last = screen.getByRole("button", { name: "payoff" });
    fireEvent.pointerDown(first, { button: 0, pointerId: 1 });
    fireEvent.pointerMove(last, { pointerId: 1 });
    fireEvent.pointerCancel(window, { pointerId: 1 });
    fireEvent.pointerMove(last, { pointerId: 1 });
    fireEvent.pointerUp(last, { pointerId: 1 });
    expect(last).not.toHaveClass("selected");
    expect(screen.queryByRole("toolbar")).not.toBeInTheDocument();
  });

  it("finds the nearest word at the end of a line instead of dropping whitespace drags", () => {
    const { onSelectRange } = renderPanel();
    const boxes = [
      { left: 10, right: 50, top: 50, bottom: 70 },
      { left: 80, right: 130, top: 50, bottom: 70 },
      { left: 10, right: 60, top: 90, bottom: 110 },
    ];
    const buttons = words.map(w => screen.getByRole("button", { name: w.text }));
    buttons.forEach((button, index) => {
      const rect = boxes[index];
      vi.spyOn(button, "getBoundingClientRect").mockReturnValue({ ...rect, width: rect.right - rect.left, height: 20, x: rect.left, y: rect.top, toJSON: () => ({}) });
    });
    fireEvent.pointerDown(buttons[0], { button: 0, pointerId: 1, clientX: 20, clientY: 60 });
    fireEvent.pointerMove(document.body, { pointerId: 1, clientX: 180, clientY: 60 });
    fireEvent.pointerUp(document.body, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Clip to selection" }));
    expect(onSelectRange).toHaveBeenCalledWith(10, 11);
  });

  it("does not restart scrolling for each word already in the reading band", () => {
    const scroll = vi.fn();
    const previous = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = scroll;
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const top = this.classList.contains("transcript-body") ? 0 : 200;
      const height = this.classList.contains("transcript-body") ? 500 : 20;
      return { top, bottom: top + height, height, width: 300, left: 0, right: 300, x: 0, y: top, toJSON: () => ({}) };
    });
    try {
      renderPanel();
      expect(scroll).not.toHaveBeenCalled();
    } finally {
      cleanup();
      geometry.mockRestore();
      HTMLElement.prototype.scrollIntoView = previous;
    }
  });

  it("opens the Opus-style speech cleanup review before removing pauses", () => {
    const onSpeechCleanup = vi.fn();
    renderPanel({ onSpeechCleanup });
    fireEvent.click(screen.getByRole("button", { name: "Speech cleanup" }));
    expect(screen.getByRole("dialog", { name: "Speech cleanup" })).toBeInTheDocument();
    expect(screen.getByText("1", { selector: "b" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove all" }));
    expect(onSpeechCleanup).toHaveBeenCalledWith(.5, true);
  });

  it("seeks when a transcript word is clicked without dragging", () => {
    const { onSeek } = renderPanel();
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    expect(onSeek).toHaveBeenCalledWith(10.5);
  });

  it("opens the four daily word actions on a single click", () => {
    const onToggleWordSubtitle = vi.fn();
    const onRemoveRange = vi.fn();
    const onTrimBoundary = vi.fn();
    renderPanel({ onRemoveRange, onToggleWordSubtitle, onTrimBoundary });
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });

    expect(screen.getByRole("toolbar", { name: "Actions for setup" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Remove word subtitle/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Remove subtitle \+ video/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Set as start of clip/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Set as end of clip/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Remove word subtitle/ }));
    expect(onToggleWordSubtitle).toHaveBeenCalledWith(words[1]);

    fireEvent.pointerDown(word, { button: 0, pointerId: 2 });
    fireEvent.pointerUp(word, { pointerId: 2 });
    fireEvent.click(screen.getByRole("button", { name: /Remove subtitle \+ video/ }));
    expect(onRemoveRange).toHaveBeenCalledWith(10.48, 11.02);
  });

  it("shows a selection toolbar after dragging and clips to the selection", () => {
    const { onSelectRange } = renderPanel();
    dragAcrossWords(screen.getByRole("button", { name: "setup" }), screen.getByRole("button", { name: "payoff" }));
    fireEvent.click(screen.getByRole("button", { name: /clip to selection/i }));
    expect(onSelectRange).toHaveBeenCalledWith(10.5, 12.5);
  });

  it("keeps selection actions inside the transcript at either horizontal edge", () => {
    renderPanel();
    const body = document.querySelector(".transcript-body") as HTMLElement;
    const first = screen.getByRole("button", { name: "setup" });
    const last = screen.getByRole("button", { name: "payoff" });
    vi.spyOn(body, "getBoundingClientRect").mockReturnValue({
      bottom: 500, height: 400, left: 0, right: 480, top: 100, width: 480, x: 0, y: 100, toJSON: () => ({}),
    });
    vi.spyOn(last, "getBoundingClientRect").mockReturnValue({
      bottom: 180, height: 24, left: 450, right: 478, top: 156, width: 28, x: 450, y: 156, toJSON: () => ({}),
    });

    dragAcrossWords(first, last);

    const toolbar = screen.getByRole("toolbar", { name: "Selected words" });
    expect(toolbar.parentElement).toHaveClass("transcript-floating-layer", "align-end");
  });

  it("removes captions only for a multi-word selection without cutting video", () => {
    const onSetWordSubtitles = vi.fn();
    const onRemoveRange = vi.fn();
    renderPanel({
      captionWords: candidate.timeline.captions.words,
      onRemoveRange,
      onSetWordSubtitles,
    });
    dragAcrossWords(screen.getByRole("button", { name: "setup" }), screen.getByRole("button", { name: "payoff" }));
    fireEvent.click(screen.getByRole("button", { name: /Remove captions only/ }));
    expect(onSetWordSubtitles).toHaveBeenCalledWith([words[1], words[2]], false);
    expect(onRemoveRange).not.toHaveBeenCalled();
  });

  it.each([false, true])("offers both actions for mixed captions, applying visible=%s without cutting footage", (visible) => {
    const onSetWordSubtitles = vi.fn(), onRemoveRange = vi.fn();
    const caption = { ...candidate.timeline.captions.words[1], id: "saved-setup" };
    renderPanel({ captionWords: [caption], onSetWordSubtitles, onRemoveRange });
    dragAcrossWords(screen.getByRole("button", {name:"setup"}), screen.getByRole("button", {name:"payoff"}));
    expect(screen.getByRole("button", {name:"Remove captions only"})).toBeInTheDocument();
    expect(screen.getByRole("button", {name:"Restore captions"})).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", {name:visible ? "Restore captions" : "Remove captions only"}));
    expect(onSetWordSubtitles).toHaveBeenCalledWith([{...words[1],id:"saved-setup"},words[2]],visible);
    expect(onRemoveRange).not.toHaveBeenCalled();
  });

  it("offers restore alone when all selected captions are removed", () => {
    const onSetWordSubtitles = vi.fn();
    renderPanel({captionWords:[],onSetWordSubtitles});
    dragAcrossWords(screen.getByRole("button", {name:"setup"}), screen.getByRole("button", {name:"payoff"}));
    expect(screen.queryByRole("button", {name:"Remove captions only"})).toBeNull();
    fireEvent.click(screen.getByRole("button", {name:"Restore captions"}));
    expect(onSetWordSubtitles).toHaveBeenCalledWith([words[1],words[2]],true);
  });

  it("trims a boundary from the selection toolbar", () => {
    const { onTrimBoundary } = renderPanel();
    dragAcrossWords(screen.getByRole("button", { name: "More" }), screen.getByRole("button", { name: "setup" }));
    fireEvent.click(screen.getByRole("button", { name: /end here/i }));
    expect(onTrimBoundary).toHaveBeenCalledWith("end", 11);
  });

  it("corrects a caption word from a double-click inline edit", () => {
    const { onEditWord } = renderPanel();
    fireEvent.doubleClick(screen.getByRole("button", { name: "payoff" }));
    const input = screen.getByRole("textbox", { name: /edit caption word/i });
    fireEvent.change(input, { target: { value: "Payoff!" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onEditWord).toHaveBeenCalledWith("w3", "Payoff!");
  });

  it("keeps a saved caption correction visible in the editable transcript", () => {
    const correctedWords = candidate.timeline.captions.words.map((word) => (
      word.id === "w3" ? { ...word, text: "Payoff!" } : word
    ));
    renderPanel({ captionWords: correctedWords });

    expect(screen.getByRole("button", { name: "Payoff!" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "payoff" })).not.toBeInTheDocument();

    fireEvent.doubleClick(screen.getByRole("button", { name: "Payoff!" }));
    expect(screen.getByRole("textbox", { name: /edit caption word/i })).toHaveValue("Payoff!");
  });

  it("adjusts caption timing through the inline timing popover", () => {
    const onAdjustTiming = vi.fn();
    renderPanel({ onAdjustTiming });
    dragAcrossWords(screen.getByRole("button", { name: "More" }), screen.getByRole("button", { name: "setup" }));
    fireEvent.click(screen.getByRole("button", { name: /timing/i }));
    expect(screen.getByRole("dialog", { name: /adjust word timing/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onAdjustTiming).toHaveBeenCalledWith(["w1", "w2"], 10, 11);
  });

  it("removes and restores pauses through the pause chip", () => {
    const onRemoveRange = vi.fn();
    renderPanel({ onRemoveRange });
    fireEvent.click(screen.getByRole("button", { name: /remove 1\.00 second pause/i }));
    expect(onRemoveRange).toHaveBeenCalledWith(11.2, 11.92);

    cleanup();
    const onRestoreCut = vi.fn();
    renderPanel({ onRestoreCut, cuts: [{ id: "c1", start: 11.04, end: 11.96 }] });
    fireEvent.click(screen.getByRole("button", { name: /restore 1\.00 second pause/i }));
    expect(onRestoreCut).toHaveBeenCalledWith("c1");
  });

  it("offers extend clip and script search in the heading", () => {
    const { onExtendClip } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /extend clip/i }));
    expect(onExtendClip).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "1.00s" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Search script" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Search script" }), { target: { value: "payoff" } });
    expect(screen.getByRole("button", { name: "payoff" })).toHaveClass("search-match");
  });

  it("dismisses transient script tools with Escape", () => {
    renderPanel({ onSpeechCleanup: vi.fn() });
    fireEvent.click(screen.getByRole("button", { name: "Speech cleanup" }));
    expect(screen.getByRole("dialog", { name: "Speech cleanup" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Speech cleanup" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Search script" }));
    expect(screen.getByRole("textbox", { name: "Search script" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "Search script" })).not.toBeInTheDocument();

    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    expect(screen.getByRole("toolbar", { name: "Actions for setup" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("toolbar", { name: "Actions for setup" })).not.toBeInTheDocument();
  });

  it("dismisses script popovers when the user returns to the canvas", () => {
    renderPanel({ onSpeechCleanup: vi.fn() });
    fireEvent.click(screen.getByRole("button", { name: "Speech cleanup" }));
    const word = screen.getByRole("button", { name: "setup" });
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    fireEvent.pointerDown(document.body);

    expect(screen.queryByRole("dialog", { name: "Speech cleanup" })).not.toBeInTheDocument();
    expect(screen.queryByRole("toolbar", { name: "Actions for setup" })).not.toBeInTheDocument();
  });

  it("matches saved caption words by timing when their IDs differ from transcript IDs", () => {
    const onToggleWordSubtitle = vi.fn();
    renderPanel({
      captionWords: words.map((word, index) => ({ ...word, id: `caption-${index}`, originalText: word.text, lineBreakAfter: false })),
      onToggleWordSubtitle,
    });
    const word = screen.getByRole("button", { name: "setup" });
    expect(word).not.toHaveClass("subtitle-hidden");
    fireEvent.pointerDown(word, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(word, { pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: /Remove word subtitle/ }));
    expect(onToggleWordSubtitle).toHaveBeenCalledWith(expect.objectContaining({ id: "caption-1", text: "setup" }));
  });

  it("does not rebuild the long script when an unrelated parent update keeps its props unchanged", () => {
    let wordReads = 0;
    const measuredCandidate = { ...candidate };
    Object.defineProperty(measuredCandidate, "words", {
      configurable: true,
      get: () => { wordReads += 1; return words; },
    });
    const stableProps = {
      candidate: measuredCandidate,
      clipEnd: 13,
      clipStart: 10,
      currentTime: 10.2,
      onSeek: vi.fn(),
      onSelectRange: vi.fn(),
      onTrimBoundary: vi.fn(),
    };
    const view = render(<TranscriptPanel {...stableProps} />);
    const readsAfterFirstRender = wordReads;
    view.rerender(<TranscriptPanel {...stableProps} />);
    expect(wordReads).toBe(readsAfterFirstRender);

    view.rerender(<TranscriptPanel {...stableProps} currentTime={12.1} />);
    expect(wordReads).toBeGreaterThan(readsAfterFirstRender);
  });
});
