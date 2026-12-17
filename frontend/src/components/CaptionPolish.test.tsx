import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CaptionPolish } from "./CaptionPolish";
import { api } from "../api";

vi.mock("../api", () => ({ api: { polishCaptions: vi.fn(), captionPolishResult: vi.fn(), rememberSpelling: vi.fn(), jobAction: vi.fn() } }));
afterEach(cleanup);
beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear(); });
const result = { changes: [{ before: "Carin", after: "Karin", start: 10, end: 11 }], preserved_edits: 2, quality: { review_count: 1, issues: [{ text: "tractor", start: 12, end: 12.01, reasons: ["very short timing"] }] } };
function mount() {
  const props = { candidateId: "clip-1", profileId: "farm", words: [{ id: "w1", originalText: "Carin", text: "Karin", start: 1, end: 2, lineBreakAfter: false }], beforeStart: vi.fn().mockResolvedValue(undefined), onApply: vi.fn().mockResolvedValue(undefined), onReplay: vi.fn() };
  render(<CaptionPolish {...props} />);
  return props;
}
function chooseMenuOption(label: string) {
  fireEvent.click(screen.getByRole("button", { name: "Fix subtitles" }));
  fireEvent.click(screen.getByRole("menuitem", { name: new RegExp(`^${label}`, "i") }));
}
describe("CaptionPolish", () => {
  it("keeps subtitle tools tucked inside one compact Fix subtitles dropdown", () => {
    mount();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Fix subtitles" }));
    expect(screen.getByRole("menu", { name: "Fix subtitles options" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /^Fix subtitles/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /^Review changes first/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /^Sync word timing/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /^Caption review/i })).toBeInTheDocument();
  });
  it("fixes subtitles from the dropdown: saves, listens again and applies without a review step", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-fix" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "completed", stage: "Ready", result });
    const props = mount();
    chooseMenuOption("Fix subtitles");
    await waitFor(() => expect(props.onApply).toHaveBeenCalledWith("job-fix"));
    expect(api.polishCaptions).toHaveBeenCalledWith("clip-1", false);
    expect(props.beforeStart).toHaveBeenCalledOnce();
    await screen.findByText("Subtitles fixed: 1 wording change, every word timed to the audio. Undo in Versions.");
    expect(screen.queryByRole("button", { name: "Apply polished subtitles" })).not.toBeInTheDocument();
  });
  it("notes when the optional local aligner was skipped instead of claiming phonetic alignment", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-fallback" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({
      status: "completed",
      stage: "Ready",
      result: { ...result, alignment_skipped: "Local word aligner not installed; used Whisper word timings." },
    });
    const props = mount();
    chooseMenuOption("Fix subtitles");
    await waitFor(() => expect(props.onApply).toHaveBeenCalledWith("job-fallback"));
    await screen.findByText(/used Whisper timing \(aligner not installed\)/);
  });
  it("keeps the review on screen when a one-click fix cannot be applied", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-fix" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "completed", stage: "Ready", result });
    const props = mount();
    props.onApply.mockRejectedValue(new Error("Timeline changed; rerun polishing"));
    chooseMenuOption("Fix subtitles");
    expect(await screen.findByRole("alert")).toHaveTextContent("Timeline changed");
    expect(screen.getByRole("button", { name: "Apply polished subtitles" })).toBeInTheDocument();
    expect(props.onApply).toHaveBeenCalledOnce();
  });
  it("queues timing-only work and requires review before applying", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-sync" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "completed", stage: "Ready", result: { ...result, changes: [], timing_only: true, timing_changes: [{ text: "Karin", start: 1.1, end: 2.1, before_start: 1, before_end: 2 }] } });
    const props = mount();
    chooseMenuOption("Sync word timing");
    await screen.findByRole("button", { name: "Apply word timing" });
    expect(api.polishCaptions).toHaveBeenCalledWith("clip-1", true);
    expect(props.onApply).not.toHaveBeenCalled();
    expect(screen.getByText(/1 timing adjustments · wording unchanged/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply word timing" }));
    await waitFor(() => expect(props.onApply).toHaveBeenCalledWith("job-sync"));
  });
  it("saves before queuing, reviews differences, replays audio and applies explicitly", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-1" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "completed", stage: "Ready", result });
    const props = mount();
    chooseMenuOption("Review changes first");
    await screen.findByRole("button", { name: "Apply polished subtitles" });
    expect(props.beforeStart).toHaveBeenCalledOnce();
    expect(props.beforeStart.mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.polishCaptions).mock.invocationCallOrder[0]);
    expect(props.onApply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Replay uncertain phrase 1" }));
    expect(props.onReplay).toHaveBeenCalledWith(12, 12.01);
    fireEvent.click(screen.getByRole("button", { name: "Apply polished subtitles" }));
    await waitFor(() => expect(props.onApply).toHaveBeenCalledWith("job-1"));
    await screen.findByText("Applied. You can undo this in Versions.");
  });
  it("keeps the result when a concurrent edit prevents applying", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-1" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "completed", stage: "Ready", result });
    const props = mount();
    props.onApply.mockRejectedValue(new Error("Timeline changed; rerun polishing"));
    chooseMenuOption("Review changes first");
    fireEvent.click(await screen.findByRole("button", { name: "Apply polished subtitles" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Timeline changed");
    expect(screen.getByRole("button", { name: "Replay change 1" })).toBeInTheDocument();
  });
  it("remembers human corrections only after the Remember click", async () => {
    vi.mocked(api.rememberSpelling).mockResolvedValue({} as never);
    mount();
    chooseMenuOption("Caption review");
    expect(api.rememberSpelling).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remember" }));
    await screen.findByRole("button", { name: "Saved" });
    expect(api.rememberSpelling).toHaveBeenCalledWith("farm", "Carin", "Karin");
  });
  it("does not apply or rewrite captions if recognition fails", async () => {
    vi.mocked(api.polishCaptions).mockResolvedValue({ id: "job-1" } as never);
    vi.mocked(api.captionPolishResult).mockResolvedValue({ status: "failed", stage: "Failed", error: "Alignment unavailable", result: null });
    const props = mount();
    chooseMenuOption("Review changes first");
    expect(await screen.findByRole("alert")).toHaveTextContent("Alignment unavailable");
    expect(props.onApply).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Apply polished subtitles" })).not.toBeInTheDocument();
  });
});
