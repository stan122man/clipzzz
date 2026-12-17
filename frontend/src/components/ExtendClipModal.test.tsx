import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail, TranscriptWord } from "../types";
import { ExtendClipModal } from "./ExtendClipModal";

const words: TranscriptWord[] = [
  { id: "w1", text: "Opening", start: 2, end: 2.8 },
  { id: "w2", text: "setup.", start: 2.9, end: 3.6 },
  { id: "w3", text: "Main", start: 10, end: 10.6 },
  { id: "w4", text: "story", start: 10.7, end: 11.4 },
  { id: "w5", text: "continues.", start: 11.5, end: 12.6 },
  { id: "w6", text: "Later", start: 25, end: 25.8 },
  { id: "w7", text: "punchline!", start: 25.9, end: 27.0 },
];

const timeline = createDefaultTimeline(10, 12.6, words.slice(2, 5));

const candidate: CandidateDetail = {
  id: "cand-1",
  sourceId: "src-1",
  sourceName: "episode.mp4",
  title: "Main story",
  start: 10,
  end: 12.6,
  duration: 2.6,
  transcriptPreview: "Main story continues.",
  status: "reviewing",
  scores: { overall: 82 },
  mediaUrl: "/proxy.mp4",
  sourceDuration: 60,
  words,
  segments: [],
  timeline,
};

describe("ExtendClipModal", () => {
  it("asks before start vs after end first, has no right sidebar, and applies a later bit before start", async () => {
    let finishApply: () => void = () => {};
    const onApply = vi.fn(() => new Promise<void>((resolve) => { finishApply = resolve; }));
    const onClose = vi.fn();

    render(<ExtendClipModal candidate={candidate} onApply={onApply} onClose={onClose} onSeek={vi.fn()} timeline={timeline} />);

    // Step 1: Upfront choice
    expect(screen.getByRole("button", { name: /Add before start/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add after end/i })).toBeInTheDocument();
    expect(screen.queryByText(/In your clip/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Add before start/i }));

    // Select a later bit ("Later punchline!") via Shift+Click and apply directly
    fireEvent.pointerDown(screen.getByRole("button", { name: "Later" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "punchline!" }), { shiftKey: true });

    const applyButton = screen.getByRole("button", { name: /Apply \+ auto-frame/i });
    fireEvent.click(applyButton);

    expect(onApply).toHaveBeenCalledWith({
      additions: [expect.objectContaining({ start: 25, end: 27, placement: "before" })],
      autoFrame: true,
    });
    expect(onClose).not.toHaveBeenCalled();

    finishApply();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("supports queuing bits on both sides and applying without auto-frame", async () => {
    const onApply = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();

    render(<ExtendClipModal candidate={candidate} onApply={onApply} onClose={onClose} onSeek={vi.fn()} timeline={timeline} />);

    fireEvent.click(screen.getByRole("button", { name: /Add after end/i }));

    // Queue an earlier bit ("Opening setup.") to go AFTER end
    fireEvent.pointerDown(screen.getByRole("button", { name: "Opening" }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "setup." }), { shiftKey: true });
    fireEvent.click(screen.getByRole("button", { name: /Add after end/i }));

    // Switch placement toggle to Before start and queue "Later"
    fireEvent.click(screen.getByRole("button", { name: /Before start/i }));
    fireEvent.pointerDown(screen.getByRole("button", { name: "Later" }));
    fireEvent.click(screen.getByRole("button", { name: /Add before start/i }));

    // Uncheck auto-frame
    fireEvent.click(screen.getByRole("checkbox", { name: /Auto-frame added bits/i }));
    fireEvent.click(screen.getByRole("button", { name: /Apply changes/i }));

    await waitFor(() => expect(onApply).toHaveBeenCalledTimes(1));
    expect(onApply).toHaveBeenCalledWith({
      additions: [
        expect.objectContaining({ start: 2, end: 3.6, placement: "after" }),
        expect.objectContaining({ start: 25, end: 25.8, placement: "before" }),
      ],
      autoFrame: false,
    });
  });

  it("searches phrases while keeping surrounding context", () => {
    const onSeek = vi.fn();
    render(<ExtendClipModal candidate={candidate} onApply={vi.fn()} onClose={vi.fn()} onSeek={onSeek} timeline={timeline} />);

    fireEvent.click(screen.getByRole("button", { name: /Add before start/i }));
    fireEvent.change(screen.getByLabelText(/Search source transcript/i), { target: { value: "punchline" } });

    expect(screen.getByText("1/1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Opening" })).toBeInTheDocument();
    expect(onSeek).toHaveBeenCalledWith(25);
  });
});
