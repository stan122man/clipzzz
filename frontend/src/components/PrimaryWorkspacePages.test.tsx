import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "../test/renderApp";
import { api } from "../api";
import type { BootstrapData, CandidateSummary, Profile, Source } from "../types";
import { CategoryClipsPage, ClipArtwork, categoryForProfile, fullShowTitle, type LibraryPosition } from "./PrimaryWorkspacePages";

const profiles: Profile[] = [
  { id: "alley", name: "Studio Team Clips" },
  { id: "travel", name: "Travel" },
  { id: "interviews", name: "Interviews Clips" },
  { id: "field", name: "Field Notes Clips" },
];
const source: Source = { id: "source-1", name: "Long podcast.mp4", duration: 3600, createdAt: "2026-08-20T10:00:00Z" };
const candidate = (id: string, profileId: string, title: string, updatedAt: string): CandidateSummary => ({
  id, sourceId: source.id, profileId, sourceName: source.name, title, start: 10, end: 40, duration: 30,
  transcriptPreview: `${title} transcript`, status: "new", scores: { overall: 90 }, updatedAt,
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});

describe("primary Clipzzz workspaces", () => {
  it("does not invent category tabs in an empty library or merge shows with similar names", () => {
    const page = (installed: Profile[]) => <CategoryClipsPage candidates={[]} importBusy={false} jobs={[]}
      onCategoryChange={vi.fn()} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={installed} selectedCategory="all" sources={[]} />;
    const { rerender } = render(page([]));
    expect(screen.queryByRole("button", { name: /Interviews|Studio Team|Travel|Field|Stories/ })).toBeNull();
    const similar = [profiles[2], { id: "podcast", name: "Interviews Retrospective" }];
    rerender(page(similar));
    expect(categoryForProfile(similar, "podcast")).toBe("profile:podcast");
    expect(screen.getByRole("button", { name: "Interviews0" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Interviews Retrospective0" })).toBeVisible();
  });

  it("navigates only search matches and restores query, cursor and scroll after editing", () => {
    const positionRef: { current: LibraryPosition | null } = { current: null };
    const items = [
      { ...candidate("old", "interviews", "Another brave moment", "2026-12-12"), createdAt: "2026-11-03" },
      candidate("new", "interviews", "The brave part", "2026-12-01"),
      candidate("other", "interviews", "Opening question", "2026-12-01"),
      { ...candidate("busy", "interviews", "Brave WIP", "2026-12-05"), processing: "Editing" },
      candidate("different", "alley", "Brave", "2026-12-05"),
    ];
    const page = () => <CategoryClipsPage candidates={items} importBusy={false} jobs={[]} positionRef={positionRef}
      onCategoryChange={vi.fn()} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />;
    const { unmount } = render(page());
    expect(screen.getByText("Another brave moment").closest("button")).toHaveTextContent("Made 3 Nov 2026");
    const input = screen.getByLabelText("Search clips");
    fireEvent.change(input, { target: { value: "brave part" } });
    fireEvent.click(screen.getByText("The brave part"));
    expect(positionRef.current?.ids).toEqual(["new"]);
    fireEvent.change(input, { target: { value: "brave" } });
    screen.getByRole("main").scrollTop = 337;
    fireEvent.click(screen.getByText("Another brave moment"));
    expect(positionRef.current).toMatchObject({ ids: ["new", "old"], query: "brave", scrollTop: 337, cursor: "old" });
    unmount();
    render(page());
    expect(screen.getByLabelText("Search clips")).toHaveValue("brave");
    expect(screen.getByText("Another brave moment").closest("button")).toHaveFocus();
    expect(screen.getByRole("main").scrollTop).toBe(337);
  });

  it("gives Stories its own category and preserves the existing show identity", () => {
    const shows = [...profiles, { id: "show-folder-stories", name: "Stories" }];
    const change = vi.fn();
    expect(categoryForProfile(shows, "show-folder-stories")).toBe("profile:show-folder-stories");
    expect(categoryForProfile([{ id: "rings", name: "Example Stories" }], "rings")).toBe("profile:rings");
    render(<CategoryClipsPage candidates={[candidate("stories", "show-folder-stories", "Inside the Workshop", "2026-09-09"), candidate("farm", "field", "Farm clip", "2026-09-09")]} importBusy={false} jobs={[]} onCategoryChange={change} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={shows} selectedCategory="profile:show-folder-stories" sources={[source]} />);
    const tab = screen.getByRole("button", { name: "Stories1" });
    expect(tab).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Inside the Workshop")).toBeInTheDocument();
    expect(screen.queryByText("Farm clip")).not.toBeInTheDocument();
    fireEvent.click(tab);
    expect(change).toHaveBeenCalledWith("profile:show-folder-stories", "show-folder-stories");
  });

  it("automatically exposes new shows even before their first clip", () => {
    const shows = [...profiles, { id: "new-show", name: "New show Clips" }];
    expect(categoryForProfile(shows, "new-show")).toBe("profile:new-show");
    render(<CategoryClipsPage candidates={[]} importBusy={false} jobs={[]} onCategoryChange={vi.fn()} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={shows} selectedCategory="profile:new-show" sources={[]} />);
    expect(screen.getByRole("button", { name: "New show0" })).toHaveAttribute("aria-pressed", "true");
  });
  it("only mounts video thumbnail decoders near the visible library cards", () => {
    let notify!: IntersectionObserverCallback;
    const disconnect = vi.fn();
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback: IntersectionObserverCallback) { notify = callback; }
      observe = vi.fn();
      disconnect = disconnect;
    });
    const { container, unmount } = render(<ClipArtwork candidate={candidate("one", "interviews", "Clip", "2026-08-20")} source={{ ...source, mediaUrl: "/proxy.mp4" }} />);
    expect(container.querySelector("video")).toBeNull();
    act(() => notify([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver));
    expect(container.querySelector("video")).not.toBeNull();
    act(() => notify([{ isIntersecting: false } as IntersectionObserverEntry], {} as IntersectionObserver));
    expect(container.querySelector("video")).toBeNull();
    unmount();
    expect(disconnect).toHaveBeenCalledOnce();
  });

  it("shows the four content categories plus All clips and filters without episode projects", () => {
    render(<CategoryClipsPage candidates={[
      candidate("one", "interviews", "Interviews clip", "2026-08-20T12:00:00Z"),
      candidate("two", "field", "Farm clip", "2026-08-19T12:00:00Z"),
    ]} importBusy={false} jobs={[]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />);
    expect(screen.getByRole("button", { name: /All clips/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Studio Team/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Travel/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Interviews1$/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Field Notes/ })).toBeInTheDocument();
    expect(screen.getByText("Interviews clip")).toBeInTheDocument();
    expect(screen.queryByText("Farm clip")).not.toBeInTheDocument();
  });

  it("shows each processing run as its own episode folder with only that run's clips", () => {
    const clips = [
      { ...candidate("one", "interviews", "First clip", "2026-08-20T12:00:00Z"), runId: "job-run-9" },
      { ...candidate("two", "interviews", "Second clip", "2026-08-20T11:00:00Z"), runId: "job-run-9" },
      candidate("old", "interviews", "Older loose clip", "2026-08-18T11:00:00Z"),
    ];
    render(<CategoryClipsPage candidates={clips} importBusy={false} jobs={[]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />);

    expect(screen.getByRole("heading", { name: "Full shows" })).toBeInTheDocument();
    expect(screen.getByText("2 clips made")).toBeInTheDocument();
    expect(screen.getByText("Older loose clip")).toBeInTheDocument();
    expect(screen.queryByText("First clip")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("2 clips made").closest("button")!);
    expect(screen.getByRole("heading", { name: "Long podcast" })).toBeInTheDocument();
    expect(screen.getByText("First clip")).toBeInTheDocument();
    expect(screen.getByText("Second clip")).toBeInTheDocument();
    expect(screen.queryByText("Older loose clip")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Your clips/ }));
    expect(screen.getByRole("heading", { name: "Full shows" })).toBeInTheDocument();
  });

  it("shows an in-flight run as a working episode folder before any clips exist", () => {
    render(<CategoryClipsPage candidates={[]} importBusy={false} jobs={[{ id: "job-live", type: "process_source", label: "Auto Clip", profileId: "interviews", sourceId: source.id, targetStage: "codex_auto_clip", status: "running", progress: 45, createdAt: "2026-08-31T09:00:00Z" }]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />);

    expect(screen.getByRole("heading", { name: "Full shows" })).toBeInTheDocument();
    expect(screen.getByText(/scanning the full episode/)).toBeInTheDocument();
    expect(screen.getByText("45%")).toBeInTheDocument();
  });

  it("names a full show readably and leads the library with it, in its show and in All clips", () => {
    expect(fullShowTitle("Field.Notes.S05E08.1080p.WEB.h264-test.mkv", "Field Notes Clips")).toBe("Field Notes — Season 5, Episode 8");
    expect(fullShowTitle("Travel.S03E05.1080p.HEVC.x265-test[sample.v2].mkv", "Podcast Clips")).toBe("Travel — Season 3, Episode 5");
    expect(fullShowTitle("Ep 637 - The Studio Tour (feat. Guest) [example0004].mp4", "Interviews Clips")).toBe("Ep 637 - The Studio Tour (feat. Guest)");
    expect(fullShowTitle("Session highlights from S1 E8 Studio Walkthrough [example0005].mp4")).toBe("Session highlights from S1 E8 Studio Walkthrough");
    expect(fullShowTitle("Guide_-_Build_It_Together______IN_FULL.mp4")).toBe("Guide - Build It Together IN FULL");
    const episode: Source = { ...source, id: "farm-ep", name: "Field.Notes.S05E08.1080p.WEB.h264-test.mkv" };
    const clips = [{ ...candidate("one", "field", "Bull escapes", "2026-08-20T12:00:00Z"), sourceId: episode.id, sourceName: episode.name, runId: "job-run-9" }];
    const montage = { id: "m1", profileId: "field", title: "Farm montage", status: "completed", progress: 100, duration: 120, clipCount: 2, clips: [], createdAt: "2026-08-21T12:00:00Z" };
    for (const category of ["profile:field", "all"] as const) {
      const view = render(<CategoryClipsPage candidates={clips} importBusy={false} jobs={[]} montages={[montage as never]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory={category} sources={[episode]} />);
      const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
      expect(headings.indexOf("Full shows")).toBeLessThan(headings.indexOf("Single clips"));
      const card = screen.getByRole("button", { name: /Field Notes — Season 5, Episode 8/ });
      expect(card).toHaveTextContent("Full show · Field Notes");
      expect(card).toHaveTextContent("1 clip made");
      expect(screen.queryByText("Bull escapes")).not.toBeInTheDocument();
      fireEvent.click(card);
      expect(screen.getByRole("heading", { name: "Field Notes — Season 5, Episode 8" })).toBeInTheDocument();
      expect(screen.getByText("Bull escapes")).toBeInTheDocument();
      view.unmount();
    }
  });

  it("returns to the same full show after a clip was opened in the editor", () => {
    const clips = [{ ...candidate("one", "interviews", "First clip", "2026-08-20T12:00:00Z"), runId: "job-run-9" }];
    let open: string | null = null;
    const page = () => <CategoryClipsPage candidates={clips} importBusy={false} jobs={[]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onOpenFullShow={(key) => { open = key; }} onUpload={() => undefined} openFullShow={open} profiles={profiles} selectedCategory="profile:interviews" sources={[source]} />;
    const first = render(page());
    fireEvent.click(screen.getByRole("button", { name: /Long podcast/ }));
    expect(open).toBe("source-1::job-run-9");
    first.unmount(); // the editor replaces the library while a clip is open
    render(page());
    expect(screen.getByRole("heading", { name: "Long podcast" })).toBeInTheDocument();
    expect(screen.getByText("First clip")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Your clips/ }));
    expect(open).toBeNull();
  });

  it("orders full shows by when they were clipped, so editing an old show's clip does not move it to the front", () => {
    const older: Source = { ...source, id: "old-show", name: "Old show.mp4" };
    const newer: Source = { ...source, id: "new-show", name: "New show.mp4" };
    const clips = [
      // Clipped in August, but one of its clips was edited today.
      { ...candidate("old-clip", "interviews", "Old clip", "2026-10-06T19:00:00Z"), sourceId: older.id, sourceName: older.name, runId: "run-old", createdAt: "2026-08-01 10:05:00" },
      { ...candidate("new-clip", "interviews", "New clip", "2026-10-05T18:31:00Z"), sourceId: newer.id, sourceName: newer.name, runId: "run-new", createdAt: "2026-10-05 18:31:00" },
    ];
    const job = (id: string, sourceId: string, createdAt: string) => ({ id, type: "process_source", label: "Auto Clip", profileId: "interviews", sourceId, targetStage: "codex_auto_clip", status: "completed", progress: 100, createdAt });
    const titles = () => screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent);
    const withJobs = render(<CategoryClipsPage candidates={clips} importBusy={false} jobs={[job("run-old", older.id, "2026-08-01 10:00:00"), job("run-new", newer.id, "2026-10-05 18:22:00")] as never} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory="profile:interviews" sources={[older, newer]} />);
    expect(titles()).toEqual(["New show", "Old show"]);
    expect(screen.getByRole("button", { name: /Old show/ })).toHaveTextContent("Clipped 1 Aug 2026");
    withJobs.unmount();
    // Without the run's own record, the day its first clip was made decides.
    render(<CategoryClipsPage candidates={clips} importBusy={false} jobs={[]} onCategoryChange={() => undefined} onOpenCandidate={() => undefined} onUpload={() => undefined} profiles={profiles} selectedCategory="profile:interviews" sources={[older, newer]} />);
    expect(titles()).toEqual(["New show", "Old show"]);
    expect(screen.getByRole("button", { name: /Old show/ })).toHaveTextContent("Clipped 1 Aug 2026");
  });

  it("does not tell an empty show to use episodes belonging to another show", async () => {
    vi.spyOn(api, "bootstrap").mockResolvedValue({
      profiles, templates: [], activeProfileId: "interviews", sources: [source], candidates: [candidate("a", "alley", "Earlier", "2026-08-18")],
      jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0, capabilities: { ollamaAvailable: false, agentEnabled: true },
    });
    vi.spyOn(api, "rememberActiveProfile").mockResolvedValue({ activeProfileId: "interviews", remembered: true });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) =>
      new Response(JSON.stringify(String(input).includes("/sessions") ? [] : { configured: true, engine: "chatgpt" }))));
    await renderApp();
    expect(await screen.findByText("Start with an episode")).toBeVisible();
    expect(screen.queryByText("No clips yet")).toBeNull();
  });

  it("keeps the Studio conversation mounted while moving through other tabs", async () => {
    const bootstrap: BootstrapData = {
      profiles, templates: [], activeProfileId: "interviews", sources: [source], candidates: [], jobs: [], batches: [], exports: [], notifications: [], unreadNotifications: 0,
      capabilities: { ollamaAvailable: false, agentEnabled: true },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "rememberActiveProfile").mockResolvedValue({ activeProfileId: "interviews", remembered: true });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      return new Response(JSON.stringify(url.includes("/sessions") ? [] : { configured: true, engine: "chatgpt", model: "gpt-5.6-sol" }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    await renderApp();
    const composer = await screen.findByRole("textbox", { name: "" });
    fireEvent.change(composer, { target: { value: "Make five clips while I edit elsewhere" } });
    fireEvent.click(screen.getByRole("button", { name: "Clips" }));
    await screen.findByRole("heading", { name: "Your clips" });
    fireEvent.click(screen.getByRole("button", { name: "Studio" }));
    await waitFor(() => expect(screen.getByDisplayValue("Make five clips while I edit elsewhere")).toBeInTheDocument());
  });
});
it("shows Stand-up Comedy as a separate empty category ready for uploads", () => {
  const standup = { id: "show-stand-up-comedy", name: "Stand-up Comedy", defaultTemplateId: "template-stand-up-comedy-stage-follow" };
  const change = vi.fn();
  expect(categoryForProfile([...profiles, standup], standup.id)).toBe(`profile:${standup.id}`);
  render(<CategoryClipsPage candidates={[]} importBusy={false} jobs={[]} onCategoryChange={change} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={[...profiles, standup]} selectedCategory={`profile:${standup.id}`} sources={[]} />);
  const tab = screen.getByRole("button", { name: "Stand-up Comedy0" });
  expect(tab).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(tab);
  expect(change).toHaveBeenCalledWith(`profile:${standup.id}`, standup.id);
});

