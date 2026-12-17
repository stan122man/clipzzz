import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "./api";
import { renderApp } from "./test/renderApp";
import type { BootstrapData, CandidateDetail } from "./types";
import { createDefaultTimeline } from "./lib/timeline";

afterEach(() => { vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

async function setup() {
  window.history.replaceState({}, "", "/?view=editor&candidate=clip-export&source=source-export");
  const profile = { id: "podcast", name: "Podcast Clips" };
  const source = { id: "source-export", name: "Podcast.mp4", duration: 90, width: 1920, height: 1080, fps: 30 };
  const words = [{ id: "word", text: "Hello", start: 4.2, end: 4.7, confidence: .98 }];
  const detail: CandidateDetail = {
    id: "clip-export", sourceId: source.id, profileId: profile.id, sourceName: source.name, title: "Export test",
    start: 4, end: 34, duration: 30, transcriptPreview: "Hello", status: "new", scores: { overall: 90 },
    mediaUrl: "/test.mp4", sourceDuration: 90, sourceWidth: 1920, sourceHeight: 1080, sourceFps: 30,
    words, segments: [], timeline: createDefaultTimeline(4, 34, words), timelineRevision: 1,
  };
  vi.spyOn(api, "bootstrap").mockResolvedValue({ profiles: [profile], templates: [], activeProfileId: profile.id,
    sources: [source], candidates: [detail], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
    capabilities: { ollamaAvailable: false, agentEnabled: true } } as BootstrapData);
  vi.spyOn(api, "candidate").mockResolvedValue(detail);
  vi.spyOn(api, "candidateMetadata").mockResolvedValue(detail);
  vi.spyOn(api, "framingStatus").mockResolvedValue({ active: false, revision: 1, job: null });
  vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });
  vi.spyOn(api, "exportDestinations").mockResolvedValue({ root: "C:/exports", destinations: [{ id: "podcast", name: "Podcast", path: "C:/exports/podcast" }] });
  const save = vi.spyOn(api, "saveTimeline");
  const exportClip = vi.spyOn(api, "exportCandidate").mockResolvedValue(undefined);
  await renderApp();
  return { save, exportClip };
}

it.each(["1080p", "720p"] as const)("saves on Export before the chooser, including edits arriving during save; resolution=%s", async (resolution) => {
  const { save, exportClip } = await setup();
  let finish!: (revision: number) => void;
  save.mockImplementationOnce(() => new Promise<number>((resolve) => { finish = resolve; })).mockResolvedValue(3);
  const size = await screen.findByRole("combobox", { name: "Video size" });
  fireEvent.change(size, { target: { value: "landscape_16_9" } });
  fireEvent.click(screen.getByRole("button", { name: "Export" }));
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("dialog", { name: "Choose export folder" })).not.toBeInTheDocument();
  expect(exportClip).not.toHaveBeenCalled();
  fireEvent.change(size, { target: { value: "square_1_1" } });
  await act(async () => { finish(2); });
  await screen.findByRole("dialog", { name: "Choose export folder" });
  expect(save.mock.calls.at(-1)?.[1].output.format).toBe("square_1_1");
  expect(save.mock.calls.at(-1)?.[2]).toBe(2);
  expect(screen.getByText(/Changes saved\. Choose export quality/)).toBeInTheDocument();
  expect(exportClip).not.toHaveBeenCalled();
  if (resolution === "720p") fireEvent.click(screen.getByRole("button", { name: /720p/ }));
  fireEvent.click(screen.getByRole("button", { name: "Export to Podcast" }));
  if (resolution === "720p") {
    await waitFor(() => expect(exportClip).toHaveBeenCalledWith("clip-export", undefined, "podcast", undefined, "720p"));
  } else {
    await waitFor(() => expect(exportClip).toHaveBeenCalledWith("clip-export", undefined, "podcast"));
  }
});

it("keeps the edit and does not open export when saving fails", async () => {
  const { save, exportClip } = await setup();
  save.mockRejectedValue(new Error("Cannot save while server is offline"));
  const size = await screen.findByRole("combobox", { name: "Video size" });
  fireEvent.change(size, { target: { value: "square_1_1" } });
  fireEvent.click(screen.getByRole("button", { name: "Export" }));
  await screen.findByText("Cannot save while server is offline");
  expect(size).toHaveValue("square_1_1");
  expect(screen.queryByRole("dialog", { name: "Choose export folder" })).not.toBeInTheDocument();
  expect(exportClip).not.toHaveBeenCalled();
});

it("cancelling the chooser leaves changes saved without exporting", async () => {
  const { save, exportClip } = await setup();
  save.mockResolvedValue(2);
  fireEvent.change(await screen.findByRole("combobox", { name: "Video size" }), { target: { value: "square_1_1" } });
  fireEvent.click(screen.getByRole("button", { name: "Export" }));
  fireEvent.click(await screen.findByRole("button", { name: "Close export folders" }));
  expect(save).toHaveBeenCalled();
  expect(screen.queryByRole("dialog", { name: "Choose export folder" })).not.toBeInTheDocument();
  expect(exportClip).not.toHaveBeenCalled();
});
