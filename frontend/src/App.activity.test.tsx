import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { renderApp } from "./test/renderApp";
import type { BootstrapData, CandidateSummary, ClipTemplate, ExportJob, ProcessingJob, Profile, Source } from "./types";
import { createDefaultTimeline } from "./lib/timeline";

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

describe("App page activity handoff", () => {
  function prepareAiClip() {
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
    const candidate = vi.spyOn(api, "candidate").mockResolvedValue({
      ...summary, mediaUrl: "/api/sources/source-ai/media", sourceDuration: 90, sourceWidth: 1920, sourceHeight: 1080,
      sourceFps: 30, words, segments: [], timeline, timelineRevision: 1,
    });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });
    return { candidate, changeStatus: vi.spyOn(api, "setCandidateStatus") };
  }

  it("offers a full reload on a stale editor module and keeps the clip link intact", async () => {
    const { candidate, changeStatus } = prepareAiClip();
    // Both halves of the editor load share the same rejection handler.
    candidate.mockRejectedValueOnce(new TypeError("Failed to fetch dynamically imported module: http://127.0.0.1:55707/assets/EditorPanels-old.js"));
    await renderApp();
    expect(await screen.findByRole("button", { name: "Reload and reopen clip" })).toBeEnabled();
    expect(screen.getByRole("alert")).not.toHaveTextContent("EditorPanels-old.js");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(window.location.search).toBe("?view=editor&candidate=clip-ai&source=source-ai");
    expect(changeStatus).not.toHaveBeenCalled();
  });

  it("retries an ordinary clip fetch in place without reloading the window", async () => {
    const { candidate } = prepareAiClip();
    candidate.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await renderApp();
    expect(await screen.findByText("Failed to fetch")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Export" })).toBeEnabled());
    expect(screen.queryByText("Failed to fetch")).not.toBeInTheDocument();
    expect(candidate).toHaveBeenLastCalledWith("clip-ai");
    expect(window.location.search).toBe("?view=editor&candidate=clip-ai&source=source-ai");
  });

  it("opens an ordinary AI clip with no approval controls and an enabled Export button", async () => {
    const { changeStatus } = prepareAiClip();

    await renderApp();

    expect((await screen.findAllByText("AI-made farm clip")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /Review status/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/approve|reject/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
    expect(changeStatus).not.toHaveBeenCalled();
  });

  it("imports a finished clip for captions only and opens it in the normal editor", async () => {
    window.history.replaceState({}, "", "/?view=activity");
    const profile: Profile = { id: "profile-field", name: "Field Notes Clips", defaultTemplateId: "template-green" };
    const template: ClipTemplate = { id: "template-green", profileId: profile.id, slug: "green", name: "Field's Green", config: { captions: { font_family: "Arial Black", font_size: 64 }, output: { format: "portrait_9_16" }, layout: { mode: "split_50_50" } } };
    const source: Source = { id: "source-caption", name: "finished-reel.mp4", duration: 8, width: 720, height: 1280, fps: 30 };
    const words = [{ id: "word-1", text: "Welcome", start: 0.2, end: 0.7, confidence: .98 }];
    const timeline = { ...createDefaultTimeline(0, 8, words), output: { format: "source" as const, width: 720, height: 1280, fps: 30 } };
    const bootstrap: BootstrapData = {
      profiles: [profile], templates: [template], activeProfileId: profile.id,
      sources: [], candidates: [], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
      capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "selectSource").mockResolvedValue("C:\\Media\\finished-reel.mp4");
    vi.spyOn(api, "importCaptionClip").mockResolvedValue({
      source,
      job: { id: "job-caption", type: "process_source", label: "Captioned clip ready", profileId: profile.id, sourceId: source.id, targetStage: "caption_clip", candidateId: "clip-caption", status: "completed", progress: 100 },
    });
    vi.spyOn(api, "candidate").mockResolvedValue({
      id: "clip-caption", sourceId: source.id, profileId: profile.id, captionOnly: true, sourceName: source.name, title: "finished-reel",
      start: 0, end: 8, duration: 8, transcriptPreview: "Welcome", status: "reviewing", scores: { overall: 100 },
      mediaUrl: "/api/sources/source-caption/media", sourceDuration: 8, sourceWidth: 720, sourceHeight: 1280, sourceFps: 30,
      words, segments: [], timeline, timelineRevision: 1,
    });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });
    vi.spyOn(api, "exportDestinations").mockResolvedValue({
      root: "C:\\Media\\exports",
      destinations: ["studio team", "field notes", "interviews", "travel"].map((name) => ({
        id: name, name, path: `C:\\Media\\exports\\${name}`,
      })),
    });
    vi.spyOn(api, "exportCandidate").mockResolvedValue({
      id: "job-export-caption", jobId: "job-export-caption", exportId: "export-caption", type: "export",
      label: "Export finished-reel", status: "queued", progress: 0,
      outputPath: "C:\\Media\\exports\\interviews\\finished-reel.mp4",
    });

    await renderApp();
    fireEvent.click(await screen.findByRole("button", { name: /import video/i }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /caption a clip/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Use brand template" }));

    await waitFor(() => expect(api.importCaptionClip).toHaveBeenCalledWith("C:\\Media\\finished-reel.mp4", profile.id, profile.defaultTemplateId));
    expect(await screen.findByRole("button", { name: "All clips" })).toBeInTheDocument();
    expect(await screen.findByRole("combobox", { name: "Video size" })).toHaveValue("source");
    expect(screen.getByText("finished-reel")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Review status/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
    const save = screen.getByRole("button", { name: /^(Saved|Save changes)$/ });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByRole("dialog", { name: "Choose export folder" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Export to / })).toHaveLength(4);
    fireEvent.click(screen.getByRole("button", { name: "Export to interviews" }));
    await waitFor(() => expect(api.exportCandidate).toHaveBeenCalledWith("clip-caption", undefined, "interviews"));
    expect(await screen.findByText(/exports\\interviews\\finished-reel\.mp4/)).toBeInTheDocument();
  });

  it("auto reframes a finished 16:9 clip into editable 9:16 camera chunks", async () => {
    const profile: Profile = { id: "profile-field", name: "Field Notes Clips", defaultTemplateId: "template-green" };
    const template: ClipTemplate = { id: "template-green", profileId: profile.id, slug: "green", name: "Field's Green", config: { captions: { font_family: "Arial Black", font_size: 64 }, output: { format: "portrait_9_16" }, layout: { mode: "split_50_50" } } };
    const source: Source = { id: "source-auto", name: "finished-wide.mp4", duration: 12, width: 1920, height: 1080, fps: 30 };
    const words = [{ id: "word-auto", text: "Welcome", start: 0.2, end: 0.7, confidence: .98 }];
    const base = createDefaultTimeline(0, 12, words);
    const timeline = {
      ...base,
      output: { format: "portrait_9_16" as const, width: 1080, height: 1920, fps: 30 },
      camera_scenes: [
        { id: "scene-one", start: 0, end: 6, crop: { x: .3, y: .5, zoom: 1 }, source: "detected" as const },
        { id: "scene-two", start: 6, end: 12, crop: { x: .7, y: .5, zoom: 1 }, source: "detected" as const },
      ],
    };
    const bootstrap: BootstrapData = {
      profiles: [profile], templates: [template], activeProfileId: profile.id,
      sources: [], candidates: [], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
      capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "selectSource").mockResolvedValue("C:\\Media\\finished-wide.mp4");
    vi.spyOn(api, "importAutoReframeClip").mockResolvedValue({
      source,
      job: { id: "job-auto", type: "process_source", label: "Auto reframe ready", profileId: profile.id, sourceId: source.id, targetStage: "auto_reframe", candidateId: "clip-auto", status: "completed", progress: 100 },
    });
    vi.spyOn(api, "candidate").mockResolvedValue({
      id: "clip-auto", sourceId: source.id, profileId: profile.id, autoReframe: true, sourceName: source.name, title: "finished-wide",
      start: 0, end: 12, duration: 12, transcriptPreview: "Welcome", status: "reviewing", scores: { overall: 100 },
      mediaUrl: "/api/sources/source-auto/media", sourceDuration: 12, sourceWidth: 1920, sourceHeight: 1080, sourceFps: 30,
      words, segments: [], timeline, timelineRevision: 2,
    });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });

    await renderApp();
    fireEvent.click(await screen.findByRole("button", { name: /import video/i }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /auto reframe/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Use brand template" }));

    await waitFor(() => expect(api.importAutoReframeClip).toHaveBeenCalledWith("C:\\Media\\finished-wide.mp4", profile.id, profile.defaultTemplateId));
    await waitFor(() => expect(api.candidate).toHaveBeenCalledWith("clip-auto"));
    expect(await screen.findByRole("combobox", { name: "Video size" })).toHaveValue("portrait_9_16");
    expect(screen.getAllByRole("button", { name: /Clip chunk \d/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Review status/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
  });

  it("shows only the selected page's live work in its Page Hub", async () => {
    window.history.replaceState({}, "", "/?view=profile");
    const comic: Profile = { id: "profile-comic", name: "Comedy" };
    const stories: Profile = { id: "profile-stories", name: "Stories" };
    const comicSource: Source = { id: "source-comic", name: "Comic interview.mp4", duration: 800 };
    const storiesSource: Source = { id: "source-stories", name: "Stories interview.mp4", duration: 900 };
    const comicJob: ProcessingJob = { id: "job-comic", profileId: comic.id, sourceId: comicSource.id, type: "process_source", label: "Comic analysis", status: "running", progress: 20 };
    const storiesJob: ProcessingJob = { id: "job-stories", profileId: stories.id, sourceId: storiesSource.id, type: "process_source", label: "Stories analysis", status: "running", progress: 50 };
    const exportRow: ProcessingJob = { id: "job-stories-export", profileId: stories.id, type: "export_candidate", label: "Stories export row", status: "queued", progress: 0 };
    const storiesExport: ExportJob = { ...exportRow, type: "export", jobId: exportRow.id, exportId: "export-stories", candidateTitle: "Stories final clip" };
    const bootstrap: BootstrapData = {
      profiles: [comic, stories], templates: [], activeProfileId: stories.id,
      sources: [comicSource, storiesSource], candidates: [], jobs: [comicJob, storiesJob, exportRow], batches: [], exports: [storiesExport],
      notifications: [], unreadNotifications: 0, capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);

    await renderApp();

    expect(await screen.findByRole("heading", { name: "Stories" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /2 Check progress/ })).toBeInTheDocument();
    expect(screen.getByText("3 active")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: storiesSource.name })).toBeInTheDocument();
    expect(screen.getByLabelText("50% processing")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: comicSource.name })).not.toBeInTheDocument();
  });

  it("generates fresh clips for a duplicate source on the selected page", async () => {
    const comic: Profile = { id: "profile-comic", name: "Comedy", defaultTemplateId: "template-comic" };
    const stories: Profile = { id: "profile-stories", name: "Stories", defaultTemplateId: "template-stories" };
    const source: Source = { id: "source-shared", name: "Shared interview.mp4", duration: 900 };
    const template = (profile: Profile): ClipTemplate => ({ id: profile.defaultTemplateId!, profileId: profile.id, slug: profile.id, name: `${profile.name} style`, config: {} });
    const candidate = (profile: Profile, id: string): CandidateSummary => ({
      id, sourceId: source.id, profileId: profile.id, sourceName: source.name, title: `${profile.name} clip`,
      start: 10, end: 40, duration: 30, transcriptPreview: "A complete passage.", status: "new", scores: { overall: 80 },
    });
    const bootstrap: BootstrapData = {
      profiles: [comic, stories], templates: [template(comic), template(stories)], activeProfileId: stories.id,
      sources: [source], candidates: [candidate(comic, "clip-comic"), candidate(stories, "clip-stories")], jobs: [], batches: [], exports: [],
      notifications: [], unreadNotifications: 0, capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "profilePresets").mockResolvedValue([]);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    vi.spyOn(api, "selectSource").mockResolvedValue("C:\\Media\\Shared interview.mp4");
    vi.spyOn(api, "checkDuplicateSource").mockResolvedValue({ duplicate: true, sha256: "same", sourceId: source.id, source });
    vi.spyOn(api, "sourceDetails").mockRejectedValue(new Error("not needed for the clip queue"));
    vi.spyOn(api, "rememberActiveProfile").mockResolvedValue({ activeProfileId: stories.id, remembered: true });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });
    const autoClip = vi.spyOn(api, "autoClipSource").mockResolvedValue({ id: "job-fresh", kind: "process_source", status: "queued", stage: "Waiting for Codex Auto Clip", progress: 0, sourceId: source.id, profileId: stories.id } as never);

    await renderApp();
    fireEvent.click(await screen.findByRole("button", { name: /import video/i }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /clip full show/i }));
    expect(await screen.findByRole("dialog", { name: "This video is already a project" })).toBeInTheDocument();
    expect(screen.getByLabelText("Import destination page")).toHaveValue(stories.id);
    expect(screen.getByText("New clips will be added under this episode on this page.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));

    await waitFor(() => expect(autoClip).toHaveBeenCalledWith(source.id, stories.id, "template-stories", "gpt-sol"));
    expect(await screen.findByRole("heading", { name: "Your clips" })).toBeInTheDocument();
    expect(screen.getByText("Stories clip")).toBeInTheDocument();
    await waitFor(() => expect(new URLSearchParams(window.location.search).get("view")).toBe("review"));
  });

  it.each(["Recent clips", "Gallery"])("returns to Studio after editing a clip from %s", async (from) => {
    window.history.replaceState({}, "", "/?view=studio");
    const profile: Profile = { id: "profile-farm", name: "Field Notes Clips", defaultTemplateId: "template-farm" };
    const template: ClipTemplate = { id: "template-farm", profileId: profile.id, slug: "farm", name: "Farm", config: {} };
    const source: Source = { id: "source-farm", name: "Field.Notes.S01E02.mp4", duration: 1800 };
    const timeline = createDefaultTimeline(10, 40, []);
    const summary: CandidateSummary = {
      id: "clip-fence", sourceId: source.id, profileId: profile.id, sourceName: source.name, title: "Field Fence Clip",
      start: 10, end: 40, duration: 30, transcriptPreview: "A complete passage.", status: "new", scores: { overall: 84 },
      createdAt: "2026-12-02 09:00:00",
    };
    const newer = { ...summary, id: "clip-tree", title: "Choosing a tree", createdAt: "2026-12-05 13:00:49" };
    const detail = {
      ...summary, mediaUrl: "/api/sources/source-farm/proxy", sourceDuration: 1800, sourceWidth: 1920, sourceHeight: 1080,
      words: [], segments: [], timeline, timelineRevision: 1,
    };
    const bootstrap: BootstrapData = {
      profiles: [profile], templates: [template], activeProfileId: profile.id,
      sources: [source], candidates: [summary, newer], jobs: [], batches: [], exports: [],
      notifications: [], unreadNotifications: 0, capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "previewCandidate").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "candidate").mockResolvedValue(detail);
    vi.spyOn(api, "profilePresets").mockResolvedValue([]);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    vi.spyOn(api, "rememberActiveProfile").mockResolvedValue({ activeProfileId: profile.id, remembered: true });
    vi.spyOn(api, "rememberActiveSource").mockResolvedValue({ activeSourceId: source.id, remembered: true });

    await renderApp();
    const leading = await screen.findByText("Choosing a tree");
    expect(leading.closest("button")).toHaveAttribute("aria-pressed", "true");
    if (from === "Gallery") fireEvent.click(screen.getByRole("button", { name: "Gallery" }));
    const card = screen.getByText("Field Fence Clip");
    fireEvent.click(card.closest("button")!);
    if (from === "Recent clips") fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const backToStudio = await screen.findByRole("button", { name: "Back to Studio" });
    // The header can paint before the effect that requests the selected clip.
    await waitFor(() => expect(api.candidate).toHaveBeenCalledWith(summary.id));
    fireEvent.click(backToStudio);

    await waitFor(() => expect(new URLSearchParams(window.location.search).get("view")).toBe("studio"));
    expect(screen.queryByRole("heading", { name: "Your clips" })).not.toBeInTheDocument();
    const returned = await screen.findByText("Field Fence Clip");
    if (from === "Recent clips") expect(returned.closest("button")).toHaveAttribute("aria-pressed", "true");
    else expect(screen.getByRole("button", { name: "Recent clips" })).toBeVisible();
  });
});

beforeEach(() => { vi.spyOn(api, "framingStatus").mockImplementation(async (id) => ({ active: false, revision: (await api.candidate(id)).timelineRevision ?? 1, job: null })); });
