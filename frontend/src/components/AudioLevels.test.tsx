import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import type { CandidateDetail, EditTimeline } from "../types";
import { AudioLevels } from "./AudioLevels";

const timeline = { clip_start: 0, clip_end: 10, volume: 1, cuts: [], crop_keyframes: [] } as unknown as EditTimeline;
const candidate = {
  id: "montage-clip",
  montage: { id: "montage-1", title: "Reel", pieces: [
    { index: 0, title: "Karin finds the pig", sourceId: "ep-1", originStart: 10, originEnd: 14, start: 0, end: 4, maxBefore: 0, maxAfter: 0 },
    { index: 1, title: "Tractor door", sourceId: "ep-3", originStart: 40, originEnd: 46, start: 4, end: 10, maxBefore: 0, maxAfter: 0 },
  ] },
  timeline,
} as unknown as CandidateDetail;

afterEach(() => vi.restoreAllMocks());

it("evens out montage parts with one click and reports what changed", async () => {
  vi.spyOn(api, "suggestAudioLevels").mockResolvedValue({
    targetLufs: -14, summary: "Matched 1 part to -14 LUFS.",
    levels: [{ id: "level-auto-0", start: 0, end: 4, gain: 3.2 }],
    parts: [{ label: "Karin finds the pig", start: 0, end: 4, loudness: -24, gain: 3.2, note: "" }, { label: "Tractor door", start: 4, end: 10, loudness: -14, gain: 1, note: "" }],
  });
  const onTimeline = vi.fn();
  render(<AudioLevels candidate={candidate} currentTime={0} onTimeline={onTimeline} timeline={timeline} />);
  fireEvent.click(screen.getByRole("button", { name: "Even out levels" }));
  await waitFor(() => expect(onTimeline).toHaveBeenCalledWith({ ...timeline, audio_levels: [{ id: "level-auto-0", start: 0, end: 4, gain: 3.2 }] }));
  expect(await screen.findByRole("status")).toHaveTextContent("Evened out 1 part.");
  expect(api.suggestAudioLevels).toHaveBeenCalledWith("montage-clip", timeline);
});

it("lets each part be set by hand, jumped to, and reset", () => {
  const onTimeline = vi.fn();
  const onSeek = vi.fn();
  const levelled = { ...timeline, audio_levels: [{ id: "x", start: 4, end: 10, gain: .5 }] };
  render(<AudioLevels candidate={candidate} currentTime={0} onSeek={onSeek} onTimeline={onTimeline} timeline={levelled} />);
  expect(screen.getByLabelText("Level for 2. Tractor door")).toHaveValue("0.5");
  fireEvent.change(screen.getByLabelText("Level for 1. Karin finds the pig"), { target: { value: "2" } });
  expect(onTimeline.mock.calls.at(-1)?.[0].audio_levels).toEqual([{ id: "level-0", start: 0, end: 4, gain: 2 }, { id: "x", start: 4, end: 10, gain: .5 }]);
  fireEvent.click(screen.getByRole("button", { name: "2. Tractor door" }));
  expect(onSeek).toHaveBeenCalledWith(4);
  fireEvent.click(screen.getByRole("button", { name: "Reset part levels" }));
  expect(onTimeline.mock.calls.at(-1)?.[0]).not.toHaveProperty("audio_levels");
});

it("shows a measuring failure without changing the clip", async () => {
  vi.spyOn(api, "suggestAudioLevels").mockRejectedValue(new Error("The original video for this clip is not available"));
  const onTimeline = vi.fn();
  render(<AudioLevels candidate={candidate} currentTime={0} onTimeline={onTimeline} timeline={timeline} />);
  fireEvent.click(screen.getByRole("button", { name: "Even out levels" }));
  expect(await screen.findByText("The original video for this clip is not available")).toBeInTheDocument();
  expect(onTimeline).not.toHaveBeenCalled();
});
