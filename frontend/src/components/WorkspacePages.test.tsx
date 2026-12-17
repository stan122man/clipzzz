import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { ApprovedExportPreview, CandidateSummary, ClipTemplate, ExportJob, ProcessingJob, Profile, Source, SourceDetails } from "../types";
import { ActivityPage, ClipLibrary, DiscoveryPage, HomePage, ImportAssignmentDialog, InsightsPage, ProfileHub, ProfileSetupPage } from "./WorkspacePages";

afterEach(() => vi.restoreAllMocks());

const profile: Profile = { id: "profile-1", name: "Clipzzz Studios", captionTheme: "Clipzzz Bold" };
const source: Source = { id: "source-1", name: "The long interview.mp4", duration: 900 };
const candidate: CandidateSummary = {
  id: "clip-1",
  sourceId: source.id,
  profileId: profile.id,
  sourceName: source.name,
  title: "The moment everything changed",
  start: 25,
  end: 80,
  duration: 55,
  transcriptPreview: "This is the exact moment the plan changed.",
  status: "new",
  scores: { overall: 91 },
};

function approvedPreview(page: Profile, counts: Partial<ApprovedExportPreview["counts"]> = {}): ApprovedExportPreview {
  const completeCounts = { approved: 1, ready: 1, alreadyQueued: 0, alreadyExported: 0, blocked: 0, attention: 0, ...counts };
  return {
    profileId: page.id,
    profileName: page.name,
    templateArchived: false,
    counts: completeCounts,
    items: [],
    fingerprint: page.id.padEnd(64, "a").slice(0, 64),
    readOnly: true,
    requiresConfirmation: completeCounts.ready > 0,
    message: "Read-only approved export check.",
  };
}

function openTemplateMoreActions() {
  const summary = screen.getByLabelText("More template actions");
  if (!summary.closest("details")?.hasAttribute("open")) fireEvent.click(summary);
}

