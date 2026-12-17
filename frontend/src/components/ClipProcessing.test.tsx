import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { normalizeCandidateSummary } from "../api";
import type { CandidateSummary, Profile, Source } from "../types";
import { clipProcessingMessage } from "./ClipProcessing";
import { CategoryClipsPage } from "./PrimaryWorkspacePages";

const profiles: Profile[] = [{ id: "interviews", name: "Interviews Clips" }];
const source: Source = { id: "source-1", name: "Long podcast.mp4", duration: 3600, createdAt: "2026-08-20T10:00:00Z" };
const clip = (id: string, title: string, processing?: string): CandidateSummary => ({
  id, sourceId: source.id, profileId: "interviews", sourceName: source.name, title, start: 10, end: 40, duration: 30,
  transcriptPreview: `${title} transcript`, status: "new", scores: { overall: 90 }, updatedAt: "2026-11-12", processing,
});

describe("a clip an AI is still working on", () => {
  it("reads the state the app reports for each clip", () => {
    const row = { id: "clip-1", source_id: "source-1", title: "Clip", start: 1, end: 9, status: "new" };
    expect(normalizeCandidateSummary(row).processing).toBeUndefined();
    expect(normalizeCandidateSummary({ ...row, processing: "Astra is still framing this clip" }).processing).toBe("Astra is still framing this clip");
  });

  it("is shown as still processing and cannot be opened; a finished clip opens as before", () => {
    const open = vi.fn();
    const page = (clips: CandidateSummary[]) => <CategoryClipsPage candidates={clips} importBusy={false} jobs={[]} onCategoryChange={vi.fn()} onOpenCandidate={open} onUpload={vi.fn()} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />;
    const { rerender } = render(page([clip("busy", "Being framed", "Astra is still framing this clip"), clip("ready", "Finished clip")]));

    const busy = screen.getByText("Being framed").closest("button")!;
    expect(busy).toBeDisabled();
    expect(busy).toHaveAttribute("aria-busy", "true");
    expect(busy).toHaveTextContent("Still processing");
    expect(busy).toHaveTextContent("Astra is still framing this clip. It opens when it is finished.");
    expect(busy).not.toHaveTextContent("Open editor");
    fireEvent.click(busy);
    expect(open).not.toHaveBeenCalled();

    const ready = screen.getByText("Finished clip").closest("button")!;
    expect(ready).toBeEnabled();
    expect(ready).toHaveTextContent("Open editor");
    expect(ready).not.toHaveTextContent("Still processing");
    fireEvent.click(ready);
    expect(open).toHaveBeenCalledWith("ready");

    // The next status poll says the work has saved: the same card opens.
    rerender(page([clip("busy", "Being framed"), clip("ready", "Finished clip")]));
    const released = screen.getByText("Being framed").closest("button")!;
    expect(released).toBeEnabled();
    expect(released).toHaveTextContent("Being framed transcript");
    fireEvent.click(released);
    expect(open).toHaveBeenLastCalledWith("busy");
  });

  it("explains itself when opened another way", () => {
    expect(clipProcessingMessage(clip("busy", "Being framed", "The AI is still editing this clip")))
      .toBe("\"Being framed\" is not ready yet. The AI is still editing this clip. It opens when it is finished.");
  });
});