it("shows Podcast Clips as a separate empty category ready for uploads", () => {
  const podcast = { id: "show-podcast-clips", name: "Podcast Clips", defaultTemplateId: "template-podcast-clips-split-track" };
  const change = vi.fn();
  expect(categoryForProfile([...profiles, podcast], podcast.id)).toBe(`profile:${podcast.id}`);
  render(<CategoryClipsPage candidates={[]} importBusy={false} jobs={[]} onCategoryChange={change} onOpenCandidate={vi.fn()} onUpload={vi.fn()} profiles={[...profiles, podcast]} selectedCategory={`profile:${podcast.id}`} sources={[]} />);
  const tab = screen.getByRole("button", { name: "Podcast0" });
  expect(tab).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(tab);
  expect(change).toHaveBeenCalledWith(`profile:${podcast.id}`, podcast.id);
});

it("shows full episode duration on full-show cards and caps full shows & single clips to 2 rows with See more", () => {
  const fullSources: Source[] = Array.from({ length: 10 }, (_, idx) => ({
    id: `src-${idx}`,
    name: `Episode ${idx + 1}.mp4`,
    duration: idx === 0 ? 4522 : 3600,
    createdAt: `2026-09-${String(10 + idx).padStart(2, "0")}T10:00:00Z`,
  }));
  const batchClips = fullSources.map((src, idx) => ({
    ...candidate(`batch-clip-${idx}`, "interviews", `Clip from ep ${idx + 1}`, `2026-09-${String(10 + idx).padStart(2, "0")}T12:00:00Z`),
    sourceId: src.id,
    sourceName: src.name,
    runId: `run-${idx}`,
    duration: 45,
  }));
  const loose = Array.from({ length: 10 }, (_, idx) =>
    candidate(`loose-${idx}`, "interviews", `Loose clip ${idx + 1}`, `2026-09-${String(10 + idx).padStart(2, "0")}T11:00:00Z`),
  );

  render(
    <CategoryClipsPage
      candidates={[...batchClips, ...loose]}
      importBusy={false}
      jobs={[]}
      onCategoryChange={vi.fn()}
      onOpenCandidate={vi.fn()}
      onUpload={vi.fn()}
      profiles={profiles}
      selectedCategory="profile:interviews"
      sources={fullSources}
    />,
  );

  // Full-show card shows full episode length (1:00:00 / 1:15:22), NOT the 45s clip duration
  expect(screen.getAllByText("1:00:00").length).toBeGreaterThan(0);

  // Default 2-row cap (8 items) shows See more buttons for both sections
  const moreShows = screen.getByRole("button", { name: /See more full shows \(2 more\)/ });
  const moreClips = screen.getByRole("button", { name: /See more single clips \(2 more\)/ });
  expect(screen.queryByText("Episode 1")).toBeNull();
  expect(screen.queryByText("Loose clip 1")).toBeNull();

  fireEvent.click(moreShows);
  expect(screen.getByText("Episode 1")).toBeInTheDocument();
  expect(screen.getByText("1:15:22")).toBeInTheDocument();

  fireEvent.click(moreClips);
  expect(screen.getByText("Loose clip 1")).toBeInTheDocument();
});

