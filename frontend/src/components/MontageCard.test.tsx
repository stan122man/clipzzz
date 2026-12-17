import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { CandidateSummary, Montage, Profile, Source } from "../types";
import { CategoryClipsPage, MontageCard } from "./PrimaryWorkspacePages";

const profiles: Profile[] = [
  { id: "interviews", name: "Interviews Clips" },
  { id: "field", name: "Field Notes Clips" },
];
const source: Source = { id: "source-1", name: "S05E01.mp4", duration: 3600, createdAt: "2026-08-20T10:00:00Z", thumbnailUrl: "http://localhost/thumb-episode.jpg" };
const montageSource: Source = { id: "src-montage", name: "Reel.mp4", duration: 152, createdAt: "2026-09-01T10:00:00Z", thumbnailUrl: "http://localhost/thumb-montage.jpg" };
const clip: CandidateSummary = {
  id: "clip-1", sourceId: source.id, profileId: "field", sourceName: source.name, title: "Karin loses it", start: 10, end: 25, duration: 15,
  transcriptPreview: "words", status: "new", scores: { overall: 90 }, updatedAt: "2026-08-20T12:00:00Z",
};
const montageClip: CandidateSummary = {
  id: "cand-montage", sourceId: montageSource.id, profileId: "field", sourceName: montageSource.name, title: "Season 5 funniest moments", start: 0, end: 152, duration: 152,
  transcriptPreview: "words", status: "new", scores: { overall: 90 }, updatedAt: "2026-09-01T12:00:00Z",
};

function montage(overrides: Partial<Montage> = {}): Montage {
  return {
    id: "montage-1",
    jobId: "job-1",
    profileId: "field",
    profileName: "Field Notes Clips",
    title: "Season 5 funniest moments",
    status: "completed",
    progress: 100,
    outputPath: "C:/data/montage-sources/Season 5 funniest moments.mp4",
    sourceId: "src-montage",
    candidateId: "cand-montage",
    candidateTitle: "Season 5 funniest moments",
    duration: 152,
    estimatedDuration: 150,
    clipCount: 2,
    clips: [
      { candidateId: "clip-1", title: "Karin loses it", sourceName: "S05E01.mp4", duration: 15, missing: false },
      { candidateId: "clip-2", title: "Gerald explains", sourceName: "S05E03.mp4", duration: 137, missing: false },
    ],
    createdBy: "agent",
    createdAt: "2026-09-01T10:00:00Z",
    ...overrides,
  };
}

describe("montages on the Clips page", () => {
  it("shows a finished montage as a clip card with its frame and title, opening the montage clip", () => {
    const onAction = vi.fn();
    const onOpenCandidate = vi.fn();
    render(<MontageCard artwork={montageClip} artworkSource={montageSource} montage={montage()} onAction={onAction} onOpenCandidate={onOpenCandidate} />);
    const card = screen.getByRole("button", { name: /Season 5 funniest moments/ });
    expect(card.querySelector("img")).toHaveAttribute("src", "http://localhost/thumb-montage.jpg");
    expect(card).toHaveTextContent("2 moments");
    expect(card).toHaveTextContent("2:32");
    fireEvent.click(card);
    expect(onOpenCandidate).toHaveBeenCalledWith("cand-montage");
    expect(screen.queryByRole("button", { name: "Retry build" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(onAction).toHaveBeenCalledWith("delete");
  });

  it("keeps a building montage closed and shows its progress", () => {
    render(<MontageCard montage={montage({ status: "running", progress: 40, message: "Cutting moment 5 of 12", candidateId: undefined, duration: 150 })} onOpenCandidate={() => undefined} />);
    expect(screen.getByText("Cutting moment 5 of 12")).toBeInTheDocument();
    expect(screen.getByText("building 40%")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Season 5 funniest moments/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Remove" })).toBeDisabled();
  });

  it("shows the error and a retry when the build failed, using the first moment's frame", () => {
    const onAction = vi.fn();
    render(<MontageCard artwork={clip} artworkSource={source} montage={montage({ status: "failed", error: "S05E03.mp4: original file is missing", candidateId: undefined })} onAction={onAction} />);
    expect(screen.getByText("S05E03.mp4: original file is missing")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Season 5 funniest moments/ }).querySelector("img")).toHaveAttribute("src", "http://localhost/thumb-episode.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Retry build" }));
    expect(onAction).toHaveBeenCalledWith("retry");
  });

  it("shows single clips and montages under Single clips without duplicates, inside their own category", () => {
    const onMontageAction = vi.fn();
    const props = { candidates: [clip, montageClip], importBusy: false, jobs: [], onCategoryChange: () => undefined, onMontageAction, onOpenCandidate: () => undefined, onUpload: () => undefined, profiles, sources: [source, montageSource] };
    const { rerender } = render(<CategoryClipsPage {...props} montages={[montage({ status: "failed", candidateId: undefined })]} selectedCategory="profile:field" />);
    expect(screen.getByRole("heading", { name: "Single clips" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Montages" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry build" }));
    expect(onMontageAction).toHaveBeenCalledWith(expect.objectContaining({ id: "montage-1" }), "retry");
    fireEvent.change(screen.getByLabelText("Search clips"), { target: { value: "gerald" } });
    expect(screen.getByRole("button", { name: /Season 5 funniest moments/ })).toBeInTheDocument();
    rerender(<CategoryClipsPage {...props} montages={[montage()]} selectedCategory="profile:field" />);
    // Ready montage should appear once (no duplicate loose card)
    expect(screen.getAllByRole("button", { name: /Season 5 funniest moments/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Season 5 funniest moments/ }).querySelector("img")).toHaveAttribute("src", "http://localhost/thumb-montage.jpg");
    rerender(<CategoryClipsPage {...props} montages={[montage()]} selectedCategory="profile:interviews" />);
    expect(screen.queryByRole("heading", { name: "Single clips" })).not.toBeInTheDocument();
  });
});
