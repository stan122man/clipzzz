import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, normalizeCandidateDetail, normalizeCandidateSummary, normalizeJob } from "../api";
import type { ReviewGroup } from "../lib/clipReview";
import type { CandidateDetail } from "../types";
import { StudioReview, type ReviewPosition } from "./StudioReview";

const row = (id: string, fields: Record<string, unknown> = {}) => ({
  id, source_id: `source-${id}`, source_name: "Show.mp4", title: `Pick ${id}`, selection_reason: `Why ${id} works.`,
  profile_id: "show", start: 10, end: 24, duration: 9, cut_count: 1, timeline_revision: 2, request_id: "message", ...fields,
});
const detail = (id: string) => normalizeCandidateDetail({
  ...row(id), media_url: `/${id}.mp4`, source_duration: 60,
  timeline: { clip_start: 10, clip_end: 24, cuts: [{ id: "out", start: 14, end: 19 }] },
  framing_points: id === "B" ? [{ time: 22, note: "Later note" }, { time: 19.5, note: "First note" }] : [],
});
const queue: ReviewGroup = {
  id: "chat:message", createdAt: "2026-12-03 10:00:00",
  clips: [row("A"), row("busy", { processing: "Still framing" }), row("B", { framing_attention: true })].map(normalizeCandidateSummary),
};
const older: ReviewGroup = { id: "chat:old", createdAt: "2026-12-02 10:00:00", clips: [] };
const button = (name: string) => screen.getByRole("button", { name });
function props(group = queue) {
  const position: { current: ReviewPosition } = { current: { clipTime: 0, scroll: 0, muted: false } };
  return { group, groups: [group, older], position, onChoose: vi.fn(), onEdit: vi.fn() };
}

beforeEach(() => {
  vi.spyOn(api, "previewCandidate").mockImplementation(async (id) => detail(id));
  vi.spyOn(api, "renewPlaybackLease").mockResolvedValue();
  vi.spyOn(api, "prepareEditPreview").mockReturnValue(new Promise(() => {}));
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Studio review player", () => {
  it("plays just the selected cut, skips work in progress and passes the finished playhead and order to Edit", async () => {
    const options = props();
    const { container, rerender } = render(<StudioReview {...options} />);
    const seek = await screen.findByRole("slider", { name: "Clip position" });
    expect(screen.getByText("Why A works.")).toBeVisible();
    expect(screen.getByText("Pick busy").closest("button")).toBeDisabled();
    expect(screen.getByText("Pick B").closest("button")).toHaveTextContent("Check framing");
    expect(seek).toHaveAttribute("max", "9");
    expect(container.querySelector(".preview-canvas-wrap")).toHaveAttribute("inert");
    expect(screen.queryByRole("button", { name: /reframe scene/i })).toBeNull();
    fireEvent.click(button("Hear the cut"));
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    expect(options.position.current.clipTime).toBeCloseTo(2.4);
    fireEvent.change(seek, { target: { value: "6.25" } });
    expect(seek).toHaveAttribute("aria-valuetext", "0:06.25 of 0:09");
    expect(screen.getByText("0:06.25")).toBeVisible();
    fireEvent.click(button("Mute preview"));
    rerender(<StudioReview {...options} group={{ ...queue, clips: [...queue.clips] }} />);
    expect(api.previewCandidate).toHaveBeenCalledTimes(1);
    fireEvent.click(button("Edit"));
    expect(options.onEdit).toHaveBeenCalledWith("A", ["A", "B"], 6.25);
    expect(options.position.current.muted).toBe(true);
    fireEvent.click(button("Next clip"));
    expect(button("Next clip")).toBeDisabled();
    expect(await screen.findByText("First note")).toBeInTheDocument();
    expect(options.position.current.clipTime).toBe(0);
    expect(button("Unmute preview")).toBeInTheDocument();
    fireEvent.click(button("Check framing 1/2"));
    expect(options.position.current.clipTime).toBeCloseTo(4);
    fireEvent.click(button("Check framing 2/2"));
    expect(options.position.current.clipTime).toBeCloseTo(6.5);
    expect(screen.getByText("Later note")).toBeVisible();
    fireEvent.change(screen.getByRole("combobox", { name: "Review request" }), { target: { value: older.id } });
    expect(options.onChoose).toHaveBeenCalledWith(older.id);
  });

  it("restores the clip position on return and leaves N/P alone while writing a chat", async () => {
    const options = props();
    options.position.current = { id: "B", clipTime: 5.72, scroll: 0, muted: false };
    render(<><textarea aria-label="Chat" /><StudioReview {...options} /></>);
    const seek = await screen.findByRole("slider", { name: "Clip position" });
    expect(Number((seek as HTMLInputElement).value)).toBeCloseTo(5.72);
    fireEvent.keyDown(screen.getByLabelText("Chat"), { key: "p" });
    expect(screen.getByText("Pick B").closest("button")).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(window, { key: "p" });
    await screen.findByRole("button", { name: "Hear the cut" });
    expect(button("Previous clip")).toBeDisabled();
    fireEvent.keyDown(window, { key: "n" });
    expect(await screen.findByText("First note")).toBeInTheDocument();
    expect(options.position.current.id).toBe("B");
  });

  it("cancels slow previews and ignores a late response after Next", async () => {
    let resolve!: (value: CandidateDetail) => void;
    vi.mocked(api.previewCandidate).mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const options = props();
    render(<StudioReview {...options} />);
    const signal = vi.mocked(api.previewCandidate).mock.calls[0][1];
    fireEvent.click(button("Next clip"));
    await screen.findByText("First note");
    expect(signal?.aborted).toBe(true);
    await act(async () => { resolve(detail("A")); });
    expect(screen.getByText("First note")).toBeInTheDocument();
    expect(screen.getByText("Why B works.")).toBeInTheDocument();
  });

  it("retries a failed preview and keeps watching the current clip when an earlier one finishes", async () => {
    const options = props({ ...queue, clips: [{ ...queue.clips[0], processing: "Starting" }, ...queue.clips.slice(1)] });
    vi.mocked(api.previewCandidate).mockRejectedValueOnce(new Error("Source unavailable"));
    const { rerender } = render(<StudioReview {...options} />);
    await screen.findByText("Source unavailable");
    fireEvent.click(button("Retry preview"));
    await screen.findByText("First note");
    rerender(<StudioReview {...options} group={queue} />);
    expect(screen.getByText("Pick B").closest("button")).toHaveAttribute("aria-pressed", "true");
    expect(button("Previous clip")).toBeEnabled();
    expect(api.previewCandidate).toHaveBeenCalledTimes(2);
  });

  it("distinguishes an empty pass from a partial one and flags failed camera work", async () => {
    const empty = props({ ...older, id: "run:empty", job: normalizeJob({ id: "empty", status: "completed", created_count: 0 }) });
    const { unmount } = render(<StudioReview {...empty} />);
    expect(screen.getByText("No new clips")).toBeVisible();
    expect(api.previewCandidate).not.toHaveBeenCalled();
    unmount();
    const partial = props({ ...queue, job: normalizeJob({ id: "pass", status: "completed", created_count: 3, framing_review_ids: ["A"] }) });
    render(<StudioReview {...partial} />);
    const current = screen.getByText("Pick A").closest("button")!;
    expect(within(current).getByText("Check framing")).toBeVisible();
    const check = await screen.findByRole("button", { name: "Check framing" });
    expect(check.title).toMatch(/didn't finish/);
    expect(button("Edit")).toBeEnabled();
  });
});
