import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CandidateSummary, Source } from "../types";
import { ClipArtwork } from "./PrimaryWorkspacePages";

const candidate = { id: "clip", sourceId: "source", title: "Clip", start: 120, end: 180, duration: 60, thumbnailUrl: "/api/candidates/clip/thumbnail?t=120000" } as CandidateSummary;
const source = { id: "source", name: "episode.mkv", duration: 3600, mediaUrl: "/api/sources/source/media?proxy=true" } as Source;

describe("clip card artwork", () => {
  it("shows the small still, not a video of the whole episode", () => {
    const { container } = render(<ClipArtwork candidate={candidate} source={source} />);
    const image = container.querySelector("img");
    expect(image).toHaveAttribute("src", candidate.thumbnailUrl);
    expect(image).toHaveAttribute("loading", "lazy");
    expect(container.querySelector("video")).toBeNull();
    expect(container).toHaveTextContent("1:00");
  });

  it("falls back to the paused video when the still cannot be loaded", () => {
    const { container } = render(<ClipArtwork candidate={candidate} source={source} />);
    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelector("img")).toBeNull();
    // jsdom has no IntersectionObserver, so the fallback video shows at once.
    expect(container.querySelector("video")).toHaveAttribute("src", source.mediaUrl);
  });

  it("uses the episode's own still when the clip has none", () => {
    const { container } = render(<ClipArtwork candidate={{ ...candidate, thumbnailUrl: undefined }} source={{ ...source, thumbnailUrl: "/api/sources/source/thumbnail" }} />);
    expect(container.querySelector("img")).toHaveAttribute("src", "/api/sources/source/thumbnail");
  });
});
