import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { renderApp } from "./test/renderApp";
import type { BootstrapData, ClipTemplate, DiscoveredItem, DiscoveryMonitor, ProcessingJob, Profile, Source } from "./types";

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

describe("App discovery handoff", () => {
  it("imports an authorised local video into the discovered page and links its metadata", async () => {
    window.history.replaceState({}, "", "/?view=discovery");
    const profile: Profile = { id: "profile-comic", name: "Comedy", defaultTemplateId: "template-comic" };
    const template: ClipTemplate = { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } };
    const monitor: DiscoveryMonitor = { id: "monitor-1", profileId: profile.id, name: "Official comedy feed", kind: "rss_atom", locator: "https://example.com/feed.xml", permissionBasis: "public_feed", enabled: true, scheduleEnabled: false, checkIntervalMinutes: 360 };
    const item: DiscoveredItem = { id: "episode-42", monitorId: monitor.id, monitorName: monitor.name, profileId: profile.id, externalId: "42", title: "Episode 42 — The closer", description: "The latest authorised episode", status: "local_file_required" };
    const importedSource: Source = { id: "source-42", name: "episode-42.mp4", duration: 3600 };
    const job: ProcessingJob = { id: "job-42", type: "transcribe", label: "Processing episode 42", status: "queued", progress: 0 };
    const bootstrap: BootstrapData = {
      profiles: [profile], templates: [template], activeProfileId: profile.id,
      sources: [], candidates: [], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
      capabilities: { ollamaAvailable: false, agentEnabled: true },
    };

    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "monitors").mockResolvedValue([monitor]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([item]);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
    vi.spyOn(api, "selectSource").mockResolvedValue("C:\\Media\\episode-42.mp4");
    vi.spyOn(api, "checkDuplicateSource").mockResolvedValue({ duplicate: false, sha256: "fresh" });
    const importSource = vi.spyOn(api, "importSource").mockResolvedValue({ source: importedSource, job });
    const linkSource = vi.spyOn(api, "linkDiscoveredSource").mockResolvedValue({ ...item, status: "linked", localSourceId: importedSource.id });

    await renderApp();

    fireEvent.click(await screen.findByRole("button", { name: "Choose authorised video" }));
    expect(await screen.findByRole("dialog", { name: "Match this episode to a local video" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Import & link episode" }));

    await waitFor(() => expect(importSource).toHaveBeenCalledWith("C:\\Media\\episode-42.mp4", profile.id, template.id, "gpt-sol"));
    await waitFor(() => expect(linkSource).toHaveBeenCalledWith(item.id, importedSource.id));
    expect(await screen.findByText("Episode linked. The clipping agent is scanning the full episode in the background.")).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("view")).toBe("review");
  });
});

beforeEach(() => { vi.spyOn(api, "framingStatus").mockImplementation(async (id) => ({ active: false, revision: (await api.candidate(id)).timelineRevision ?? 1, job: null })); });
