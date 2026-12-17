import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { ClipTemplate, Profile } from "../types";
import { AiTemplateBuilderModal } from "./AiTemplateBuilderModal";

const PROFILES: Profile[] = [
  { id: "show-pod", name: "Podcast Clips", defaultTemplateId: "tpl-1" },
  { id: "show-comedy", name: "Stand-up Clips", defaultTemplateId: "tpl-2" },
];

const GENERATED_DRAFT = {
  templateName: "Neon Pink Podcast",
  showNameSuggestion: "Podcast",
  summary: "Bold uppercase white captions with neon pink karaoke highlight and 50/50 split screen.",
  observations: ["9:16 vertical · 30 fps", "Bold sans-serif uppercase captions at 72% height"],
  fontMatchNote: "",
  templateConfig: {
    output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
    captions: {
      font_family: "Arial Black",
      font_size: 68,
      primary_color: "#FFFFFF",
      highlight_color: "#FF5FA2",
      outline_color: "#000000",
      outline_width: 6,
      vertical_position: 72,
      uppercase: true,
      max_words_per_card: 3,
      animation: "highlight",
      animation_duration_ms: 120,
      animation_intensity: 1.1,
    },
    layout: { mode: "split_50_50", allowed_modes: ["split_50_50", "center"], x: 0.5, y: 0.5, zoom: 1 },
    export: { quality_crf: 19, folder_template: "{profile}/{source}", filename_template: "{candidate}.mp4" },
  },
  aiClipping: { maxClipSeconds: 45, aiInstructions: "Prefer punchy banter." },
  modelUsed: "claude-sonnet",
  providerUsed: "claude",
  previewBackdropUrl: "/api/templates/ai-references/ref-111111111111/preview",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AiTemplateBuilderModal", () => {
  it("uploads an example screenshot, generates a template, refines it, and saves", async () => {
    const uploadSpy = vi.spyOn(api, "uploadAiTemplateReference").mockResolvedValue({
      id: "ref-111111111111",
      filename: "example_reel.png",
      kind: "image",
      width: 1080,
      height: 1920,
      fps: null,
      duration: null,
      frameCount: 1,
      previewUrl: "/api/templates/ai-references/ref-111111111111/preview",
    });
    const genSpy = vi.spyOn(api, "generateAiTemplate")
      .mockResolvedValueOnce(GENERATED_DRAFT)
      .mockResolvedValueOnce({
        ...GENERATED_DRAFT,
        templateName: "Neon Pink Podcast Big",
        templateConfig: {
          ...GENERATED_DRAFT.templateConfig,
          captions: { ...GENERATED_DRAFT.templateConfig.captions, font_size: 80 },
        },
      });
    const savedTemplate: ClipTemplate = {
      id: "tpl-ai-1",
      profileId: "show-pod",
      slug: "neon-pink-podcast-big",
      name: "Neon Pink Podcast Big",
      config: GENERATED_DRAFT.templateConfig,
    };
    const createTplSpy = vi.spyOn(api, "createTemplate").mockResolvedValue(savedTemplate);
    const updateProfileCfgSpy = vi.spyOn(api, "updateProfileConfig").mockResolvedValue(PROFILES[0]);
    const onCreated = vi.fn();

    render(
      <AiTemplateBuilderModal
        initialProfileId="show-pod"
        onClose={vi.fn()}
        onCreated={onCreated}
        profiles={PROFILES}
      />,
    );

    const fileInput = screen.getByLabelText("Upload example screenshots or reels");
    const file = new File(["fake-png"], "example_reel.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(uploadSpy).toHaveBeenCalledWith(file));
    expect(await screen.findByText("example_reel.png")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Analyse examples & build template/i }));
    expect(await screen.findByText(/Bold uppercase white captions/i)).toBeInTheDocument();
    expect(screen.getByDisplayValue("Neon Pink Podcast")).toBeInTheDocument();

    // Refine the generated draft
    fireEvent.change(screen.getByLabelText("Ask AI to refine this template"), { target: { value: "Make text bigger" } });
    fireEvent.click(screen.getByRole("button", { name: /^Refine$/i }));
    await waitFor(() => expect(genSpy).toHaveBeenCalledTimes(2));
    expect(await screen.findByDisplayValue("Neon Pink Podcast Big")).toBeInTheDocument();

    // Save & open in Brand Studio
    fireEvent.click(screen.getByRole("button", { name: /Save & open in Brand Studio/i }));
    await waitFor(() => expect(createTplSpy).toHaveBeenCalledWith("show-pod", "Neon Pink Podcast Big", expect.any(Object), true));
    expect(updateProfileCfgSpy).toHaveBeenCalledWith("show-pod", expect.objectContaining({
      max_clip_seconds: 45,
      ai_instructions: "Prefer punchy banter.",
    }));
    expect(onCreated).toHaveBeenCalledWith(savedTemplate, expect.objectContaining({ id: "show-pod" }), GENERATED_DRAFT.aiClipping);
  });
});