describe("Names & language template picker", () => {
  const shows: Profile[] = [
    { id: "pod", name: "Podcast Clips", defaultTemplateId: "pink", config: { known_names: ["Matt"], vocabulary: ["pod"] } },
    { id: "farm", name: "Farm Clips", defaultTemplateId: "green", config: { known_names: ["Karin"], vocabulary: ["tractor"], language: "fr" } },
  ];
  const designs: ClipTemplate[] = [
    { id: "copy", name: "Podcast square", profileId: "pod", slug: "copy", config: {} },
    { id: "pink", name: "Pink karaoke", profileId: "pod", slug: "pink", config: {} },
    { id: "old", name: "Archived design", profileId: "pod", slug: "old", config: {}, archived: true },
    { id: "green", name: "Green captions", profileId: "farm", slug: "green", config: {} },
    { id: "square", name: "Farm square", profileId: "farm", slug: "square", config: {} },
  ];
  const picker = () => screen.getByRole("combobox", { name: "Template" });
  const select = (id: string) => fireEvent.change(picker(), { target: { value: id } });
  const language = () => screen.getByRole("button", { name: "Names & language" });
  const visual = () => fireEvent.click(screen.getByRole("button", { name: "Visual style" }));

  async function openPicker() {
    vi.spyOn(api, "templates").mockImplementation(async (id) => designs.filter((item) => !id || item.profileId === id));
    vi.spyOn(api, "spellingDictionary").mockImplementation(async (id) => [
      { id: 1, incorrect: "misheard", replacement: id === "pod" ? "Podcast term" : "Farm term", useCount: 1 },
    ]);
    const setDefault = vi.spyOn(api, "setDefaultTemplate");
    const saveTemplate = vi.spyOn(api, "updateTemplate");
    const saveRules = vi.spyOn(api, "updateProfileConfig").mockImplementation(async (id, config) => ({
      ...shows.find((show) => show.id === id)!, config,
    }));
    function Setup() {
      const [current, setCurrent] = useState(shows[0].id);
      return <ProfileSetupPage profiles={shows} profile={shows.find((show) => show.id === current)!}
        onBack={vi.fn()} onProfileChange={setCurrent} />;
    }
    render(<Setup />);
    await screen.findByLabelText("Template name");
    fireEvent.click(language());
    expect(picker()).toHaveValue("pink");
    return { setDefault, saveTemplate, saveRules };
  }

  it("shows each active template once, grouped by show, and keeps shared fields when swapping designs", async () => {
    const { setDefault, saveTemplate, saveRules } = await openPicker();
    const header = screen.getByRole("heading", { name: "Names and vocabulary" }).closest("header")!;
    expect(header).toContainElement(picker());
    expect(within(picker()).getAllByRole("option").map((option) => (option as HTMLOptionElement).value))
      .toEqual(["green", "square", "pink", "copy"]);
    expect(within(picker()).getByRole("group", { name: "Podcast" })).toHaveTextContent("Pink karaoke");
    expect(within(picker()).queryByText("Archived design")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Page vocabulary"), { target: { value: "pod\nnew word" } });
    select("copy");
    expect(picker()).toHaveValue("copy");
    expect(screen.getByLabelText("Page vocabulary")).toHaveValue("pod\nnew word");
    expect(screen.getByText("Podcast term")).toBeVisible();
    visual();
    expect(screen.getByLabelText("Template name")).toHaveValue("Podcast square");
    expect(setDefault).not.toHaveBeenCalled();
    expect(saveTemplate).not.toHaveBeenCalled();
    expect(saveRules).not.toHaveBeenCalled();
  });

  it("opens a non-default design on another show without leaving Names & language and saves only to that show", async () => {
    const { setDefault, saveTemplate, saveRules } = await openPicker();
    select("square");
    expect(language()).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("Podcast term")).not.toBeInTheDocument();
    expect(await screen.findByText("Farm term")).toBeVisible();
    expect(picker()).toHaveValue("square");
    expect(screen.getByLabelText("Page known names")).toHaveValue("Karin");
    expect(screen.getByLabelText("Page vocabulary")).toHaveValue("tractor");
    expect(screen.getByLabelText("Show language")).toHaveValue("fr");
    fireEvent.change(screen.getByLabelText("Page known names"), { target: { value: "Karin\nGerald" } });
    fireEvent.click(screen.getByRole("button", { name: "Save names & language" }));
    expect(saveRules).toHaveBeenCalledWith("farm", expect.objectContaining({ known_names: ["Karin", "Gerald"] }));
    await screen.findByText(/Page rules saved/);
    visual();
    expect(screen.getByLabelText("Template name")).toHaveValue("Farm square");
    expect(setDefault).not.toHaveBeenCalled();
    expect(saveTemplate).not.toHaveBeenCalled();
  });

  it("protects language and correction drafts when crossing shows, including from the visual shelf", async () => {
    const { saveRules } = await openPicker();
    const corrected = screen.getByLabelText("Correct name or term");
    fireEvent.change(corrected, { target: { value: "Matt" } });
    select("square");
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(picker()).toHaveValue("pink");
    expect(corrected).toHaveValue("Matt");
    fireEvent.change(corrected, { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Show language"), { target: { value: "es" } });
    visual();
    fireEvent.click(screen.getByRole("button", { name: "Farm" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    fireEvent.click(language());
    expect(screen.getByLabelText("Show language")).toHaveValue("es");
    select("square");
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    expect(await screen.findByText("Farm term")).toBeVisible();
    expect(picker()).toHaveValue("square");
    expect(screen.getByLabelText("Correct name or term")).toHaveValue("");
    expect(saveRules).not.toHaveBeenCalled();
  });

  it("keeps spaces and new lines while typing and switching, and cleans the lists only on save", async () => {
    const { saveRules } = await openPicker();
    const names = screen.getByLabelText("Page known names");
    const vocabulary = screen.getByLabelText("Page vocabulary");
    fireEvent.change(names, { target: { value: "Matt " } });
    expect(names).toHaveValue("Matt ");
    fireEvent.change(names, { target: { value: "Matt Smith\n" } });
    fireEvent.change(vocabulary, { target: { value: "the boys\n\npod, guest " } });
    select("copy");
    expect(names).toHaveValue("Matt Smith\n");
    expect(vocabulary).toHaveValue("the boys\n\npod, guest ");
    fireEvent.click(screen.getByRole("button", { name: "Save names & language" }));
    expect(saveRules).toHaveBeenCalledWith("pod", expect.objectContaining({
      known_names: ["Matt Smith"], vocabulary: ["the boys", "pod", "guest"],
    }));
    await screen.findByText(/Page rules saved/);
    expect(picker()).toHaveValue("copy");
    expect(screen.queryByText("Unsaved")).not.toBeInTheDocument();
  });

  it("returns keyboard focus on Escape and switches without a warning when settings were put back", async () => {
    await openPicker();
    const showLanguage = screen.getByLabelText("Show language");
    fireEvent.change(showLanguage, { target: { value: "es" } });
    picker().focus();
    select("green");
    const keep = screen.getByRole("button", { name: "Keep editing" });
    expect(keep).toHaveFocus();
    fireEvent.keyDown(keep, { key: "Escape" });
    expect(picker()).toHaveFocus();
    expect(picker()).toHaveValue("pink");
    fireEvent.change(showLanguage, { target: { value: "en" } });
    select("green");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(await screen.findByText("Farm term")).toBeVisible();
  });

  it("asks before discarding an unsaved visual design but keeps same-show names", async () => {
    await openPicker();
    visual();
    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Edited karaoke" } });
    fireEvent.click(language());
    expect(picker()).toHaveDisplayValue(/Edited karaoke/);
    fireEvent.change(screen.getByLabelText("Page known names"), { target: { value: "Matt\nJamie" } });
    select("copy");
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(picker()).toHaveValue("pink");
    select("copy");
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    expect(picker()).toHaveValue("copy");
    expect(screen.getByLabelText("Page known names")).toHaveValue("Matt\nJamie");
  });

  it("keeps the picker focusable but locks choices until the requested show has loaded", async () => {
    await openPicker();
    let complete!: (items: ClipTemplate[]) => void;
    const loading = new Promise<ClipTemplate[]>((resolve) => { complete = resolve; });
    vi.mocked(api.templates).mockImplementation(async (id) => id === "farm" ? loading : designs);
    picker().focus();
    select("square");
    expect(picker()).toHaveAttribute("aria-busy", "true");
    expect(picker()).toBeEnabled();
    expect(within(picker()).getByRole("group", { name: "Podcast" })).toBeDisabled();
    expect(picker()).toHaveDisplayValue("Loading templates…");
    expect(screen.queryByText("Podcast term")).not.toBeInTheDocument();
    complete(designs.filter((item) => item.profileId === "farm"));
    await waitFor(() => expect(picker()).toHaveAttribute("aria-busy", "false"));
    expect(picker()).toHaveFocus();
    expect(picker()).toHaveValue("square");
  });
});

describe("workspace product pages", () => {
  it("passes Astra from the Auto Clip picker when importing or reprocessing", () => {
    const onConfirm = vi.fn();
    const onReprocess = vi.fn();
    const styledProfile = { ...profile, defaultTemplateId: "template-astra" };
    const props = {
      busy: false, initialProfileId: profile.id, onCancel: vi.fn(), onConfirm, onReprocess,
      path: "C:\\Media\\episode.mp4", profiles: [styledProfile],
      templates: [{ id: "template-astra", profileId: profile.id, slug: "astra", name: "Saved style", config: {} }],
    };
    const view = render(<ImportAssignmentDialog {...props} duplicateCheck={{ duplicate: false, sha256: "fresh" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Clipping agent" }));
    fireEvent.mouseEnter(screen.getByRole("menuitem", { name: /OpenAI/i }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: /GPT Astra/i }));
    fireEvent.click(screen.getByRole("button", { name: "Start processing" }));
    expect(onConfirm).toHaveBeenCalledWith(profile.id, "template-astra", "gpt-astra");
    view.rerender(<ImportAssignmentDialog {...props} duplicateCheck={{ duplicate: true, sha256: "fresh", source }} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));
    expect(onReprocess).toHaveBeenCalledWith(source.id, profile.id, "template-astra", "gpt-astra");
  });

  it("groups long-running batches with partial results and explicit controls", () => {
    const onBatchAction = vi.fn();
    const onOpenProject = vi.fn();
    const batch = {
      id: "batch-1", name: "Two comedy podcasts", profileId: profile.id, status: "running" as const,
      progress: 65, sourceCount: 2, completedCount: 1, createdBy: "agent" as const, targetStage: "candidates" as const,
      items: [
        { jobId: "job-1", sourceId: "source-1", filename: "First.mp4", status: "completed" as const, progress: 100, stage: "Ready", targetStage: "candidates" as const },
        { jobId: "job-2", sourceId: "source-2", filename: "Second.mp4", status: "running" as const, progress: 30, stage: "Transcribing" },
      ],
    };
    render(<ActivityPage batches={[batch]} exports={[]} jobs={[]} onBack={vi.fn()} onBatchAction={onBatchAction} onJobAction={vi.fn()} onOpenProject={onOpenProject} />);
    expect(screen.getByRole("heading", { name: "Two comedy podcasts" })).toBeInTheDocument();
    expect(screen.getByText("One project is ready now.")).toBeInTheDocument();
    expect(screen.getByText(/Completed source results are available for review while the rest continues/)).toBeInTheDocument();
    expect(screen.getByText("ready").parentElement).toHaveTextContent("1 ready");
    fireEvent.click(screen.getByRole("button", { name: "Review first result" }));
    expect(onOpenProject).toHaveBeenCalledWith("source-1");
    fireEvent.click(screen.getByText(/2 sources · see each result/));
    fireEvent.click(screen.getByRole("button", { name: "Review clips" }));
    expect(onOpenProject).toHaveBeenLastCalledWith("source-1");
    fireEvent.click(screen.getByRole("button", { name: "Pause batch" }));
    expect(onBatchAction).toHaveBeenCalledWith(batch, "pause");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onBatchAction).toHaveBeenCalledWith(batch, "cancel");
  });

  it("separates finished videos, failures, and ordinary history into obvious handoff sections", () => {
    const finished: ExportJob = { id: "job-export", jobId: "job-export", exportId: "export-1", candidateId: "clip-final", candidateTitle: "The finished punchline", sourceName: "Comedy special.mp4", profileName: "Comedy", timelineRevision: 4, type: "export", label: "Final export", status: "completed", progress: 100, outputPath: "C:\\outputs\\final.mp4", templateName: "Comic Pop", renderStyle: { fontFamily: "Arial Black", animation: "pop", format: "portrait_9_16" } };
    const duplicate: ProcessingJob = { id: finished.id, type: "export", label: "Export clip", status: "completed", progress: 100 };
    const active: ProcessingJob = { id: "job-active", type: "transcribe", label: "Transcribing episode", status: "running", progress: 45 };
    const failed: ProcessingJob = { id: "job-failed", type: "proxy", label: "Proxy failed", status: "failed", progress: 20, error: "Disk was unavailable" };
    const completed: ProcessingJob = { id: "job-complete", sourceId: source.id, targetStage: "transcript", type: "transcribe", label: "Transcript prepared", status: "completed", progress: 100 };
    const cancelled: ProcessingJob = { id: "job-cancelled", type: "analyse", label: "Analysis stopped", status: "cancelled", progress: 12 };
    const onOpenProject = vi.fn();
    render(<ActivityPage batches={[]} exports={[finished]} jobs={[duplicate, active, failed, completed, cancelled]} onBack={vi.fn()} onBatchAction={vi.fn()} onJobAction={vi.fn()} onOpenProject={onOpenProject} />);

    const files = screen.getByRole("region", { name: "Finished files" });
    expect(within(files).getByText("The finished punchline")).toBeInTheDocument();
    expect(within(files).getByText("Comedy special.mp4")).toBeInTheDocument();
    expect(within(files).getByText("Comedy")).toBeInTheDocument();
    expect(within(files).getByText("Revision 4")).toBeInTheDocument();
    expect(within(files).getByRole("button", { name: "Open file" })).toBeInTheDocument();
    expect(within(files).getByRole("button", { name: "Open folder" })).toBeInTheDocument();
    expect(within(files).queryByText("Transcript prepared")).not.toBeInTheDocument();
    expect(within(files).getAllByText(/Final export · completed/)).toHaveLength(1);

    const attention = screen.getByRole("region", { name: "Needs attention" });
    expect(within(attention).getByText("Proxy failed")).toBeInTheDocument();
    expect(within(attention).queryByText("Analysis stopped")).not.toBeInTheDocument();

    const recent = screen.getByRole("region", { name: "Recent activity" });
    expect(within(recent).getByText("Transcript prepared")).toBeInTheDocument();
    fireEvent.click(within(recent).getByRole("button", { name: "Open project" }));
    expect(onOpenProject).toHaveBeenCalledWith(source.id);
    expect(within(recent).getByText("Analysis stopped")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "History" })).not.toBeInTheDocument();
  });

  it("keeps page activity isolated and does not count an export twice", async () => {
    const otherProfile: Profile = { id: "profile-other", name: "Other Page" };
    vi.spyOn(api, "approvedExportPreview").mockResolvedValue({
      profileId: profile.id, profileName: profile.name, templateArchived: false,
      counts: { approved: 0, ready: 0, alreadyQueued: 0, alreadyExported: 0, blocked: 0, attention: 0 },
      items: [], fingerprint: "a".repeat(64), readOnly: true, requiresConfirmation: false,
      message: "Nothing waiting.",
    });
    const pageJob: ProcessingJob = { id: "job-page", profileId: profile.id, type: "process_source", label: "Clipzzz transcript", status: "running", progress: 40 };
    const exportRow: ProcessingJob = { id: "job-export-page", profileId: profile.id, type: "export_candidate", label: "Export processing row", status: "running", progress: 20 };
    const pageExport: ExportJob = { ...exportRow, type: "export", jobId: exportRow.id, exportId: "export-page", candidateTitle: "Clipzzz final export" };
    const otherJob: ProcessingJob = { id: "job-other", profileId: otherProfile.id, type: "process_source", label: "Other page transcript", status: "running", progress: 60 };
    const pageBatch = { id: "batch-page", name: "Clipzzz batch", profileId: profile.id, status: "running" as const, progress: 20, sourceCount: 1, completedCount: 0, createdBy: "human_ui" as const, items: [] };
    const otherBatch = { ...pageBatch, id: "batch-other", name: "Other page batch", profileId: otherProfile.id };

    render(<ActivityPage batches={[pageBatch, otherBatch]} exports={[pageExport]} jobs={[pageJob, exportRow, otherJob]} onBack={vi.fn()} onBatchAction={vi.fn()} onJobAction={vi.fn()} profile={profile} />);

    const progressSection = (await screen.findByRole("heading", { name: "In progress" })).closest("section")!;
    expect(within(progressSection).getByText("Clipzzz transcript")).toBeInTheDocument();
    expect(within(progressSection).getByText("Clipzzz final export")).toBeInTheDocument();
    expect(within(progressSection).queryByText("Export processing row")).not.toBeInTheDocument();
    expect(within(progressSection).queryByText("Other page transcript")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Clipzzz batch" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Other page batch" })).not.toBeInTheDocument();
  });

  it("keeps Activity focused on renders without an approval queue", () => {
    const preview = vi.spyOn(api, "approvedExportPreview");
    render(<ActivityPage batches={[]} exports={[]} jobs={[]} onBack={vi.fn()} onBatchAction={vi.fn()} onJobAction={vi.fn()} profile={profile} />);

    expect(screen.getByRole("heading", { name: "Processing and exports" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Finished files" })).toBeInTheDocument();
    expect(screen.queryByText(/approved exports/i)).not.toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it("starts from a page and project oriented home instead of the editor", () => {
    const openProfile = vi.fn();
    render(<HomePage candidates={[candidate]} importBusy={false} onImport={vi.fn()} onOpenProfile={openProfile} onOpenProject={vi.fn()} profiles={[profile]} sources={[source]} />);

    expect(screen.getByRole("heading", { name: /Make the next clip/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Page profile Clipzzz Studios/ }));
    expect(openProfile).toHaveBeenCalledWith(profile.id);
  });

  it("turns Home into one ordered next step and opens the active page's saved clips", () => {
    const otherProfile: Profile = { id: "profile-other", name: "Stories" };
    const otherSource: Source = { id: "source-other", name: "A New Chapter.mp4", duration: 1000 };
    const openProject = vi.fn();
    const reviewing = { ...candidate, id: "clip-reviewing", sourceId: otherSource.id, sourceName: otherSource.name, profileId: otherProfile.id, title: "Theoden remembers who he is", status: "reviewing" as const };
    render(<HomePage activeProfileId={profile.id} candidates={[candidate, reviewing]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={openProject} profiles={[profile, otherProfile]} sources={[source, otherSource]} />);

    expect(screen.getByText("Next up · Clipzzz Studios")).toBeInTheDocument();
    expect(screen.getByText("The moment everything changed · The long interview.mp4")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open saved clips" }));
    expect(openProject).toHaveBeenCalledWith(source.id, profile.id);
  });

  it("keeps a legacy approved clip in the normal saved-clips flow", async () => {
    const otherProfile: Profile = { id: "profile-other", name: "Stories" };
    const approved = { ...candidate, profileId: otherProfile.id, status: "approved" as const };
    const running: ProcessingJob = { id: "job-running", profileId: profile.id, type: "process_source", label: "Processing comedy", status: "running", progress: 40 };
    const openProject = vi.fn();
    const preview = vi.spyOn(api, "approvedExportPreview");
    render(<HomePage candidates={[approved]} importBusy={false} jobs={[running]} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={openProject} profiles={[profile, otherProfile]} sources={[source]} />);

    expect(await screen.findByText("Next up · Stories")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Open saved clips" }));
    expect(openProject).toHaveBeenCalledWith(source.id, otherProfile.id);
    expect(preview).not.toHaveBeenCalled();
  });

  it("keeps a clip visible while its export is running", async () => {
    const approved = { ...candidate, status: "approved" as const };
    const exportRow: ProcessingJob = { id: "job-export", profileId: profile.id, type: "export_candidate", label: "Final render", status: "running", progress: 45 };
    const queuedExport: ExportJob = { ...exportRow, type: "export", jobId: exportRow.id, exportId: "export-1", candidateId: approved.id, isDraft: false, timelineRevision: 2 };
    const preview = vi.spyOn(api, "approvedExportPreview");
    const openProject = vi.fn();

    render(<HomePage candidates={[approved]} exports={[queuedExport]} importBusy={false} jobs={[exportRow]} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={openProject} profiles={[profile]} sources={[source]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Open saved clips" }));
    expect(screen.getByText("1 background task in progress")).toBeInTheDocument();
    expect(openProject).toHaveBeenCalledWith(source.id, profile.id);
    expect(preview).not.toHaveBeenCalled();
  });

  it("does not create a blocked approval state on Home", async () => {
    const approved = { ...candidate, status: "approved" as const };
    const preview = vi.spyOn(api, "approvedExportPreview");
    render(<HomePage candidates={[approved]} importBusy={false} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[source]} />);

    expect(await screen.findByRole("button", { name: "Open saved clips" })).toBeInTheDocument();
    expect(screen.queryByText(/approved clip/i)).not.toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it("surfaces failed work before ordinary progress and keeps it on the owning Home page", () => {
    const otherProfile: Profile = { id: "profile-other", name: "Stories" };
    const failed: ProcessingJob = { id: "job-failed", profileId: otherProfile.id, type: "process_source", label: "Stories analysis", status: "failed", progress: 72, error: "Source moved" };
    const running: ProcessingJob = { id: "job-running", profileId: profile.id, type: "process_source", label: "Comedy analysis", status: "running", progress: 40 };
    const openActivity = vi.fn();
    render(<HomePage candidates={[]} importBusy={false} jobs={[running, failed]} onImport={vi.fn()} onOpenActivity={openActivity} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile, otherProfile]} sources={[]} />);

    expect(screen.getByText("Next up · Stories")).toBeInTheDocument();
    expect(screen.getByText("1 task needs attention · 1 background task in progress")).toBeInTheDocument();
    const storiesCard = screen.getByRole("button", { name: /Page profile Stories/ });
    expect(within(storiesCard).getByText("1 task needs attention")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Check failed work" }));
    expect(openActivity).toHaveBeenCalledWith(otherProfile.id);
  });

  it("keeps import as the single next step when every queue is clear", () => {
    const onImport = vi.fn();
    render(<HomePage candidates={[]} importBusy={false} onImport={onImport} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[source]} />);

    expect(screen.getByText("Next up · Queue clear")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start the next project" }));
    expect(onImport).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "Import another video" })).not.toBeInTheDocument();
  });

  it("shows page-scoped discovery attention on Home without mixing pages", async () => {
    const storiesProfile: Profile = { ...profile, id: "profile-stories", name: "Stories" };
    vi.spyOn(api, "monitors").mockImplementation(async (profileId) => profileId === profile.id ? [{
      id: "monitor-comic", profileId: profileId ?? "", name: "Official comedy feed", kind: "rss_atom",
      locator: "https://example.com/comedy.xml", permissionBasis: "public_feed", enabled: true,
      scheduleEnabled: true, checkIntervalMinutes: 360, lastError: "Feed returned 503",
    }] : [{
      id: "monitor-stories", profileId: profileId ?? "", name: "Official Stories feed", kind: "rss_atom",
      locator: "https://example.com/stories.xml", permissionBasis: "public_feed", enabled: true,
      scheduleEnabled: true, checkIntervalMinutes: 360,
    }]);
    vi.spyOn(api, "discoveredItems").mockImplementation(async (profileId) => profileId === profile.id ? [
      { id: "episode-1", monitorId: "monitor-comic", monitorName: "Official comedy feed", profileId: profileId ?? "", externalId: "one", title: "Episode one", description: "", status: "local_file_required" },
      { id: "episode-2", monitorId: "monitor-comic", monitorName: "Official comedy feed", profileId: profileId ?? "", externalId: "two", title: "Episode two", description: "", status: "metadata_only" },
    ] : [{ id: "episode-3", monitorId: "monitor-stories", monitorName: "Official Stories feed", profileId: profileId ?? "", externalId: "three", title: "Episode three", description: "", status: "local_file_required" }]);

    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile, storiesProfile]} sources={[]} />);

    const comicCard = await screen.findByRole("button", { name: /Clipzzz Studios.*2 episodes waiting · 1 feed issue/ });
    const storiesCard = screen.getByRole("button", { name: /Stories.*1 episode waiting/ });
    expect(comicCard).toHaveClass("has-discovery-attention", "has-discovery-error");
    expect(storiesCard).toHaveClass("has-discovery-attention");
    expect(storiesCard).not.toHaveTextContent("feed issue");
    expect(screen.getByText("3 discovered episodes waiting · 1 feed issue")).toBeInTheDocument();
  });

  it("shows page-scoped background work on Home and counts export twins once", async () => {
    const storiesProfile: Profile = { ...profile, id: "profile-stories", name: "Stories" };
    vi.spyOn(api, "profilePresets").mockResolvedValue([]);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    const comicJob: ProcessingJob = { id: "job-comic", profileId: profile.id, type: "process_source", label: "Comic work", status: "running", progress: 30 };
    const storiesJob: ProcessingJob = { id: "job-stories", profileId: storiesProfile.id, type: "process_source", label: "Stories work", status: "paused", progress: 50 };
    const exportRow: ProcessingJob = { id: "job-stories-export", profileId: storiesProfile.id, type: "export_candidate", label: "Stories render row", status: "queued", progress: 0 };
    const storiesExport: ExportJob = { ...exportRow, type: "export", jobId: exportRow.id, exportId: "export-stories", candidateTitle: "Stories final clip" };

    render(<HomePage candidates={[]} exports={[storiesExport]} importBusy={false} jobs={[comicJob, storiesJob, exportRow]} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile, storiesProfile]} sources={[]} />);

    expect(screen.getByText("2 background tasks in progress · 1 task paused")).toBeInTheDocument();
    const comicCard = screen.getByRole("button", { name: /Page profile Clipzzz Studios/ });
    const storiesCard = screen.getByRole("button", { name: /Page profile Stories/ });
    expect(within(comicCard).getByText("1 task in progress")).toBeInTheDocument();
    expect(within(storiesCard).getByText("1 task in progress · 1 task paused")).toBeInTheDocument();
  });

  it("makes paused-only Home work an explicit resume handoff", () => {
    const paused: ProcessingJob = { id: "job-paused", profileId: profile.id, sourceId: source.id, type: "process_source", label: "Paused transcript", status: "paused", progress: 48 };
    const openActivity = vi.fn();
    render(<HomePage candidates={[]} importBusy={false} jobs={[paused]} onImport={vi.fn()} onOpenActivity={openActivity} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[source]} />);

    expect(screen.getAllByText("1 task paused")).toHaveLength(2);
    expect(screen.queryByText(/background task in progress/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clipzzz Studios project.*Paused · resume in Activity/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Resume paused work" }));
    expect(screen.getByText("All local work on this page is paused. Open Activity when you are ready to continue.")).toBeInTheDocument();
    expect(openActivity).toHaveBeenCalledWith(profile.id);
  });

  it("shows saved clips and activity without an approval handoff", async () => {
    const storiesProfile: Profile = { ...profile, id: "profile-stories", name: "Stories" };
    const approvedCandidates: CandidateSummary[] = [
      { ...candidate, id: "clip-comic-approved", status: "approved" },
      { ...candidate, id: "clip-stories-approved-1", profileId: storiesProfile.id, status: "approved", title: "Stories clip one" },
      { ...candidate, id: "clip-stories-approved-2", profileId: storiesProfile.id, status: "approved", title: "Stories clip two" },
    ];
    const storiesJob: ProcessingJob = { id: "job-stories", profileId: storiesProfile.id, type: "process_source", label: "Stories work", status: "running", progress: 50 };
    const preview = vi.spyOn(api, "approvedExportPreview");

    render(<HomePage candidates={approvedCandidates} importBusy={false} jobs={[storiesJob]} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile, storiesProfile]} sources={[]} />);

    expect(await screen.findByText("1 background task in progress")).toBeInTheDocument();
    const comicCard = screen.getByRole("button", { name: /Page profile Clipzzz Studios/ });
    const storiesCard = screen.getByRole("button", { name: /Page profile Stories/ });
    expect(within(comicCard).getByText(/1 saved clip/)).toBeInTheDocument();
    expect(within(comicCard).queryByText(/task.*progress/)).not.toBeInTheDocument();
    expect(within(storiesCard).getByText(/2 saved clips/)).toBeInTheDocument();
    expect(within(storiesCard).getByText("1 task in progress")).toBeInTheDocument();
    expect(preview).not.toHaveBeenCalled();
  });

  it("labels a page's discovery status unavailable instead of implying an empty feed", async () => {
    vi.spyOn(api, "monitors").mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "discoveredItems").mockRejectedValue(new Error("offline"));

    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[]} />);

    const pageCard = await screen.findByRole("button", { name: /Clipzzz Studios.*Discovery status unavailable/ });
    expect(pageCard).not.toHaveClass("has-discovery-attention");
    expect(within(pageCard).queryByText(/episode.*waiting/i)).not.toBeInTheDocument();
  });

  it("puts the last opened project first with one clear continue cue", () => {
    const olderSource: Source = { id: "source-older", name: "Yesterday's podcast.mp4", duration: 1200 };
    const openProject = vi.fn();
    render(<HomePage candidates={[candidate, { ...candidate, id: "clip-older", sourceId: olderSource.id, sourceName: olderSource.name }]} importBusy={false} lastProjectId={olderSource.id} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={openProject} profiles={[profile]} sources={[source, olderSource]} />);

    const projectCards = screen.getAllByRole("button", { name: /project/i }).filter((item) => item.classList.contains("project-card"));
    expect(projectCards[0]).toHaveTextContent("Continue project");
    expect(projectCards[0]).toHaveTextContent("Yesterday's podcast.mp4");
    expect(projectCards[0]).toHaveClass("is-last-project");
    fireEvent.click(projectCards[0]);
    expect(openProject).toHaveBeenCalledWith(olderSource.id, profile.id);
  });

  it("keeps one reused source separate for each page on Home", () => {
    const storiesProfile: Profile = { id: "profile-stories", name: "Stories" };
    const comicClip = { ...candidate, id: "clip-comic", title: "Comic cut", status: "reviewing" as const };
    const storiesClips: CandidateSummary[] = [
      { ...candidate, id: "clip-stories-1", profileId: storiesProfile.id, title: "Stories cut one", status: "new" },
      { ...candidate, id: "clip-stories-2", profileId: storiesProfile.id, title: "Stories cut two", start: 160, end: 215, status: "approved" },
    ];
    vi.spyOn(api, "approvedExportPreview").mockResolvedValue(approvedPreview(storiesProfile));
    const openProject = vi.fn();
    const { container } = render(<HomePage activeProfileId={storiesProfile.id} candidates={[comicClip, ...storiesClips]} importBusy={false} lastProjectId={source.id} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={openProject} profiles={[profile, storiesProfile]} sources={[source]} />);

    const projectCards = screen.getAllByRole("button").filter((item) => item.classList.contains("project-card"));
    expect(projectCards).toHaveLength(2);
    expect(projectCards[0]).toHaveTextContent("Continue project · Stories");
    expect(projectCards[0]).toHaveTextContent("2 passages · 2 saved clips");
    expect(projectCards[1]).toHaveTextContent("Clipzzz Studios project");
    expect(projectCards[1]).toHaveTextContent("1 passage · 1 saved clip");
    const pageProjects = [...container.querySelectorAll(".home-overview-card li")].find((item) => item.textContent?.includes("Page projects"));
    expect(pageProjects).toHaveTextContent("2 Page projects");

    fireEvent.click(projectCards[0]);
    fireEvent.click(projectCards[1]);
    expect(openProject).toHaveBeenNthCalledWith(1, source.id, storiesProfile.id);
    expect(openProject).toHaveBeenNthCalledWith(2, source.id, profile.id);
  });

  it("shows each page's real default clip style before the page is opened", () => {
    const templates: ClipTemplate[] = [
      { id: "old-style", profileId: profile.id, slug: "old", name: "Old archived style", archived: true, config: {} },
      { id: "comic-style", profileId: profile.id, slug: "clean-pop", name: "Comedy — Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } },
    ];
    const styledProfile = { ...profile, defaultTemplateId: "comic-style" };
    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[styledProfile]} sources={[]} templates={templates} />);

    const pageCard = screen.getByRole("button", { name: /Clipzzz Studios/ });
    expect(pageCard).toHaveTextContent("Comedy — Clean Pop");
    expect(pageCard).toHaveTextContent("Arial Black · Word pop · 9:16");
    expect(pageCard.querySelector(".home-template-stage")).toHaveAttribute("data-animation", "pop");
    expect(pageCard.querySelector(".home-template-stage")).toHaveAttribute("data-layout", "center");
    expect(pageCard).not.toHaveTextContent("Old archived style");
    expect(pageCard).not.toHaveTextContent("clean-pop");
  });

  it("shows whether each page's exact current default style passed a real render", async () => {
    const template: ClipTemplate = { id: "comic-style", profileId: profile.id, slug: "clean-pop", name: "Comedy — Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } };
    const styledProfile = { ...profile, defaultTemplateId: template.id };
    vi.spyOn(api, "templateVerifications").mockResolvedValue([{ templateId: template.id, templateName: template.name, profileId: profile.id, archived: false, fingerprint: "f".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-16T15:00:00Z", font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [], personalMediaUsed: false, projectDataChanged: false, message: "Passed." }]);
    const { rerender } = render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[styledProfile]} sources={[]} templates={[template]} />);

    expect(await screen.findByText("Real render checked")).toBeInTheDocument();

    vi.mocked(api.templateVerifications).mockResolvedValue([]);
    const secondProfile = { ...styledProfile, id: "profile-2", name: "Second page" };
    const secondTemplate = { ...template, id: "second-style", profileId: secondProfile.id };
    secondProfile.defaultTemplateId = secondTemplate.id;
    rerender(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[secondProfile]} sources={[]} templates={[secondTemplate]} />);
    expect(await screen.findByText("Render check needed")).toBeInTheDocument();
  });

  it("keeps a clear Home fallback when a page has no saved style", () => {
    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[]} templates={[]} />);
    const pageCard = screen.getByRole("button", { name: /Clipzzz Studios/ });
    expect(pageCard).toHaveTextContent("No default style");
    expect(pageCard).toHaveTextContent("Style not configured");
  });

  it("confirms the destination page and frozen style before importing", () => {
    const confirm = vi.fn();
    const cancel = vi.fn();
    const comicProfile = { ...profile, defaultTemplateId: "template-comic" };
    const storiesProfile: Profile = { id: "profile-stories", name: "Stories", defaultTemplateId: "template-stories" };
    const templates: ClipTemplate[] = [
      { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comedy — Clean Pop", config: { captions: { font_family: "Arial Black", font_size: 74, primary_color: "#FFFFFF", highlight_color: "#FFE14A", outline_color: "#111111", vertical_position: 76, animation: "pop" }, output: { format: "portrait_9_16", fps: 30 }, layout: { mode: "center" }, export: { quality_crf: 19 } } },
      { id: "template-stories", profileId: storiesProfile.id, slug: "gold-story", name: "Stories — Gold Story", config: { captions: { font_family: "Georgia", font_size: 70, primary_color: "#FFF7DD", highlight_color: "#D7B45A", outline_color: "#17120A", vertical_position: 76, animation: "fade" }, output: { format: "portrait_9_16", fps: 24 }, layout: { mode: "center" }, export: { quality_crf: 21 } } },
    ];
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: false, sha256: "fresh" }} initialProfileId={comicProfile.id} onCancel={cancel} onConfirm={confirm} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\authorised-show.mkv" profiles={[comicProfile, storiesProfile]} templates={templates} />);

    expect(screen.getByRole("dialog", { name: "Choose where this video belongs" })).toBeInTheDocument();
    expect(screen.getByText("authorised-show.mkv")).toBeInTheDocument();
    expect(screen.getByText("Comedy — Clean Pop")).toBeInTheDocument();
    expect(screen.getByText("Arial Black · Word pop · 9:16")).toBeInTheDocument();
    expect(document.querySelector(".import-template-stage")).toHaveAttribute("data-animation", "pop");
    expect(screen.getByText("to clip")).toHaveStyle({ color: "#FFE14A" });
    expect(screen.getByText("Centre crop")).toBeInTheDocument();
    expect(screen.getByText("30 fps")).toBeInTheDocument();
    expect(screen.getByText("Quality 19")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Import destination page"), { target: { value: storiesProfile.id } });
    expect(screen.getByText("Stories — Gold Story")).toBeInTheDocument();
    expect(screen.getByText("Georgia · Word fade · 9:16")).toBeInTheDocument();
    expect(document.querySelector(".import-template-stage")).toHaveAttribute("data-animation", "fade");
    expect(screen.getByText("to clip")).toHaveStyle({ color: "#D7B45A" });
    expect(screen.getByText("24 fps")).toBeInTheDocument();
    expect(screen.getByText("Quality 21")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start processing" }));
    expect(confirm).toHaveBeenCalledWith(storiesProfile.id, "template-stories", "gpt-sol");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("lets one project use a non-default saved template without changing the page default", () => {
    const confirm = vi.fn();
    const styledProfile = { ...profile, defaultTemplateId: "template-default" };
    const templates: ClipTemplate[] = [
      { id: "template-default", profileId: profile.id, slug: "daily", name: "Daily Pop", config: { captions: { font_family: "Arial Black", primary_color: "#FFFFFF", highlight_color: "#FFE14A", animation: "pop" }, output: { format: "portrait_9_16", fps: 30 }, layout: { mode: "center" }, export: { quality_crf: 19 } } },
      { id: "template-story", profileId: profile.id, slug: "story", name: "Story Fade", config: { captions: { font_family: "Georgia", primary_color: "#FFF7DD", highlight_color: "#D7B45A", animation: "fade" }, output: { format: "portrait_4_5", fps: 24 }, layout: { mode: "background" }, export: { quality_crf: 21 } } },
    ];
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: false, sha256: "fresh" }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={confirm} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\story.mp4" profiles={[styledProfile]} templates={templates} />);

    const selector = screen.getByLabelText("Project clip template");
    expect(selector).toHaveValue("template-default");
    expect(screen.getByText("Daily Pop", { selector: ".import-style-copy strong" })).toBeInTheDocument();
    fireEvent.change(selector, { target: { value: "template-story" } });
    expect(screen.getByText("Story Fade", { selector: ".import-style-copy strong" })).toBeInTheDocument();
    expect(screen.getByText("Georgia · Word fade · 4:5")).toBeInTheDocument();
    expect(screen.getByText("Wide + background")).toBeInTheDocument();
    expect(screen.getByText(/Frozen onto every new suggestion/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start processing" }));

    expect(confirm).toHaveBeenCalledWith(profile.id, "template-story", "gpt-sol");
    expect(styledProfile.defaultTemplateId).toBe("template-default");
  });

  it("locks a discovered episode to its page and confirms the local-video handoff", () => {
    const confirm = vi.fn();
    const comicProfile = { ...profile, defaultTemplateId: "template-comic" };
    const otherProfile: Profile = { id: "profile-other", name: "Another page", defaultTemplateId: "template-other" };
    const templates: ClipTemplate[] = [
      { id: "template-comic", profileId: comicProfile.id, slug: "clean-pop", name: "Comedy — Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } },
      { id: "template-other", profileId: otherProfile.id, slug: "other", name: "Other style", config: {} },
    ];
    render(<ImportAssignmentDialog busy={false} discoveryTitle="Episode 42 — The closer" duplicateCheck={{ duplicate: false, sha256: "fresh" }} fixedProfileId={comicProfile.id} initialProfileId={otherProfile.id} onCancel={vi.fn()} onConfirm={confirm} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\episode-42.mp4" profiles={[comicProfile, otherProfile]} templates={templates} />);

    expect(screen.getByRole("dialog", { name: "Match this episode to a local video" })).toBeInTheDocument();
    expect(screen.getByText("Episode 42 — The closer")).toBeInTheDocument();
    expect(screen.getByText("Comedy — Clean Pop")).toBeInTheDocument();
    expect(screen.getByLabelText("Import destination page")).toBeDisabled();
    expect(screen.getByText("Fixed by the discovery feed. You can still choose any saved clip template on this page.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Import & link episode" }));
    expect(confirm).toHaveBeenCalledWith(comicProfile.id, "template-comic", "gpt-sol");
  });

  it("links a discovered duplicate already processed on the page without reprocessing", () => {
    const linkExisting = vi.fn();
    const reprocess = vi.fn();
    const styledProfile = { ...profile, defaultTemplateId: "template-comic" };
    const template: ClipTemplate = { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: {} };
    render(<ImportAssignmentDialog busy={false} discoveryTitle="Episode already here" duplicateCheck={{ duplicate: true, sha256: "same", source }} existingInDestination fixedProfileId={profile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onLinkExisting={linkExisting} onOpenExisting={vi.fn()} onReprocess={reprocess} path="C:\\Media\\episode.mp4" profiles={[styledProfile]} templates={[template]} />);

    fireEvent.click(screen.getByRole("button", { name: "Link & open project" }));
    expect(linkExisting).toHaveBeenCalledWith(source.id);
    expect(screen.queryByRole("button", { name: "Process for this page & link" })).not.toBeInTheDocument();
    expect(reprocess).not.toHaveBeenCalled();
  });

  it("reprocesses a discovered duplicate from another page with the destination style", () => {
    const reprocess = vi.fn();
    const styledProfile = { ...profile, defaultTemplateId: "template-comic" };
    const template: ClipTemplate = { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: {} };
    render(<ImportAssignmentDialog busy={false} discoveryTitle="Episode from elsewhere" duplicateCheck={{ duplicate: true, sha256: "same", source }} existingInDestination={false} fixedProfileId={profile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onLinkExisting={vi.fn()} onOpenExisting={vi.fn()} onReprocess={reprocess} path="C:\\Media\\episode.mp4" profiles={[styledProfile]} templates={[template]} />);

    fireEvent.click(screen.getByRole("button", { name: "Process for this page & link" }));
    expect(reprocess).toHaveBeenCalledWith(source.id, profile.id, template.id, "gpt-sol");
    expect(screen.queryByRole("button", { name: "Link & open project" })).not.toBeInTheDocument();
  });

  it("shows the destination template's current render readiness without blocking import", async () => {
    const comicProfile = { ...profile, defaultTemplateId: "template-comic" };
    const storiesProfile: Profile = { id: "profile-stories", name: "Stories", defaultTemplateId: "template-stories" };
    const templates: ClipTemplate[] = [
      { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } },
      { id: "template-stories", profileId: storiesProfile.id, slug: "gold-story", name: "Gold Story", config: { captions: { font_family: "Georgia", animation: "fade" }, output: { format: "portrait_9_16" } } },
    ];
    vi.spyOn(api, "templateVerifications").mockImplementation(async (profileId) => profileId === comicProfile.id ? [{ templateId: templates[0].id, templateName: templates[0].name, profileId, archived: false, fingerprint: "c".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-16T15:00:00Z", font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [], personalMediaUsed: false, projectDataChanged: false, message: "Passed." }] : []);
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: false, sha256: "fresh" }} initialProfileId={comicProfile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[comicProfile, storiesProfile]} templates={templates} />);

    expect(await screen.findByText("Real render checked")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Import destination page"), { target: { value: storiesProfile.id } });
    expect(await screen.findByText("Render check needed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start processing" })).toBeEnabled();
  });

  it("keeps render-status transport failure distinct from missing evidence", async () => {
    const template: ClipTemplate = { id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: {} };
    vi.spyOn(api, "templateVerifications").mockRejectedValue(new Error("local service unavailable"));
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: false, sha256: "fresh" }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[{ ...profile, defaultTemplateId: template.id }]} templates={[template]} />);

    expect(await screen.findByText("Render status unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Render check needed")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start processing" })).toBeEnabled();
  });

  it("does not start an import into a page without a saved default style", () => {
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: false, sha256: "fresh" }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[profile]} templates={[]} />);
    expect(screen.getByText("No default style")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start processing" })).toBeDisabled();
  });

  it("offers one Generate clips action that reruns a duplicate source fresh", () => {
    const confirm = vi.fn();
    const reprocess = vi.fn();
    const styledProfile = { ...profile, defaultTemplateId: "template-comic" };
    const templates: ClipTemplate[] = [{ id: "template-comic", profileId: profile.id, slug: "clean-pop", name: "Comic Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } }];
    const existing: Source = { ...source, createdAt: "2026-07-11T13:30:00Z" };
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: true, sha256: "same", sourceId: existing.id, source: existing }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={confirm} onOpenExisting={vi.fn()} onReprocess={reprocess} path="C:\\Moved\\renamed-video.mp4" profiles={[styledProfile]} templates={templates} />);

    expect(screen.getByRole("dialog", { name: "This video is already a project" })).toBeInTheDocument();
    expect(screen.getByText("Clipzzz matched the file contents, even if the file was renamed or moved. Generate clips runs a completely fresh pass over the episode — clips from earlier runs are kept alongside the new batch.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start processing" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Open/ })).not.toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));
    expect(reprocess).toHaveBeenCalledWith(existing.id, profile.id, "template-comic", "gpt-sol");
  });

  it("disables Generate clips when the destination has no style", () => {
    const existing: Source = { ...source };
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: true, sha256: "same", source: existing }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[profile]} templates={[]} />);
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeDisabled();
  });

  it("shows which page owns a duplicate before generating a fresh batch", () => {
    const storiesProfile: Profile = { id: "profile-stories", name: "Stories", defaultTemplateId: "template-stories" };
    const templates: ClipTemplate[] = [{ id: "template-stories", profileId: storiesProfile.id, slug: "gold", name: "Stories Gold", config: {} }];
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: true, sha256: "same", source }} existingProfileIds={[profile.id]} initialProfileId={storiesProfile.id} onCancel={vi.fn()} onConfirm={vi.fn()} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[profile, storiesProfile]} templates={templates} />);

    expect(screen.getByText(/Pages: Clipzzz Studios/)).toBeInTheDocument();
    expect(screen.getByText("This video currently belongs to Clipzzz Studios. Generating here starts a separate project on Stories.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Import destination page"), { target: { value: profile.id } });
    expect(screen.getByText("New clips will be added under this episode on this page.")).toBeInTheDocument();
  });

  it("fails closed when a duplicate match cannot identify its existing project", () => {
    const confirm = vi.fn();
    render(<ImportAssignmentDialog busy={false} duplicateCheck={{ duplicate: true, sha256: "same" }} initialProfileId={profile.id} onCancel={vi.fn()} onConfirm={confirm} onOpenExisting={vi.fn()} onReprocess={vi.fn()} path="C:\\Media\\clip.mp4" profiles={[profile]} templates={[]} />);
    expect(screen.getByText("Clipzzz will not process this file yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start processing" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Generate clips" })).not.toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });

  it("describes dashboard workload as distinct passages and candidate cuts", () => {
    const grouped = [
      { ...candidate, overlapGroupId: "passage-1", overlapGroupSize: 2, overlapPrimary: true },
      { ...candidate, id: "clip-variant", title: "A tighter cut", overlapGroupId: "passage-1", overlapGroupSize: 2, overlapPrimary: false },
      { ...candidate, id: "clip-separate", title: "Another passage", start: 200, end: 250 },
    ];
    const { container } = render(<HomePage candidates={grouped} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[source]} />);
    const overview = container.querySelector(".home-overview-card");
    expect(overview).not.toBeNull();
    expect(overview).toHaveTextContent("3saved clips across 2 passages");
    const candidateCuts = [...(overview as HTMLElement).querySelectorAll("li")].find((item) => item.textContent?.includes("Candidate cuts"));
    expect(candidateCuts).toHaveTextContent("3 Candidate cuts");
    expect(screen.getByRole("button", { name: /Page profile Clipzzz Studios.*2 passages · 3 saved clips/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clipzzz Studios project.*2 passages · 3 saved clips/ })).toBeInTheDocument();
  });

  it("opens a safe page-profile creator from Home", () => {
    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[]} />);
    fireEvent.click(screen.getByRole("button", { name: /Add another profile/ }));
    expect(screen.getByRole("dialog", { name: "Set up another clip page" })).toBeInTheDocument();
    expect(screen.getByLabelText("Base page profile")).toHaveValue(profile.id);
    expect(screen.getByRole("button", { name: "Create page" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New page name"), { target: { value: "Debate" } });
    expect(screen.getByRole("button", { name: "Create page" })).toBeEnabled();
  });

  it("offers planned page presets without adding them to Home until chosen", async () => {
    vi.spyOn(api, "profilePresets").mockResolvedValue([{ id: "field-notes", name: "Field Notes", description: "Character-led farm stories.", accent: "#8ED957", templateName: "Field Notes — Full 9:16 Green", summary: { font: "Arial Black", animation: "highlight", format: "portrait_9_16", layout: "center", quality: 19, fontSize: 64, primaryColor: "#FFFFFF", highlightColor: "#8ED957", outlineColor: "#000000", uppercase: true, verticalPosition: 50 } }]);
    const createProfile = vi.spyOn(api, "createProfile").mockImplementation(() => new Promise(() => {}));
    render(<HomePage candidates={[]} importBusy={false} onImport={vi.fn()} onOpenProfile={vi.fn()} onOpenProject={vi.fn()} profiles={[profile]} sources={[]} />);

    fireEvent.click(screen.getByRole("button", { name: /Add another profile/ }));
    const preset = await screen.findByRole("button", { name: /Field Notes.*Character-led farm stories/i });
    expect(preset.querySelector(".page-preset-stage")).toHaveAttribute("data-animation", "highlight");
    expect(preset.querySelector(".page-preset-stage")).toHaveAttribute("data-layout", "center");
    expect(within(preset).getByText("changed")).toHaveStyle({ color: "#8ED957" });
    expect(within(preset).getByText("Arial Black · Word highlight · 9:16")).toBeInTheDocument();
    fireEvent.click(preset);
    expect(screen.getByLabelText("New page name")).toHaveValue("Field Notes");
    expect(screen.queryByLabelText("Base page profile")).not.toBeInTheDocument();
    const selectedStarter = screen.getByLabelText("Selected starter style");
    expect(selectedStarter).toHaveTextContent("Field Notes");
    expect(selectedStarter).toHaveTextContent("Field Notes — Full 9:16 Green · New independent page");
    fireEvent.click(screen.getByRole("button", { name: "Create page" }));
    await waitFor(() => expect(createProfile).toHaveBeenCalledWith("Field Notes", undefined, "field-notes"));
  });

  it("edits safe export folder and filename defaults with the clip template", async () => {
    const template = {
      id: "template-1", profileId: profile.id, slug: "clean", name: "Clean",
      config: {
        output: { format: "portrait_9_16", fps: 30 },
        captions: { font_family: "Arial Black", font_size: 74, animation: "pop" },
        layout: { mode: "center" },
        export: { quality_crf: 19, folder_template: "{profile}/{source}", filename_template: "{candidate}.mp4" },
      },
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([template]);
    const updateTemplate = vi.spyOn(api, "updateTemplate").mockImplementation(async (value) => value);
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} />);

    fireEvent.click(await screen.findByRole("button", { name: /^Export/ }));
    fireEvent.change(await screen.findByLabelText("Template export folder pattern"), { target: { value: "ready/{profile}/{source}" } });
    fireEvent.change(screen.getByLabelText("Template export filename pattern"), { target: { value: "{candidate}-{candidate_id}.mp4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(updateTemplate).toHaveBeenCalledWith(expect.objectContaining({
      config: expect.objectContaining({ export: expect.objectContaining({ folder_template: "ready/{profile}/{source}", filename_template: "{candidate}-{candidate_id}.mp4" }) }),
    })));
    expect(screen.getByText(/Saved inside Clipzzz's output folder/)).toBeInTheDocument();
  });

  it("exposes the complete reusable template contract with a live style preview", async () => {
    const template = {
      id: "template-complete", profileId: profile.id, slug: "complete", name: "Complete Style",
      config: {
        output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
        captions: {
          font_family: "Arial Black", font_size: 74, primary_color: "#FFFFFF", highlight_color: "#FFE14A",
          outline_color: "#101319", outline_width: 6, vertical_position: 76, uppercase: false,
          max_words_per_card: 6, animation: "pop", animation_duration_ms: 120, animation_intensity: 1.1,
        },
        layout: { mode: "split_50_50", x: .5, y: .5, zoom: 1 },
        export: { quality_crf: 19, folder_template: "{profile}/{source}", filename_template: "{candidate}.mp4" },
      },
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([template]);
    vi.spyOn(api, "fonts")
      .mockResolvedValueOnce({ fonts: ["Arial", "Arial Black", "Georgia"], count: 3, source: "windows_registry", localOnly: true })
      .mockResolvedValue({ fonts: ["Arial", "Arial Black", "Georgia", "Clipzzz Custom"], customFonts: [{ id: "custom-1", family: "Clipzzz Custom", fileName: "custom.ttf", sizeBytes: 1200, url: "/api/fonts/custom/custom-1" }], count: 4, source: "windows_registry", localOnly: true });
    const uploadFont = vi.spyOn(api, "uploadFont").mockResolvedValue({ id: "custom-1", family: "Clipzzz Custom", fileName: "custom.ttf", sizeBytes: 1200, url: "/api/fonts/custom/custom-1" });
    const updateTemplate = vi.spyOn(api, "updateTemplate").mockImplementation(async (value) => value);
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} />);

    const preview = await screen.findByRole("img", { name: "Live template preview" });
    expect(preview).toHaveAttribute("data-format", "portrait_9_16");
    expect(preview).toHaveAttribute("data-animation", "pop");
    expect(preview).toHaveAttribute("data-layout", "split_50_50");
    expect(screen.getByText("9:16 · 30 fps")).toBeInTheDocument();
    expect(await screen.findByText("Installed locally")).toBeInTheDocument();
    expect(screen.getByLabelText("Template font")).toHaveAttribute("list", `template-fonts-${profile.id}`);
    fireEvent.change(screen.getByLabelText("Template font"), { target: { value: "Missing Caption Font" } });
    expect(screen.getByText(/Not found in Windows fonts/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Template font"), { target: { value: "Georgia" } });
    expect(screen.getByText("Installed locally")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Upload custom font"), { target: { files: [new File(["font"], "custom.ttf", { type: "font/ttf" })] } });
    await waitFor(() => expect(uploadFont).toHaveBeenCalledOnce());
    await waitFor(() => expect(screen.getByLabelText("Template font")).toHaveValue("Clipzzz Custom"));
    expect(screen.getByText(/Clipzzz Custom uploaded and selected/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Frame/ }));
    expect(screen.getByRole("button", { name: /^Frame/ })).toHaveTextContent("Split (50/50)");
    expect(screen.getByLabelText("Template video layout")).toHaveValue("split_50_50");
    fireEvent.change(screen.getByLabelText("Screen format"), { target: { value: "square_1_1" } });
    fireEvent.click(screen.getByRole("button", { name: /^Export/ }));
    fireEvent.change(screen.getByLabelText("Template frame rate"), { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: /^Captions/ }));
    fireEvent.change(screen.getByLabelText("Subtitle animation"), { target: { value: "fade" } });
    fireEvent.change(screen.getByLabelText("Subtitle animation intensity"), { target: { value: "1.35" } });
    fireEvent.click(screen.getByLabelText("Uppercase captions"));
    fireEvent.change(screen.getByLabelText("Template outline colour"), { target: { value: "#224466" } });
    fireEvent.change(screen.getByLabelText("Template horizontal crop"), { target: { value: "0.35" } });
    fireEvent.change(screen.getByLabelText("Template vertical crop"), { target: { value: "0.6" } });
    fireEvent.change(screen.getByLabelText("Template default zoom"), { target: { value: "1.4" } });
    fireEvent.change(screen.getByLabelText("Template video layout"), { target: { value: "background" } });

    expect(preview).toHaveAttribute("data-format", "square_1_1");
    expect(preview).toHaveAttribute("data-animation", "fade");
    expect(preview).toHaveAttribute("data-layout", "background");
    expect(screen.getByText("1:1 · 60 fps")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(updateTemplate).toHaveBeenCalledWith(expect.objectContaining({
      config: expect.objectContaining({
        output: expect.objectContaining({ format: "square_1_1", fps: 60 }),
        captions: expect.objectContaining({ font_family: "Clipzzz Custom", animation: "fade", animation_intensity: 1.35, uppercase: true, outline_color: "#224466" }),
        layout: expect.objectContaining({ mode: "background", x: .35, y: .6, zoom: 1.4 }),
      }),
    })));
  });

  it("shows one brand per content type and protects unsaved changes when switching", async () => {
    const comic = { id: "template-comic", profileId: profile.id, slug: "comic", name: "Comedy", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop", highlight_color: "#FFE14A" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const storiesProfile = { id: "profile-stories", name: "Stories Clips", defaultTemplateId: "template-stories" };
    const stories = { id: "template-stories", profileId: storiesProfile.id, slug: "stories", name: "Stories Gold", config: { output: { format: "portrait_4_5", fps: 24 }, captions: { font_family: "Georgia", animation: "fade", highlight_color: "#D9B85C" }, layout: { mode: "background" }, export: { quality_crf: 21 } } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockImplementation(async (profileId) => profileId ? [comic] : [comic, stories]);
    vi.spyOn(api, "fonts").mockResolvedValue({ fonts: ["Impact", "Georgia"], count: 2, source: "windows_registry", localOnly: true });
    const onProfileChange = vi.fn();
    render(<ProfileSetupPage onBack={vi.fn()} onProfileChange={onProfileChange} profile={{ ...profile, defaultTemplateId: comic.id }} profiles={[{ ...profile, defaultTemplateId: comic.id }, storiesProfile]} />);

    const comicCard = await screen.findByRole("button", { name: profile.name });
    const storiesCard = screen.getByRole("button", { name: "Stories" });
    expect(comicCard).toHaveAttribute("aria-pressed", "true");
    expect(storiesCard).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText("2 brands")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create new brand template" })).toBeInTheDocument();
    expect(screen.queryByText("Saved templates")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Captions/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /^Frame/ }));
    expect(screen.getByRole("button", { name: /^Frame/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /^Export/ }));
    expect(screen.getByRole("button", { name: /^Export/ })).toHaveAttribute("aria-pressed", "true");

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Comic Unsaved" } });
    fireEvent.click(storiesCard);
    const dialog = screen.getByRole("dialog", { name: "Switch to Stories?" });
    expect(within(dialog).getByText(/unsaved changes.*will be discarded/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Template name")).toHaveValue("Comic Unsaved");
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Template name")).toHaveValue("Comic Unsaved");
    fireEvent.click(storiesCard);
    fireEvent.click(within(screen.getByRole("dialog", { name: "Switch to Stories?" })).getByRole("button", { name: "Discard and switch" }));
    expect(onProfileChange).toHaveBeenCalledWith(storiesProfile.id);
  });

  it("opens visual style first and preserves its unsaved draft across setup sections", async () => {
    const comic = { id: "template-focused", profileId: profile.id, slug: "focused", name: "Daily Style", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comic]);
    const updateTemplate = vi.spyOn(api, "updateTemplate");
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: comic.id }} />);

    expect(screen.getByRole("button", { name: "Visual style" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByLabelText("Template name")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clip rules" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Misheard name or term")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Unsaved Daily Style" } });
    fireEvent.click(screen.getByRole("button", { name: "AI clipping settings" }));
    expect(screen.getByLabelText("Custom AI clipping instructions")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Names & language" }));
    expect(screen.getByLabelText("Page known names")).toBeInTheDocument();
    expect(screen.getByLabelText("Misheard name or term")).toBeInTheDocument();
    expect(screen.queryByLabelText("Template name")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Visual style" }));
    expect(screen.getByLabelText("Template name")).toHaveValue("Unsaved Daily Style");
    expect(updateTemplate).not.toHaveBeenCalled();
  });

  it("shows exact current template references without implying old export provenance", async () => {
    const comic = { id: "template-usage", profileId: profile.id, slug: "comic", name: "Comic Usage", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comic]);
    vi.spyOn(api, "templateUsage").mockResolvedValue({
      profile: { id: profile.id, name: profile.name }, readOnly: true,
      templates: [{ templateId: comic.id, name: comic.name, archived: false, isDefault: true, effectiveClipCount: 7, assignedOnlyCount: 2, savedTimelineCount: 5, statusCounts: { new: 2, reviewing: 1, approved: 3, rejected: 0, exported: 1 } }],
      totals: { candidateCount: 7, assignedOnlyCount: 2, savedTimelineCount: 5, unassignedCount: 0, unknownReferenceCount: 0 },
    });
    const viewTemplateClips = vi.fn();
    render(<ProfileSetupPage onBack={vi.fn()} onViewTemplateClips={viewTemplateClips} profile={{ ...profile, defaultTemplateId: comic.id }} />);

    const usageSummary = await screen.findByText("Used by 7 clips");
    const usageDetails = usageSummary.closest("details")!;
    expect(usageDetails).not.toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "Captions settings" }).compareDocumentPosition(usageDetails) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(usageSummary.closest("summary")!);
    expect(usageDetails).toHaveAttribute("open");
    const usage = screen.getByLabelText("Current template usage");
    expect(usage).toHaveTextContent("7clips currently use this template");
    expect(within(usage).getByText("Saved timelines").parentElement).toHaveTextContent("5");
    expect(within(usage).getByText("Assigned, not opened").parentElement).toHaveTextContent("2");
    expect(within(usage).getByText("Exported").parentElement).toHaveTextContent("1");
    expect(within(usage).getByText(/does not claim which style an older export used/)).toBeInTheDocument();
    fireEvent.click(within(usage).getByRole("button", { name: "View clips" }));
    expect(viewTemplateClips).toHaveBeenCalledWith(comic.id);
  });

  it("tests a saved template through the real synthetic render contract", async () => {
    const comic = { id: "template-render", profileId: profile.id, slug: "comic", name: "Comic Render", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comic]);
    const verify = vi.spyOn(api, "verifyTemplateRender").mockResolvedValue({
      templateId: comic.id, templateName: comic.name, profileId: profile.id, archived: false,
      fingerprint: "b".repeat(64), contractVersion: 1, verified: true, cached: false, verifiedAt: "2026-07-12T20:00:00Z",
      font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" },
      presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" },
      checks: [{ key: "dimensions", label: "Output dimensions match", passed: true, detail: "1080×1920" }, { key: "captions", label: "Timed ASS captions generated", passed: true, detail: "6 words/card" }],
      personalMediaUsed: false, projectDataChanged: false, message: "Passed.",
    });
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: comic.id }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Test real render" }));
    await waitFor(() => expect(verify).toHaveBeenCalledWith(comic.id));
    const verificationSummary = await screen.findByText("Real render passed");
    fireEvent.click(verificationSummary.closest("summary")!);
    const result = screen.getByLabelText("Real template render verification");
    expect(within(result).getByText("Real FFmpeg render passed")).toBeInTheDocument();
    expect(within(result).getByText("1080×1920 · H264 / AAC")).toBeInTheDocument();
    expect(within(result).getByText("Timed ASS captions generated")).toBeInTheDocument();
    expect(within(result).getByText(/no personal media or project record used or changed/)).toBeInTheDocument();
    const video = within(result).getByLabelText(`Playable synthetic render for ${comic.name}`);
    expect(video).toHaveAttribute("src", `/api/templates/${comic.id}/verification-video?fingerprint=${"b".repeat(64)}`);
    expect(video).toHaveAttribute("poster", `/api/templates/${comic.id}/verification-frame?fingerprint=${"b".repeat(64)}`);
    expect(video).toHaveAttribute("controls");
    expect(video).toHaveAttribute("loop");
    expect(within(result).getByText(/Play to inspect real caption motion/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-test real render" })).toBeInTheDocument();
  });

  it("restores current real-render evidence after Page Setup reopens without rerendering", async () => {
    const comic = { id: "template-persisted-verification", profileId: profile.id, slug: "comic", name: "Verified Comic", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const verification = { templateId: comic.id, templateName: comic.name, profileId: profile.id, archived: false, fingerprint: "f".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-12T20:00:00Z", font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [{ key: "font", label: "Requested font selected by renderer", passed: true, detail: "Arial Black → Arial-Black" }], personalMediaUsed: false, projectDataChanged: false, message: "Passed." };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comic]);
    vi.spyOn(api, "templateVerifications").mockResolvedValue([verification]);
    const verifyRender = vi.spyOn(api, "verifyTemplateRender");
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: comic.id }} />);

    const verificationSummary = await screen.findByText("Real render passed");
    fireEvent.click(verificationSummary.closest("summary")!);
    const result = screen.getByLabelText("Real template render verification");
    expect(within(result).getByText("Real FFmpeg render passed")).toBeInTheDocument();
    expect(screen.getByText("Real render verified")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-test real render" })).toBeInTheDocument();
    expect(verifyRender).not.toHaveBeenCalled();
  });

  it("compares complete saved template variants without changing either one", async () => {
    const comic = { id: "template-comic-compare", profileId: profile.id, slug: "comic", name: "Comic Pop", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const storiesProfile = { id: "profile-stories", name: "Stories", defaultTemplateId: "template-stories-compare" };
    const stories = { id: "template-stories-compare", profileId: storiesProfile.id, slug: "stories", name: "Gold Story", config: { output: { format: "square_1_1", fps: 25 }, captions: { font_family: "Georgia", animation: "fade" }, layout: { mode: "background" }, export: { quality_crf: 22 } } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockImplementation(async (profileId) => profileId ? [comic] : [comic, stories]);
    const compare = vi.spyOn(api, "compareTemplates").mockResolvedValue({
      left: { id: comic.id, name: comic.name, profileId: profile.id, profileName: profile.name, isDefault: true, archived: false },
      right: { id: stories.id, name: stories.name, profileId: storiesProfile.id, profileName: storiesProfile.name, isDefault: true, archived: false },
      same: false, differenceCount: 4, readOnly: true, message: "Found 4 differences.",
      changes: [
        { key: "captions.font_family", section: "captions", label: "Font", left: "Impact", right: "Georgia" },
        { key: "captions.animation", section: "captions", label: "Subtitle animation", left: "Word pop", right: "Word fade" },
        { key: "layout.mode", section: "layout", label: "Video layout", left: "Centre crop", right: "Wide with background" },
        { key: "output.format", section: "output", label: "Screen format", left: "Vertical 9:16", right: "Square 1:1" },
      ],
    });
    const update = vi.spyOn(api, "updateTemplate");
    const rollout = vi.spyOn(api, "applyTemplateRollout");
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: comic.id }} profiles={[profile, storiesProfile]} />);

    await screen.findByLabelText("More template actions");
    openTemplateMoreActions();
    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    const dialog = screen.getByRole("dialog", { name: "Compare Comic Pop" });
    expect(within(dialog).getByLabelText("Template to compare")).toHaveValue(stories.id);
    fireEvent.click(within(dialog).getByRole("button", { name: "Compare saved templates" }));
    await waitFor(() => expect(compare).toHaveBeenCalledWith(comic.id, stories.id));
    expect(await within(dialog).findByText("Captions & motion")).toBeInTheDocument();
    expect(within(dialog).getByText("Impact")).toBeInTheDocument();
    expect(within(dialog).getByText("Georgia")).toBeInTheDocument();
    expect(within(dialog).getByText("Square 1:1")).toBeInTheDocument();
    expect(within(dialog).getByText(/Read-only.*no template, default, clip, approval or export was changed/)).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
    expect(rollout).not.toHaveBeenCalled();
  });

  it("creates a new default brand from the design currently open", async () => {
    const comicTemplate = { id: "comic-template", profileId: profile.id, slug: "comic", name: "Comic Pop", config: { output: {}, captions: {}, layout: {}, export: {} } };
    const created = { ...comicTemplate, id: "created-template", name: "New Comic Brand" };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comicTemplate]);
    const createTemplate = vi.spyOn(api, "createTemplate").mockResolvedValue(created);
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: comicTemplate.id }} profiles={[{ ...profile, defaultTemplateId: comicTemplate.id }]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Create new brand template" }));
    const dialog = screen.getByRole("dialog", { name: "Save this reel design" });
    fireEvent.change(within(dialog).getByLabelText("New brand template name"), { target: { value: created.name } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create template" }));
    await waitFor(() => expect(createTemplate).toHaveBeenCalledWith(profile.id, created.name, comicTemplate.config, true));
    expect(await screen.findByDisplayValue(created.name)).toBeInTheDocument();
  });

  it("duplicates a saved template as a safe independent experiment and protects unsaved drafts", async () => {
    const original = { id: "template-original", profileId: profile.id, slug: "original", name: "Comic Pop", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const existingCopy = { ...original, id: "template-copy-1", slug: "copy-1", name: "Comic Pop — Copy" };
    const created = { ...original, id: "template-copy-2", slug: "copy-2", name: "Comic Pop — Copy 2" };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([original, existingCopy]);
    const duplicate = vi.spyOn(api, "duplicateTemplate").mockResolvedValue(created);
    const setDefault = vi.spyOn(api, "setDefaultTemplate");
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: original.id }} />);

    await screen.findByLabelText("More template actions");
    openTemplateMoreActions();
    fireEvent.click(screen.getByRole("button", { name: "Duplicate" }));
    await waitFor(() => expect(duplicate).toHaveBeenCalledWith(original.id));
    await waitFor(() => expect(screen.getByLabelText("Template name")).toHaveValue("Comic Pop — Copy 2"));
    expect(screen.getByRole("status")).toHaveTextContent("independent copy of Comic Pop");
    expect(screen.getByRole("status")).toHaveTextContent("default for new clips did not change");
    expect(screen.getByRole("button", { name: profile.name })).toHaveAttribute("aria-pressed", "false");
    expect(setDefault).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Unsaved experiment" } });
    openTemplateMoreActions();
    expect(screen.getByRole("button", { name: "Duplicate" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Use for new clips" })).toBeDisabled();
    expect(screen.getByText(/Save or discard this draft before duplicating it/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.getByLabelText("Template name")).toHaveValue("Comic Pop — Copy 2");
    expect(screen.getByRole("button", { name: "Duplicate" })).toBeEnabled();
    expect(duplicate).toHaveBeenCalledTimes(1);
  });

  it("shows immutable template history and confirms a forward restore", async () => {
    const current = { id: "template-history", profileId: profile.id, slug: "history", name: "Comic Large", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black", font_size: 82, animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const restoredTemplate = { ...current, name: "Comic Original", config: { ...current.config, captions: { ...current.config.captions, font_size: 74 } } };
    const versions = [
      { id: "revision-2", templateId: current.id, revision: 2, name: current.name, config: current.config, actor: "human_ui" as const, reason: "Template saved", createdAt: "2026-07-10 12:00:00", isCurrent: true, changes: ["Template name", "Caption styling"] },
      { id: "revision-1", templateId: current.id, revision: 1, name: restoredTemplate.name, config: restoredTemplate.config, actor: "system" as const, reason: "Initial version", createdAt: "2026-07-10 11:00:00", isCurrent: false, changes: ["Initial version"] },
    ];
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([current]);
    vi.spyOn(api, "fonts").mockResolvedValue({ fonts: ["Arial Black"], count: 1, source: "windows_registry", localOnly: true });
    const revisions = vi.spyOn(api, "templateRevisions").mockResolvedValueOnce(versions).mockResolvedValue([{ ...versions[0], id: "revision-3", revision: 3, name: restoredTemplate.name, config: restoredTemplate.config, isCurrent: true }, ...versions.map((item) => ({ ...item, isCurrent: false }))]);
    const restore = vi.spyOn(api, "restoreTemplateRevision").mockResolvedValue({ template: restoredTemplate, restored: true, sourceRevision: 1, createdRevision: 3, message: "Restored version 1 as new version 3. Existing clip timelines were not changed." });
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: current.id }} />);

    await screen.findByLabelText("More template actions");
    openTemplateMoreActions();
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    const dialog = await screen.findByRole("dialog", { name: "Saved versions of Comic Large" });
    expect(within(dialog).getByText("Version 2")).toBeInTheDocument();
    expect(within(dialog).getByText("Current")).toBeInTheDocument();
    const oldVersion = within(dialog).getByText("Version 1").closest("article");
    expect(oldVersion).not.toBeNull();
    fireEvent.click(within(oldVersion as HTMLElement).getByRole("button", { name: "Restore" }));
    expect(within(dialog).getByText("Restore version 1?")).toBeInTheDocument();
    expect(restore).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore version" }));

    await waitFor(() => expect(restore).toHaveBeenCalledWith(current.id, 1));
    expect(await within(dialog).findByText(/Existing clip timelines were not changed/)).toBeInTheDocument();
    expect(screen.getByLabelText("Template font size")).toHaveValue(74);
    expect(revisions).toHaveBeenCalledTimes(2);
  });

  it("backs up complete template history and confirms safe restore into the current page", async () => {
    const template = { id: "template-backup", profileId: profile.id, slug: "backup", name: "Comic Pop", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Impact", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const restoredTemplate = { ...template, id: "template-restored", slug: "restored", name: "Restored Comic Pop" };
    const backup = {
      fileName: "comic-pop.stanley-template.json", templateName: "Comic Pop", sourceProfileName: "Comedy",
      exportedAt: "2026-07-10T20:00:00+00:00", revisionCount: 3, sizeBytes: 4096, valid: true,
      archivedSource: false, summary: { font: "Impact", animation: "pop", format: "portrait_9_16", layout: "center", quality: 19 },
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([template]);
    vi.spyOn(api, "fonts").mockResolvedValue({ fonts: ["Impact"], count: 1, source: "windows_registry", localOnly: true });
    vi.spyOn(api, "templateBackups").mockResolvedValue([]);
    const backUp = vi.spyOn(api, "backupTemplate").mockResolvedValue({ backup, folder: "C:/Backups", message: "Backed up Comic Pop with 3 saved versions." });
    const restore = vi.spyOn(api, "restoreTemplateBackup").mockResolvedValue({ restored: true, matchedExisting: false, template: restoredTemplate, revisionCount: 3, madeDefault: false, backup, message: "Restored Comic Pop with 3 saved versions." });
    const openFolder = vi.spyOn(api, "openTemplateBackupFolder").mockResolvedValue();
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} />);

    await screen.findByDisplayValue("Comic Pop");
    openTemplateMoreActions();
    fireEvent.click(screen.getByRole("button", { name: "Back up" }));
    await waitFor(() => expect(backUp).toHaveBeenCalledWith(template.id));
    expect(await screen.findByText("Backed up Comic Pop with 3 saved versions.")).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Local template backups/));
    expect(screen.getByText(/Comedy · 3 versions · Impact · portrait_9_16/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restore to this page" }));
    const dialog = screen.getByRole("dialog", { name: `Restore Comic Pop to ${profile.name}?` });
    expect(within(dialog).getByText(/Existing clips, approvals, exports and this page's default template will not change/)).toBeInTheDocument();
    expect(restore).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore backup" }));
    await waitFor(() => expect(restore).toHaveBeenCalledWith(backup.fileName, profile.id, false));
    expect(await screen.findByText("Restored Comic Pop with 3 saved versions.")).toBeInTheDocument();
    expect(screen.getByLabelText("Template name")).toHaveValue("Restored Comic Pop");
    fireEvent.click(screen.getByRole("button", { name: "Open template backup folder" }));
    await waitFor(() => expect(openFolder).toHaveBeenCalled());
  });

  it("creates and re-verifies a whole-library snapshot without offering live restore", async () => {
    const template = { id: "template-backup", profileId: profile.id, slug: "backup", name: "Comic Pop", config: { output: {}, captions: {}, layout: {}, export: {} } };
    const snapshot = {
      fileName: "stanley-library.stanley-library.sqlite", createdAt: "2026-07-13T12:00:00+00:00", verifiedAt: "2026-07-13T12:00:01+00:00",
      sizeBytes: 380928, sha256: "abc123", schemaVersion: 14, appVersion: "0.1.0", tableCounts: { page_profiles: 2, sources: 3, clip_candidates: 36 },
      origin: "automatic" as const, valid: true, containsMedia: false, restoreRequiresAppClosed: true,
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([template]);
    vi.spyOn(api, "templateBackups").mockResolvedValue([]);
    vi.spyOn(api, "libraryBackups").mockResolvedValue([]);
    const create = vi.spyOn(api, "backupLibrary").mockResolvedValue({ backup: snapshot, message: "Created and verified a Clipzzz library snapshot." });
    const verify = vi.spyOn(api, "verifyLibraryBackup").mockResolvedValue({ ...snapshot, verifiedAt: "2026-07-13T12:05:00+00:00" });
    const openFolder = vi.spyOn(api, "openLibraryBackupFolder").mockResolvedValue();
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} />);

    await screen.findByDisplayValue("Comic Pop");
    fireEvent.click(screen.getByText(/Whole library snapshots/));
    expect(screen.getByText(/no source videos, cache media, exports or secrets/i)).toBeInTheDocument();
    expect(screen.getByText(/Restoring requires Clipzzz to be closed/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restore library/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back up library" }));
    await waitFor(() => expect(create).toHaveBeenCalledOnce());
    expect(await screen.findByText("Integrity passed")).toBeInTheDocument();
    expect(screen.getByText(/372 KB · 2 pages · 3 sources · 36 clips/)).toBeInTheDocument();
    expect(screen.getByText(/Automatic safety copy/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Verify again" }));
    await waitFor(() => expect(verify).toHaveBeenCalledWith(snapshot.fileName));
    expect(await screen.findByText(/passed its SHA-256, table-count and SQLite integrity checks/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open library backup folder" }));
    await waitFor(() => expect(openFolder).toHaveBeenCalledOnce());
  });

  it("archives a non-default template with confirmation and restores it without deletion", async () => {
    const primary = { id: "template-primary", profileId: profile.id, slug: "primary", name: "Default Style", config: { output: {}, captions: {}, layout: {}, export: {} } };
    const alternate = { id: "template-alternate", profileId: profile.id, slug: "alternate", name: "Old Style", config: { output: {}, captions: {}, layout: {}, export: {} } };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockImplementation(async (profileId, includeArchived) => profileId && includeArchived ? [primary, alternate] : [primary, alternate]);
    vi.spyOn(api, "templateUsage").mockResolvedValue({ profile: { id: profile.id, name: profile.name }, readOnly: true, templates: [{ templateId: primary.id, name: primary.name, archived: false, isDefault: true, effectiveClipCount: 0, assignedOnlyCount: 0, savedTimelineCount: 0, statusCounts: { new: 0, reviewing: 0, approved: 0, rejected: 0, exported: 0 } }, { templateId: alternate.id, name: alternate.name, archived: true, isDefault: false, effectiveClipCount: 2, assignedOnlyCount: 1, savedTimelineCount: 1, statusCounts: { new: 1, reviewing: 1, approved: 0, rejected: 0, exported: 0 } }], totals: { candidateCount: 2, assignedOnlyCount: 1, savedTimelineCount: 1, unassignedCount: 0, unknownReferenceCount: 0 } });
    const archive = vi.spyOn(api, "archiveTemplate").mockResolvedValue({ ...alternate, archived: true, archivedAt: "2026-07-10 16:00:00" });
    const unarchive = vi.spyOn(api, "unarchiveTemplate").mockResolvedValue({ ...alternate, archived: false, archivedAt: undefined });
    const viewTemplateClips = vi.fn();
    render(<ProfileSetupPage onBack={vi.fn()} onViewTemplateClips={viewTemplateClips} profile={{ ...profile, defaultTemplateId: primary.id }} />);

    await screen.findByDisplayValue("Default Style");
    expect(screen.queryByRole("button", { name: "Archive" })).not.toBeInTheDocument();
    openTemplateMoreActions();
    fireEvent.change(screen.getByLabelText("Older saved templates"), { target: { value: alternate.id } });
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    const dialog = screen.getByRole("dialog", { name: "Archive Old Style?" });
    expect(within(dialog).getByText(/This is not deletion/)).toBeInTheDocument();
    expect(archive).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Archive template" }));

    await waitFor(() => expect(archive).toHaveBeenCalledWith(alternate.id));
    expect(await screen.findByDisplayValue("Default Style")).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Archived templates/));
    expect(screen.getByText(/Existing clips and template history were kept/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View clips" }));
    expect(viewTemplateClips).toHaveBeenCalledWith(alternate.id);
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(unarchive).toHaveBeenCalledWith(alternate.id));
    await waitFor(() => expect(screen.getByLabelText("Template name")).toHaveValue("Old Style"));
  });

  it("previews and explicitly applies a saved template to existing clip revisions", async () => {
    const template = { id: "template-rollout", profileId: profile.id, slug: "rollout", name: "Comic Pop", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black", animation: "pop" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const preview = {
      template, statuses: ["new", "reviewing", "approved"] as Array<"new" | "reviewing" | "approved">, candidateCount: 4,
      statusCounts: { new: 2, reviewing: 1, approved: 1 }, alreadyApplied: 1,
      approvedReturnToReview: 1, changes: ["caption_style"], preserves: ["caption_text"],
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([template]);
    const previewRollout = vi.spyOn(api, "previewTemplateRollout").mockResolvedValue(preview);
    const applyRollout = vi.spyOn(api, "applyTemplateRollout").mockResolvedValue({ ...preview, updated: 4, unchanged: 0, returnedToReview: 0, message: "Applied Comic Pop to 4 clips. All clips remain in the library and can be exported directly." });
    render(<ProfileSetupPage onBack={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} />);

    fireEvent.click(await screen.findByRole("button", { name: "Apply to existing clips" }));
    expect(await screen.findByRole("dialog", { name: "Update existing clips with Comic Pop" })).toBeInTheDocument();
    await waitFor(() => expect(previewRollout).toHaveBeenCalledWith(template.id, ["new", "reviewing", "approved"]));
    expect(screen.getByRole("button", { name: "Apply to 4 clips" })).toBeEnabled();
    expect(screen.getByText(/Trim and caption corrections/)).toBeInTheDocument();
    expect(screen.getByText(/unchanged timelines will not gain a duplicate revision/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Apply to 4 clips" }));
    await waitFor(() => expect(applyRollout).toHaveBeenCalledWith(template.id, ["new", "reviewing", "approved"]));
    expect(await screen.findByText(/All clips remain in the library/)).toBeInTheDocument();
  });

  it("edits AI clipping max length and optional instructions inside the brand template studio", async () => {
    const comic = { id: "template-ai-rules", profileId: profile.id, slug: "comic", name: "Comic AI", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black", animation: "highlight" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const configuredProfile: Profile = {
      ...profile,
      defaultTemplateId: comic.id,
      config: {
        schema_version: 1,
        known_names: ["Jamie Winter"], vocabulary: ["roast"],
        preferred_duration: { min_seconds: 20, target_seconds: 55, max_seconds: 120 },
        ranking: { instructions: "Prefer complete jokes.", weights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 } },
        default_layout: { mode: "center_crop", x: .5, y: .5, zoom: 1 },
        timing: { setup_padding_ms: 800, ending_padding_ms: 1400, preserve_reaction: true },
        max_clip_seconds: null,
        ai_instructions: "",
      },
    };
    vi.spyOn(api, "spellingDictionary").mockResolvedValue([]);
    vi.spyOn(api, "templates").mockResolvedValue([comic]);
    const updateRules = vi.spyOn(api, "updateProfileConfig").mockImplementation(async (_id, config) => ({ ...configuredProfile, config }));
    const updateTemplate = vi.spyOn(api, "updateTemplate").mockResolvedValue(comic);
    render(<ProfileSetupPage onBack={vi.fn()} profile={configuredProfile} />);

    fireEvent.click(await screen.findByRole("button", { name: "AI clipping settings" }));
    expect(screen.getByText("Built-in Auto Clip brain")).toBeInTheDocument();
    const splits = screen.getByRole("checkbox", { name: "Split shots when speakers change" });
    expect(splits).not.toBeChecked();
    fireEvent.click(splits);
    expect(splits).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "60s (Shorts)" }));
    fireEvent.change(screen.getByLabelText("Custom AI clipping instructions"), {
      target: { value: "Don't clip sponsor reads and keep most clips around 30 seconds." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Names & language" }));
    fireEvent.change(screen.getByLabelText("Page known names"), { target: { value: "Jamie Winter\nCasey Taylor" } });
    fireEvent.click(screen.getByRole("button", { name: "Visual style" }));
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(updateRules).toHaveBeenCalledWith(profile.id, expect.objectContaining({
      known_names: ["Jamie Winter", "Casey Taylor"],
      max_clip_seconds: 60,
      speaker_chunks: true,
      ai_instructions: "Don't clip sponsor reads and keep most clips around 30 seconds.",
    })));
    expect(updateTemplate).not.toHaveBeenCalled();
    expect(await screen.findByText(/apply to future processing and new clips only/i)).toBeInTheDocument();
    expect(screen.getByText(/Existing clips and timelines will not be changed/)).toBeInTheDocument();
  });

  it("keeps clip selection in the library and opens the editor only on demand", () => {
    const openCandidate = vi.fn();
    render(<ClipLibrary candidates={[{ ...candidate, templateId: "template-clean", templateName: "Comedy — Clean Pop" }]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByRole("heading", { name: "Choose a clip to work on" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show compact queue" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTitle("Assigned clip style: Comedy — Clean Pop")).toHaveTextContent("Comedy — Clean Pop");
    fireEvent.click(screen.getByRole("button", { name: /The moment everything changed/ }));
    expect(openCandidate).toHaveBeenCalledWith(candidate.id);
  });

  it("keeps every clip available without an approval queue", () => {
    const reviewing = { ...candidate, id: "clip-reviewing", title: "The half-finished story", status: "reviewing" as const, scores: { overall: 72 } };
    const decided = { ...candidate, id: "clip-decided", title: "The clip already checked", status: "rejected" as const, scores: { overall: 98 } };
    const openCandidate = vi.fn();
    render(<ClipLibrary candidates={[candidate, reviewing, decided]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByText(/Every AI-made and edited clip stays here/)).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Filter clip status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /The moment everything changed/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /The clip already checked/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /The half-finished story/ }));
    expect(openCandidate).toHaveBeenCalledWith(reviewing.id);
  });

  it("keeps each Auto Clip run a standalone batch folder in the library", () => {
    const clips = [
      { ...candidate, id: "clip-old", title: "Old batch moment", updatedAt: "2026-08-27T10:00:00Z" },
      { ...candidate, id: "clip-new-1", title: "Fresh run opener", runId: "job-run-2", updatedAt: "2026-08-31T10:00:00Z" },
      { ...candidate, id: "clip-new-2", title: "Fresh run closer", runId: "job-run-2", updatedAt: "2026-08-31T10:05:00Z" },
    ];
    render(<ClipLibrary candidates={clips} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByText("Clip batches")).toBeInTheDocument();
    const batchCards = screen.getAllByRole("button", { name: new RegExp(source.name) });
    expect(batchCards).toHaveLength(2);
    expect(screen.getByText(/Clip batch · 2 clips/)).toBeInTheDocument();
    expect(screen.getByText(/Earlier clips · 1 clip/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Clip batch · 2 clips/).closest("button")!);
    expect(screen.getByRole("button", { name: /Fresh run opener/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Fresh run closer/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Old batch moment/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "All clip batches" }));
    expect(screen.getByText("Clip batches")).toBeInTheDocument();
  });

  it("shows legacy-status clips together instead of hiding either one", () => {
    const clips = [
      { ...candidate, id: "clip-approved", title: "Approved moment", status: "approved" as const },
      { ...candidate, id: "clip-rejected", title: "Rejected moment", status: "rejected" as const },
    ];
    render(<ClipLibrary candidates={clips} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByRole("button", { name: /Approved moment/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Rejected moment/ })).toBeInTheDocument();
    expect(screen.queryByText(/^Approved$/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Rejected$/)).not.toBeInTheDocument();
  });

  it("separates a read-only searchable project transcript and technical details from clips", async () => {
    const openCandidate = vi.fn();
    const details: SourceDetails = {
      ...source,
      path: "C:\\Media\\The long interview.mp4",
      technical: { extension: ".mp4", sizeBytes: 1_500_000_000, sha256: "source-fingerprint", duration: 900, width: 1920, height: 1080, fps: 29.97, videoCodec: "h264", audioCodec: "aac", status: "ready", proxyReady: true, audioReady: true, waveformReady: true },
      transcript: {
        id: "transcript-1", engine: "faster-whisper", model: "large-v3", language: "en", text: "Jamie tells a complete story.", confidence: .88, segmentCount: 2, wordCount: 6, speakers: [{ id: "speaker-1", label: "SPEAKER_00", displayName: "Jamie Winter", confidence: .8 }], ungroupedWords: [],
        segments: [
          { id: "segment-1", ordinal: 0, start: 10, end: 13, text: "Jamie tells a complete story.", speaker: "Jamie Winter", confidence: .82, words: [{ id: "word-1", ordinal: 0, segmentId: "segment-1", text: "Jamie", normalizedText: "jamie", start: 10, end: 10.5, confidence: .93 }] },
          { id: "segment-2", ordinal: 1, start: 20, end: 23, text: "The audience reaction lands.", confidence: .68, words: [] },
        ],
      },
    };
    const sourceDetails = vi.spyOn(api, "sourceDetails").mockResolvedValue(details);
    const rememberSpelling = vi.spyOn(api, "rememberSpelling").mockResolvedValue({ id: 4, incorrect: "chain winter", replacement: "Jamie Winter", useCount: 0 });
    const openSetup = vi.fn();
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onOpenSetup={openSetup} onSourceChange={vi.fn()} profile={profile} sourceId={source.id} sources={[source]} />);

    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    await waitFor(() => expect(sourceDetails).toHaveBeenCalledWith(source.id));
    expect(await screen.findByText("Saved transcript")).toBeInTheDocument();
    expect(screen.getByText("faster-whisper · large-v3 · EN")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search full project transcript"), { target: { value: "Jamie" } });
    expect(screen.getByText("1 matching segment")).toBeInTheDocument();
    const segment = screen.getByRole("button", { name: /Jamie Winter.*Jamie tells a complete story/ });
    fireEvent.click(segment);
    expect(screen.getByLabelText("Word timing for segment at 0:10.0")).toHaveTextContent("Jamie0:10.0");
    expect(openCandidate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remember recurring correction for Jamie" }));
    expect(screen.getByRole("dialog", { name: "Teach this page a name or phrase" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Recurring phrase heard as"), { target: { value: "chain winter" } });
    fireEvent.change(screen.getByLabelText("Recurring phrase replacement"), { target: { value: "Jamie Winter" } });
    fireEvent.click(screen.getByRole("button", { name: "Remember correction" }));
    await waitFor(() => expect(rememberSpelling).toHaveBeenCalledWith(profile.id, "chain winter", "Jamie Winter"));
    expect(await screen.findByText(/will be used in future The long interview\.mp4 transcriptions/)).toBeInTheDocument();
    expect(screen.getByText("Jamie tells a complete story.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Manage saved corrections" }));
    expect(openSetup).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(await screen.findByText("Original protected")).toBeInTheDocument();
    expect(screen.getByText("1920×1080")).toBeInTheDocument();
    expect(screen.getByText("1.4 GB")).toBeInTheDocument();
    expect(sourceDetails).toHaveBeenCalledTimes(1);
  });

  it("recovers a moved original only after an explicit matching-file selection", async () => {
    const missing: SourceDetails = {
      ...source,
      path: "C:\\Media\\missing.mp4",
      technical: { extension: ".mp4", sizeBytes: 42, sha256: "exact-hash", duration: 900, width: 1920, height: 1080, fps: 30, proxyReady: true, audioReady: true, waveformReady: true, originalAvailable: false, sourceRelinkCount: 0 },
    };
    const recovered: SourceDetails = {
      ...missing,
      path: "D:\\Archive\\moved.mp4",
      technical: { ...missing.technical, originalAvailable: true, sourceRelinkCount: 1 },
    };
    const sourceDetails = vi.spyOn(api, "sourceDetails").mockResolvedValueOnce(missing).mockResolvedValueOnce(recovered);
    const selectSource = vi.spyOn(api, "selectSource").mockResolvedValueOnce(null).mockResolvedValueOnce("D:\\Archive\\wrong.mp4").mockResolvedValueOnce("D:\\Archive\\moved.mp4");
    const relinkSource = vi.spyOn(api, "relinkSource")
      .mockRejectedValueOnce(new Error("Selected file does not exactly match this project's original SHA-256 and size"))
      .mockResolvedValueOnce({ source: { ...source, path: "D:\\Archive\\moved.mp4" }, previousPath: "C:\\Media\\missing.mp4", newPath: "D:\\Archive\\moved.mp4", sha256: "exact-hash", changed: true, projectDataChanged: false });
    const onSourceRelinked = vi.fn().mockResolvedValue(undefined);
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} onSourceRelinked={onSourceRelinked} profile={profile} sourceId={source.id} sources={[source]} />);

    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(await screen.findByText("Original file has moved")).toBeInTheDocument();
    const findOriginal = screen.getByRole("button", { name: "Find moved original" });
    fireEvent.click(findOriginal);
    await waitFor(() => expect(selectSource).toHaveBeenCalledTimes(1));
    expect(relinkSource).not.toHaveBeenCalled();

    fireEvent.click(findOriginal);
    expect(await screen.findByRole("alert")).toHaveTextContent("does not exactly match");
    expect(sourceDetails).toHaveBeenCalledTimes(1);

    fireEvent.click(findOriginal);
    await waitFor(() => expect(relinkSource).toHaveBeenLastCalledWith(source.id, "D:\\Archive\\moved.mp4"));
    await waitFor(() => expect(sourceDetails).toHaveBeenCalledTimes(2));
    expect(onSourceRelinked).toHaveBeenCalledOnce();
    expect(await screen.findByText(/Exact original verified and reconnected/)).toBeInTheDocument();
    expect(screen.queryByText("Original file has moved")).not.toBeInTheDocument();
  });

  it("names a diarized speaker for one project without changing transcript evidence", async () => {
    const baseDetails: SourceDetails = {
      ...source,
      technical: { sizeBytes: 10, duration: 900, width: 1920, height: 1080, fps: 30, proxyReady: true, audioReady: true, waveformReady: true },
      transcript: {
        id: "transcript-speaker", engine: "faster-whisper", language: "en", text: "A complete story.", segmentCount: 1, wordCount: 3, ungroupedWords: [],
        speakers: [{ id: "speaker-1", label: "SPEAKER_00", displayName: "SPEAKER_00", confidence: .8 }],
        segments: [{ id: "segment-speaker", ordinal: 0, start: 2, end: 4, text: "A complete story.", speaker: "SPEAKER_00", words: [{ id: "speaker-word", ordinal: 0, segmentId: "segment-speaker", text: "A", start: 2, end: 2.2, speaker: "SPEAKER_00" }] }],
      },
    };
    const renamedDetails: SourceDetails = {
      ...baseDetails,
      transcript: { ...baseDetails.transcript!, speakers: [{ id: "speaker-1", label: "SPEAKER_00", displayName: "Robin Vale", confidence: .8 }], segments: [{ ...baseDetails.transcript!.segments[0], speaker: "Robin Vale", words: [{ ...baseDetails.transcript!.segments[0].words[0], speaker: "Robin Vale" }] }] },
    };
    const sourceDetails = vi.spyOn(api, "sourceDetails").mockResolvedValueOnce(baseDetails).mockResolvedValueOnce(renamedDetails);
    const nameSpeaker = vi.spyOn(api, "nameSourceSpeaker").mockResolvedValue({ id: "speaker-1", label: "SPEAKER_00", displayName: "Robin Vale", confidence: .8, profileId: profile.id, rememberedForProfile: true });
    const memoryChanged = vi.fn().mockResolvedValue(undefined);
    const openSetup = vi.fn();
    const speakerProfile = { ...profile, config: { known_names: ["Robin Vale", "Jamie Winter"] } };
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onOpenSetup={openSetup} onProfileMemoryChanged={memoryChanged} onSourceChange={vi.fn()} profile={speakerProfile} sourceId={source.id} sources={[source]} />);

    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    expect(await screen.findByText("Saved transcript")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Name speakers" }));
    expect(await screen.findByText("Name this project's speakers")).toBeInTheDocument();
    expect(screen.getByLabelText("Name SPEAKER_00")).toHaveValue("");
    expect(screen.getByLabelText("Name SPEAKER_00")).toHaveAttribute("list", "page-known-speaker-names");
    expect(screen.getByRole("checkbox", { name: /Remember newly saved names on this page/ })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Manage page names" }));
    expect(openSetup).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Use automatic" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Name SPEAKER_00"), { target: { value: "Robin Vale" } });
    fireEvent.click(screen.getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(nameSpeaker).toHaveBeenCalledWith(source.id, "speaker-1", "Robin Vale", profile.id, true));
    await waitFor(() => expect(sourceDetails).toHaveBeenCalledTimes(2));
    expect(memoryChanged).toHaveBeenCalledOnce();
    expect(await screen.findByText(/SPEAKER_00 is now shown as Robin Vale.*added to this page's future transcription/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Robin Vale.*A complete story/ })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search full project transcript"), { target: { value: "Robin Vale" } });
    expect(screen.getByText("1 matching segment")).toBeInTheDocument();
    expect(screen.getByText("A complete story.")).toBeInTheDocument();
    expect(screen.getByText(/Current words, timing, captions, clips, templates and approvals are unchanged/)).toBeInTheDocument();
  });

  it("keeps speaker-name cancellation and failures non-destructive", async () => {
    const details: SourceDetails = {
      ...source,
      technical: { sizeBytes: 10, duration: 900, width: 1920, height: 1080, fps: 30, proxyReady: true, audioReady: true, waveformReady: true },
      transcript: { id: "transcript-speaker", engine: "local", text: "Original words.", segmentCount: 1, wordCount: 2, ungroupedWords: [], speakers: [{ id: "speaker-1", label: "SPEAKER_00" }], segments: [{ id: "segment-speaker", ordinal: 0, start: 0, end: 2, text: "Original words.", speaker: "SPEAKER_00", words: [] }] },
    };
    vi.spyOn(api, "sourceDetails").mockResolvedValue(details);
    const nameSpeaker = vi.spyOn(api, "nameSourceSpeaker").mockRejectedValue(new Error("Speaker name write failed"));
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sourceId={source.id} sources={[source]} />);

    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    await screen.findByText("Saved transcript");
    fireEvent.click(screen.getByRole("button", { name: "Name speakers" }));
    fireEvent.change(await screen.findByLabelText("Name SPEAKER_00", {}, { timeout: 5000 }), { target: { value: "Unsaved Name" } });
    fireEvent.click(screen.getByRole("button", { name: "Close speaker names" }));
    expect(nameSpeaker).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /SPEAKER_00.*Original words/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Name speakers" }));
    await screen.findByLabelText("Name SPEAKER_00", {}, { timeout: 5000 });
    fireEvent.click(screen.getByRole("checkbox", { name: /Remember newly saved names on this page/ }));
    fireEvent.change(screen.getByLabelText("Name SPEAKER_00"), { target: { value: "Failed Name" } });
    fireEvent.click(screen.getByRole("button", { name: "Save name" }));
    await waitFor(() => expect(nameSpeaker).toHaveBeenCalledWith(source.id, "speaker-1", "Failed Name", profile.id, false));
    expect(await screen.findByRole("alert")).toHaveTextContent("Speaker name write failed");
    expect(screen.getByRole("button", { name: /SPEAKER_00.*Original words/ })).toBeInTheDocument();
    expect(screen.getByText("Original words.")).toBeInTheDocument();
  });

  it("queues optional local speaker identification only after a clear confirmation", async () => {
    const details: SourceDetails = {
      ...source,
      duration: 3600,
      technical: { sizeBytes: 10, duration: 3600, width: 1920, height: 1080, fps: 30, proxyReady: true, audioReady: true, waveformReady: true },
      transcript: { id: "transcript-no-speakers", engine: "local", text: "Two people talk.", segmentCount: 1, wordCount: 3, ungroupedWords: [], speakers: [], segments: [{ id: "segment-a", ordinal: 0, start: 0, end: 2, text: "Two people talk.", words: [] }] },
    };
    vi.spyOn(api, "sourceDetails").mockResolvedValue(details);
    const identify = vi.fn().mockResolvedValue(undefined);
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onIdentifySpeakers={identify} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sourceId={source.id} sources={[source]} />);

    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    await screen.findByText("Saved transcript");
    expect(screen.queryByRole("button", { name: "Name speakers" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Identify speakers" }));
    expect(await screen.findByRole("dialog", { name: "Identify who speaks when" }, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByText("First run: about 47 MB")).toBeInTheDocument();
    expect(screen.getByText("About 10 minutes for this project")).toBeInTheDocument();
    expect(screen.getByLabelText("Expected speaker count")).toHaveValue("0");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(identify).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Identify speakers" }));
    await screen.findByRole("dialog", { name: "Identify who speaks when" });
    fireEvent.change(screen.getByLabelText("Expected speaker count"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Queue identification" }));
    await waitFor(() => expect(identify).toHaveBeenCalledWith(source.id, 3));
  });

  it("keeps the local speaker confirmation open when queueing fails", async () => {
    const details: SourceDetails = {
      ...source,
      technical: { sizeBytes: 10, duration: 60, width: 1920, height: 1080, fps: 30, proxyReady: true, audioReady: true, waveformReady: true },
      transcript: { id: "transcript-no-speakers", engine: "local", text: "Talk.", segmentCount: 1, wordCount: 1, ungroupedWords: [], speakers: [], segments: [{ id: "segment-a", ordinal: 0, start: 0, end: 1, text: "Talk.", words: [] }] },
    };
    vi.spyOn(api, "sourceDetails").mockResolvedValue(details);
    const identify = vi.fn().mockRejectedValue(new Error("Could not queue local analysis"));
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onIdentifySpeakers={identify} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sourceId={source.id} sources={[source]} />);
    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    await screen.findByText("Saved transcript");
    fireEvent.click(screen.getByRole("button", { name: "Identify speakers" }));
    fireEvent.click(screen.getByRole("button", { name: "Queue identification" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not queue local analysis");
    expect(screen.getByRole("dialog", { name: "Identify who speaks when" })).toBeInTheDocument();
    expect(screen.getByText("Talk.")).toBeInTheDocument();
  });

  it("keeps transcript correction cancellation and failures safe", async () => {
    const details: SourceDetails = {
      ...source,
      technical: { sizeBytes: 10, duration: 900, width: 1920, height: 1080, fps: 30, status: "ready", proxyReady: true, audioReady: true, waveformReady: true },
      transcript: { id: "transcript-safe", engine: "local", text: "Chain.", segmentCount: 1, wordCount: 1, speakers: [], ungroupedWords: [], segments: [{ id: "segment-safe", ordinal: 0, start: 1, end: 2, text: "Chain.", confidence: .55, words: [{ id: "word-safe", ordinal: 0, segmentId: "segment-safe", text: "Chain", start: 1, end: 2, confidence: .5 }] }] },
    };
    vi.spyOn(api, "sourceDetails").mockResolvedValue(details);
    const remember = vi.spyOn(api, "rememberSpelling").mockRejectedValue(new Error("Dictionary is unavailable"));
    render(<ClipLibrary candidates={[candidate]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sourceId={source.id} sources={[source]} />);
    fireEvent.click(screen.getByRole("button", { name: "Transcript" }));
    fireEvent.click(await screen.findByRole("button", { name: /Speaker not identified.*Chain/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remember recurring correction for Chain" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Teach this page a name or phrase" })).not.toBeInTheDocument();
    expect(remember).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Remember recurring correction for Chain" }));
    fireEvent.change(screen.getByLabelText("Recurring phrase replacement"), { target: { value: "Jamie" } });
    fireEvent.click(screen.getByRole("button", { name: "Remember correction" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Dictionary is unavailable");
    expect(screen.getByRole("dialog", { name: "Teach this page a name or phrase" })).toBeInTheDocument();
    expect(screen.getByText("Chain.")).toBeInTheDocument();
  });

  it("switches library density and moves through saved clips with arrow keys", () => {
    const clips = [
      candidate,
      { ...candidate, id: "clip-2", title: "A second complete joke", transcriptPreview: "The second moment has a payoff.", status: "reviewing" as const },
      { ...candidate, id: "clip-3", title: "A rejected tangent", transcriptPreview: "This did not work.", status: "rejected" as const },
    ];
    const openCandidate = vi.fn();
    const { container } = render(<ClipLibrary candidates={clips} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    const queue = container.querySelector(".library-clip-grid");
    expect(queue).toHaveClass("queue");
    fireEvent.click(screen.getByRole("button", { name: "Show visual grid" }));
    expect(queue).toHaveClass("grid");
    expect(screen.getByRole("button", { name: "Show visual grid" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Show compact queue" }));

    const newClip = screen.getByRole("button", { name: /The moment everything changed/ });
    const inProgress = screen.getByRole("button", { name: /A second complete joke/ });
    const queueCards = [...container.querySelectorAll(".library-clip-card")];
    expect(queueCards[0]).toBe(newClip);
    newClip.focus();
    fireEvent.keyDown(newClip, { key: "ArrowDown" });
    expect(inProgress).toHaveFocus();
    fireEvent.keyDown(inProgress, { key: "ArrowUp" });
    expect(newClip).toHaveFocus();
    expect(screen.getByRole("button", { name: /A rejected tangent/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /A second complete joke/ }));
    expect(openCandidate).toHaveBeenCalledWith("clip-2");
  });

  it("filters a mixed-style review queue by the frozen assigned template", () => {
    const clips = [
      { ...candidate, id: "comic-clip", title: "Comic styled clip", templateId: "template-comic", templateName: "Comedy — Clean Pop" },
      { ...candidate, id: "stories-clip", title: "Stories styled clip", templateId: "template-stories", templateName: "Stories — Gold Story", status: "reviewing" as const },
      { ...candidate, id: "legacy-clip", title: "Legacy clip", templateId: undefined, templateName: undefined },
    ];
    render(<ClipLibrary candidates={clips} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    const styleFilter = screen.getByLabelText("Filter clip style");
    expect(styleFilter).toHaveValue("all");
    expect(within(styleFilter).getByRole("option", { name: "Comedy — Clean Pop" })).toBeInTheDocument();
    expect(within(styleFilter).getByRole("option", { name: "Stories — Gold Story" })).toBeInTheDocument();
    expect(within(styleFilter).getByRole("option", { name: "Legacy / unassigned style" })).toBeInTheDocument();

    fireEvent.change(styleFilter, { target: { value: "template-stories" } });
    expect(screen.getByRole("button", { name: /Stories styled clip/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Comic styled clip/ })).not.toBeInTheDocument();
    expect(screen.getByText("1 clip")).toBeInTheDocument();
    fireEvent.change(styleFilter, { target: { value: "unassigned" } });
    expect(screen.getByRole("button", { name: /Legacy clip/ })).toBeInTheDocument();
  });

  it("opens a mixed-style queue with a requested template filter already applied", () => {
    const clips = [
      { ...candidate, id: "comic-clip", title: "Comic styled clip", templateId: "template-comic", templateName: "Comedy — Clean Pop" },
      { ...candidate, id: "stories-clip", title: "Stories styled clip", templateId: "template-stories", templateName: "Stories — Gold Story" },
    ];
    render(<ClipLibrary candidates={clips} initialTemplateId="template-stories" onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByLabelText("Filter clip style")).toHaveValue("template-stories");
    expect(screen.getByRole("button", { name: /Stories styled clip/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Comic styled clip/ })).not.toBeInTheDocument();
  });

  it("keeps the style filter hidden when every visible project clip uses one template", () => {
    render(<ClipLibrary candidates={[{ ...candidate, templateId: "template-comic", templateName: "Comedy — Clean Pop" }]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);
    expect(screen.queryByLabelText("Filter clip style")).not.toBeInTheDocument();
  });

  it("shows an explicitly requested style even on a single-style queue", () => {
    render(<ClipLibrary candidates={[{ ...candidate, templateId: "template-comic", templateName: "Comedy — Clean Pop" }]} initialTemplateId="template-comic" onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={vi.fn()} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);
    expect(screen.getByLabelText("Filter clip style")).toHaveValue("template-comic");
  });

  it("groups overlapping candidate cuts without deleting or hiding them permanently", () => {
    const overlapId = "passage-one";
    const primary = { ...candidate, id: "clip-reviewing", title: "The complete passage", status: "reviewing" as const, overlapGroupId: overlapId, overlapGroupSize: 2, overlapPrimary: true };
    const alternative = { ...candidate, id: "clip-alternative", title: "A tighter alternative", status: "new" as const, start: 30, overlapGroupId: overlapId, overlapGroupSize: 2, overlapPrimary: false };
    const separate = { ...candidate, id: "clip-separate", title: "A separate moment", status: "new" as const, start: 200, end: 250 };
    const openCandidate = vi.fn();
    render(<ClipLibrary candidates={[alternative, separate, primary]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    expect(screen.getByText(/2 distinct passages · 3 clips/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /The complete passage/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /A tighter alternative/ })).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "Show 1 overlapping alternative" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: /A tighter alternative/ })).toBeInTheDocument();
    expect(screen.getByText("Alternative cut")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide 1 overlapping alternative" })).toHaveAttribute("aria-expanded", "true");
    expect(openCandidate).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Search clip library"), { target: { value: "tighter" } });
    expect(screen.getByRole("button", { name: /A tighter alternative/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /The complete passage/ })).not.toBeInTheDocument();
  });

  it("reveals stored candidate scores, rationale, and warnings without opening the editor", () => {
    const explained = {
      ...candidate,
      selectionReason: "Strong opening, complete payoff, and a clear page match.",
      warning: "May need additional setup.",
      warnings: ["May need additional setup.", "Ending may need more reaction."],
      scores: { overall: 91, hook: 95, clarity: 87, payoff: 93, context: 82, relevance: 96 },
      priorUseCount: 1,
      priorUseMatches: [{ candidateId: "clip-old", title: "Earlier approved story", sourceId: "source-old", sourceName: "Old episode.mp4", status: "approved" as const, matchBasis: "approved" as const, similarity: 96 }],
    };
    const openCandidate = vi.fn();
    render(<ClipLibrary candidates={[explained]} onBack={vi.fn()} onImport={vi.fn()} onOpenCandidate={openCandidate} onSourceChange={vi.fn()} profile={profile} sources={[source]} />);

    const toggle = screen.getByRole("button", { name: "Why this cut?" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    const evidence = screen.getByRole("region", { name: `Why ${candidate.title} was selected` });
    expect(within(evidence).getByText("Stored selection evidence")).toBeInTheDocument();
    expect(within(evidence).getByText("Strong opening, complete payoff, and a clear page match.")).toBeInTheDocument();
    expect(within(evidence).getByText("May need additional setup.")).toBeInTheDocument();
    expect(within(evidence).getByText("Ending may need more reaction.")).toBeInTheDocument();
    expect(within(evidence).getByText("hook").parentElement).toHaveTextContent("95");
    expect(within(evidence).getByText("payoff").parentElement).toHaveTextContent("93");
    expect(within(evidence).getByText("Similar material used before")).toBeInTheDocument();
    expect(within(evidence).getByText("Earlier approved story")).toBeInTheDocument();
    expect(within(evidence).getByText(/Old episode\.mp4 · Previously selected · 96% transcript match/)).toBeInTheDocument();
    expect(within(evidence).getByText(/does not edit or export/)).toBeInTheDocument();
    expect(openCandidate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Hide evidence" }));
    expect(screen.queryByRole("region", { name: `Why ${candidate.title} was selected` })).not.toBeInTheDocument();
  });

  it("keeps page learning separate from editing and shows transparent evidence", async () => {
    const openInsights = vi.fn();
    render(<ProfileHub activeJobs={0} candidates={[{ ...candidate, status: "approved" }]} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={vi.fn()} onOpenInsights={openInsights} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={profile} sources={[source]} />);
    fireEvent.click(screen.getByRole("button", { name: /Learning/ }));
    expect(openInsights).toHaveBeenCalled();

    vi.spyOn(api, "profileInsights").mockResolvedValue({
      profileId: profile.id,
      counts: { total: 2, pending: 0, decided: 2, approved: 1, rejected: 1, exported: 0 },
      approvalRate: 50,
      averageReviewSeconds: 10,
      evidenceLevel: "early",
      componentSignals: [{ component: "hook", approvedAverage: 90, rejectedAverage: 45, delta: 45 }],
      rejectionReasons: [{ reason: "Weak opening", count: 1 }],
      scoreBands: [{ label: "80–100", decided: 1, approved: 1, rejected: 0, approvalRate: 100 }],
      recommendations: ["Review 3 more clips before treating these patterns as reliable."],
      rankingWeightProposal: {
        eligible: false, minimumDecisions: 10, decided: 2, approved: 1, rejected: 1,
        reason: "Review 8 more clips to unlock a ranking suggestion.", maximumShiftPercentagePoints: 3,
        currentWeights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 },
        suggestedWeights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 }, changes: [],
      },
      correctionSummary: {
        timelineCount: 2,
        editedClips: 1,
        humanRevisions: 2,
        evidenceLevel: "early",
        trimAdjustedClips: 1,
        averageStartShiftSeconds: 1.5,
        averageEndShiftSeconds: 2,
        averageDurationChangeSeconds: 0.5,
        startEarlier: 0,
        startLater: 1,
        endEarlier: 0,
        endLater: 1,
        captionCorrections: 1,
        lineBreakChanges: 1,
        recurringCaptionCorrections: [{ original: "Chain Winter", corrected: "Jamie Winter", count: 1 }],
        cropAdjustedClips: 1,
        averageZoomChange: 0.2,
        layoutChangedClips: 1,
        captionStyleChangedClips: 1,
        outputFormatChangedClips: 0,
        manualCuts: 1,
        guidance: ["You tend to start clips later and tighten the ending."],
        automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 0, observations: 0, latestTotalViews: 0, evidenceLevel: "early" },
      performanceEntries: [],
      automaticChangesApplied: false,
    });
    render(<InsightsPage onBack={vi.fn()} profile={profile} />);

    expect(await screen.findByRole("heading", { name: "What your decisions are teaching Clipzzz" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("+45 approved")).toBeInTheDocument());
    expect(screen.getByText("Weak opening")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "What you change" })).toBeInTheDocument();
    expect(screen.getByText(/Chain Winter/)).toBeInTheDocument();
    expect(screen.getByText(/No template or timeline changes were applied/)).toBeInTheDocument();
    expect(screen.getByText(/applied no automatic ranking changes/i)).toBeInTheDocument();
    expect(screen.getByText("Review 8 more clips to unlock a ranking suggestion.")).toBeInTheDocument();
  });

  it("uses passage workload consistently on the page workspace and project rows", () => {
    const grouped = [
      { ...candidate, overlapGroupId: "passage-1", overlapGroupSize: 2, overlapPrimary: true },
      { ...candidate, id: "clip-variant", overlapGroupId: "passage-1", overlapGroupSize: 2, overlapPrimary: false },
      { ...candidate, id: "clip-separate", start: 200, end: 250 },
    ];
    render(<ProfileHub activeJobs={0} candidates={grouped} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={vi.fn()} onOpenInsights={vi.fn()} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={profile} sources={[source]} />);
    expect(screen.getByRole("button", { name: /3 Open saved clips 2 passages ready to edit or export directly/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /2 passages · 3 saved clips.*3 saved clips/ })).toBeInTheDocument();
  });

  it("makes the page workspace primary action follow the next unfinished stage", async () => {
    const openProject = vi.fn();
    const openActivity = vi.fn();
    const onImport = vi.fn();
    const props = { activeJobs: 0, importBusy: false, onHome: vi.fn(), onImport, onOpenActivity: openActivity, onOpenDiscovery: vi.fn(), onOpenInsights: vi.fn(), onOpenProject: openProject, onOpenSetup: vi.fn(), profile, sources: [source] };
    const { rerender } = render(<ProfileHub {...props} candidates={[candidate]} />);

    fireEvent.click(screen.getByRole("button", { name: /1 Open saved clip/ }));
    expect(openProject).toHaveBeenCalledTimes(1);

    rerender(<ProfileHub {...props} candidates={[{ ...candidate, status: "approved" }]} />);
    fireEvent.click(await screen.findByRole("button", { name: /1 Open saved clip/ }));
    expect(openProject).toHaveBeenCalledTimes(2);

    rerender(<ProfileHub {...props} activeJobs={2} candidates={[{ ...candidate, status: "exported" }]} failedJobs={1} />);
    fireEvent.click(screen.getByRole("button", { name: /1 Check failed task/ }));
    expect(openActivity).toHaveBeenCalledTimes(1);

    rerender(<ProfileHub {...props} activeJobs={2} candidates={[{ ...candidate, status: "exported" }]} />);
    fireEvent.click(screen.getByRole("button", { name: /2 Check progress/ }));
    expect(openActivity).toHaveBeenCalledTimes(2);

    rerender(<ProfileHub {...props} candidates={[{ ...candidate, status: "exported" }]} />);
    fireEvent.click(screen.getByRole("button", { name: /Clear Start the next project/ }));
    expect(onImport).toHaveBeenCalledTimes(1);
  });

  it("names paused-only page work as something to resume, not running progress", () => {
    const pausedJob: ProcessingJob = { id: "job-paused", profileId: profile.id, sourceId: source.id, type: "process_source", label: "Transcript paused", status: "paused", progress: 52 };
    const openActivity = vi.fn();
    render(<ProfileHub activeJobs={1} candidates={[]} importBusy={false} jobs={[pausedJob]} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={openActivity} onOpenDiscovery={vi.fn()} onOpenInsights={vi.fn()} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={profile} sources={[source]} />);

    const resume = screen.getByRole("button", { name: /1 Resume paused work All local work is paused/ });
    expect(screen.queryByText("Local processing is running. Finished clips will appear in Activity.")).not.toBeInTheDocument();
    expect(screen.getByText("Paused work is waiting for you in Activity.")).toBeInTheDocument();
    expect(screen.getByLabelText("Paused")).toHaveTextContent("resume in Activity");
    fireEvent.click(resume);
    expect(openActivity).toHaveBeenCalledOnce();
  });

  it("keeps a legacy approved clip as a normal saved clip", async () => {
    const preview = vi.spyOn(api, "approvedExportPreview");
    const openProject = vi.fn();
    render(<ProfileHub activeJobs={0} candidates={[{ ...candidate, status: "approved" }]} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={vi.fn()} onOpenInsights={vi.fn()} onOpenProject={openProject} onOpenSetup={vi.fn()} profile={profile} sources={[source]} />);

    const primary = await screen.findByRole("button", { name: /1 Open saved clip/ });
    fireEvent.click(primary);
    expect(openProject).toHaveBeenCalledTimes(1);
    expect(preview).not.toHaveBeenCalled();
  });

  it("surfaces discovered episodes as the next daily step when clip work is clear", async () => {
    const openDiscovery = vi.fn();
    vi.spyOn(api, "monitors").mockResolvedValue([{
      id: "monitor-1", profileId: profile.id, name: "Official show feed", kind: "rss_atom",
      locator: "https://example.com/feed.xml", permissionBasis: "public_feed", enabled: true,
      scheduleEnabled: true, checkIntervalMinutes: 360,
    }]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([
      { id: "episode-1", monitorId: "monitor-1", monitorName: "Official show feed", profileId: profile.id, externalId: "one", title: "Episode one", description: "", status: "local_file_required" },
      { id: "episode-2", monitorId: "monitor-1", monitorName: "Official show feed", profileId: profile.id, externalId: "two", title: "Episode two", description: "", status: "metadata_only" },
      { id: "episode-3", monitorId: "monitor-1", monitorName: "Official show feed", profileId: profile.id, externalId: "three", title: "Episode three", description: "", status: "linked", localSourceId: source.id },
    ]);

    render(<ProfileHub activeJobs={0} candidates={[{ ...candidate, status: "exported" }]} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={openDiscovery} onOpenInsights={vi.fn()} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={profile} sources={[source]} />);

    const nextStep = await screen.findByRole("button", { name: /2 Match discovered episodes/ });
    expect(screen.getByRole("button", { name: /2 waiting Discovery Choose authorised local videos/ })).toBeInTheDocument();
    fireEvent.click(nextStep);
    expect(openDiscovery).toHaveBeenCalledTimes(1);
  });

  it("shows discovery feed failures without displacing unfinished clip work", async () => {
    const openDiscovery = vi.fn();
    vi.spyOn(api, "monitors").mockResolvedValue([{
      id: "monitor-error", profileId: profile.id, name: "Official show feed", kind: "rss_atom",
      locator: "https://example.com/feed.xml", permissionBasis: "public_feed", enabled: true,
      scheduleEnabled: true, checkIntervalMinutes: 360, lastError: "Feed returned 503",
    }]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    const props = { activeJobs: 0, importBusy: false, onHome: vi.fn(), onImport: vi.fn(), onOpenActivity: vi.fn(), onOpenDiscovery: openDiscovery, onOpenInsights: vi.fn(), onOpenProject: vi.fn(), onOpenSetup: vi.fn(), profile, sources: [source] };
    const { rerender } = render(<ProfileHub {...props} candidates={[]} />);

    const feedStep = await screen.findByRole("button", { name: /1 Fix discovery feed/ });
    expect(screen.getByRole("button", { name: /1 issue Discovery An authorised metadata feed needs attention/ })).toBeInTheDocument();
    fireEvent.click(feedStep);
    expect(openDiscovery).toHaveBeenCalledTimes(1);

    rerender(<ProfileHub {...props} candidates={[candidate]} />);
    expect(screen.getByRole("button", { name: /1 Open saved clip/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /1 Fix discovery feed/ })).not.toBeInTheDocument();
  });

  it("does not claim discovery is empty when its status cannot be loaded", async () => {
    vi.spyOn(api, "monitors").mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "discoveredItems").mockRejectedValue(new Error("offline"));
    render(<ProfileHub activeJobs={0} candidates={[]} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={vi.fn()} onOpenInsights={vi.fn()} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={profile} sources={[]} />);

    expect(await screen.findByRole("button", { name: /Unavailable Discovery Open Discovery to check feed status/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clear Start the next project/ })).toBeInTheDocument();
    expect(screen.queryByText("No feeds")).not.toBeInTheDocument();
  });

  it("shows the human default template identity instead of an internal caption slug", () => {
    const comicTemplate = { id: "template-comic", profileId: profile.id, slug: "comic-clean", name: "Comedy — Clean Pop", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" }, layout: {}, export: {} } };
    const storiesProfile = { ...profile, id: "profile-stories", name: "Stories", captionTheme: "stories-gold", defaultTemplateId: "template-stories" };
    const storiesTemplate = { id: "template-stories", profileId: storiesProfile.id, slug: "stories-gold", name: "Stories — Gold Story", config: { captions: { font_family: "Georgia", animation: "fade" }, output: { format: "portrait_4_5" }, layout: {}, export: {} } };
    const props = { activeJobs: 0, candidates: [] as CandidateSummary[], importBusy: false, onHome: vi.fn(), onImport: vi.fn(), onOpenActivity: vi.fn(), onOpenDiscovery: vi.fn(), onOpenInsights: vi.fn(), onOpenProject: vi.fn(), onOpenSetup: vi.fn(), sources: [] as Source[] };
    const { rerender } = render(<ProfileHub {...props} profile={{ ...profile, defaultTemplateId: comicTemplate.id }} templates={[comicTemplate]} />);

    const comicSetup = screen.getByRole("button", { name: /Comedy — Clean Pop Page setup Arial Black · Word pop · 9:16/ });
    expect(comicSetup.querySelector(".workflow-template-stage")).toHaveAttribute("data-animation", "pop");
    expect(within(comicSetup).queryByText("comic-clean")).not.toBeInTheDocument();
    fireEvent.click(comicSetup);
    expect(props.onOpenSetup).toHaveBeenCalledTimes(1);

    rerender(<ProfileHub {...props} profile={storiesProfile} templates={[comicTemplate, storiesTemplate]} />);
    const storiesSetup = screen.getByRole("button", { name: /Stories — Gold Story Page setup Georgia · Word fade · 4:5/ });
    expect(storiesSetup.querySelector(".workflow-template-stage")).toHaveAttribute("data-animation", "fade");

    rerender(<ProfileHub {...props} profile={{ ...profile, captionTheme: "Fallback style", defaultTemplateId: "missing" }} templates={[]} />);
    expect(screen.getByRole("button", { name: /Fallback style Page setup Choose a reusable style/ })).toBeInTheDocument();
  });

  it("carries current default real-render readiness into the page workspace", async () => {
    const template: ClipTemplate = { id: "template-verified", profileId: profile.id, slug: "verified", name: "Verified default", config: { captions: { font_family: "Arial Black", animation: "pop" }, output: { format: "portrait_9_16" } } };
    vi.spyOn(api, "templateVerifications").mockResolvedValue([{ templateId: template.id, templateName: template.name, profileId: profile.id, archived: false, fingerprint: "a".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-16T15:00:00Z", font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [], personalMediaUsed: false, projectDataChanged: false, message: "Passed." }]);
    render(<ProfileHub activeJobs={0} candidates={[]} importBusy={false} onHome={vi.fn()} onImport={vi.fn()} onOpenActivity={vi.fn()} onOpenDiscovery={vi.fn()} onOpenInsights={vi.fn()} onOpenProject={vi.fn()} onOpenSetup={vi.fn()} profile={{ ...profile, defaultTemplateId: template.id }} sources={[]} templates={[template]} />);
    expect(await screen.findByText("Real render checked")).toBeInTheDocument();
  });

  it("previews and explicitly confirms a conservative ranking suggestion", async () => {
    const currentWeights = { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 };
    const suggestedWeights = { hook: .28, clarity: .195, payoff: .265, context: .07, relevance: .19 };
    const insight = {
      profileId: profile.id,
      counts: { total: 12, pending: 2, decided: 10, approved: 5, rejected: 5, exported: 0 },
      approvalRate: 50, evidenceLevel: "growing" as const,
      componentSignals: [], rejectionReasons: [], scoreBands: [], recommendations: ["Keep reviewing."],
      rankingWeightProposal: {
        eligible: true, proposalId: "123456789012345678901234", minimumDecisions: 10,
        decided: 10, approved: 5, rejected: 5,
        reason: "A conservative re-balance based on your decisions.", maximumShiftPercentagePoints: 3,
        currentWeights, suggestedWeights,
        changes: [{ component: "hook", current: .25, suggested: .28, change: .03, approvedRejectedDelta: 42 }],
      },
      correctionSummary: {
        timelineCount: 0, editedClips: 0, humanRevisions: 0, evidenceLevel: "early" as const,
        trimAdjustedClips: 0, startEarlier: 0, startLater: 0, endEarlier: 0, endLater: 0,
        captionCorrections: 0, lineBreakChanges: 0, recurringCaptionCorrections: [], cropAdjustedClips: 0,
        layoutChangedClips: 0, captionStyleChangedClips: 0, outputFormatChangedClips: 0, manualCuts: 0,
        guidance: ["Keep editing."], automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 0, observations: 0, latestTotalViews: 0, evidenceLevel: "early" as const },
      performanceEntries: [], automaticChangesApplied: false,
    };
    vi.spyOn(api, "profileInsights").mockResolvedValue(insight);
    const updatedProfile = { ...profile, config: { ranking: { weights: suggestedWeights } } };
    const apply = vi.spyOn(api, "applyLearningProposal").mockResolvedValue({
      applied: true, profile: updatedProfile,
      message: "Ranking balance updated for future candidate generation. Existing clips were not rescored or changed.",
    });
    const onProfileUpdated = vi.fn();
    render(<InsightsPage onBack={vi.fn()} onProfileUpdated={onProfileUpdated} profile={profile} />);

    expect(await screen.findByRole("heading", { name: "Suggested ranking balance" })).toBeInTheDocument();
    expect(screen.getByText("10 decisions")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review suggestion" }));
    expect(screen.getByRole("dialog", { name: `Use this balance for future ${profile.name} clips?` })).toBeInTheDocument();
    expect(screen.getByText(/existing clips, approvals, timelines and exports remain unchanged/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply to future clips" }));

    await waitFor(() => expect(apply).toHaveBeenCalledWith(profile.id, "123456789012345678901234"));
    expect(onProfileUpdated).toHaveBeenCalledWith(updatedProfile);
    expect(await screen.findByText(/Existing clips were not rescored or changed/)).toBeInTheDocument();
  });

  it("previews and explicitly confirms future padding learned only from human edits", async () => {
    const insight = {
      profileId: profile.id,
      counts: { total: 8, pending: 3, decided: 5, approved: 3, rejected: 2, exported: 0 },
      approvalRate: 60, evidenceLevel: "early" as const,
      componentSignals: [], rejectionReasons: [], scoreBands: [], recommendations: ["Keep reviewing."],
      rankingWeightProposal: {
        eligible: false, minimumDecisions: 10, decided: 5, approved: 3, rejected: 2,
        reason: "Review 5 more clips.", maximumShiftPercentagePoints: 3,
        currentWeights: {}, suggestedWeights: {}, changes: [],
      },
      timingPreferenceProposal: {
        eligible: true, proposalId: "abcdefghijklmnopqrstuvwx", minimumAdjustedClips: 5, humanEditedClips: 6,
        reason: "A bounded future-padding adjustment based only on consistent human timeline edits.",
        maximumPaddingShiftMs: 1000, minimumDirectionConsistency: .7,
        currentTiming: { setupPaddingMs: 800, endingPaddingMs: 1400, preserveReaction: true },
        suggestedTiming: { setupPaddingMs: 1400, endingPaddingMs: 2200, preserveReaction: true },
        changes: [
          { field: "setup_padding_ms" as const, currentMs: 800, suggestedMs: 1400, changeMs: 600, sampleCount: 6, directionConsistency: .83, averageHumanShiftSeconds: -.6 },
          { field: "ending_padding_ms" as const, currentMs: 1400, suggestedMs: 2200, changeMs: 800, sampleCount: 5, directionConsistency: .8, averageHumanShiftSeconds: .8 },
        ],
      },
      correctionSummary: {
        timelineCount: 8, editedClips: 6, humanRevisions: 9, evidenceLevel: "growing" as const,
        trimAdjustedClips: 6, averageStartShiftSeconds: -.6, averageEndShiftSeconds: .8,
        averageDurationChangeSeconds: 1.4, startEarlier: 5, startLater: 1, endEarlier: 1, endLater: 5,
        captionCorrections: 0, lineBreakChanges: 0, recurringCaptionCorrections: [], cropAdjustedClips: 0,
        layoutChangedClips: 0, captionStyleChangedClips: 0, outputFormatChangedClips: 0, manualCuts: 0,
        guidance: ["You usually add setup."], automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 0, observations: 0, latestTotalViews: 0, evidenceLevel: "early" as const },
      performanceEntries: [], automaticChangesApplied: false,
    };
    vi.spyOn(api, "profileInsights").mockResolvedValue(insight);
    const updatedProfile = { ...profile, config: { timing: { setup_padding_ms: 1400, ending_padding_ms: 2200, preserve_reaction: true } } };
    const apply = vi.spyOn(api, "applyTimingLearningProposal").mockResolvedValue({
      applied: true, profile: updatedProfile,
      message: "Future clip padding updated from your confirmed human-edit pattern. Existing clips and timelines were not changed.",
    });
    const onProfileUpdated = vi.fn();
    render(<InsightsPage onBack={vi.fn()} onProfileUpdated={onProfileUpdated} profile={profile} />);

    expect(await screen.findByRole("heading", { name: "Suggested clip padding" })).toBeInTheDocument();
    expect(screen.getByText("6 human-edited clips")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review timing suggestion" }));
    const dialog = screen.getByRole("dialog", { name: `Use your timing pattern for future ${profile.name} clips?` });
    expect(within(dialog).getByText(/Existing candidates, clips, timelines, approvals, templates and exports remain unchanged/i)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply to future clips" }));

    await waitFor(() => expect(apply).toHaveBeenCalledWith(profile.id, "abcdefghijklmnopqrstuvwx"));
    expect(onProfileUpdated).toHaveBeenCalledWith(updatedProfile);
    expect(await screen.findByText(/Existing clips and timelines were not changed/)).toBeInTheDocument();
  });

  it("previews and explicitly confirms a repeated human caption fix for future transcripts", async () => {
    const insight = {
      profileId: profile.id,
      counts: { total: 8, pending: 8, decided: 0, approved: 0, rejected: 0, exported: 0 },
      evidenceLevel: "early" as const,
      componentSignals: [], rejectionReasons: [], scoreBands: [], recommendations: ["Keep reviewing."],
      rankingWeightProposal: {
        eligible: false, minimumDecisions: 10, decided: 0, approved: 0, rejected: 0,
        reason: "Review 10 more clips.", maximumShiftPercentagePoints: 3,
        currentWeights: {}, suggestedWeights: {}, changes: [],
      },
      captionDictionaryProposal: {
        eligible: true, proposalId: "captionproposal1234567890", minimumCorrectedClips: 2,
        humanCorrectionCount: 2, observedClipCount: 2, original: "Chain Winter", corrected: "Jamie Winter",
        reason: "The same human caption correction appears on multiple clips and is not in this page's dictionary.",
        futureTranscriptionsOnly: true, existingClipsChanged: false,
      },
      correctionSummary: {
        timelineCount: 2, editedClips: 2, humanRevisions: 2, evidenceLevel: "early" as const,
        trimAdjustedClips: 0, startEarlier: 0, startLater: 0, endEarlier: 0, endLater: 0,
        captionCorrections: 2, lineBreakChanges: 0,
        recurringCaptionCorrections: [{ original: "Chain Winter", corrected: "Jamie Winter", count: 2 }],
        cropAdjustedClips: 0, layoutChangedClips: 0, captionStyleChangedClips: 0,
        outputFormatChangedClips: 0, manualCuts: 0, guidance: ["Repeated caption correction."],
        automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 0, observations: 0, latestTotalViews: 0, evidenceLevel: "early" as const },
      performanceEntries: [], automaticChangesApplied: false,
    };
    vi.spyOn(api, "profileInsights").mockResolvedValue(insight);
    const apply = vi.spyOn(api, "applyCaptionDictionaryProposal").mockResolvedValue({
      applied: true,
      entry: { id: 9, incorrect: "chain winter", replacement: "Jamie Winter", useCount: 0 },
      message: "Remembered ‘Chain Winter’ → ‘Jamie Winter’ for future transcriptions on this page. Existing transcripts, captions, clips and exports were not changed.",
    });
    render(<InsightsPage onBack={vi.fn()} profile={profile} />);

    expect(await screen.findByRole("heading", { name: "Suggested recurring spelling" })).toBeInTheDocument();
    expect(screen.getByText("2 separately edited clips")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review spelling suggestion" }));
    const dialog = screen.getByRole("dialog", { name: `Remember this correction for future ${profile.name} transcripts?` });
    expect(within(dialog).getByText(/Existing transcripts, captions, clips, timelines, approvals, templates and exports remain unchanged/i)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remember for future transcripts" }));

    await waitFor(() => expect(apply).toHaveBeenCalledWith(profile.id, "captionproposal1234567890"));
    expect(await screen.findByText(/Existing transcripts, captions, clips and exports were not changed/)).toBeInTheDocument();
  });

  it("previews and explicitly confirms a quality-only performance ranking suggestion", async () => {
    const currentWeights = { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 };
    const suggestedWeights = { hook: .27, clarity: .2, payoff: .25, context: .08, relevance: .2 };
    const insight = {
      profileId: profile.id,
      counts: { total: 8, pending: 3, decided: 5, approved: 5, rejected: 0, exported: 5 },
      approvalRate: 100, evidenceLevel: "early" as const,
      componentSignals: [], rejectionReasons: [], scoreBands: [], recommendations: ["Keep tracking."],
      rankingWeightProposal: {
        eligible: false, minimumDecisions: 10, decided: 5, approved: 5, rejected: 0,
        reason: "Need rejected clips.", maximumShiftPercentagePoints: 3,
        currentWeights, suggestedWeights: currentWeights, changes: [],
      },
      performanceRankingProposal: {
        eligible: true, proposalId: "performanceproposal123456", minimumTrackedClips: 5, trackedClips: 5,
        reason: "A bounded ranking adjustment from average-watched and engagement results on exported clips.",
        maximumShiftPercentagePoints: 2, usesRawViewsAlone: false,
        qualitySignals: ["average_watch_percent", "engagement_rate"], currentWeights, suggestedWeights,
        changes: [
          { component: "hook", current: .25, suggested: .27, change: .02, performanceRankCorrelation: .8 },
          { component: "context", current: .1, suggested: .08, change: -.02, performanceRankCorrelation: -.7 },
        ],
      },
      correctionSummary: {
        timelineCount: 0, editedClips: 0, humanRevisions: 0, evidenceLevel: "early" as const,
        trimAdjustedClips: 0, startEarlier: 0, startLater: 0, endEarlier: 0, endLater: 0,
        captionCorrections: 0, lineBreakChanges: 0, recurringCaptionCorrections: [], cropAdjustedClips: 0,
        layoutChangedClips: 0, captionStyleChangedClips: 0, outputFormatChangedClips: 0, manualCuts: 0,
        guidance: ["Keep editing."], automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 5, observations: 5, latestTotalViews: 50000, averageEngagementRate: 8.4, averageWatchPercent: 66, evidenceLevel: "growing" as const },
      performanceEntries: [], automaticChangesApplied: false,
    };
    vi.spyOn(api, "profileInsights").mockResolvedValue(insight);
    const updatedProfile = { ...profile, config: { ranking: { weights: suggestedWeights } } };
    const apply = vi.spyOn(api, "applyPerformanceRankingProposal").mockResolvedValue({
      applied: true, profile: updatedProfile,
      message: "Ranking balance updated for future candidate generation from your confirmed published-result pattern. Existing clips, scores, timelines, approvals and exports were not changed.",
    });
    const onProfileUpdated = vi.fn();
    render(<InsightsPage onBack={vi.fn()} onProfileUpdated={onProfileUpdated} profile={profile} />);

    expect(await screen.findByRole("heading", { name: "Suggested performance balance" })).toBeInTheDocument();
    expect(screen.getByText("Raw views alone never count")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review performance suggestion" }));
    const dialog = screen.getByRole("dialog", { name: `Use published-result patterns for future ${profile.name} clips?` });
    expect(within(dialog).getByText(/Raw view totals by themselves cannot train this suggestion/i)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply to future clips" }));

    await waitFor(() => expect(apply).toHaveBeenCalledWith(profile.id, "performanceproposal123456"));
    expect(onProfileUpdated).toHaveBeenCalledWith(updatedProfile);
    expect(await screen.findByText(/Existing clips, scores, timelines, approvals and exports were not changed/)).toBeInTheDocument();
  });

  it("records published results only for an exported clip and refreshes Learning", async () => {
    const exported = { ...candidate, status: "exported" as const };
    const insight = {
      profileId: profile.id,
      counts: { total: 1, pending: 0, decided: 1, approved: 1, rejected: 0, exported: 1 },
      approvalRate: 100,
      evidenceLevel: "early" as const,
      componentSignals: [],
      rejectionReasons: [],
      scoreBands: [],
      recommendations: ["Track more results."],
      rankingWeightProposal: {
        eligible: false, minimumDecisions: 10, decided: 1, approved: 1, rejected: 0,
        reason: "Review 9 more clips to unlock a ranking suggestion.", maximumShiftPercentagePoints: 3,
        currentWeights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 },
        suggestedWeights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 }, changes: [],
      },
      correctionSummary: {
        timelineCount: 0, editedClips: 0, humanRevisions: 0, evidenceLevel: "early" as const,
        trimAdjustedClips: 0, startEarlier: 0, startLater: 0, endEarlier: 0, endLater: 0,
        captionCorrections: 0, lineBreakChanges: 0, recurringCaptionCorrections: [], cropAdjustedClips: 0,
        layoutChangedClips: 0, captionStyleChangedClips: 0, outputFormatChangedClips: 0, manualCuts: 0,
        guidance: ["Correction learning will appear after edits."], automaticChangesApplied: false,
      },
      performanceSummary: { trackedClips: 0, observations: 0, latestTotalViews: 0, evidenceLevel: "early" as const },
      performanceEntries: [],
      automaticChangesApplied: false,
    };
    const loadInsights = vi.spyOn(api, "profileInsights").mockResolvedValue(insight);
    const recordPerformance = vi.spyOn(api, "recordPerformance").mockResolvedValue({
      id: "performance-1",
      candidateId: exported.id,
      candidateTitle: exported.title,
      platform: "TikTok",
      observedAt: "2026-07-10T10:00:00Z",
      metrics: { views: 1200, likes: 150 },
    });
    render(<InsightsPage candidates={[exported]} onBack={vi.fn()} profile={profile} />);

    await screen.findByLabelText("Performance clip");
    fireEvent.change(screen.getByLabelText("Performance views"), { target: { value: "1200" } });
    fireEvent.change(screen.getByLabelText("Performance likes"), { target: { value: "150" } });
    fireEvent.click(screen.getByRole("button", { name: "Save result" }));

    await waitFor(() => expect(recordPerformance).toHaveBeenCalledWith(exported.id, "TikTok", {
      views: 1200,
      likes: 150,
      comments: undefined,
      shares: undefined,
      saves: undefined,
      averageWatchPercent: undefined,
    }));
    expect(await screen.findByText("Result saved locally. Learning has been refreshed.")).toBeInTheDocument();
    await waitFor(() => expect(loadInsights).toHaveBeenCalledTimes(2));
  });

  it("creates a feed monitor without checking or ingesting it", async () => {
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    const createMonitor = vi.spyOn(api, "createMonitor").mockResolvedValue({
      id: "monitor-1", profileId: profile.id, name: "Official feed", kind: "rss_atom",
      locator: "https://example.com/feed.xml", permissionBasis: "public_feed", enabled: true, scheduleEnabled: false, checkIntervalMinutes: 360,
    });
    const checkMonitor = vi.spyOn(api, "checkMonitor");
    render(<DiscoveryPage onBack={vi.fn()} profile={profile} />);

    await screen.findByText("No feeds configured for this page.");
    fireEvent.change(screen.getByLabelText("Discovery feed name"), { target: { value: "Official feed" } });
    fireEvent.change(screen.getByLabelText("Discovery feed URL"), { target: { value: "https://example.com/feed.xml" } });
    fireEvent.click(screen.getByRole("button", { name: "Save feed" }));

    await waitFor(() => expect(createMonitor).toHaveBeenCalledWith(profile.id, "Official feed", "https://example.com/feed.xml", "public_feed", 360));
    expect(await screen.findByText("Feed saved. Use Check now when you want to fetch metadata.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Official feed" })).toBeInTheDocument();
    expect(checkMonitor).not.toHaveBeenCalled();
  });

  it("checks a configured monitor explicitly and keeps results local-file-required", async () => {
    const monitor = { id: "monitor-2", profileId: profile.id, name: "Comedy feed", kind: "rss_atom" as const, locator: "https://example.com/comedy.xml", permissionBasis: "official_api" as const, enabled: true, scheduleEnabled: false, checkIntervalMinutes: 60 };
    vi.spyOn(api, "monitors").mockResolvedValue([monitor]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    const checkMonitor = vi.spyOn(api, "checkMonitor").mockResolvedValue({
      monitor: { ...monitor, lastCheckedAt: "2026-07-10T10:00:00Z" }, seen: 1, newItems: 1,
      items: [{ id: "item-1", monitorId: monitor.id, monitorName: monitor.name, profileId: profile.id, externalId: "episode-1", title: "New episode", description: "Metadata only", status: "local_file_required" }],
    });
    const setSchedule = vi.spyOn(api, "setMonitorSchedule").mockResolvedValue({ ...monitor, scheduleEnabled: true, nextCheckAt: "2026-07-10T11:00:00Z" });
    render(<DiscoveryPage onBack={vi.fn()} profile={profile} />);

    fireEvent.click(await screen.findByRole("button", { name: "Check now" }));
    await waitFor(() => expect(checkMonitor).toHaveBeenCalledWith(monitor.id));
    expect(await screen.findByText("Check finished: 1 new · 1 seen. No media was downloaded.")).toBeInTheDocument();
    expect(screen.getByText("New episode")).toBeInTheDocument();
    expect(screen.getByText("Local file required")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Schedule Comedy feed"));
    await waitFor(() => expect(setSchedule).toHaveBeenCalledWith(monitor.id, true));
    expect(await screen.findByText("Automatic metadata checks enabled. No media will be downloaded.")).toBeInTheDocument();
  });

  it("links discovered metadata to a chosen imported source without starting work", async () => {
    const monitor = { id: "monitor-3", profileId: profile.id, name: "Official", kind: "rss_atom" as const, locator: "https://example.com/feed.xml", permissionBasis: "public_feed" as const, enabled: true, scheduleEnabled: false, checkIntervalMinutes: 360 };
    const item = { id: "item-3", monitorId: monitor.id, monitorName: monitor.name, profileId: profile.id, externalId: "episode-3", title: "Episode three", description: "Metadata", status: "local_file_required" as const };
    vi.spyOn(api, "monitors").mockResolvedValue([monitor]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([item]);
    const link = vi.spyOn(api, "linkDiscoveredSource").mockResolvedValue({ ...item, status: "linked", localSourceId: source.id });
    const unlink = vi.spyOn(api, "unlinkDiscoveredSource").mockResolvedValue(item);
    const chooseLocalFile = vi.fn();
    const openProject = vi.fn();
    render(<DiscoveryPage onBack={vi.fn()} onChooseLocalFile={chooseLocalFile} onOpenProject={openProject} profile={profile} sources={[source]} />);

    fireEvent.click(await screen.findByRole("button", { name: "Choose authorised video" }));
    expect(chooseLocalFile).toHaveBeenCalledWith(item);
    fireEvent.change(await screen.findByLabelText("Local source for Episode three"), { target: { value: source.id } });
    fireEvent.click(screen.getByRole("button", { name: "Link project" }));
    await waitFor(() => expect(link).toHaveBeenCalledWith(item.id, source.id));
    expect(await screen.findByText("Local source linked. No processing was started.")).toBeInTheDocument();
    expect(screen.getByText(source.name)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open project" }));
    expect(openProject).toHaveBeenCalledWith(source.id);

    fireEvent.click(screen.getByRole("button", { name: "Unlink" }));
    await waitFor(() => expect(unlink).toHaveBeenCalledWith(item.id));
    expect(await screen.findByText("Discovery link removed. The imported source remains untouched.")).toBeInTheDocument();
  });
});
