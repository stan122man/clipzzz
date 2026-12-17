import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, normalizeJob } from "../api";
import { StudioHome } from "./StudioHome";
import type { CandidateSummary, ClipTemplate, Profile } from "../types";

const profiles: Profile[] = [
  { id: "show-standup", name: "Stand-up Comedy", defaultTemplateId: "tpl-stage" },
  { id: "show-interviews", name: "Interviews Clips", defaultTemplateId: "tpl-interviews" },
];

const templates: ClipTemplate[] = [
  { id: "tpl-stage", profileId: "show-standup", slug: "stage", name: "Stand-up Comedy — Stage Follow 9:16", config: {} },
  { id: "tpl-interviews", profileId: "show-interviews", slug: "interviews", name: "Interviews — Pink Karaoke", config: {} },
];

const candidates: CandidateSummary[] = [
  {
    id: "clip-1",
    sourceId: "src-1",
    profileId: "show-standup",
    sourceName: "Studio Session #101 - Listener Questions [example0006].mp4",
    title: "Dice's Bombing Album",
    start: 10,
    end: 120,
    duration: 110,
    transcriptPreview: "Funny story",
    status: "new",
    scores: { overall: 92 },
    updatedAt: "2026-11-27T10:00:00Z",
  },
];

afterEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function stubFetch() {
  const sessions = [
    { id: "s-standup", profile_id: "show-standup", template_id: "tpl-stage", title: "Standup reframe chat", model: "gpt-5.6-sol", updated_at: "2026-11-27T10:00:00Z" },
    { id: "s-interviews", profile_id: "show-interviews", template_id: "tpl-interviews", title: "Interviews friendsgiving chat", model: "gpt-5.6-sol", updated_at: "2026-11-27T09:00:00Z" },
  ];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/sessions?")) {
      return new Response(JSON.stringify(sessions), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes("/sessions/")) {
      return new Response(JSON.stringify({ ...sessions[0], messages: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response(
      JSON.stringify({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }));
}

function studioProps() {
  stubFetch();
  vi.spyOn(api, "previewCandidate").mockReturnValue(new Promise(() => {}));
  return {
    activeProfileId: "show-standup", profiles, templates, sources: [], importBusy: false,
    onActivity: vi.fn(), onImport: vi.fn(), onOpenCandidate: vi.fn(), onOpenLibrary: vi.fn(),
    onOpenSetup: vi.fn(), onProfileChange: vi.fn(),
  };
}

const review = () => within(screen.getByRole("region", { name: "Review clips" }));
const switcher = () => review().getByRole("combobox", { name: "Review request" });
const selectedTitle = () => review().getByRole("button", { pressed: true }).querySelector("strong")?.textContent;

describe("StudioHome 2-pane split layout", () => {
  it("opens on the newest clips even when the only known request is an old Auto Clip pass", () => {
    const props = studioProps();
    const automatic = Array.from({ length: 9 }, (_, i) => ({
      ...candidates[0], id: `auto-${i}`, title: `Old podcast ${i}`, runId: "old",
      createdAt: "2026-11-25 16:44:36", creationOrder: i, updatedAt: "2026-12-13 08:00:00",
    }));
    // Older versions of chat did not store request IDs. Several clips can be made in one second.
    const christmas = Array.from({ length: 17 }, (_, i) => ({
      ...candidates[0], id: `chat-${i}`, title: `Christmas ${i}`, sourceId: `episode-${i % 4}`,
      createdAt: "2026-12-05 13:00:49", creationOrder: 100 + i,
    }));
    const other = { ...christmas[0], id: "unrelated", title: "Different show", profileId: "show-interviews", createdAt: "2026-12-12 10:30:12" };
    const unassigned = { ...other, id: "unassigned", profileId: undefined };
    const { container } = render(<StudioHome {...props} candidates={[...automatic, other, unassigned, ...christmas]} />);
    expect(switcher()).toHaveValue("recent");
    expect(selectedTitle()).toBe("Christmas 16");
    expect(Array.from(container.querySelectorAll(".review-row strong"), (el) => el.textContent))
      .toEqual([...automatic, ...christmas].reverse().map((clip) => clip.title));
    expect(api.previewCandidate).toHaveBeenCalledWith("chat-16", expect.any(AbortSignal));
    fireEvent.change(switcher(), { target: { value: "run:old" } });
    expect(review().getAllByText(/^Old podcast /)).toHaveLength(9);
    expect(review().queryByText("Christmas 16")).toBeNull();
    fireEvent.change(switcher(), { target: { value: "recent" } });
    expect(selectedTitle()).toBe("Christmas 16");
    fireEvent.click(screen.getByRole("button", { name: "Gallery" }));
    fireEvent.click(screen.getByRole("button", { name: "Recent clips" }));
    expect(selectedTitle()).toBe("Christmas 16");
  });

  it.each([true, false])("follows new clips unless a review is in progress (editing: %s)", (editing) => {
    const props = studioProps();
    const first = { ...candidates[0], requestId: "first", createdAt: "2026-12-01 12:00:00" };
    const second = { ...candidates[0], id: "clip-2", title: "New pick", createdAt: "2026-12-02 12:00:00" };
    const { rerender } = render(<StudioHome {...props} active candidates={[first]} />);
    expect(selectedTitle()).toBe(first.title);
    if (editing) {
      fireEvent.click(review().getByRole("button", { name: "Edit" }));
      expect(props.onOpenCandidate).toHaveBeenCalledWith(first.id, [first.id], 0);
      rerender(<StudioHome {...props} active={false} preserveReview candidates={[first, second]} />);
    }
    rerender(<StudioHome {...props} active candidates={[first, second]} />);
    if (editing) {
      expect(selectedTitle()).toBe(first.title);
      fireEvent.click(review().getByRole("button", { name: "New clips" }));
    }
    expect(selectedTitle()).toBe(second.title);
    expect(review().getByText(first.title)).toBeInTheDocument();
    expect(review().queryByRole("button", { name: "New clips" })).toBeNull();
    fireEvent.change(switcher(), { target: { value: "chat:first" } });
    expect(selectedTitle()).toBe(first.title);
    expect(review().queryByText(second.title)).toBeNull();
    rerender(<StudioHome {...props} active={false} candidates={[first, second]} />);
    rerender(<StudioHome {...props} active candidates={[first, second]} />);
    expect(selectedTitle()).toBe(second.title);
  });

  it("pages through a large show, keeps the full edit order and jumps back to new clips", () => {
    const props = studioProps();
    const earlier = Array.from({ length: 65 }, (_, i) => ({
      ...candidates[0], id: `pick-${i}`, title: `Clip ${i}`, creationOrder: 100 - i, createdAt: "2026-12-05 13:00:49",
    }));
    const { container, rerender } = render(<StudioHome {...props} candidates={earlier} />);
    const rows = () => container.querySelectorAll(".review-row");
    expect(rows()).toHaveLength(30);
    expect(container.querySelectorAll(".review-day")).toHaveLength(1);
    fireEvent.click(review().getByText("Clip 29"));
    fireEvent.keyDown(window, { key: "n" });
    expect(selectedTitle()).toBe("Clip 30");
    expect(rows()).toHaveLength(60);
    fireEvent.keyDown(window, { key: "p" });
    fireEvent.click(review().getByRole("button", { name: "Show 5 more" }));
    fireEvent.click(review().getByText("Clip 64"));
    fireEvent.click(review().getByRole("button", { name: "Edit" }));
    expect(props.onOpenCandidate).toHaveBeenCalledWith("pick-64", earlier.map(({ id }) => id), 0);
    const newClip = { ...earlier[0], id: "new", title: "Newest clip", creationOrder: 101 };
    const updated = [...earlier, newClip];
    rerender(<StudioHome {...props} active={false} preserveReview candidates={updated} />);
    rerender(<StudioHome {...props} active candidates={updated} />);
    expect(selectedTitle()).toBe("Clip 64");
    const list = review().getByLabelText("Recent clips");
    fireEvent.scroll(list, { target: { scrollTop: 800 } });
    fireEvent.click(review().getByRole("button", { name: "New clips" }));
    expect(selectedTitle()).toBe("Newest clip");
    expect(list.scrollTop).toBe(0);
    expect(review().queryByRole("button", { name: "New clips" })).toBeNull();
  });

  it("keeps the playing clip until a newer chat clip is ready and selected, then resets on show change", () => {
    const props = studioProps();
    const first = { ...candidates[0], runId: "pass", createdAt: "2026-12-05 12:00:00" };
    const next = { ...first, runId: undefined, requestId: "chat", id: "second", title: "Chat pick", createdAt: "2026-12-06 12:00:00" };
    const other = { ...next, id: "third", title: "Another show", profileId: "show-interviews" };
    const jobs = [normalizeJob({ id: "pass", target_stage: "codex_auto_clip", status: "completed",
      profile_id: props.activeProfileId, framing_review_ids: [first.id], created_count: 1 })];
    const { rerender } = render(<StudioHome {...props} jobs={jobs} candidates={[first, other]} />);
    expect(review().getByText("Check framing")).toBeInTheDocument();
    fireEvent.click(review().getByText(first.title));
    rerender(<StudioHome {...props} jobs={jobs} candidates={[first, other, { ...next, processing: "Finishing" }]} />);
    expect(review().queryByRole("button", { name: "New clips" })).toBeNull();
    const updated = [first, next, other];
    rerender(<StudioHome {...props} jobs={jobs} candidates={updated} />);
    expect(selectedTitle()).toBe(first.title);
    expect(api.previewCandidate).toHaveBeenCalledTimes(1);
    expect(review().getByRole("button", { name: "New clips" })).toBeVisible();
    fireEvent.click(review().getByText(next.title));
    expect(selectedTitle()).toBe(next.title);
    expect(review().queryByRole("button", { name: "New clips" })).toBeNull();
    fireEvent.change(switcher(), { target: { value: "run:pass" } });
    rerender(<StudioHome {...props} jobs={jobs} candidates={updated} activeProfileId={other.profileId} />);
    expect(selectedTitle()).toBe(other.title);
    rerender(<StudioHome {...props} jobs={jobs} candidates={updated} />);
    expect(switcher()).toHaveValue("recent");
    expect(selectedTitle()).toBe(next.title);
  });

  it("does not let an empty or running Auto Clip hide existing clips and follows a new one when ready", () => {
    const props = studioProps();
    const jobs = ["completed", "running"].map((status) => normalizeJob({
      id: status, status, target_stage: "codex_auto_clip", profile_id: props.activeProfileId,
      created_at: "2026-12-12 08:00:00", created_count: 0,
    }));
    const newer = { ...candidates[0], id: "next", title: "Next clip made", createdAt: "2026-12-05 12:00:00" };
    const { rerender } = render(<StudioHome {...props} jobs={jobs} candidates={candidates} />);
    expect(switcher()).toHaveValue("recent");
    expect(selectedTitle()).toBe(candidates[0].title);
    rerender(<StudioHome {...props} jobs={jobs} candidates={[...candidates, { ...newer, processing: "Framing" }]} />);
    expect(selectedTitle()).toBe(candidates[0].title);
    expect(review().getByText(newer.title).closest("button")).toBeDisabled();
    rerender(<StudioHome {...props} jobs={jobs} candidates={[...candidates, newer]} />);
    expect(selectedTitle()).toBe(newer.title);
    fireEvent.change(switcher(), { target: { value: "run:completed" } });
    expect(review().getByText("No new clips")).toBeInTheDocument();
    fireEvent.change(switcher(), { target: { value: "run:running" } });
    expect(review().getByText("Finding moments…")).toBeInTheDocument();
  });

  it("scopes chat history to the active show, switches shows via custom dropdown, toggles full-screen chat, and resizes", async () => {
    const props = studioProps();
    const { container } = render(<StudioHome {...props} active candidates={candidates} />);

    // History drawer starts closed in 2-pane Studio mode
    expect(screen.queryByRole("complementary", { name: "Conversation history" })).toBeNull();
    // Clicking Chats opens slide-over history drawer scoped ONLY to Stand-up Comedy
    fireEvent.click(screen.getByRole("button", { name: "Conversation history" }));
    const history = screen.getByRole("complementary", { name: "Conversation history" });
    expect(await within(history).findByText("Standup reframe chat")).toBeInTheDocument();
    expect(within(history).queryByText("Interviews friendsgiving chat")).toBeNull();

    // Custom Show dropdown opens and switches show cleanly
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    const showMenu = screen.getByRole("listbox", { name: "Show" });
    fireEvent.click(within(showMenu).getByRole("option", { name: /Interviews Clips/ }));
    expect(props.onProfileChange).toHaveBeenCalledWith("show-interviews");

    // Clips gallery cleans the raw filename and renders the portrait card
    fireEvent.click(screen.getByRole("button", { name: "Gallery" }));
    expect(screen.getByText("Dice's Bombing Album")).toBeInTheDocument();
    expect(screen.getByText("Studio Session #101 - Listener Questions")).toBeInTheDocument();

    // Keyboard resize & double-click reset on the split bar
    const splitter = screen.getByRole("separator", { name: "Resize chat and clips panels" });
    expect(splitter).toHaveAttribute("aria-valuenow", "52");
    fireEvent.keyDown(splitter, { key: "ArrowRight" });
    expect(splitter).toHaveAttribute("aria-valuenow", "56");
    expect(window.localStorage.getItem("stanley.studio.splitPct")).toBe("56");
    fireEvent.doubleClick(splitter);
    expect(splitter).toHaveAttribute("aria-valuenow", "52");

    // Full-screen chat toggle hides Clips pane & splitter, then restores them
    fireEvent.click(screen.getByRole("button", { name: "Expand chat to full screen" }));
    expect(container.querySelector(".studio-split-view.is-fullscreen")).not.toBeNull();
    expect(screen.queryByRole("separator", { name: "Resize chat and clips panels" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Clips" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show clips panel" }));
    expect(screen.getByRole("separator", { name: "Resize chat and clips panels" })).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Clips" })).toBeInTheDocument();
  });
});
