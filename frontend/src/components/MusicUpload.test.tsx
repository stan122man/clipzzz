import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail, EditorMediaAsset } from "../types";
import { EditorToolDock } from "./EditorToolDock";
import { EditorTimeline } from "./EditorTimeline";

const timeline = createDefaultTimeline(10, 20, []);
const candidate = { id: "music-test", sourceId: "source", sourceName: "test.mp4", title: "Test", start: 10, end: 20,
  duration: 10, transcriptPreview: "", status: "reviewing", scores: { overall: 80 }, sourceDuration: 30, mediaUrl: "/test.mp4", words: [], segments: [], timeline } as CandidateDetail;
const asset: EditorMediaAsset = { id: "song", name: "Song.wav", kind: "audio", asset: "C:/cache/Song.wav", url: "/api/broll/Song.wav", sizeBytes: 100 };
beforeEach(() => { vi.spyOn(api, "editorMedia").mockResolvedValue([]); vi.spyOn(api, "musicCatalog").mockResolvedValue([]); });
afterEach(() => vi.restoreAllMocks());

it("changes only the selected song segment and restores its saved start when reselected", () => {
  const song = { asset: asset.asset, name: "Song", start: 10, end: 14, asset_start: 3, volume: .2 };
  const saved = { ...timeline, music: song, music_tracks: [{ ...song, id: "second", start: 14, end: 20, asset_start: 30 }] };
  const onTimeline = vi.fn();
  const props = { candidate, currentTime: 10, onTimeline, onQuickAction: vi.fn(), activeTool: "audio" as const };
  const view = render(<EditorToolDock {...props} timeline={saved} />);
  fireEvent.click(screen.getByRole("button", { name: "Select music segment 2 Song" }));
  const input = screen.getByLabelText("Start song at");
  fireEvent.change(input, { target: { value: "1:30" } }); fireEvent.blur(input);
  const updated = onTimeline.mock.calls[0][0];
  expect(updated).toEqual({ ...saved, music_tracks: [{ ...saved.music_tracks[0], asset_start: 90 }] });
  view.rerender(<EditorToolDock {...props} timeline={updated} />);
  fireEvent.click(screen.getByRole("button", { name: "Select music segment 1 Song" }));
  expect(screen.getByLabelText("Start song at")).toHaveValue("0:03.0");
  fireEvent.click(screen.getByRole("button", { name: "Select music segment 2 Song" }));
  expect(screen.getByLabelText("Start song at")).toHaveValue("1:30.0");
});

it("opens music directly from the timeline without editing the clip", () => {
  const onAddMusic = vi.fn(); const onCommitTimeline = vi.fn();
  render(<EditorTimeline candidate={candidate} timeline={timeline} currentTime={10} playing={false} activeBoundary="start"
    onActiveBoundary={vi.fn()} onExtendClip={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} onPreviewTimeline={vi.fn()}
    onCommitTimeline={onCommitTimeline} onAddMusic={onAddMusic} />);
  fireEvent.click(screen.getByRole("button", { name: "Add music" }));
  expect(onAddMusic).toHaveBeenCalledOnce(); expect(onCommitTimeline).not.toHaveBeenCalled();
});

it("uploads a song straight to the timeline while keeping edits made during upload", async () => {
  let finish!: (value: EditorMediaAsset) => void;
  vi.spyOn(api, "uploadEditorMedia").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const onTimeline = vi.fn(); const props = { candidate, timeline, currentTime: 10, onTimeline, onQuickAction: vi.fn(), activeTool: "audio" as const };
  const view = render(<EditorToolDock {...props} />);
  fireEvent.change(screen.getByLabelText("Choose music file"), { target: { files: [new File(["wav"], "Song.wav", { type: "audio/wav" })] } });
  view.rerender(<EditorToolDock {...props} timeline={{ ...timeline, tag: "Keep my new headline" }} />);
  await act(async () => finish(asset));
  await waitFor(() => expect(onTimeline).toHaveBeenCalledOnce());
  expect(onTimeline.mock.calls[0][0]).toMatchObject({ tag: "Keep my new headline", music: { asset: asset.asset, volume: .15, fade_in: .35, fade_out: .8 } });
});

it("does not attach an upload after leaving the clip and rejects non-music files", async () => {
  let finish!: (value: EditorMediaAsset) => void;
  const upload = vi.spyOn(api, "uploadEditorMedia").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const onTimeline = vi.fn();
  const view = render(<EditorToolDock candidate={candidate} timeline={timeline} currentTime={10} onTimeline={onTimeline} onQuickAction={vi.fn()} activeTool="audio" />);
  fireEvent.change(screen.getByLabelText("Choose music file"), { target: { files: [new File(["x"], "movie.mp4")] } });
  expect(screen.getByText("Choose one MP3, WAV, M4A or AAC music file.")).toBeInTheDocument(); expect(upload).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Choose music file"), { target: { files: [new File(["wav"], "Song.wav")] } });
  view.rerender(<EditorToolDock candidate={{ ...candidate, id: "another-clip" }} timeline={timeline} currentTime={10} onTimeline={onTimeline} onQuickAction={vi.fn()} activeTool="audio" />);
  await act(async () => finish(asset)); expect(onTimeline).not.toHaveBeenCalled();
});

it("the timeline shortcut returns to Music even if the Audio drawer was on sound effects", () => {
  const props = { candidate, timeline, currentTime: 10, onTimeline: vi.fn(), onQuickAction: vi.fn(), activeTool: "audio" as const, musicRequest: 0 };
  const view = render(<EditorToolDock {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Auto SFX" }));
  expect(screen.queryByLabelText("Choose music file")).not.toBeInTheDocument();
  view.rerender(<EditorToolDock {...props} musicRequest={1} />);
  expect(screen.getByLabelText("Choose music file")).toBeInTheDocument();
});