it("keeps All clips pinned and shows scroll controls plus a searchable Shows menu when categories overflow", () => {
  const manyProfiles = Array.from({ length: 12 }, (_, index) => ({
    id: `show-${index + 1}`,
    name: `Show Number ${index + 1} Clips`,
    sourceType: "show",
    layout: "center",
    defaultTemplateId: "t",
    settings: {},
  })) as Profile[];
  const onCategoryChange = vi.fn();

  const { container } = render(
    <CategoryClipsPage
      candidates={[]}
      importBusy={false}
      jobs={[]}
      onCategoryChange={onCategoryChange}
      onOpenCandidate={vi.fn()}
      onUpload={vi.fn()}
      profiles={manyProfiles}
      selectedCategory="all"
      sources={[source]}
    />,
  );

  // Simulate horizontal overflow on the category rail
  const rail = container.querySelector<HTMLDivElement>(".clip-category-rail")!;
  Object.defineProperty(rail, "clientWidth", { configurable: true, value: 420 });
  Object.defineProperty(rail, "scrollWidth", { configurable: true, value: 1400 });
  Object.defineProperty(rail, "scrollLeft", { configurable: true, writable: true, value: 0 });
  fireEvent.scroll(rail);

  // All clips stays pinned outside the scrolling rail, and overflow controls appear
  expect(container.querySelector(".clip-category-tab-pinned")).toHaveTextContent("All clips");
  const rightBtn = screen.getByRole("button", { name: "Scroll shows right" });
  expect(rightBtn).toBeInTheDocument();

  // Vertical mouse wheel scrolls horizontally
  fireEvent.wheel(rail, { deltaY: 160, deltaX: 0 });
  expect(rail.scrollLeft).toBe(160);

  // Clicking Shows opens the searchable overflow dropdown and lets you pick a show
  fireEvent.click(screen.getByRole("button", { name: "Browse all shows" }));
  fireEvent.change(screen.getByLabelText("Filter shows"), { target: { value: "Number 11" } });
  const item = screen.getByRole("menuitem", { name: /Show Number 11/ });
  fireEvent.click(item);
  expect(onCategoryChange).toHaveBeenCalledWith("profile:show-11", "show-11");
});
