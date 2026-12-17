import { act, fireEvent, screen } from "@testing-library/react";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { renderApp } from "./test/renderApp";
import type { BootstrapData, CandidateSummary, ClipTemplate, Profile, Source } from "./types";
import { createDefaultTimeline } from "./lib/timeline";
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

it("backs up later edits quietly after dismissal and resumes normal autosave after explicit recovery", async () => {
    window.history.replaceState({}, "", "/?view=editor&candidate=clip-ai&source=source-ai");
    const profile: Profile = { id: "profile-field", name: "Field Notes Clips", defaultTemplateId: "template-green" };
    const template: ClipTemplate = { id: "template-green", profileId: profile.id, slug: "green", name: "Field's Green", config: { captions: { font_family: "Arial Black", font_size: 64 }, output: { format: "portrait_9_16" }, layout: { mode: "split_50_50" } } };
    const source: Source = { id: "source-ai", name: "Field episode.mp4", duration: 90, width: 1920, height: 1080, fps: 30 };
    const words = [{ id: "word-ai", text: "Welcome", start: 4.2, end: 4.7, confidence: .98 }];
    const timeline = createDefaultTimeline(4, 34, words);
    const summary: CandidateSummary = {
      id: "clip-ai", sourceId: source.id, profileId: profile.id, sourceName: source.name, title: "AI-made farm clip",
      start: 4, end: 34, duration: 30, transcriptPreview: "Welcome", status: "new", scores: { overall: 91 },
    };
    const bootstrap: BootstrapData = {
      profiles: [profile], templates: [template], activeProfileId: profile.id,
      sources: [source], candidates: [summary], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
      capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "candidate").mockResolvedValue({
      ...summary, mediaUrl: "/api/sources/source-ai/media", sourceDuration: 90, sourceWidth: 1920, sourceHeight: 1080,
      sourceFps: 30, words, segments: [], timeline, timelineRevision: 4,
    });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });

    const conflict = new ApiError("timeline changed: expected revision 4, current revision 33", 409, { code: "timeline_revision_conflict", current_revision: 33, recovery_saved: true });
    let resolved = false;
    const save = vi.spyOn(api, "saveTimeline").mockImplementation(async (_id, _timeline, expected) => {
      if (expected === 33) { resolved = true; return 34; }
      if (resolved && expected === 34) return 35;
      throw conflict;
    });
    vi.spyOn(api, "candidateMetadata").mockResolvedValue(summary);
    const exportClip = vi.spyOn(api, "exportCandidate");
    await renderApp();
    const size = await screen.findByRole("combobox", { name: "Video size" });
    // Exercise the real debounce without three 700 ms wall-clock waits, which
    // made this conflict test race the test timeout on busy machines.
    vi.useFakeTimers();
    const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
    fireEvent.change(size, { target: { value: "landscape_16_9" } });
    await tick(699);
    expect(save).not.toHaveBeenCalled();
    await tick(1);
    expect(screen.getByRole("dialog", { name: "Keep your finished edit" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("dialog", { name: "Keep your finished edit" })).not.toBeInTheDocument();
    fireEvent.change(size, { target: { value: "square_1_1" } });
    await tick(700);
    expect(save).toHaveBeenCalledTimes(2);
    expect(save.mock.calls[1][2]).toBe(4);
    expect(screen.queryByRole("dialog", { name: "Keep your finished edit" })).not.toBeInTheDocument();
    expect(size).toHaveValue("square_1_1");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Export" })); });
    expect(screen.getByRole("dialog", { name: "Keep your finished edit" })).toBeInTheDocument();
    expect(exportClip).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    fireEvent.click(screen.getByRole("button", { name: "Resolve save" }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Keep my on-screen edit" })); });
    expect(screen.getByText(/Your on-screen edit is saved/)).toBeInTheDocument();
    expect(save.mock.calls[2][2]).toBe(33);
    expect(save.mock.calls[2][1].output.format).toBe("square_1_1");
    fireEvent.change(size, { target: { value: "portrait_9_16" } });
    await tick(700);
    expect(save).toHaveBeenCalledTimes(4);
    expect(save.mock.calls[3][2]).toBe(34);
    expect(screen.queryByRole("dialog", { name: "Keep your finished edit" })).not.toBeInTheDocument();
    expect(exportClip).not.toHaveBeenCalled();
});

beforeEach(() => { vi.spyOn(api, "framingStatus").mockImplementation(async (id) => ({ active: false, revision: (await api.candidate(id)).timelineRevision ?? 1, job: null })); });
