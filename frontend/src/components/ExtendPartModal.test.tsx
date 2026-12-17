import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { CandidateDetail, MontageInfo } from "../types";
import { ExtendPartModal, buildContextRows } from "./ExtendPartModal";
import { TranscriptPanel, montageBoundaryLabel } from "./TranscriptPanel";

const montage: MontageInfo = {
  id: "montage-1",
  title: "Reel",
  pieces: [
    { index: 0, candidateId: "clip-a", title: "Karin finds the pig", sourceName: "S05E01.mp4", originStart: 10, originEnd: 14, start: 0, end: 4, maxBefore: 10, maxAfter: 120 },
    { index: 1, candidateId: "clip-b", title: "Tractor door", sourceName: "S05E03.mp4", originStart: 40, originEnd: 46, start: 4, end: 10, maxBefore: 40, maxAfter: 120 },
  ],
};

afterEach(() => vi.restoreAllMocks());

describe("extending a montage part", () => {
  it("labels boundaries by the parts around them", () => {
    expect(montageBoundaryLabel(montage, 0)).toBe('Add more before "Karin finds the pig"');
    expect(montageBoundaryLabel(montage, 1)).toBe('Add more between "Karin finds the pig" and "Tractor door"');
    expect(montageBoundaryLabel(montage, 2)).toBe('Add more after "Tractor door"');
  });

  it("groups episode words into sentence rows", () => {
    const rows = buildContextRows([
      { id: "a", start: 1, end: 1.3, text: "Right" }, { id: "b", start: 1.4, end: 1.8, text: "then." },
      { id: "c", start: 3, end: 3.3, text: "Next" },
    ]);
    expect(rows.map((row) => row.text)).toEqual(["Right then.", "Next"]);
  });

  it("shows a plus bar at every part boundary of a montage clip", () => {
    const onExtendPart = vi.fn();
    const candidate = {
      id: "cand", sourceId: "src", profileId: "p", sourceName: "Reel.mp4", title: "Reel", start: 0, end: 10, duration: 10,
      transcriptPreview: "", status: "new", scores: { overall: 1 }, mediaUrl: "", sourceDuration: 10,
      words: [
        { id: "w1", text: "Karin", start: 0.2, end: 0.6 }, { id: "w2", text: "pig", start: 3.5, end: 3.9 },
        { id: "w3", text: "tractor", start: 4.1, end: 4.5 }, { id: "w4", text: "again", start: 9, end: 9.4 },
      ],
      segments: [],
      montage,
      timeline: { clip_start: 0, clip_end: 10, layout: "center", crop: { x: .5, y: .5, zoom: 1 }, crop_keyframes: [], volume: 1, cuts: [], output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 }, export: { quality: 19, folderTemplate: "", filenameTemplate: "" }, captions: { words: [], style: {} }, keep_pauses: true },
    } as unknown as CandidateDetail;
    render(<TranscriptPanel candidate={candidate} clipEnd={10} clipStart={0} currentTime={0} montage={montage} onExtendClip={() => undefined} onExtendPart={onExtendPart} onSeek={() => undefined} onSelectRange={() => undefined} onTrimBoundary={() => undefined} />);
    expect(screen.queryByRole("button", { name: "Extend clip" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: 'Add more before "Karin finds the pig"' }));
    fireEvent.click(screen.getByRole("button", { name: 'Add more between "Karin finds the pig" and "Tractor door"' }));
    fireEvent.click(screen.getByRole("button", { name: 'Add more after "Tractor door"' }));
    expect(onExtendPart.mock.calls.map((call) => call[0])).toEqual([0, 1, 2]);
  });

  it("lets the user pick sentences on either side of a boundary and applies each part", async () => {
    vi.spyOn(api, "montagePieceContext").mockImplementation(async (_montageId, pieceIndex) => pieceIndex === 0
      ? { ...montage.pieces[0], before: [], after: [{ id: "x", start: 14.2, end: 14.6, text: "and" }, { id: "y", start: 14.7, end: 15.3, text: "then it exploded." }] }
      : { ...montage.pieces[1], before: [{ id: "z", start: 38.5, end: 39.1, text: "Right then." }], after: [] });
    const onApply = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(<ExtendPartModal boundary={1} montage={montage} onApply={onApply} onClose={onClose} />);
    await waitFor(() => expect(screen.getByText("and then it exploded.")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Add footage" })).toBeDisabled();
    fireEvent.click(screen.getByText("and then it exploded.").closest("button")!);
    fireEvent.click(screen.getByText("Right then.").closest("button")!);
    expect(screen.getByText("+3.3s")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add footage" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(onApply.mock.calls).toEqual([[0, 0, 1.55], [1, 1.75, 0]]);
  });
});
