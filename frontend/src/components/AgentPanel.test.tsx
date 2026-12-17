import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { AgentPanel } from "./AgentPanel";

function openMoreCommands() {
  fireEvent.click(screen.getByText("More commands"));
}

function openSourcePicker() {
  fireEvent.click(screen.getByText("Sources"));
}

describe("AgentPanel", () => {
  beforeEach(() => {
    vi.spyOn(api, "agentStatus").mockResolvedValue({
      defaultPlanner: "deterministic", deterministicToolsActive: true,
      candidateRanking: { engine: "transparent deterministic page rules", usesLanguageModel: false },
      ollama: { detected: true, available: true, model: "qwen3:14b", optInPerRequest: true, role: "structured command interpretation only" },
      transcription: { engine: "faster-whisper", model: "small.en", devicePreference: "cuda", localOnly: true },
      privacy: "local_only",
    });
    vi.spyOn(api, "pendingAgentPlans").mockResolvedValue([]);
    vi.spyOn(api, "dismissAgentPlan").mockResolvedValue();
    vi.spyOn(api, "templateVerifications").mockResolvedValue([]);
  });

  afterEach(() => vi.restoreAllMocks());

  it("shows and refreshes the exact local intelligence boundary", async () => {
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable onClose={vi.fn()} onCommand={vi.fn()} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    const runtimeSummary = screen.getByText("Local tools ready");
    const runtimeDetails = runtimeSummary.closest("details")!;
    expect(runtimeDetails).not.toHaveAttribute("open");
    expect(screen.getByText("Deterministic tools active")).toBeInTheDocument();
    expect(screen.getByText("Clip ranking and safe operations do not use a language model.")).toBeInTheDocument();
    expect(await screen.findByText("Local AI ready · qwen3:14b")).toBeInTheDocument();
    expect(screen.getByText("Optional command interpretation only")).toBeInTheDocument();
    expect(screen.getByText("Voice transcription · small.en")).toBeInTheDocument();
    expect(screen.getByText("faster-whisper · CUDA preferred · local only")).toBeInTheDocument();
    fireEvent.click(runtimeSummary.closest("summary")!);
    expect(runtimeDetails).toHaveAttribute("open");
    expect(api.agentStatus).toHaveBeenCalledWith();

    fireEvent.click(screen.getByRole("button", { name: "Refresh active AI status" }));
    await waitFor(() => expect(api.agentStatus).toHaveBeenLastCalledWith(true));
  });

  it("keeps the daily agent surface simple and reveals contextual tools on demand", () => {
    const template = { id: "template-pop", profileId: "profile-1", slug: "pop", name: "Comic Pop", config: {} };
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={vi.fn()} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} sources={[{ id: "source-1", name: "Episode.mp4", duration: 120 }]} templates={[template]} />);

    expect(screen.getByRole("button", { name: "Show saved clips" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export status" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Selected template usage" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Full analysis" })).toBeInTheDocument();
    expect(screen.getByText("More commands").closest("details")).not.toHaveAttribute("open");
    expect(screen.getByText("Sources").closest("details")).not.toHaveAttribute("open");

    openMoreCommands();
    expect(screen.getByText("More commands").closest("details")).toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "Run local app check" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saved clips using selected template" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Customize selected template" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "More setup + reaction" })).toBeInTheDocument();
    openSourcePicker();
    expect(screen.getByText("Sources").closest("details")).toHaveAttribute("open");
    expect(screen.getByRole("checkbox", { name: "Episode.mp4" })).toBeInTheDocument();
  });

  it("restores, separates and clears durable command drafts for each page", async () => {
    const loadDraft = vi.fn(async (profileId: string) => ({
      profileId,
      text: profileId === "profile-1" ? "Finish the Comic caption plan" : "Check the Stories format",
    }));
    const saveDraft = vi.fn(async (profileId: string, text: string) => ({ profileId, text, remembered: Boolean(text.trim()) }));
    const onCommand = vi.fn().mockResolvedValue({ message: "Done", requiresConfirmation: false });
    render(<AgentPanel activeProfileId="profile-1" loadDraft={loadDraft} ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comic" }, { id: "profile-2", name: "Stories" }]} saveDraft={saveDraft} />);

    expect(await screen.findByDisplayValue("Finish the Comic caption plan")).toBeInTheDocument();
    expect(screen.getByText("Draft restored for this page · saved on this PC")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Finish the calmer Comic caption plan" } });
    expect(screen.queryByText("Draft restored for this page · saved on this PC")).not.toBeInTheDocument();
    await waitFor(() => expect(saveDraft).toHaveBeenCalledWith("profile-1", "Finish the calmer Comic caption plan"), { timeout: 1500 });

    fireEvent.change(screen.getByRole("combobox", { name: "Agent page profile" }), { target: { value: "profile-2" } });
    expect(await screen.findByDisplayValue("Check the Stories format")).toBeInTheDocument();
    expect(loadDraft).toHaveBeenLastCalledWith("profile-2");
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Check the Stories format", false, [], "profile-2", undefined, undefined));
    await waitFor(() => expect(saveDraft).toHaveBeenCalledWith("profile-2", ""), { timeout: 1500 });
  });

  it("shows a local draft save failure and retries without losing the command", async () => {
    const loadDraft = vi.fn(async (profileId: string) => ({ profileId, text: "" }));
    const saveDraft = vi.fn()
      .mockRejectedValueOnce(new Error("disk unavailable"))
      .mockResolvedValue({ profileId: "profile-1", text: "Keep the reaction", remembered: true });
    render(<AgentPanel activeProfileId="profile-1" loadDraft={loadDraft} ollamaAvailable={false} onClose={vi.fn()} onCommand={vi.fn()} open profiles={[{ id: "profile-1", name: "Comic" }]} saveDraft={saveDraft} />);

    await screen.findByLabelText("Agent command");
    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Keep the reaction" } });
    expect(await screen.findByText("Draft not saved on this PC", { exact: false }, { timeout: 1500 })).toBeInTheDocument();
    expect(screen.getByLabelText("Agent command")).toHaveValue("Keep the reaction");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(saveDraft).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("Draft not saved on this PC", { exact: false })).not.toBeInTheDocument());
    expect(screen.getByLabelText("Agent command")).toHaveValue("Keep the reaction");
  });

  it("restores each page's last Agent style but never retains source authorisation", async () => {
    const templates = [
      { id: "template-clean", profileId: "profile-1", slug: "clean", name: "Clean Pop", config: {} },
      { id: "template-bold", profileId: "profile-1", slug: "bold", name: "Bold Pop", config: {} },
      { id: "template-gold", profileId: "profile-2", slug: "gold", name: "Gold Story", config: {} },
    ];
    const profiles = [
      { id: "profile-1", name: "Comic", defaultTemplateId: "template-clean" },
      { id: "profile-2", name: "Stories", defaultTemplateId: "template-gold" },
    ];
    const sources = [{ id: "source-1", name: "Episode.mp4", duration: 120 }];
    const loadTemplatePreference = vi.fn(async (profileId: string) => ({
      profileId, templateId: profileId === "profile-1" ? "template-bold" : "template-gold",
    }));
    const saveTemplatePreference = vi.fn(async (profileId: string, templateId: string) => ({ profileId, templateId, remembered: true }));
    const onClose = vi.fn();
    const onCommand = vi.fn();
    const { rerender } = render(<AgentPanel activeProfileId="profile-1" loadTemplatePreference={loadTemplatePreference} ollamaAvailable={false} onClose={onClose} onCommand={onCommand} open profiles={profiles} saveTemplatePreference={saveTemplatePreference} sources={sources} templates={templates} />);

    const style = await screen.findByRole("combobox", { name: "Agent clip template" });
    await waitFor(() => expect(style).toHaveValue("template-bold"));
    expect(loadTemplatePreference).toHaveBeenCalledWith("profile-1");
    fireEvent.change(style, { target: { value: "template-clean" } });
    await waitFor(() => expect(saveTemplatePreference).toHaveBeenCalledWith("profile-1", "template-clean"));

    openSourcePicker();
    fireEvent.click(screen.getByRole("checkbox", { name: "Episode.mp4" }));
    expect(screen.getByRole("checkbox", { name: "Episode.mp4" })).toBeChecked();
    fireEvent.change(screen.getByRole("combobox", { name: "Agent page profile" }), { target: { value: "profile-2" } });
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Agent clip template" })).toHaveValue("template-gold"));
    expect(screen.getByRole("checkbox", { name: "Episode.mp4" })).not.toBeChecked();
    expect(loadTemplatePreference).toHaveBeenLastCalledWith("profile-2");

    fireEvent.click(screen.getByRole("checkbox", { name: "Episode.mp4" }));
    rerender(<AgentPanel activeProfileId="profile-2" loadTemplatePreference={loadTemplatePreference} ollamaAvailable={false} onClose={onClose} onCommand={onCommand} open={false} profiles={profiles} saveTemplatePreference={saveTemplatePreference} sources={sources} templates={templates} />);
    rerender(<AgentPanel activeProfileId="profile-2" loadTemplatePreference={loadTemplatePreference} ollamaAvailable={false} onClose={onClose} onCommand={onCommand} open profiles={profiles} saveTemplatePreference={saveTemplatePreference} sources={sources} templates={templates} />);
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Episode.mp4" })).not.toBeChecked());
  });

  it("does not let a slow remembered style overwrite a newer human choice", async () => {
    let resolvePreference!: (value: { profileId: string; templateId: string }) => void;
    const loadTemplatePreference = vi.fn(() => new Promise<{ profileId: string; templateId: string }>((resolve) => { resolvePreference = resolve; }));
    const saveTemplatePreference = vi.fn(async (profileId: string, templateId: string) => ({ profileId, templateId, remembered: true }));
    const templates = [
      { id: "template-clean", profileId: "profile-1", slug: "clean", name: "Clean Pop", config: {} },
      { id: "template-bold", profileId: "profile-1", slug: "bold", name: "Bold Pop", config: {} },
    ];
    render(<AgentPanel activeProfileId="profile-1" loadTemplatePreference={loadTemplatePreference} ollamaAvailable={false} onClose={vi.fn()} onCommand={vi.fn()} open profiles={[{ id: "profile-1", name: "Comic", defaultTemplateId: "template-clean" }]} saveTemplatePreference={saveTemplatePreference} templates={templates} />);

    const style = await screen.findByRole("combobox", { name: "Agent clip template" });
    expect(style).toHaveValue("template-clean");
    fireEvent.change(style, { target: { value: "template-bold" } });
    await waitFor(() => expect(saveTemplatePreference).toHaveBeenCalledWith("profile-1", "template-bold"));
    await act(async () => resolvePreference({ profileId: "profile-1", templateId: "template-clean" }));
    expect(style).toHaveValue("template-bold");
  });

  it("shows real-render readiness for the exact style selected by typed and voice commands", async () => {
    const verified = { id: "template-verified", profileId: "profile-1", slug: "verified", name: "Verified Pop", config: {} };
    const unchecked = { id: "template-unchecked", profileId: "profile-1", slug: "unchecked", name: "Unchecked Story", config: {} };
    vi.mocked(api.templateVerifications).mockResolvedValue([{ templateId: verified.id, templateName: verified.name, profileId: "profile-1", archived: false, fingerprint: "v".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-16T15:00:00Z", font: { requested: "Arial Black", installedInWindows: true, rendererSelected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [], personalMediaUsed: false, projectDataChanged: false, message: "Passed." }]);
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={vi.fn()} open profiles={[{ id: "profile-1", name: "Comic", defaultTemplateId: verified.id }]} templates={[verified, unchecked]} />);

    expect(await screen.findByText("Real render checked")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Agent clip template" }), { target: { value: unchecked.id } });
    expect(await screen.findByText("Render check needed")).toBeInTheDocument();
    expect(screen.getByText(/Typed and voice style requests use Unchecked Story/)).toBeInTheDocument();
  });

  it("scopes the read-only saved clips to the selected template", async () => {
    const template = { id: "template-pop", profileId: "profile-1", slug: "pop", name: "Comic Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({ message: "1 clip using Comic Pop is waiting for review.", requiresConfirmation: false, reviewQueuePassageCount: 1, reviewQueue: [{ id: "clip-1", sourceId: "source-1", sourceName: "Episode.mp4", profileId: "profile-1", templateId: template.id, templateName: template.name, title: "The strongest joke", start: 2, end: 42, duration: 40, transcriptPreview: "Words", status: "new", scores: { overall: 91 } }] });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Saved clips using selected template" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Show saved clips using the selected template", false, [], "profile-1", undefined, template.id));
    expect(await screen.findByText(/using Comic Pop/)).toBeInTheDocument();
    expect(screen.getByText("Episode.mp4 · Comic Pop")).toBeInTheDocument();
  });

  it("shows selected-template usage as a read-only typed or voice result", async () => {
    const template = { id: "template-pop", profileId: "profile-1", slug: "pop", name: "Comic Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "7 clips currently reference Comic Pop. I changed nothing.", requiresConfirmation: false,
      templateUsage: { profile: { id: "profile-1", name: "Comedy" }, readOnly: true, templates: [{ templateId: template.id, name: template.name, archived: false, isDefault: true, effectiveClipCount: 7, assignedOnlyCount: 2, savedTimelineCount: 5, statusCounts: { new: 2, reviewing: 1, approved: 3, rejected: 0, exported: 1 } }], totals: { candidateCount: 7, assignedOnlyCount: 2, savedTimelineCount: 5, unassignedCount: 0, unknownReferenceCount: 0 } },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);
    fireEvent.click(screen.getByRole("button", { name: "Selected template usage" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("How many clips use the selected template?", false, [], "profile-1", undefined, template.id));
    expect(await screen.findByText("Current template usage")).toBeInTheDocument();
    expect(screen.getByText("5 saved · 2 assigned, not opened · 1 exported")).toBeInTheDocument();
    expect(screen.getByText(/Read-only current references/)).toBeInTheDocument();
  });

  it("compares a selected saved template with the page default read-only", async () => {
    const current = { id: "template-default", profileId: "profile-1", slug: "default", name: "Clean Pop", config: {} };
    const variant = { id: "template-variant", profileId: "profile-1", slug: "variant", name: "Gold Variant", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Found two differences. Nothing changed.", requiresConfirmation: false,
      templateComparison: { left: { id: variant.id, name: variant.name, profileId: "profile-1", profileName: "Comedy", isDefault: false, archived: false }, right: { id: current.id, name: current.name, profileId: "profile-1", profileName: "Comedy", isDefault: true, archived: false }, same: false, differenceCount: 2, readOnly: true, message: "Nothing changed", changes: [{ key: "captions.font_family", section: "captions" as const, label: "Font", left: "Georgia", right: "Impact" }, { key: "output.format", section: "output" as const, label: "Screen format", left: "Square 1:1", right: "Vertical 9:16" }] },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: current.id }]} templates={[current, variant]} />);
    fireEvent.change(screen.getByLabelText("Agent clip template"), { target: { value: variant.id } });
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Compare selected with default" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Compare the selected template with this page's default template", false, [], "profile-1", undefined, variant.id));
    expect(await screen.findByText("Saved template comparison")).toBeInTheDocument();
    expect(screen.getByText("Compared with page default · Clean Pop")).toBeInTheDocument();
    expect(screen.getByText("Square 1:1")).toBeInTheDocument();
    expect(screen.getByText(/Read-only saved values/)).toBeInTheDocument();
  });

  it("shows immutable selected-template history without offering restoration", async () => {
    const template = { id: "template-history", profileId: "profile-1", slug: "history", name: "Comic Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Comic Pop has 2 saved versions. I changed nothing.", requiresConfirmation: false,
      templateHistory: { templateId: template.id, templateName: template.name, profileId: "profile-1", profileName: "Comedy", count: 2, readOnly: true, versions: [{ id: "v1", templateId: template.id, revision: 1, name: template.name, config: {}, actor: "system" as const, reason: "Initial template", createdAt: "2026-07-10", isCurrent: false, changes: ["Initial saved template"] }, { id: "v2", templateId: template.id, revision: 2, name: template.name, config: {}, actor: "human_ui" as const, reason: "Updated captions", createdAt: "2026-07-11", isCurrent: true, changes: ["Captions & motion"] }] },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Selected template history" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Show the saved version history for the selected template", false, [], "profile-1", undefined, template.id));
    expect(await screen.findByText("Immutable template history")).toBeInTheDocument();
    expect(screen.getByText("Version 2")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /restore/i })).not.toBeInTheDocument();
    expect(screen.getByText(/restoring remains a separate confirmed Page Setup action/)).toBeInTheDocument();
  });

  it("runs and displays a real synthetic template verification from typed or voice control", async () => {
    const template = { id: "template-verify", profileId: "profile-1", slug: "verify", name: "Comic Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Passed.", requiresConfirmation: false,
      templateVerification: { templateId: template.id, templateName: template.name, profileId: "profile-1", archived: false, fingerprint: "d".repeat(64), contractVersion: 1, verified: true, cached: true, verifiedAt: "2026-07-12", font: { requested: "Arial Black", installedInWindows: true }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, videoCodec: "h264", audioCodec: "aac" }, checks: [{ key: "dimensions", label: "Output dimensions match", passed: true, detail: "1080×1920" }], personalMediaUsed: false, projectDataChanged: false, message: "Passed." },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Test selected template render" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Test the selected template through a real synthetic render", false, [], "profile-1", undefined, template.id));
    expect(await screen.findByText("Real template render passed")).toBeInTheDocument();
    expect(screen.getByText("1080×1920 · H264 / AAC")).toBeInTheDocument();
    expect(screen.getByText(/Managed synthetic media only/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: `Synthetic render verification for ${template.name}` })).toHaveAttribute("src", `/api/templates/${template.id}/verification-frame?fingerprint=${"d".repeat(64)}`);
  });

  it("previews a selected-source batch and exposes a working confirmation control", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "This needs review.",
      planId: "plan-1",
      jobPreview: { goal: "Process an episode", expectedVideos: 1 },
      requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({ message: "Started one local source job.", batchId: "batch-1" });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable ollamaModel="qwen3:14b" onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy" }]} sources={[{ id: "source-1", name: "Episode.mp4", duration: 120 }]} />);

    expect(screen.getByText("Local AI · qwen3:14b")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Use local AI planner"));
    openSourcePicker();
    fireEvent.click(screen.getByRole("checkbox", { name: "Episode.mp4" }));
    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Process an episode" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));

    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Process an episode", true, ["source-1"], "profile-1", undefined, undefined));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm and start batch" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-1"));
    expect(await screen.findByText("Started one local source job.")).toBeInTheDocument();
  });

  it("recovers only the selected page's recent plans and lets the user dismiss or confirm them", async () => {
    vi.mocked(api.pendingAgentPlans).mockResolvedValueOnce([
      { message: "Recovered your recent plan: Make proxies", planId: "plan-dismiss", recovered: true, recoveredRequest: "Make proxies", requiresConfirmation: true, jobPreview: { goal: "Make proxies", expectedVideos: 1 } },
      { message: "Recovered your recent plan: Analyse episode", planId: "plan-confirm", recovered: true, recoveredRequest: "Analyse episode", requiresConfirmation: true, jobPreview: { goal: "Analyse episode", expectedVideos: 1 } },
    ]);
    const onConfirmPlan = vi.fn().mockResolvedValue({ message: "Started the saved plan.", batchId: "batch-recovered" });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={vi.fn()} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy" }, { id: "profile-2", name: "Stories" }]} />);

    expect(await screen.findByText("Recovered your recent plan: Make proxies")).toBeInTheDocument();
    expect(api.pendingAgentPlans).toHaveBeenCalledWith("profile-1");
    expect(screen.getAllByText("Saved plan · nothing has run")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Dismiss recovered plan Make proxies" }));
    await waitFor(() => expect(api.dismissAgentPlan).toHaveBeenCalledWith("plan-dismiss"));
    expect(screen.queryByText("Recovered your recent plan: Make proxies")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Confirm and start batch" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-confirm"));
    expect(await screen.findByText("Started the saved plan.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Dismiss recovered plan Analyse episode" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: "Agent page profile" }), { target: { value: "profile-2" } });
    await waitFor(() => expect(api.pendingAgentPlans).toHaveBeenLastCalledWith("profile-2"));
    expect(screen.queryByText("Recovered your recent plan: Analyse episode")).not.toBeInTheDocument();
  });

  it("offers a transcript-only voice/typed workflow with the stopping boundary visible", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this transcript-only plan.", planId: "plan-transcript",
      jobPreview: { goal: "Transcribe without clips", targetStage: "transcript" as const, expectedVideos: 1, output: "No clip candidates created" },
      requiresConfirmation: true,
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={vi.fn()} open profiles={[{ id: "profile-1", name: "Comedy" }]} sources={[{ id: "source-1", name: "Episode.mp4", duration: 120 }]} />);
    openSourcePicker();
    fireEvent.click(screen.getByRole("checkbox", { name: "Episode.mp4" }));
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Transcript only" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Transcribe the selected sources without making clips", false, ["source-1"], "profile-1", undefined, undefined));
    expect(await screen.findByText("Word-timed transcript")).toBeInTheDocument();
    expect(screen.getByText("No clip candidates created")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm and start batch" })).toBeInTheDocument();
  });

  it("previews and confirms saved-transcript candidate reprocessing for another page", async () => {
    const preview = {
      phase: "preview" as const, profileId: "profile-stories", profileName: "Stories", defaultTemplateName: "Stories — Gold Story",
      sources: [{ sourceId: "source-1", filename: "Episode.mp4", proposedCount: 12, newCount: 10, existingCount: 2 }],
      proposedCount: 12, newCount: 10, existingCount: 2, transcriptReused: true, localOnly: true,
      preserves: ["existing_candidates", "timelines", "review_decisions", "exports", "templates", "page_default"],
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this transcript-reuse candidate reprocessing plan. Nothing has changed yet.",
      planId: "plan-reprocess", jobPreview: { goal: "Reprocess", profile: "Stories", expectedVideos: 1 },
      candidateReprocessing: preview, requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Created 10 new Stories suggestions from saved transcripts. Existing work was unchanged.",
      candidateReprocessing: { ...preview, phase: "applied" as const }, requiresConfirmation: false,
    });
    render(<AgentPanel activeProfileId="profile-comic" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-comic", name: "Comedy" }, { id: "profile-stories", name: "Stories" }]} sources={[{ id: "source-1", name: "Episode.mp4", duration: 120 }]} />);

    fireEvent.change(screen.getByRole("combobox", { name: "Agent page profile" }), { target: { value: "profile-stories" } });
    openSourcePicker();
    fireEvent.click(screen.getByRole("checkbox", { name: "Episode.mp4" }));
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Reprocess selected sources for this page" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Reprocess the selected sources into candidate suggestions using this page profile", false, ["source-1"], "profile-stories", undefined, undefined));
    expect(await screen.findByText("Candidate reprocessing preview")).toBeInTheDocument();
    expect(screen.getByText("Future edit style · Stories — Gold Story")).toBeInTheDocument();
    expect(screen.getByText("10 new · 2 existing")).toBeInTheDocument();
    expect(screen.getByText(/Existing candidates, edits, decisions, exports, jobs, templates and the page default stay unchanged/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and start batch" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm candidate reprocessing" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-reprocess"));
    expect(await screen.findByText("Candidates reprocessed")).toBeInTheDocument();
    expect(screen.getByText(/New suggestions are waiting/)).toBeInTheDocument();
  });

  it("turns a local recording into an editable draft without executing it", async () => {
    const onCommand = vi.fn().mockResolvedValue({ message: "Draft reviewed." });
    const transcribe = vi.spyOn(api, "transcribeVoice").mockResolvedValue({
      text: "Give this clip more setup and keep the reaction",
      language: "en",
      wordCount: 9,
      model: "small.en",
      device: "cpu",
      localOnly: true,
    });
    const stopTrack = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] }) },
    });

    class FakeMediaRecorder {
      static isTypeSupported = () => true;
      state: RecordingState = "inactive";
      mimeType = "audio/webm;codecs=opus";
      ondataavailable: ((event: BlobEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onstop: (() => void) | null = null;
      constructor(_stream: MediaStream, _options?: MediaRecorderOptions) {}
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob(["recorded locally"], { type: this.mimeType }) } as BlobEvent);
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", FakeMediaRecorder);

    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Record voice command" }));
    await screen.findByRole("button", { name: "Stop recording" });
    expect(screen.getByText("Listening — press stop when finished · 0:00 / 1:00")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Discard voice recording" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }));

    await waitFor(() => expect(screen.getByLabelText("Agent command")).toHaveValue("Give this clip more setup and keep the reaction"));
    expect(screen.getByText("Transcript ready — edit it before sending")).toBeInTheDocument();
    expect(transcribe).toHaveBeenCalledWith(expect.objectContaining({ type: "audio/webm;codecs=opus" }));
    expect(onCommand).not.toHaveBeenCalled();
    expect(stopTrack).toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Give this clip 2 seconds more setup and keep the reaction" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Give this clip 2 seconds more setup and keep the reaction", false, [], "profile-1", "clip-1", undefined));
  });

  it("discards a voice recording without transcribing or sending it", async () => {
    const onCommand = vi.fn();
    const transcribe = vi.spyOn(api, "transcribeVoice");
    const stopTrack = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] }) },
    });
    class FakeMediaRecorder {
      static isTypeSupported = () => true;
      state: RecordingState = "inactive";
      mimeType = "audio/webm;codecs=opus";
      ondataavailable: ((event: BlobEvent) => void) | null = null;
      onerror: (() => void) | null = null;
      onstop: (() => void) | null = null;
      constructor(_stream: MediaStream, _options?: MediaRecorderOptions) {}
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob(["discard me"], { type: this.mimeType }) } as BlobEvent);
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    fireEvent.click(screen.getByRole("button", { name: "Record voice command" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard voice recording" }));

    expect(await screen.findByText("Recording discarded — nothing was transcribed or sent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Discard voice recording" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Agent command")).toHaveValue("");
    expect(transcribe).not.toHaveBeenCalled();
    expect(onCommand).not.toHaveBeenCalled();
    expect(stopTrack).toHaveBeenCalled();
  });

  it("renders saved page clips and a read-only explanation for the current clip", async () => {
    const queueClip = { id: "clip-1", sourceId: "source-1", profileId: "profile-1", sourceName: "Episode.mp4", title: "A complete joke", start: 12, end: 50, duration: 38, transcriptPreview: "words", status: "new" as const, scores: { overall: 88 }, overlapGroupId: "passage-1", overlapGroupSize: 2, overlapPrimary: true };
    const tighterCut = { ...queueClip, id: "clip-1b", title: "A tighter duplicate cut", start: 18, overlapPrimary: false };
    const otherClip = { ...queueClip, id: "clip-2", title: "A separate story", start: 100, end: 150, overlapGroupId: "passage-2", overlapGroupSize: 1 };
    const onCommand = vi.fn()
      .mockResolvedValueOnce({ message: "There are three cuts across two passages.", reviewQueue: [queueClip, tighterCut, otherClip], reviewQueuePassageCount: 2, requiresConfirmation: false })
      .mockResolvedValueOnce({ message: "Stored evidence.", candidateExplanation: { candidateId: "clip-1", title: "A complete joke", sourceName: "Episode.mp4", status: "new", overallScore: 88, scores: { overall: 88, hook: 92, clarity: 84, payoff: 86, context: 80, relevance: 90 }, rationale: "Strong hook and complete payoff.", warnings: ["Ending may need more reaction"] }, requiresConfirmation: false });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    fireEvent.click(screen.getByRole("button", { name: "Show saved clips" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Saved clips on this page")).toBeInTheDocument();
    expect(screen.getByText("A complete joke")).toBeInTheDocument();
    expect(screen.getByText("A separate story")).toBeInTheDocument();
    expect(screen.queryByText("A tighter duplicate cut")).not.toBeInTheDocument();
    expect(screen.getByText("2 distinct passages · 3 candidate cuts")).toBeInTheDocument();
    expect(screen.getByText(/2 overlapping cuts/)).toBeInTheDocument();
    await waitFor(() => expect(onCommand).toHaveBeenNthCalledWith(1, "Show my saved clips", false, [], "profile-1", "clip-1", undefined));

    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Explain why this clip was selected" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Strong hook and complete payoff.")).toBeInTheDocument();
    expect(screen.getByText("Ending may need more reaction")).toBeInTheDocument();
    expect(screen.getByText(/Read-only evidence/)).toBeInTheDocument();
    await waitFor(() => expect(onCommand).toHaveBeenNthCalledWith(2, "Explain why this clip was selected", false, [], "profile-1", "clip-1", undefined));

  });

  it("recalls legacy clip decisions as read-only history", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "You rejected A rejected clip because: Missing context. I changed nothing.",
      requiresConfirmation: false,
      reviewHistory: {
        candidateId: "clip-1", candidateTitle: "A rejected clip", sourceName: "Episode.mp4",
        profileId: "profile-1", profileName: "Comedy", currentStatus: "rejected", decisionCount: 2,
        latestDecision: { id: "decision-2", actor: "human_ui", decision: "rejected", reason: "Missing context", timeSpentMs: 9400, createdAt: "2026-07-11 08:00:00" },
        decisions: [
          { id: "decision-2", actor: "human_ui", decision: "rejected", reason: "Missing context", timeSpentMs: 9400, createdAt: "2026-07-11 08:00:00" },
          { id: "decision-1", actor: "human_ui", decision: "reviewing", reason: "Opened for review", timeSpentMs: 1000, createdAt: "2026-07-11 07:59:00" },
        ],
        readOnly: true, humanApprovalRequired: true, message: "Recorded history.",
      },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Show saved history" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Show this clip's saved history", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Legacy clip history")).toBeInTheDocument();
    expect(screen.getByText("Missing context")).toBeInTheDocument();
    expect(screen.getByText(/Saved decision · 9s review/)).toBeInTheDocument();
    expect(screen.getByText("Opened for review")).toBeInTheDocument();
    expect(screen.getByText(/current clips need no decision/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm/ })).not.toBeInTheDocument();
  });

  it("shows conservative prior-use evidence without offering an automatic decision", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "Found one strong prior-use match.", requiresConfirmation: false,
      priorUse: { candidateId: "clip-1", candidateTitle: "A familiar story", profileId: "profile-1", count: 1, thresholdPercent: 72, readOnly: true, automaticDecision: false, matches: [{ candidateId: "clip-old", title: "Earlier exported story", sourceId: "source-old", sourceName: "Old episode.mp4", status: "exported", matchBasis: "exported", similarity: 95 }] },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Used before?" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Have I used this clip before?", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Prior-use check")).toBeInTheDocument();
    expect(screen.getByText("Earlier exported story")).toBeInTheDocument();
    expect(screen.getByText("95%")).toBeInTheDocument();
    expect(screen.getByText(/no automatic hiding/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm|Reject/ })).not.toBeInTheDocument();
  });

  it("shows a compact expandable read-only local app check", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "Clipzzz is ready, with 1 item worth attention. I changed nothing.",
      requiresConfirmation: false,
      systemReadiness: {
        profileId: "profile-1", profileName: "Comedy", overall: "attention",
        blockedCount: 0, attentionCount: 1, optionalCount: 1, readOnly: true, checkedAt: "2026-07-18T05:00:00Z",
        checks: [
          { key: "database", label: "Project library", status: "ready", detail: "SQLite quick check passed." },
          { key: "ffmpeg", label: "FFmpeg renderer", status: "ready", detail: "Available locally · ffmpeg version test" },
          { key: "templates", label: "Page clip styles", status: "attention", detail: "1 of 2 active styles have current real-render evidence." },
          { key: "local_ai", label: "Optional local planner", status: "optional", detail: "Ollama is optional and unavailable; deterministic tools remain active." },
        ],
        message: "Ready with attention.",
      },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Run local app check" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));

    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Run a local app check for this page", false, [], "profile-1", undefined, undefined));
    expect(await screen.findByText("Local app check")).toBeInTheDocument();
    expect(screen.getByText("Ready · 1 item needs attention")).toBeInTheDocument();
    const summary = screen.getByText("Review 4 checks · 0 blocked · 1 attention · 1 optional");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    fireEvent.click(summary);
    expect(screen.getByText("SQLite quick check passed.")).toBeInTheDocument();
    expect(screen.getByText(/no repair, install, download, job, or project write/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm/ })).not.toBeInTheDocument();
  });

  it("shows a simple read-only export preflight before queuing anything", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "This clip is technically ready for a local draft; human approval is still required for a final export. I changed nothing.",
      requiresConfirmation: false,
      exportReadiness: {
        candidateId: "clip-1", candidateTitle: "A complete joke", profileId: "profile-1", profileName: "Comedy",
        candidateStatus: "reviewing", draftReady: true, finalReady: true, blockedCount: 0, attentionCount: 0, readOnly: true,
        checks: [
          { key: "source", label: "Original video", status: "ready", detail: "Present and its quick fingerprint matches. Full SHA-256 is rechecked before rendering." },
          { key: "output", label: "Output contract", status: "ready", detail: "1080×1920 · 30 fps · H.264/AAC · CRF 19" },
          { key: "export", label: "Final export", status: "ready", detail: "Ready when you choose Export. No approval step is required." },
        ],
        message: "Draft ready.",
      },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Check export readiness" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));

    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Check export readiness for this clip", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Export preflight")).toBeInTheDocument();
    expect(screen.getByText("Ready for final export")).toBeInTheDocument();
    expect(screen.getByText("Review 3 checks · 0 blocked · 0 need attention").closest("details")).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("Review 3 checks · 0 blocked · 0 need attention"));
    expect(screen.getByText("1080×1920 · 30 fps · H.264/AAC · CRF 19")).toBeInTheDocument();
    expect(screen.getByText(/no timeline, export, job, or file created/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm/ })).not.toBeInTheDocument();
  });

  it("shows current-clip export progress and explicitly opens its validated folder", async () => {
    const exportJob = {
      id: "job-export-1", exportId: "export-1", jobId: "job-export-1", candidateId: "clip-1",
      candidateTitle: "A complete joke", profileId: "profile-1", profileName: "Comedy", isDraft: true,
      type: "export", label: "Draft export", status: "running" as const, progress: 45,
      outputPath: "C:\\outputs\\comedy\\joke.mp4",
      templateId: "template-pop", templateName: "Comic Pop",
      renderStyle: { fontFamily: "Impact", animation: "pop", format: "portrait_9_16", layout: "center", quality: 19 },
      styleSource: "export_snapshot" as const,
    };
    const base = { profileId: "profile-1", profileName: "Comedy", candidateId: "clip-1", exports: [exportJob], count: 1, readOnly: true };
    const onCommand = vi.fn()
      .mockResolvedValueOnce({ message: "Found one export.", exportStatus: { ...base, folderOpened: false }, requiresConfirmation: false })
      .mockResolvedValueOnce({ message: "Opened the local export folder.", exportStatus: { ...base, folderOpened: true, openedExportId: "export-1" }, requiresConfirmation: false });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    fireEvent.click(screen.getByRole("button", { name: "Export status" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenNthCalledWith(1, "Show export status for this clip", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Export status")).toBeInTheDocument();
    expect(screen.getByText("A complete joke")).toBeInTheDocument();
    expect(screen.getByText("Draft · running")).toBeInTheDocument();
    expect(screen.getByText("45%")).toBeInTheDocument();
    expect(screen.getByText("Comic Pop · Impact · Word pop · 9:16 · CRF 19")).toBeInTheDocument();
    expect(screen.getByText(/style comes from the queued export snapshot or immutable timeline/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Open the export folder for this clip" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenNthCalledWith(2, "Open the export folder for this clip", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Export folder opened")).toBeInTheDocument();
    expect(screen.getByText(/Opened the validated local folder/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm/ })).not.toBeInTheDocument();
  });

  it("compares saved versions of the open clip as read-only history", async () => {
    const onCommand = vi.fn().mockResolvedValue({
      message: "Compared version 1 with version 3. Found 2 change groups. I changed nothing.",
      requiresConfirmation: false,
      versionComparison: {
        candidateId: "clip-1", candidateTitle: "A complete joke", profileId: "profile-1", profileName: "Comedy",
        revisionCount: 3,
        fromVersion: { revision: 1, author: "system", reason: "Initial candidate timeline", createdAt: "2026-07-10 10:00:00" },
        toVersion: { revision: 3, author: "human_ui", reason: "Trim and captions", createdAt: "2026-07-10 10:05:00" },
        changes: [
          { kind: "timing", label: "Timing", before: "10.0s–40.0s · 30.0s", after: "8.0s–43.0s · 35.0s", details: ["Start -2.0s", "End +3.0s"] },
          { kind: "captions", label: "Caption text", before: "20 timed words", after: "20 timed words", details: ["“Chain” → “Jamie”"] },
        ],
        changeCount: 2, readOnly: true, message: "Compared versions. I changed nothing.",
      },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "What changed?" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("What changed on this clip?", false, [], "profile-1", "clip-1", undefined));
    expect(await screen.findByText("Saved version comparison")).toBeInTheDocument();
    expect(screen.getByText("Version 1 → 3")).toBeInTheDocument();
    expect(screen.getByText("Caption text")).toBeInTheDocument();
    expect(screen.getByText(/“Chain” → “Jamie”/)).toBeInTheDocument();
    expect(screen.getByText(/Read-only history/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm/ })).not.toBeInTheDocument();
  });

  it("queues the open clip as a visibly draft-only job", async () => {
    const onCommand = vi.fn().mockResolvedValue({ message: "Queued a local draft export.", draftOnly: true, job: { id: "job-draft", type: "export", label: "Draft export · A complete joke", status: "queued", progress: 0 }, requiresConfirmation: false });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Draft export current clip" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Draft queued")).toBeInTheDocument();
    expect(screen.getByText("Preview render only · final export not queued")).toBeInTheDocument();
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Queue a draft export of this clip", false, [], "profile-1", "clip-1", undefined));
  });

  it("previews and confirms a reversible page-template rollout", async () => {
    const template = { id: "template-comic", profileId: "profile-1", slug: "comic", name: "Comic Clean Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this reversible template rollout. Nothing has changed yet.",
      planId: "plan-template",
      requiresConfirmation: true,
      templateRollout: {
        phase: "preview",
        profileName: "Comedy",
        template,
        statuses: ["approved"],
        candidateCount: 3,
        statusCounts: { approved: 3 },
        alreadyApplied: 0,
        approvedReturnToReview: 3,
        changes: ["caption_style", "screen_format", "video_layout", "export_defaults"],
        preserves: ["trim", "caption_text", "line_breaks", "crop_keyframes", "cuts", "volume", "pause_choices"],
      },
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Applied Comic Clean Pop to 3 clips. 3 approved clips returned to review.",
      templateRollout: {
        phase: "applied",
        profileName: "Comedy",
        template,
        statuses: ["approved"],
        candidateCount: 3,
        statusCounts: { approved: 3 },
        alreadyApplied: 0,
        approvedReturnToReview: 3,
        changes: ["caption_style"],
        preserves: ["trim"],
        updated: 3,
        unchanged: 0,
        returnedToReview: 0,
      },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Apply selected template to page clips" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Template rollout preview")).toBeInTheDocument();
    expect(screen.getByText(/legacy-status clips will stay in the clip library/i)).toBeInTheDocument();
    expect(screen.getByText(/caption corrections/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and apply template" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-template"));
    expect(await screen.findByText("Template applied")).toBeInTheDocument();
    expect(screen.getByText("Updated")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and apply template" })).not.toBeInTheDocument();
  });

  it("scopes a template request and confirmation to only the open clip", async () => {
    const defaultTemplate = { id: "template-comic", profileId: "profile-1", slug: "comic", name: "Comic Clean Pop", config: {} };
    const template = { id: "template-story", profileId: "profile-1", slug: "story", name: "Comic Gold Story", config: {} };
    const preview = {
      phase: "preview" as const,
      scope: "current_clip" as const,
      candidateId: "clip-1",
      candidateTitle: "A complete joke",
      profileName: "Comedy",
      template,
      statuses: ["approved" as const],
      candidateCount: 1,
      statusCounts: { approved: 1 },
      alreadyApplied: 0,
      approvedReturnToReview: 1,
      changes: ["caption_style", "screen_format", "video_layout", "export_defaults"],
      preserves: ["trim", "caption_text", "line_breaks", "crop_keyframes", "cuts", "volume", "pause_choices"],
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this reversible template rollout. Nothing has changed yet.",
      planId: "plan-current-template",
      templateRollout: preview,
      requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Applied Comic Clean Pop to 1 clip.",
      templateRollout: { ...preview, phase: "applied", updated: 1, unchanged: 0, returnedToReview: 1 },
      requiresConfirmation: false,
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: "template-comic" }]} templates={[defaultTemplate, template]} />);

    expect(screen.getByRole("combobox", { name: "Agent clip template" })).toHaveValue("template-comic");
    fireEvent.change(screen.getByRole("combobox", { name: "Agent clip template" }), { target: { value: "template-story" } });
    expect(screen.getByText(/Typed and voice style requests use Comic Gold Story/)).toBeInTheDocument();
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Apply selected template to current clip" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Apply the selected template to this clip", false, [], "profile-1", "clip-1", "template-story"));
    expect(await screen.findByText("Current clip template preview")).toBeInTheDocument();
    expect(screen.getByText("A complete joke")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and apply to clip" }));

    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-current-template"));
    expect(await screen.findByText("Template applied to clip")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and apply to clip" })).not.toBeInTheDocument();
  });

  it("shows a verified current-clip template no-op without a confirm action", async () => {
    const template = { id: "template-comic", profileId: "profile-1", slug: "comic", name: "Comic Clean Pop", config: {} };
    const onCommand = vi.fn().mockResolvedValue({
      message: "A complete joke already matches Comic Clean Pop. I changed nothing.",
      requiresConfirmation: false,
      templateRollout: {
        phase: "preview", scope: "current_clip", candidateId: "clip-1", candidateTitle: "A complete joke",
        template,
        statuses: ["new"], candidateCount: 1, statusCounts: { new: 1 }, alreadyApplied: 1,
        approvedReturnToReview: 0, changes: ["caption_style"], preserves: ["trim"],
      },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={vi.fn()} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: template.id }]} templates={[template]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Apply selected template to current clip" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText(/Already matches this template/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Confirm and apply/ })).not.toBeInTheDocument();
  });

  it("previews and confirms the selected template as the future-clip page default", async () => {
    const current = { id: "template-current", profileId: "profile-1", slug: "current", name: "Comic Clean Pop", config: {} };
    const selected = { id: "template-story", profileId: "profile-1", slug: "story", name: "Comic Gold Story", config: {} };
    const change = {
      profileId: "profile-1", profileName: "Comedy", template: selected, previousTemplate: current,
      changed: true, futureClipsOnly: true, existingClipsChanged: 0,
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this page default change. Existing clips and timelines will stay unchanged.",
      planId: "plan-default", requiresConfirmation: true,
      templateDefaultChange: { ...change, phase: "preview" as const },
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Comic Gold Story is now the default for future clips. Existing clips were not changed.",
      requiresConfirmation: false,
      templateDefaultChange: { ...change, phase: "applied" as const },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: "template-current" }]} templates={[current, selected]} />);

    fireEvent.change(screen.getByRole("combobox", { name: "Agent clip template" }), { target: { value: "template-story" } });
    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Use selected template for future clips" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Use the selected template as the default for future clips", false, [], "profile-1", undefined, "template-story"));
    expect(await screen.findByText("Future clip default preview")).toBeInTheDocument();
    expect(screen.getByText("Current default")).toBeInTheDocument();
    expect(screen.getByText("Future default")).toBeInTheDocument();
    expect(screen.getByText(/Existing clips, timelines and exports stay unchanged/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm future clip default" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-default"));
    expect(await screen.findByText("Page default updated")).toBeInTheDocument();
    expect(screen.getByText("New clips will inherit this template")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm future clip default" })).not.toBeInTheDocument();
  });

  it("previews exact selected-template settings and confirms an immutable template version", async () => {
    const previous = { id: "template-comic", profileId: "profile-1", slug: "comic", name: "Comic Clean Pop", config: { captions: { font_family: "Arial Black" } } };
    const proposed = { ...previous, config: { captions: { font_family: "Impact", animation: "fade" }, output: { format: "portrait_4_5" } } };
    const update = {
      profileId: "profile-1", profileName: "Comedy", previousTemplate: previous, template: proposed,
      changes: [
        { key: "captions.font_family", label: "Font", before: "Arial Black", after: "Impact" },
        { key: "captions.animation", label: "Subtitle animation", before: "Word pop", after: "Word fade" },
        { key: "output.format", label: "Screen format", before: "Vertical 9:16", after: "Portrait 4:5" },
      ],
      changeCount: 3, changed: true, isDefault: true, affectsFutureClips: true, existingClipsChanged: 0,
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review these reusable template changes. Existing clips and timelines will stay unchanged.",
      planId: "plan-settings", requiresConfirmation: true,
      templateUpdate: { ...update, phase: "preview" as const },
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Saved 3 setting changes as template version 2.", requiresConfirmation: false,
      templateUpdate: { ...update, phase: "applied" as const, createdRevision: 2 },
    });
    render(<AgentPanel activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: "template-comic" }]} templates={[previous]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Customize selected template" }));
    expect(screen.getByLabelText("Agent command")).toHaveValue("Customize the selected template: Impact font, pop captions, 9:16 format, centre crop");
    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Customize the selected template: Impact font, fade captions, 4:5 format" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Customize the selected template: Impact font, fade captions, 4:5 format", false, [], "profile-1", undefined, "template-comic"));
    expect(await screen.findByText("Template settings preview")).toBeInTheDocument();
    expect(screen.getByText("Subtitle animation")).toBeInTheDocument();
    expect(screen.getByText("Portrait 4:5")).toBeInTheDocument();
    expect(screen.getByText(/Existing clips, timelines and exports stay unchanged/)).toBeInTheDocument();
    expect(screen.getByText(/New clips on this page will inherit/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm template changes" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-settings"));
    expect(await screen.findByText("Reusable template saved")).toBeInTheDocument();
    expect(screen.getByText("Saved as template version 2")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm template changes" })).not.toBeInTheDocument();
  });

  it("captures the current clip look as an independent reusable template", async () => {
    const pageTemplate = { id: "template-comic", profileId: "profile-1", slug: "comic", name: "Comic Clean Pop", config: {} };
    const capturedTemplate = { id: "template-green", profileId: "profile-1", slug: "podcast-green", name: "Podcast Green", config: { captions: { font_family: "Impact" } } };
    const capture = {
      candidateId: "clip-1", candidateTitle: "A complete joke", profileId: "profile-1", profileName: "Comedy",
      name: "Podcast Green", config: capturedTemplate.config, sourceRevision: 4, willCreate: true,
      existingClipChanged: false, pageDefaultChanged: false,
      settings: [
        { key: "font", label: "Font", value: "Impact · 74" },
        { key: "captions", label: "Captions", value: "Word pop · 6 words" },
        { key: "output", label: "Format", value: "Vertical 9:16 · 30 fps" },
        { key: "layout", label: "Layout", value: "Centre crop · x 0.5 · y 0.5 · 1×" },
      ],
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this independent reusable-template snapshot.", planId: "plan-capture", requiresConfirmation: true,
      templateCapture: { ...capture, phase: "preview" as const },
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Created Podcast Green as an independent reusable template.", requiresConfirmation: false,
      templateCapture: { ...capture, phase: "created" as const, willCreate: false, template: capturedTemplate, createdRevision: 1 },
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy", defaultTemplateId: "template-comic" }]} templates={[pageTemplate]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Save current clip look as template" }));
    expect(screen.getByLabelText("Agent command")).toHaveValue("Save this clip's style as a reusable template named \"New clip style\"");
    fireEvent.change(screen.getByLabelText("Agent command"), { target: { value: "Save this clip's style as a reusable template named \"Podcast Green\"" } });
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith("Save this clip's style as a reusable template named \"Podcast Green\"", false, [], "profile-1", "clip-1", "template-comic"));
    expect(await screen.findByText("Clip look capture preview")).toBeInTheDocument();
    expect(screen.getByText("A complete joke · version 4")).toBeInTheDocument();
    expect(screen.getByText("Vertical 9:16 · 30 fps")).toBeInTheDocument();
    expect(screen.getByText(/Captures presentation and export defaults only/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and create template" }));
    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-capture"));
    expect(await screen.findByText("Reusable template created")).toBeInTheDocument();
    expect(screen.getByText(/Independent template version 1/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and create template" })).not.toBeInTheDocument();
  });

  it("previews and confirms more setup and reaction as a reversible clip revision", async () => {
    const preview = {
      phase: "preview" as const, candidateId: "clip-1", candidateTitle: "A complete joke", profileName: "Comedy",
      statusBefore: "approved" as const,
      before: { start: 12, end: 42, duration: 30 }, after: { start: 10, end: 45, duration: 35 },
      setupAddedSeconds: 2, reactionAddedSeconds: 3, sourceBoundaryLimited: false, returnsToReview: true,
      preserves: ["caption_text", "crop", "cuts"],
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this reversible timing adjustment. Nothing has changed yet.",
      planId: "plan-timing", clipAdjustment: preview, requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Updated A complete joke to 35.0 seconds as a reversible agent revision.",
      clipAdjustment: { ...preview, phase: "applied", statusAfter: "reviewing", revision: 4 },
      requiresConfirmation: false,
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "More setup + reaction" }));
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Timing preview")).toBeInTheDocument();
    expect(screen.getByText("+2.0s setup")).toBeInTheDocument();
    expect(screen.getByText("+3.0s reaction")).toBeInTheDocument();
    expect(screen.getByText(/legacy-status clip will stay in the library/i)).toBeInTheDocument();
    expect(screen.getByText(/Keeps captions, line breaks, crop, cuts, volume, layout, template and export defaults/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm clip adjustment" }));

    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-timing"));
    expect(await screen.findByText("Timing updated")).toBeInTheDocument();
    expect(screen.getByText(/Reversible revision 4/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm clip adjustment" })).not.toBeInTheDocument();
  });

  it("shows evidence and confirmation boundaries for local face-aware framing", async () => {
    const preview = {
      phase: "preview" as const, candidateId: "clip-1", candidateTitle: "A complete joke", profileName: "Comedy",
      analyzerVersion: "opencv-haar-scene-v2", mediaKind: "proxy" as const, confidence: "high" as const,
      sampleCount: 100, faceSamples: 82, faceCoverage: .82, multipleFaceSamples: 12, sceneChanges: 3,
      sceneMarkers: [{ time: 12, visualDistance: .73 }, { time: 18.5, visualDistance: .64 }, { time: 24, visualDistance: .68 }],
      keyframes: [{ id: "crop-auto-1", time: 12, x: .2, y: .5, zoom: 1 }], keyframeCount: 8,
      existingKeyframeCount: 2, replacesExistingKeyframes: true, usable: true, changed: true,
      returnsToReview: true, warnings: ["Framing follows detected frontal faces; it does not identify a person or infer the active speaker."],
      preserves: ["trim", "caption_text"], readOnly: true,
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review this locally analysed crop path. Nothing has changed until you confirm it.",
      planId: "plan-crop", cropSuggestion: preview, requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Applied eight crop keyframes as a reversible revision.",
      cropSuggestion: { ...preview, phase: "applied", readOnly: false, statusAfter: "reviewing" as const, revision: 5 },
      requiresConfirmation: false,
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Suggest framing" }));
    expect(screen.getByLabelText("Agent command")).toHaveValue("Suggest a smooth face-aware crop for this clip");
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Local framing preview")).toBeInTheDocument();
    expect(screen.getByText("82%")).toBeInTheDocument();
    expect(screen.getByText("8")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Sampled camera cuts · 0:12.0 · 0:18.5 · 0:24.0")).toBeInTheDocument();
    expect(screen.getByText(/does not identify a person or infer the active speaker/)).toBeInTheDocument();
    expect(screen.getByText(/replace 2 existing crop keyframes/)).toBeInTheDocument();
    expect(screen.getByText(/legacy-status clip will stay in the library/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm suggested framing" }));

    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-crop"));
    expect(await screen.findByText("Framing revision saved")).toBeInTheDocument();
    expect(screen.getByText(/Reversible revision 5/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm suggested framing" })).not.toBeInTheDocument();
  });

  it("shows conservative dead-air evidence before saving reversible cuts", async () => {
    const preview = {
      phase: "preview" as const, candidateId: "clip-1", candidateTitle: "A complete joke", profileName: "Comedy",
      analyzerVersion: "waveform-transcript-silence-v1", existingCutCount: 1, newCutCount: 2,
      examinedGapCount: 5, audibleGapCount: 3, removedSeconds: 1.4, durationBefore: 32, durationAfter: 30.6,
      newCuts: [{ id: "cut-auto-1", start: 12.2, end: 12.9, source: "agent" as const }],
      usable: true, changed: true, returnsToReview: true,
      warnings: ["Only low-energy gaps between timed transcript words are proposed; speech and audible reactions are preserved."],
      preserves: ["trim", "caption_text"], readOnly: true,
    };
    const onCommand = vi.fn().mockResolvedValue({
      message: "Review these locally verified low-energy pause cuts.",
      planId: "plan-silence", deadAirSuggestion: preview, requiresConfirmation: true,
    });
    const onConfirmPlan = vi.fn().mockResolvedValue({
      message: "Applied two low-energy pause cuts.",
      deadAirSuggestion: { ...preview, phase: "applied", readOnly: false, statusAfter: "reviewing" as const, revision: 6 },
      requiresConfirmation: false,
    });
    render(<AgentPanel activeCandidateId="clip-1" activeProfileId="profile-1" ollamaAvailable={false} onClose={vi.fn()} onCommand={onCommand} onConfirmPlan={onConfirmPlan} open profiles={[{ id: "profile-1", name: "Comedy" }]} />);

    openMoreCommands();
    fireEvent.click(screen.getByRole("button", { name: "Suggest dead-air cuts" }));
    expect(screen.getByLabelText("Agent command")).toHaveValue("Remove dead air from this clip while preserving audible reactions");
    fireEvent.click(screen.getByRole("button", { name: "Send command" }));
    expect(await screen.findByText("Local silence preview")).toBeInTheDocument();
    expect(screen.getByText("1.4s")).toBeInTheDocument();
    expect(screen.getByText("30.6s")).toBeInTheDocument();
    expect(screen.getByText(/preserved 3 audible gaps/)).toBeInTheDocument();
    expect(screen.getByText(/Keeps 1 existing cut/)).toBeInTheDocument();
    expect(screen.getByText(/legacy-status clip will stay in the library/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm dead-air cuts" }));

    await waitFor(() => expect(onConfirmPlan).toHaveBeenCalledWith("plan-silence"));
    expect(await screen.findByText("Pause revision saved")).toBeInTheDocument();
    expect(screen.getByText(/Reversible revision 6/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm dead-air cuts" })).not.toBeInTheDocument();
  });
});
