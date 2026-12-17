import { afterEach, describe, expect, it, vi } from "vitest";
import { api, normalizeBootstrap, normalizeCandidateDetail, normalizeSourceDetails } from "./api";

afterEach(() => vi.unstubAllGlobals());

describe("API normalization", () => {
  it("requests video duration from the bounded media endpoint with one API prefix", async () => {
    const fetchMock=vi.fn().mockResolvedValue({ok:true,headers:{get:()=>"application/json"},json:async()=>({duration_seconds:2.4})});
    vi.stubGlobal("fetch",fetchMock);
    expect(await api.editorVideoDuration("C:\\media\\cow video.mp4")).toBe(2.4);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/editor-media/cow%20video.mp4/metadata");
  });
  it("keeps original B-roll video lengths after save and reopening", () => {
    const detail=normalizeCandidateDetail({id:"clip",start:0,end:10,timeline:{clip_start:0,clip_end:10,overlays:[{id:"v",asset:"cow.mp4",start:1,end:5,asset_start:2,asset_duration:6}]}});
    expect(detail.timeline.overlays![0]).toMatchObject({asset_duration:6,asset_start:2});
    expect(normalizeCandidateDetail({id:"clip",start:0,end:10,timeline:JSON.parse(JSON.stringify(detail.timeline))}).timeline.overlays![0].asset_duration).toBe(6);
  });
  it("preserves slide-left animation on reopening", () => {
    expect(normalizeCandidateDetail({id:"clip",start:0,end:2,timeline:{clip_start:0,clip_end:2,captions:{style:{animation:"slide_left"}}}}).timeline.captions.style.animation).toBe("slide_left");
  });
  it("retains saved chunk caption positions, motion and zoom when reopening", () => {
    const timeline = { clip_start: 0, clip_end: 4, camera_scenes: [
      {id:"a",start:0,end:2,crop:{x:.5,y:.5,zoom:1},caption_position:0,fit_crop:{x:.2,y:.4,zoom:1.3},motion_enabled:false,slow_zoom:{enabled:true,amount:1.3,x:.2,y:.4,target:"secondary"}},
      {id:"b",start:2,end:4,crop:{x:.5,y:.5,zoom:1},caption_position:83.25},
    ], text_overlays:[{id:"title",text:"Hello",start:0,end:4,x:12,y:20,style:{outlineWidth:6}}] };
    const loaded = normalizeCandidateDetail({id:"clip",start:0,end:4,timeline});
    expect(loaded.timeline.camera_scenes![0]).toMatchObject(timeline.camera_scenes[0]);
    expect(loaded.timeline.camera_scenes![1].caption_position).toBe(83.25);
    expect(loaded.timeline.text_overlays![0].style.outlineWidth).toBe(6);
    const reopened = normalizeCandidateDetail({id:"clip",start:0,end:4,timeline:JSON.parse(JSON.stringify(loaded.timeline))});
    expect(reopened.timeline.camera_scenes).toEqual(loaded.timeline.camera_scenes);
  });
  it("does not resurrect intentionally empty captions when loading a clip", () => {
    const detail = normalizeCandidateDetail({ id: "clip", start: 1, end: 3, words: [{ id: "old", text: "hidden", start: 1, end: 2 }], timeline: { clip_start: 1, clip_end: 3, captions: { words: [] } } });
    expect(detail.timeline.captions.words).toEqual([]);
  });

  it("loads polished script words rather than the stale source recognizer wording", () => {
    const word = { id: "polish-1", text: "Karin", originalText: "Karin", start: 1, end: 2, lineBreakAfter: false };
    const detail = normalizeCandidateDetail({ id: "clip", start: 1, end: 3, words: [{ id: "old", text: "Carin", start: 1, end: 2 }], timeline: { clip_start: 1, clip_end: 3, captions: { words: [word], scriptWords: [word] } } });
    expect(detail.words.map(w => w.text)).toEqual(["Karin"]);
    expect(detail.timeline.captions.scriptWords?.[0].id).toBe("polish-1");
  });
  it("loads current export folders and sends the selected folder with export", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        root: "C:\\exports",
        destinations: [
          { id: "interviews", name: "interviews", path: "C:\\exports\\interviews" },
          { id: "travel", name: "travel", path: "C:\\exports\\travel" },
        ],
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        export: { id: "export-1", job_id: "job-1", status: "queued", output_path: "C:\\exports\\interviews\\clip.mp4" },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.exportDestinations()).resolves.toEqual({
      root: "C:\\exports",
      destinations: [
        { id: "interviews", name: "interviews", path: "C:\\exports\\interviews" },
        { id: "travel", name: "travel", path: "C:\\exports\\travel" },
      ],
    });
    await expect(api.exportCandidate("clip-1", undefined, "interviews")).resolves.toMatchObject({
      exportId: "export-1", outputPath: "C:\\exports\\interviews\\clip.mp4",
    });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/export-destinations", expect.any(Object));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/candidates/clip-1/export", expect.objectContaining({
      method: "POST", body: JSON.stringify({ destination: "interviews" }),
    }));
  });

  it("sends the original widescreen export variant without editing the timeline", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ export: { id: "wide", status: "queued" } }) });
    vi.stubGlobal("fetch", fetchMock);
    await api.exportCandidate("clip", undefined, "travel", "original_16_9");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("/api/candidates/clip/export", expect.objectContaining({ body: JSON.stringify({ destination: "travel", variant: "original_16_9" }) }));
  });

  it("normalizes the local royalty-free music catalogue", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => [{
        id: "quiet-focus", name: "Quiet Focus", kind: "audio", asset: "C:\\music\\quiet.wav", url: "/api/music/music-quiet.wav",
        size_bytes: 1200, duration_seconds: 16, category: "Ambient", mood: "Soft and thoughtful", bpm: 76, color: "#53b9d9",
      }],
    })));
    await expect(api.musicCatalog()).resolves.toEqual([expect.objectContaining({
      id: "quiet-focus", category: "Ambient", mood: "Soft and thoughtful", bpm: 76,
      durationSeconds: 16, url: "/api/music/music-quiet.wav",
    })]);
  });

  it("persists the last active page through the typed preference route", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ active_profile_id: "profile-stories", remembered: true }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.rememberActiveProfile("profile-stories")).resolves.toEqual({
      activeProfileId: "profile-stories", remembered: true,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/preferences/active-profile", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ profile_id: "profile-stories" }),
    }));
  });

  it("persists the last opened project through the typed preference route", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ active_source_id: "source-last", remembered: true }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.rememberActiveSource("source-last")).resolves.toEqual({
      activeSourceId: "source-last", remembered: true,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/preferences/active-source", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ source_id: "source-last" }),
    }));
  });

  it("loads and saves a page-specific local Agent draft", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true, headers: { get: () => "application/json" },
        json: async () => ({ profile_id: "profile-comic", text: "Finish this thought", updated_at: "2026-07-16 16:00:00" }),
      })
      .mockResolvedValueOnce({
        ok: true, headers: { get: () => "application/json" },
        json: async () => ({ profile_id: "profile-comic", text: "Edited thought", remembered: true }),
      });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.agentDraft("profile-comic")).resolves.toEqual({
      profileId: "profile-comic", text: "Finish this thought", updatedAt: "2026-07-16 16:00:00",
    });
    await expect(api.rememberAgentDraft("profile-comic", "Edited thought")).resolves.toEqual({
      profileId: "profile-comic", text: "Edited thought", remembered: true,
    });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/preferences/agent-draft?profile_id=profile-comic", expect.any(Object));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/preferences/agent-draft", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ profile_id: "profile-comic", text: "Edited thought" }),
    }));
  });

  it("loads and saves the last Agent template selected for a page", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true, headers: { get: () => "application/json" },
        json: async () => ({ profile_id: "profile-comic", template_id: "template-pop", updated_at: "2026-07-16 16:30:00" }),
      })
      .mockResolvedValueOnce({
        ok: true, headers: { get: () => "application/json" },
        json: async () => ({ profile_id: "profile-comic", template_id: "template-clean", remembered: true }),
      });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.agentTemplatePreference("profile-comic")).resolves.toEqual({
      profileId: "profile-comic", templateId: "template-pop", updatedAt: "2026-07-16 16:30:00",
    });
    await expect(api.rememberAgentTemplate("profile-comic", "template-clean")).resolves.toEqual({
      profileId: "profile-comic", templateId: "template-clean", remembered: true,
    });
    expect(fetchMock).toHaveBeenNthCalledWith(1,
      "/api/preferences/agent-template?profile_id=profile-comic", expect.any(Object));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/preferences/agent-template", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ profile_id: "profile-comic", template_id: "template-clean" }),
    }));
  });

  it("reports and force-refreshes the exact local intelligence boundary", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({
        default_planner: "deterministic", deterministic_tools_active: true,
        candidate_ranking: { engine: "transparent deterministic page rules", uses_language_model: false },
        ollama: { detected: true, available: true, model: "qwen3:14b", reason: null, opt_in_per_request: true, role: "structured command interpretation only" },
        transcription: { engine: "faster-whisper", model: "small.en", device_preference: "cuda", local_only: true },
        privacy: "local_only",
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.agentStatus(true)).resolves.toEqual({
      defaultPlanner: "deterministic", deterministicToolsActive: true,
      candidateRanking: { engine: "transparent deterministic page rules", usesLanguageModel: false },
      ollama: { detected: true, available: true, model: "qwen3:14b", reason: undefined, optInPerRequest: true, role: "structured command interpretation only" },
      transcription: { engine: "faster-whisper", model: "small.en", devicePreference: "cuda", localOnly: true },
      privacy: "local_only",
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/agent/status?refresh=true", expect.any(Object));
  });

  it("normalizes recovered confirmation plans and dismisses them through explicit routes", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true, headers: { get: () => "application/json" },
        json: async () => ([{
          plan_id: "plan-recovered", request_text: "Apply Comic Pop", created_at: "2026-07-16 14:00:00",
          message: "Recovered your recent plan: Apply Comic Pop", recovered: true, requires_confirmation: true,
          template_rollout: { phase: "preview", template: { id: "template-pop", profile_id: "comic", slug: "pop", name: "Comic Pop", config: {} }, statuses: ["new"], candidate_count: 3, status_counts: { new: 3 }, already_applied: 0, approved_return_to_review: 0, changes: ["caption_style"], preserves: ["trim"] },
        }]),
      })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ plan_id: "plan-recovered", status: "cancelled", dismissed: true }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.pendingAgentPlans("comic")).resolves.toMatchObject([{
      planId: "plan-recovered", recovered: true, recoveredRequest: "Apply Comic Pop",
      recoveredAt: "2026-07-16 14:00:00", requiresConfirmation: true,
      templateRollout: { phase: "preview", candidateCount: 3, template: { name: "Comic Pop" } },
    }]);
    await expect(api.dismissAgentPlan("plan-recovered")).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/agent/plans/pending?profile_id=comic&limit=10");
    expect(fetchMock.mock.calls[1]).toEqual(["/api/agent/plans/plan-recovered/dismiss", expect.objectContaining({ method: "POST" })]);
  });

  it("normalizes the complete read-only visual summary for page starter styles", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ([{
        id: "stories-gold-story", name: "Gold Story", description: "Lore and dialogue.", accent: "#D7B45A", template_name: "Stories — Gold Story",
        summary: { font: "Georgia", font_size: 70, animation: "fade", format: "portrait_9_16", layout: "center", quality: 19, primary_color: "#FFF7DD", highlight_color: "#D7B45A", outline_color: "#17120A", uppercase: false, vertical_position: 76 },
      }]),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.profilePresets()).resolves.toMatchObject([{ templateName: "Stories — Gold Story", summary: { font: "Georgia", fontSize: 70, primaryColor: "#FFF7DD", highlightColor: "#D7B45A", outlineColor: "#17120A", uppercase: false, verticalPosition: 76 } }]);
    expect(fetchMock).toHaveBeenCalledWith("/api/profile-presets", { headers: {} });
  });

  it("checks duplicate file contents without importing and can deliberately reprocess an existing source", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ duplicate: true, sha256: "abc123", source_id: "source-1", source: { id: "source-1", filename: "episode.mp4", duration: 90 } }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "job-1", source_id: "source-1", kind: "process_source", status: "queued", progress: 0 }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.checkDuplicateSource("C:\\Media\\episode.mp4")).resolves.toMatchObject({ duplicate: true, sha256: "abc123", sourceId: "source-1", source: { id: "source-1", name: "episode.mp4" } });
    await expect(api.processSource("source-1", "comic")).resolves.toMatchObject({ id: "job-1", sourceId: "source-1", status: "queued" });
    expect(fetchMock.mock.calls[0]).toEqual(["/api/sources/check-duplicate", expect.objectContaining({ method: "POST", body: JSON.stringify({ path: "C:\\Media\\episode.mp4" }) })]);
    expect(fetchMock.mock.calls[1]).toEqual(["/api/sources/source-1/process", expect.objectContaining({ method: "POST", body: JSON.stringify({ profile_id: "comic" }) })]);
    expect(fetchMock.mock.calls.some((call) => call[0] === "/api/sources/import")).toBe(false);
  });

  it("queues an existing source for a full Codex Auto Clip pass", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ id: "job-codex", source_id: "source-1", kind: "process_source", target_stage: "codex_auto_clip", status: "queued", progress: 0 }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.autoClipSource("source-1", "comic", "template-comic")).resolves.toMatchObject({
      id: "job-codex", sourceId: "source-1", targetStage: "codex_auto_clip",
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/sources/source-1/auto-clip", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ profile_id: "comic", template_id: "template-comic" }),
    }));
  });

  it("relinks a moved original through the hash-verified source route", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true, headers: { get: () => "application/json" }, json: async () => ({
        source: { id: "source-1", filename: "episode.mp4", original_path: "D:\\Archive\\episode.mp4", duration: 90 },
        previous_path: "C:\\Media\\episode.mp4", new_path: "D:\\Archive\\episode.mp4", sha256: "abc123",
        changed: true, project_data_changed: false,
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.relinkSource("source-1", "D:\\Archive\\episode.mp4")).resolves.toMatchObject({
      source: { id: "source-1", name: "episode.mp4", path: "D:\\Archive\\episode.mp4" },
      previousPath: "C:\\Media\\episode.mp4", newPath: "D:\\Archive\\episode.mp4", sha256: "abc123",
      changed: true, projectDataChanged: false,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/sources/source-1/relink", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ path: "D:\\Archive\\episode.mp4" }),
    }));
  });

  it("keeps proxy, transcription, and full analysis as distinct typed jobs", async () => {
    const response = (target: string) => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: `job-${target}`, kind: "process_source", status: "queued", progress: 0, target_stage: target }) });
    const fetchMock = vi.fn().mockResolvedValueOnce(response("proxy")).mockResolvedValueOnce(response("transcript")).mockResolvedValueOnce(response("candidates"));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.createSourceProxy("source one")).resolves.toMatchObject({ id: "job-proxy", targetStage: "proxy" });
    await expect(api.transcribeSource("source one", "profile-stories")).resolves.toMatchObject({ id: "job-transcript", targetStage: "transcript" });
    await expect(api.analyzeSource("source one", "profile-stories")).resolves.toMatchObject({ id: "job-candidates", targetStage: "candidates" });
    expect(fetchMock.mock.calls).toEqual([
      ["/api/sources/source%20one/proxy", expect.objectContaining({ method: "POST" })],
      ["/api/sources/source%20one/transcribe", expect.objectContaining({ method: "POST", body: JSON.stringify({ profile_id: "profile-stories" }) })],
      ["/api/sources/source%20one/analyze", expect.objectContaining({ method: "POST", body: JSON.stringify({ profile_id: "profile-stories" }) })],
    ]);
  });

  it("starts a caption-only clip import and keeps the completed candidate handoff", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({
        source: { id: "source-caption", filename: "finished-reel.mp4", duration_ms: 32000, width: 1080, height: 1920 },
        job: { id: "job-caption", kind: "process_source", status: "completed", progress: 1, target_stage: "caption_clip", candidate_id: "clip-caption" },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.importCaptionClip("C:\\Media\\finished-reel.mp4", "profile-field", "template-green")).resolves.toMatchObject({
      source: { id: "source-caption", name: "finished-reel.mp4" },
      job: { id: "job-caption", targetStage: "caption_clip", candidateId: "clip-caption", progress: 100 },
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/sources/import-caption-clip", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ path: "C:\\Media\\finished-reel.mp4", profile_id: "profile-field", template_id: "template-green" }),
    }));
  });

  it("starts an auto-reframe import and keeps the completed candidate handoff", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({
        source: { id: "source-auto", filename: "finished-wide.mp4", duration_ms: 18000, width: 1920, height: 1080 },
        job: { id: "job-auto", kind: "process_source", status: "completed", progress: 1, target_stage: "auto_reframe", candidate_id: "clip-auto" },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.importAutoReframeClip("C:\\Media\\finished-wide.mp4", "profile-field", "template-green")).resolves.toMatchObject({
      source: { id: "source-auto", name: "finished-wide.mp4" },
      job: { id: "job-auto", targetStage: "auto_reframe", candidateId: "clip-auto", progress: 100 },
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/sources/import-auto-reframe", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ path: "C:\\Media\\finished-wide.mp4", profile_id: "profile-field", template_id: "template-green" }),
    }));
  });

  it("normalizes a read-only saved-template comparison", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      left: { id: "comic", name: "Comic Pop", profile_id: "page-comic", profile_name: "Comedy", is_default: true, archived: false },
      right: { id: "stories", name: "Gold Story", profile_id: "page-stories", profile_name: "Stories", is_default: true, archived: false },
      same: false, difference_count: 2, read_only: true, message: "Nothing changed.",
      changes: [
        { key: "captions.font_family", section: "captions", label: "Font", left: "Impact", right: "Georgia" },
        { key: "output.format", section: "output", label: "Screen format", left: "Vertical 9:16", right: "Square 1:1" },
      ],
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.compareTemplates("comic", "stories")).resolves.toMatchObject({
      left: { profileId: "page-comic", isDefault: true }, right: { profileName: "Stories" },
      differenceCount: 2, readOnly: true, changes: [{ section: "captions", left: "Impact", right: "Georgia" }, expect.anything()],
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/templates/comic/compare/stories", { headers: {} });
  });

  it("normalizes exact read-only template usage", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      profile: { id: "comic/page", name: "Comedy" }, read_only: true,
      templates: [{ template_id: "comic pop", name: "Comic Pop", archived: false, is_default: true, effective_clip_count: 7, assigned_only_count: 2, saved_timeline_count: 5, status_counts: { new: 2, reviewing: 1, approved: 3, rejected: 0, exported: 1 } }],
      totals: { candidate_count: 8, assigned_only_count: 3, saved_timeline_count: 5, unassigned_count: 1, unknown_reference_count: 0 },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.templateUsage("comic/page", "comic pop")).resolves.toMatchObject({
      readOnly: true, templates: [{ templateId: "comic pop", effectiveClipCount: 7, savedTimelineCount: 5, statusCounts: { approved: 3 } }],
      totals: { candidateCount: 8, unassignedCount: 1 },
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic%2Fpage/template-usage?template_id=comic+pop", { headers: {} });
  });

  it("normalizes a real synthetic template-render verification", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      template_id: "pop", template_name: "Comic Pop", profile_id: "comic", archived: false,
      fingerprint: "a".repeat(64), contract_version: 1, verified: true, cached: false, verified_at: "2026-07-12T20:00:00Z",
      font: { requested: "Arial Black", installed_in_windows: true, renderer_selected: "Arial-Black" },
      presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, video_codec: "h264", audio_codec: "aac" },
      checks: [{ key: "dimensions", label: "Output dimensions match", passed: true, detail: "1080×1920" }],
      personal_media_used: false, project_data_changed: false, message: "Passed.",
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.verifyTemplateRender("pop")).resolves.toMatchObject({
      templateId: "pop", verified: true, font: { installedInWindows: true, rendererSelected: "Arial-Black" },
      presentation: { width: 1080, videoCodec: "h264" }, personalMediaUsed: false, projectDataChanged: false,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/templates/pop/verify-render", expect.objectContaining({ method: "POST" }));
    expect(api.templateVerificationFrameUrl("pop", "a".repeat(64))).toBe(`/api/templates/pop/verification-frame?fingerprint=${"a".repeat(64)}`);
    expect(api.templateVerificationVideoUrl("pop", "a".repeat(64))).toBe(`/api/templates/pop/verification-video?fingerprint=${"a".repeat(64)}`);
  });

  it("loads current page verification evidence without rerendering", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      profile: { id: "comic", name: "Comedy" }, verified_count: 1, read_only: true,
      verifications: [{ template_id: "pop", template_name: "Comic Pop", profile_id: "comic", archived: false, fingerprint: "e".repeat(64), contract_version: 1, verified: true, cached: true, verified_at: "2026-07-12T20:00:00Z", font: { requested: "Arial Black", installed_in_windows: true, renderer_selected: "Arial-Black" }, presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, video_codec: "h264", audio_codec: "aac" }, checks: [], personal_media_used: false, project_data_changed: false, message: "Passed." }],
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.templateVerifications("comic")).resolves.toMatchObject([{ templateId: "pop", verified: true, cached: true }]);
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/template-verifications", { headers: {} });
    expect((fetchMock.mock.calls as unknown[][]).some((call) => (call[1] as RequestInit | undefined)?.method === "POST")).toBe(false);
  });

  it("normalizes synthetic template verification returned by the Agent", async () => {
    const verification = {
      template_id: "pop", template_name: "Comic Pop", profile_id: "comic", archived: false, fingerprint: "c".repeat(64),
      contract_version: 1, verified: true, cached: true, verified_at: "2026-07-12T20:00:00Z",
      font: { requested: "Arial Black", installed_in_windows: true },
      presentation: { animation: "pop", format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", quality: 19, video_codec: "h264", audio_codec: "aac" },
      checks: [{ key: "captions", label: "Timed ASS captions generated", passed: true, detail: "yes" }],
      personal_media_used: false, project_data_changed: false, message: "Passed.",
    };
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ message: "Passed.", template_verification: verification, requires_confirmation: false }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.agentCommand("Test selected template render", false, [], "comic", undefined, "pop")).resolves.toMatchObject({
      requiresConfirmation: false, templateVerification: { templateId: "pop", verified: true, cached: true, personalMediaUsed: false },
    });
  });

  it("normalizes template usage returned by the typed or voice Agent", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      message: "7 clips currently reference Comic Pop. I changed nothing.", requires_confirmation: false,
      template_usage: { profile: { id: "comic", name: "Comedy" }, read_only: true, templates: [{ template_id: "pop", name: "Comic Pop", archived: false, is_default: true, effective_clip_count: 7, assigned_only_count: 2, saved_timeline_count: 5, status_counts: { new: 2, reviewing: 1, approved: 3, rejected: 0, exported: 1 } }], totals: { candidate_count: 7, assigned_only_count: 2, saved_timeline_count: 5, unassigned_count: 0, unknown_reference_count: 0 } },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.agentCommand("How many clips use this template?", false, [], "comic", undefined, "pop")).resolves.toMatchObject({
      requiresConfirmation: false, templateUsage: { readOnly: true, templates: [{ templateId: "pop", effectiveClipCount: 7 }] },
    });
  });

  it("normalizes a canonical template comparison returned by the Agent", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      message: "Found 2 saved setting differences. Nothing was changed.", requires_confirmation: false,
      template_comparison: { left: { id: "variant", name: "Variant", profile_id: "comic", profile_name: "Comedy", is_default: false, archived: false }, right: { id: "default", name: "Clean Pop", profile_id: "comic", profile_name: "Comedy", is_default: true, archived: false }, same: false, difference_count: 2, read_only: true, changes: [{ key: "captions.font_family", section: "captions", label: "Font", left: "Georgia", right: "Impact" }, { key: "output.format", section: "output", label: "Screen format", left: "Square 1:1", right: "Vertical 9:16" }] },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.agentCommand("Compare selected with default", false, [], "comic", undefined, "variant")).resolves.toMatchObject({
      requiresConfirmation: false, templateComparison: { differenceCount: 2, readOnly: true, right: { isDefault: true }, changes: [{ left: "Georgia", right: "Impact" }, expect.anything()] },
    });
  });

  it("normalizes immutable template history returned by the Agent", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      message: "Comic Pop has 2 saved versions. I changed nothing.", requires_confirmation: false,
      template_history: { template_id: "pop", template_name: "Comic Pop", profile_id: "comic", profile_name: "Comedy", count: 2, read_only: true, versions: [{ id: "v1", template_id: "pop", revision: 1, name: "Comic Pop", config: {}, actor: "system", reason: "Initial", created_at: "2026-07-10 10:00:00", is_current: false, changes: ["Initial saved template"] }, { id: "v2", template_id: "pop", revision: 2, name: "Comic Pop", config: {}, actor: "human_ui", reason: "Updated captions", created_at: "2026-07-11 10:00:00", is_current: true, changes: ["Captions & motion"] }] },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.agentCommand("Show template history", false, [], "comic", undefined, "pop")).resolves.toMatchObject({
      requiresConfirmation: false, templateHistory: { templateId: "pop", count: 2, readOnly: true, versions: [{ revision: 1, isCurrent: false }, { revision: 2, isCurrent: true }] },
    });
  });

  it("accepts the backend snake_case bootstrap contract", () => {
    const result = normalizeBootstrap({
      api_version: "1",
      active_profile_id: "comic",
      active_source_id: "source-1",
      profiles: [{ id: "comic", name: "Comedy", caption_theme: "comedy" }],
      templates: [{ id: "template-comic", profile_id: "comic", slug: "clean-pop", name: "Clean Pop", config: {} }],
      sources: [{ id: "source-1", filename: "episode.mp4", duration: 1800 }],
      candidates: [{
        id: "clip-1",
        source_id: "source-1",
        source_name: "episode.mp4",
        template_id: "template-comic",
        template_name: "Clean Pop",
        title: "The roast",
        start: 40,
        end: 82,
        transcript_excerpt: "A self-contained exchange",
        overall_score: 0.91,
        status: "new",
        overlap_group_id: "clip-1",
        overlap_group_size: 3,
        overlap_primary: true,
        prior_use_count: 1,
        prior_use_matches: [{ candidate_id: "clip-old", title: "Earlier clip", source_id: "source-old", source_name: "old.mp4", status: "exported", match_basis: "exported", similarity: 94 }],
        warnings: ["May need more setup", "Check the ending"],
      }],
      jobs: [{ id: "job-1", profile_id: "comic", kind: "process_source", stage: "Transcribing", status: "running", progress: 0.38 }],
      batches: [{ id: "batch-1", name: "Two sources", profile_id: "comic", status: "paused", progress: .5, source_count: 2, completed_count: 1, created_by: "agent", items: [{ processing_job_id: "job-1", source_id: "source-1", filename: "episode.mp4", status: "completed", progress: 1 }] }],
      exports: [{ id: "export-1", job_id: "job-export-1", candidate_id: "clip-1", type: "export", label: "Final export", status: "completed", progress: 1, output_path: "C:\\outputs\\clip.mp4" }],
      notifications: [{ id: "notification-1", kind: "job", severity: "success", title: "Complete", message: "Ready", action_view: "activity", read: false }],
      unread_notifications: 1,
      capabilities: { ollama_available: true },
    });

    expect(result.activeProfileId).toBe("comic");
    expect(result.activeSourceId).toBe("source-1");
    expect(result.templates[0]).toMatchObject({ id: "template-comic", profileId: "comic", name: "Clean Pop" });
    expect(result.sources[0].mediaUrl).toContain("/api/sources/source-1/media");
    expect(result.candidates[0]).toMatchObject({ transcriptPreview: "A self-contained exchange", duration: 42, templateId: "template-comic", templateName: "Clean Pop", overlapGroupId: "clip-1", overlapGroupSize: 3, overlapPrimary: true, priorUseCount: 1, priorUseMatches: [{ candidateId: "clip-old", matchBasis: "exported", similarity: 94 }] });
    expect(result.candidates[0].warnings).toEqual(["May need more setup", "Check the ending"]);
    expect(result.candidates[0].scores.overall).toBe(91);
    expect(result.jobs[0]).toMatchObject({ profileId: "comic", progress: 38 });
    expect(result.batches[0]).toMatchObject({ id: "batch-1", profileId: "comic", status: "paused", progress: 50, sourceCount: 2, completedCount: 1, createdBy: "agent" });
    expect(result.exports[0]).toMatchObject({ id: "job-export-1", jobId: "job-export-1", exportId: "export-1", outputPath: "C:\\outputs\\clip.mp4" });
    expect(result.capabilities.ollamaAvailable).toBe(true);
    expect(result.notifications[0]).toMatchObject({ id: "notification-1", actionView: "activity", read: false });
    expect(result.unreadNotifications).toBe(1);
  });

  it("normalizes candidate words, captions, and camelCase timeline variants", () => {
    const result = normalizeCandidateDetail({ data: {
      candidate_id: "clip-2",
      source_id: "source-2",
      title: "A story",
      start_time: 12,
      end_time: 20,
      proxy_url: "/media/proxy.mp4",
      timeline_revision: 14,
      source: { id: "source-2", name: "episode.mp4", fps: 29.97 },
      transcript: { words: [{ word_id: "w1", word: "Jamie", start_time: 12, end_time: 12.4 }] },
      edit_timeline: {
        clipStart: 12,
        clipEnd: 20,
        tagStart: 13,
        tagEnd: 19,
        layout: "top-bottom",
        crop: { x: 0.4, y: 0.6, zoom: 1.2 },
        cameraScenes: [
          { id: "scene-1", start: 12, end: 16, layout: "background", crop: { x: .2, y: .5, zoom: 1 }, keyframes: [{ id: "move-1", time: 13, x: .3, y: .5, zoom: 1 }], source: "detected" },
          { id: "scene-2", start: 16, end: 20, layout: "four", crop: { x: .8, y: .5, zoom: 1.2 }, secondaryCrop: { x: .65, y: .4, zoom: 1.3 }, extraCrops: [{ x: .25, y: .6, zoom: 1.1 }, { x: .75, y: .55, zoom: 1.4 }] },
        ],
        sceneOrder: ["scene-2", "scene-1"],
        overlays: [{ id: "free-tree", asset: "C:\\media\\tree.png", start: 12, end: 14, placement: "free", x: -18, y: 22, width: 145, height: 30 }],
        music: { asset: "C:\\music\\theme.wav", name: "Theme", start: 12, end: 20, assetStart: 1, volume: .2, fadeIn: .35, fadeOut: .8, ducking: .55 },
        musicTracks: [{ id: "music-two", asset: "C:\\music\\ending.wav", name: "Ending", start: 16, end: 20, assetStart: 2, volume: .3, fadeIn: .2, fadeOut: 1, ducking: .4 }],
        captions: { words: [{ id: "w1", text: "Jamie", original_text: "shame", line_break_after: true }] },
      },
    }});

    expect(result.mediaUrl).toBe("/media/proxy.mp4");
    expect(result.timeline.layout).toBe("top_bottom");
    expect(result.timeline).toMatchObject({ tag_start: 13, tag_end: 19 });
    expect(result.timelineRevision).toBe(14);
    expect(result.sourceFps).toBe(29.97);
    expect(result.timeline.captions.words[0]).toMatchObject({ text: "Jamie", originalText: "shame", lineBreakAfter: true });
    expect(result.timeline.camera_scenes).toEqual([
      expect.objectContaining({ id: "scene-1", layout: "background", crop: { x: .2, y: .5, zoom: 1 }, keyframes: [expect.objectContaining({ id: "move-1", x: .3 })], source: "detected" }),
      expect.objectContaining({ id: "scene-2", layout: "four", secondary_crop: { x: .65, y: .4, zoom: 1.3 }, extra_crops: [{ x: .25, y: .6, zoom: 1.1 }, { x: .75, y: .55, zoom: 1.4 }] }),
    ]);
    expect(result.timeline.scene_order).toEqual(["scene-2", "scene-1"]);
    expect(result.timeline.overlays?.[0]).toMatchObject({ placement: "free", x: -18, y: 22, width: 145, height: 30 });
    expect(result.timeline.music).toMatchObject({ asset_start: 1, fade_in: .35, fade_out: .8, ducking: .55 });
    expect(result.timeline.music_tracks?.[0]).toMatchObject({ id: "music-two", asset_start: 2, fade_in: .2, fade_out: 1, ducking: .4 });
  });

  it("normalizes read-only source transcript and technical details", () => {
    const details = normalizeSourceDetails({
      id: "source-1", filename: "show.mkv", path: "C:\\Media\\show.mkv", duration: 120,
      technical: { size_bytes: 5000, sha256: "abc", width: 1920, height: 1080, fps: 29.97, video_codec: "h264", audio_codec: "aac", status: "ready", proxy_ready: true, audio_ready: true, waveform_ready: false },
      transcript: {
        id: "transcript-1", engine: "faster-whisper", model: "large-v3", language: "en", text: "A complete thought.", confidence: .9, segment_count: 1, word_count: 3,
        speakers: [{ id: "speaker-1", label: "SPEAKER_00", display_name: "Jamie Winter", confidence: .82 }],
        segments: [{ id: "segment-1", ordinal: 0, start: 1, end: 3, text: "A complete thought.", speaker: "Jamie Winter", confidence: .8, words: [{ id: "word-1", ordinal: 0, segment_id: "segment-1", text: "A", normalized_text: "a", start: 1, end: 1.3, confidence: .95 }] }],
      },
    });
    expect(details.technical).toMatchObject({ sizeBytes: 5000, videoCodec: "h264", proxyReady: true, waveformReady: false });
    expect(details.transcript).toMatchObject({ engine: "faster-whisper", model: "large-v3", segmentCount: 1, wordCount: 3 });
    expect(details.transcript?.speakers[0]).toMatchObject({ displayName: "Jamie Winter", confidence: .82 });
    expect(details.transcript?.segments[0]).toMatchObject({ start: 1, end: 3, speaker: "Jamie Winter", confidence: .8 });
    expect(details.transcript?.segments[0].words[0]).toMatchObject({ segmentId: "segment-1", normalizedText: "a", confidence: .95 });
  });

  it("saves and resets a source-scoped speaker display name", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "speaker-1", source_id: "source 1", label: "SPEAKER_00", display_name: "Robin Vale", confidence: .82 }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "speaker-1", source_id: "source 1", label: "SPEAKER_00", display_name: null, confidence: .82 }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.nameSourceSpeaker("source 1", "speaker/1", "  Robin Vale  ")).resolves.toMatchObject({ id: "speaker-1", label: "SPEAKER_00", displayName: "Robin Vale" });
    await expect(api.nameSourceSpeaker("source 1", "speaker/1", "")).resolves.toMatchObject({ id: "speaker-1", label: "SPEAKER_00", displayName: undefined });
    expect(fetchMock.mock.calls[0]).toEqual(["/api/sources/source%201/speakers/speaker%2F1", expect.objectContaining({ method: "PUT", body: JSON.stringify({ display_name: "Robin Vale", profile_id: undefined, remember_for_profile: false }) })]);
    expect(fetchMock.mock.calls[1]).toEqual(["/api/sources/source%201/speakers/speaker%2F1", expect.objectContaining({ method: "PUT", body: JSON.stringify({ display_name: null, profile_id: undefined, remember_for_profile: false }) })]);
  });

  it("can explicitly remember a speaker name on one page", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "speaker-1", label: "SPEAKER_00", display_name: "Robin Vale", profile_id: "comic", remembered_for_profile: true }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.nameSourceSpeaker("source-1", "speaker-1", "Robin Vale", "comic", true)).resolves.toMatchObject({ displayName: "Robin Vale", profileId: "comic", rememberedForProfile: true });
    expect(fetchMock).toHaveBeenCalledWith("/api/sources/source-1/speakers/speaker-1", expect.objectContaining({ body: JSON.stringify({ display_name: "Robin Vale", profile_id: "comic", remember_for_profile: true }) }));
  });

  it("queues optional local speaker identification with an explicit or automatic count", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "job-speakers", source_id: "source-1", kind: "identify_speakers", status: "queued", stage: "Waiting to identify speakers", progress: 0 }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.identifySourceSpeakers("source-1", 3)).resolves.toMatchObject({ id: "job-speakers", sourceId: "source-1", type: "identify_speakers", status: "queued" });
    await api.identifySourceSpeakers("source-1");
    expect(fetchMock.mock.calls[0]).toEqual(["/api/sources/source-1/speakers/identify", expect.objectContaining({ method: "POST", body: JSON.stringify({ expected_speakers: 3 }) })]);
    expect(fetchMock.mock.calls[1]).toEqual(["/api/sources/source-1/speakers/identify", expect.objectContaining({ method: "POST", body: JSON.stringify({ expected_speakers: null }) })]);
  });

  it("guards timeline writes with the expected backend revision", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ revision: 6 }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const candidate = normalizeCandidateDetail({
      id: "clip-3",
      source_id: "source-3",
      start: 0,
      end: 2,
      timeline_revision: 5,
    });

    await expect(api.saveTimeline(candidate.id, candidate.timeline, candidate.timelineRevision)).resolves.toBe(6);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/candidates/clip-3/timeline?expected_revision=5",
      expect.objectContaining({ method: "PUT" }),
    );
  });

  it("sends microphone audio as raw local media rather than JSON", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ text: "Review my clips", word_count: 3, local_only: true }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const audio = new Blob(["voice bytes"], { type: "audio/webm" });

    await expect(api.transcribeVoice(audio)).resolves.toMatchObject({ text: "Review my clips", wordCount: 3, localOnly: true });
    expect(fetchMock).toHaveBeenCalledWith("/api/agent/voice/transcribe", {
      method: "POST",
      headers: { "Content-Type": "audio/webm" },
      body: audio,
    });
  });

  it("normalizes profile learning insights without inventing missing evidence", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({
        profile_id: "comic",
        counts: { total: 4, pending: 2, decided: 2, approved: 1, rejected: 1, exported: 0 },
        approval_rate: 50,
        average_review_seconds: null,
        evidence_level: "early",
        component_signals: [{ component: "hook", approved_average: 88, rejected_average: 50, delta: 38 }],
        rejection_reasons: [{ reason: "Weak opening", count: 1 }],
        score_bands: [{ label: "80–100", decided: 1, approved: 1, rejected: 0, approval_rate: 100 }],
        recommendations: ["Keep reviewing."],
        ranking_weight_proposal: {
          eligible: true, proposal_id: "123456789012345678901234", minimum_decisions: 10,
          decided: 10, approved: 5, rejected: 5, reason: "Conservative suggestion.", maximum_shift_percentage_points: 3,
          current_weights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 },
          suggested_weights: { hook: .28, clarity: .19, payoff: .26, context: .08, relevance: .19 },
          changes: [{ component: "hook", current: .25, suggested: .28, change: .03, approved_rejected_delta: 38 }],
        },
        timing_preference_proposal: {
          eligible: true, proposal_id: "abcdefghijklmnopqrstuvwx", minimum_adjusted_clips: 5,
          human_edited_clips: 6, reason: "Consistent human edits.", maximum_padding_shift_ms: 1000,
          minimum_direction_consistency: .7,
          current_timing: { setup_padding_ms: 800, ending_padding_ms: 1400, preserve_reaction: true },
          suggested_timing: { setup_padding_ms: 1400, ending_padding_ms: 2200, preserve_reaction: true },
          changes: [{ field: "setup_padding_ms", current_ms: 800, suggested_ms: 1400, change_ms: 600, sample_count: 6, direction_consistency: .83, average_human_shift_seconds: -.6 }],
        },
        caption_dictionary_proposal: {
          eligible: true, proposal_id: "captionproposal1234567890", minimum_corrected_clips: 2,
          human_correction_count: 3, observed_clip_count: 2, original: "Chain Winter", corrected: "Jamie Winter",
          reason: "Repeated human correction.", future_transcriptions_only: true, existing_clips_changed: false,
        },
        performance_ranking_proposal: {
          eligible: true, proposal_id: "performanceproposal123456", minimum_tracked_clips: 5, tracked_clips: 6,
          reason: "Quality-linked result pattern.", maximum_shift_percentage_points: 2, uses_raw_views_alone: false,
          quality_signals: ["average_watch_percent", "engagement_rate"],
          current_weights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 },
          suggested_weights: { hook: .27, clarity: .2, payoff: .25, context: .08, relevance: .2 },
          changes: [{ component: "hook", current: .25, suggested: .27, change: .02, performance_rank_correlation: .8 }],
        },
        correction_summary: {
          timeline_count: 3, edited_clips: 2, human_revisions: 4, evidence_level: "growing",
          trim_adjusted_clips: 2, average_start_shift_seconds: 1.25, average_end_shift_seconds: -0.5,
          average_duration_change_seconds: -1.75, start_earlier: 0, start_later: 2, end_earlier: 1, end_later: 0,
          caption_corrections: 3, line_break_changes: 1,
          recurring_caption_corrections: [{ original: "Chain Winter", corrected: "Jamie Winter", count: 2 }],
          crop_adjusted_clips: 1, average_zoom_change: 0.15, layout_changed_clips: 1,
          caption_style_changed_clips: 1, output_format_changed_clips: 0, manual_cuts: 2,
          guidance: ["You usually start clips later."], automatic_changes_applied: false,
        },
        performance_summary: { tracked_clips: 1, observations: 2, latest_total_views: 1500, average_engagement_rate: 13.3, average_watch_percent: 78, evidence_level: "early" },
        performance_entries: [{ id: "performance-1", candidate_id: "clip-1", candidate_title: "The clip", export_id: "export-1", platform: "TikTok", observed_at: "2026-07-10T10:00:00Z", metrics: { views: 1500, average_watch_percent: 78 } }],
        automatic_changes_applied: false,
      }),
    })));

    const result = await api.profileInsights("comic");
    expect(result).toMatchObject({ profileId: "comic", approvalRate: 50, averageReviewSeconds: undefined, evidenceLevel: "early", automaticChangesApplied: false });
    expect(result.componentSignals[0]).toEqual({ component: "hook", approvedAverage: 88, rejectedAverage: 50, delta: 38 });
    expect(result.correctionSummary).toMatchObject({ timelineCount: 3, editedClips: 2, humanRevisions: 4, evidenceLevel: "growing", averageStartShiftSeconds: 1.25, captionCorrections: 3, manualCuts: 2, automaticChangesApplied: false });
    expect(result.correctionSummary.recurringCaptionCorrections[0]).toEqual({ original: "Chain Winter", corrected: "Jamie Winter", count: 2 });
    expect(result.performanceSummary).toMatchObject({ trackedClips: 1, observations: 2, latestTotalViews: 1500, averageWatchPercent: 78 });
    expect(result.performanceEntries[0]).toMatchObject({ candidateId: "clip-1", metrics: { views: 1500, averageWatchPercent: 78 } });
    expect(result.rankingWeightProposal).toMatchObject({ eligible: true, proposalId: "123456789012345678901234", minimumDecisions: 10, maximumShiftPercentagePoints: 3 });
    expect(result.rankingWeightProposal.changes[0]).toEqual({ component: "hook", current: .25, suggested: .28, change: .03, approvedRejectedDelta: 38 });
    expect(result.timingPreferenceProposal).toMatchObject({
      eligible: true, proposalId: "abcdefghijklmnopqrstuvwx", minimumAdjustedClips: 5, humanEditedClips: 6,
      currentTiming: { setupPaddingMs: 800, endingPaddingMs: 1400, preserveReaction: true },
      suggestedTiming: { setupPaddingMs: 1400, endingPaddingMs: 2200, preserveReaction: true },
    });
    expect(result.timingPreferenceProposal?.changes[0]).toEqual({
      field: "setup_padding_ms", currentMs: 800, suggestedMs: 1400, changeMs: 600,
      sampleCount: 6, directionConsistency: .83, averageHumanShiftSeconds: -.6,
    });
    expect(result.captionDictionaryProposal).toEqual({
      eligible: true, proposalId: "captionproposal1234567890", minimumCorrectedClips: 2,
      humanCorrectionCount: 3, observedClipCount: 2, original: "Chain Winter", corrected: "Jamie Winter",
      reason: "Repeated human correction.", futureTranscriptionsOnly: true, existingClipsChanged: false,
    });
    expect(result.performanceRankingProposal).toMatchObject({
      eligible: true, proposalId: "performanceproposal123456", minimumTrackedClips: 5, trackedClips: 6,
      maximumShiftPercentagePoints: 2, usesRawViewsAlone: false,
      qualitySignals: ["average_watch_percent", "engagement_rate"],
      suggestedWeights: { hook: .27, context: .08 },
    });
    expect(result.performanceRankingProposal?.changes[0]).toEqual({
      component: "hook", current: .25, suggested: .27, change: .02, performanceRankCorrelation: .8,
    });
  });

  it("applies only the exact reviewed learning proposal", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ applied: true, profile: { id: "comic", name: "Comic", config: { ranking: { weights: { hook: .28 } } } }, message: "Updated future clips." }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.applyLearningProposal("comic", "123456789012345678901234")).resolves.toMatchObject({ applied: true, profile: { id: "comic" }, message: "Updated future clips." });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/learning-proposal/apply", expect.objectContaining({
      method: "POST", body: JSON.stringify({ proposal_id: "123456789012345678901234" }),
    }));
  });

  it("applies only the exact reviewed human-timing proposal", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ applied: true, profile: { id: "comic", name: "Comic", config: { timing: { setup_padding_ms: 1400, ending_padding_ms: 2200, preserve_reaction: true } } }, message: "Updated future padding." }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.applyTimingLearningProposal("comic", "abcdefghijklmnopqrstuvwx")).resolves.toMatchObject({ applied: true, profile: { id: "comic" }, message: "Updated future padding." });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/timing-learning-proposal/apply", expect.objectContaining({
      method: "POST", body: JSON.stringify({ proposal_id: "abcdefghijklmnopqrstuvwx" }),
    }));
  });

  it("applies only the exact reviewed recurring-spelling proposal", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ applied: true, entry: { id: 9, incorrect: "chain winter", replacement: "Jamie Winter", use_count: 0 }, message: "Saved for future transcripts." }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.applyCaptionDictionaryProposal("comic", "captionproposal1234567890")).resolves.toEqual({
      applied: true,
      entry: { id: 9, incorrect: "chain winter", replacement: "Jamie Winter", useCount: 0 },
      message: "Saved for future transcripts.",
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/caption-dictionary-proposal/apply", expect.objectContaining({
      method: "POST", body: JSON.stringify({ proposal_id: "captionproposal1234567890" }),
    }));
  });

  it("applies only the exact reviewed performance-ranking proposal", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ applied: true, profile: { id: "comic", name: "Comic", config: { ranking: { weights: { hook: .27 } } } }, message: "Updated future ranking from results." }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.applyPerformanceRankingProposal("comic", "performanceproposal123456")).resolves.toMatchObject({
      applied: true, profile: { id: "comic" }, message: "Updated future ranking from results.",
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/performance-ranking-proposal/apply", expect.objectContaining({
      method: "POST", body: JSON.stringify({ proposal_id: "performanceproposal123456" }),
    }));
  });

  it("sends page-rule updates through the typed profile configuration route", async () => {
    const config = { preferred_duration: { min_seconds: 20, target_seconds: 65, max_seconds: 120 }, ranking: { instructions: "Complete jokes", weights: { hook: .25, clarity: .2, payoff: .25, context: .1, relevance: .2 } } };
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ id: "comic", name: "Comic", config }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.updateProfileConfig("comic", config)).resolves.toMatchObject({ id: "comic", config });
    expect(fetchMock).toHaveBeenCalledWith("/api/profiles/comic/config", expect.objectContaining({ method: "PUT", body: JSON.stringify({ config }) }));
  });

  it("normalizes the local Windows font catalogue", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ fonts: ["Arial", "Arial Black", "Georgia"], count: 3, source: "windows_registry", local_only: true }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.fonts()).resolves.toEqual({ fonts: ["Arial", "Arial Black", "Georgia"], count: 3, source: "windows_registry", localOnly: true });
    expect(fetchMock).toHaveBeenCalledWith("/api/fonts", expect.any(Object));
  });

  it("normalizes template history and explicit forward restore", async () => {
    const template = { id: "template-1", profile_id: "comic", slug: "clean", name: "Clean", config: { captions: { font_size: 74 } } };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ([{
        id: "revision-2", template_id: "template-1", revision: 2, name: "Clean Large",
        config: { captions: { font_size: 82 } }, actor: "human_ui", reason: "Template saved",
        created_at: "2026-07-10 12:00:00", is_current: true, changes: ["Caption styling"],
      }]) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        template, restored: true, source_revision: 1, created_revision: 3,
        message: "Restored version 1 as new version 3. Existing clip timelines were not changed.",
      }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.templateRevisions("template-1")).resolves.toMatchObject([{
      templateId: "template-1", revision: 2, actor: "human_ui", isCurrent: true, changes: ["Caption styling"],
    }]);
    await expect(api.restoreTemplateRevision("template-1", 1)).resolves.toMatchObject({
      template: { id: "template-1", profileId: "comic" }, restored: true, sourceRevision: 1, createdRevision: 3,
    });
    expect(fetchMock.mock.calls[1]).toEqual(["/api/templates/template-1/revisions/1/restore", expect.objectContaining({ method: "POST" })]);
  });

  it("creates a new content-type brand and makes it the visible default", async () => {
    const config = { output: { format: "portrait_9_16" }, captions: { font_family: "Futura PT" } };
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "template-new", profile_id: "field", slug: "farm-new", name: "Farm New", config }) }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.createTemplate("field", "Farm New", config, true)).resolves.toMatchObject({ id: "template-new", profileId: "field", name: "Farm New" });
    expect(fetchMock).toHaveBeenCalledWith("/api/templates", expect.objectContaining({ method: "POST", body: JSON.stringify({ profile_id: "field", name: "Farm New", config, make_default: true }) }));
  });

  it("lists, archives, and restores templates without a delete request", async () => {
    const template = { id: "template-old", profile_id: "comic", slug: "old", name: "Old Style", config: {}, archived_at: "2026-07-10 16:00:00", archived: true };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => [template] })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => template })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ ...template, archived_at: null, archived: false }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.templates("comic", true)).resolves.toMatchObject([{ id: "template-old", archived: true, archivedAt: "2026-07-10 16:00:00" }]);
    await expect(api.archiveTemplate("template-old")).resolves.toMatchObject({ archived: true });
    await expect(api.unarchiveTemplate("template-old")).resolves.toMatchObject({ archived: false });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/templates?profile_id=comic&include_archived=true",
      "/api/templates/template-old/archive",
      "/api/templates/template-old/unarchive",
    ]);
    expect(fetchMock.mock.calls.some((call) => String(call[1]?.method).toUpperCase() === "DELETE")).toBe(false);
  });

  it("normalizes managed template backup, listing, restore and folder routes", async () => {
    const backup = {
      file_name: "comic-pop.stanley-template.json", template_name: "Comic Pop", source_profile_name: "Comedy",
      exported_at: "2026-07-10T20:00:00+00:00", revision_count: 3, size_bytes: 4096, valid: true,
      archived_source: false, summary: { font: "Impact", animation: "pop", format: "portrait_9_16", layout: "center", quality: 19 },
    };
    const template = { id: "template-restored", profile_id: "stories", slug: "comic-pop", name: "Comic Pop", config: {} };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => [backup] })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ backup, folder: "C:/Backups", message: "Backed up Comic Pop." }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ restored: true, matched_existing: false, template, revision_count: 3, made_default: false, backup, message: "Restored Comic Pop." }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ opened: true }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.templateBackups()).resolves.toMatchObject([{ fileName: backup.file_name, templateName: "Comic Pop", revisionCount: 3, valid: true, summary: { font: "Impact", format: "portrait_9_16", quality: 19 } }]);
    await expect(api.backupTemplate("template/one")).resolves.toMatchObject({ folder: "C:/Backups", backup: { sizeBytes: 4096 } });
    await expect(api.restoreTemplateBackup(backup.file_name, "stories", false)).resolves.toMatchObject({ restored: true, matchedExisting: false, template: { id: "template-restored", profileId: "stories" }, revisionCount: 3, madeDefault: false });
    await api.openTemplateBackupFolder();
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/template-backups",
      "/api/templates/template%2Fone/backup",
      "/api/template-backups/comic-pop.stanley-template.json/restore",
      "/api/template-backups/open-folder",
    ]);
    expect(fetchMock.mock.calls[2][1]).toEqual(expect.objectContaining({ method: "POST", body: JSON.stringify({ target_profile_id: "stories", make_default: false }) }));
  });

  it("normalizes integrity-checked whole-library snapshot routes", async () => {
    const backup = {
      file_name: "stanley-library.stanley-library.sqlite", created_at: "2026-07-13T12:00:00+00:00",
      verified_at: "2026-07-13T12:00:01+00:00", size_bytes: 380928, sha256: "abc123", schema_version: 14,
      app_version: "0.1.0", table_counts: { page_profiles: 2, sources: 3, clip_candidates: 36 }, valid: true,
      contains_media: false, restore_requires_app_closed: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => [backup] })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ backup, message: "Snapshot verified." }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => backup })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ opened: true }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.libraryBackups()).resolves.toMatchObject([{ fileName: backup.file_name, valid: true, containsMedia: false, restoreRequiresAppClosed: true, tableCounts: { sources: 3, clip_candidates: 36 } }]);
    await expect(api.backupLibrary()).resolves.toMatchObject({ message: "Snapshot verified.", backup: { sha256: "abc123", schemaVersion: 14 } });
    await expect(api.verifyLibraryBackup(backup.file_name)).resolves.toMatchObject({ valid: true, sizeBytes: 380928 });
    await api.openLibraryBackupFolder();
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/library-backups",
      "/api/library-backups",
      "/api/library-backups/stanley-library.stanley-library.sqlite/verify",
      "/api/library-backups/open-folder",
    ]);
    expect(fetchMock.mock.calls[1][1]).toEqual(expect.objectContaining({ method: "POST" }));
  });

  it("uses explicit pause and resume job routes", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "job-1", kind: "process_source", status: "paused", progress: .4 }) }));
    vi.stubGlobal("fetch", fetchMock);
    await api.jobAction("job-1", "pause");
    await api.jobAction("job-1", "resume");
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/jobs/job-1/pause", expect.objectContaining({ method: "POST" }));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/jobs/job-1/resume", expect.objectContaining({ method: "POST" }));
  });

  it("uses explicit batch lifecycle routes", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "batch-1", name: "Batch", status: "paused", progress: .25, items: [] }) }));
    vi.stubGlobal("fetch", fetchMock);
    await api.batchAction("batch-1", "pause");
    expect(fetchMock).toHaveBeenCalledWith("/api/batches/batch-1/pause", expect.objectContaining({ method: "POST" }));
  });

  it("normalizes read-only agent queue and candidate evidence", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      message: "Stored evidence.", requires_confirmation: false,
      review_queue: [{ id: "clip-1", source_id: "source-1", profile_id: "comic", source_name: "Episode.mp4", title: "Clip", start: 1, end: 20, status: "new", scores: { overall: 88 } }],
      review_queue_passage_count: 1,
      candidate_explanation: { candidate_id: "clip-1", title: "Clip", source_name: "Episode.mp4", status: "new", overall_score: 88, scores: { overall: 88, hook: 91 }, rationale: "Strong hook.", warnings: ["Check ending"] },
      prior_use: { candidate_id: "clip-1", candidate_title: "Clip", profile_id: "comic", count: 1, threshold_percent: 72, read_only: true, automatic_decision: false, matches: [{ candidate_id: "clip-old", title: "Earlier clip", source_id: "source-old", source_name: "Old.mp4", status: "exported", match_basis: "exported", similarity: 96 }] },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.agentCommand("Explain this clip", false, [], "comic", "clip-1");
    expect(response.reviewQueue?.[0]).toMatchObject({ id: "clip-1", profileId: "comic", scores: { overall: 88 } });
    expect(response.reviewQueuePassageCount).toBe(1);
    expect(response.candidateExplanation).toMatchObject({ candidateId: "clip-1", overallScore: 88, rationale: "Strong hook.", scores: { hook: 91 } });
    expect(response.priorUse).toMatchObject({ candidateId: "clip-1", count: 1, thresholdPercent: 72, readOnly: true, automaticDecision: false, matches: [{ candidateId: "clip-old", matchBasis: "exported", similarity: 96 }] });
    expect(fetchMock).toHaveBeenCalledWith("/api/agent/command", expect.objectContaining({ body: JSON.stringify({ text: "Explain this clip", use_ollama: false, source_ids: [], profile_id: "comic", candidate_id: "clip-1", template_id: undefined }) }));
  });

  it("normalizes candidate review memory for direct API and Agent answers", async () => {
    const history = {
      candidate_id: "clip-1", candidate_title: "A rejected clip", source_name: "Episode.mp4",
      profile_id: "comic", profile_name: "Comedy", current_status: "rejected", decision_count: 2,
      latest_decision: { id: "decision-2", actor: "human_ui", decision: "rejected", reason: "Missing context", time_spent_ms: 9400, created_at: "2026-07-11 08:00:00" },
      decisions: [
        { id: "decision-2", actor: "human_ui", decision: "rejected", reason: "Missing context", time_spent_ms: 9400, created_at: "2026-07-11 08:00:00" },
        { id: "decision-1", actor: "human_ui", decision: "reviewing", reason: "Opened", time_spent_ms: 1000, created_at: "2026-07-11 07:59:00" },
      ],
      read_only: true, human_approval_required: true, message: "You rejected it because: Missing context. I changed nothing.",
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => history })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ message: history.message, review_history: history, requires_confirmation: false }) });
    vi.stubGlobal("fetch", fetchMock);

    const direct = await api.candidateReviewHistory("clip-1");
    expect(direct).toMatchObject({ candidateId: "clip-1", currentStatus: "rejected", decisionCount: 2, readOnly: true, humanApprovalRequired: true, latestDecision: { decision: "rejected", reason: "Missing context", timeSpentMs: 9400 } });
    const agent = await api.agentCommand("Why did I reject this clip?", false, [], "comic", "clip-1");
    expect(agent).toMatchObject({ requiresConfirmation: false, reviewHistory: { candidateTitle: "A rejected clip", latestDecision: { reason: "Missing context" } } });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/candidates/clip-1/review-history", expect.objectContaining({ headers: expect.any(Object) }));
  });

  it("normalizes scoped export status for direct API and Agent", async () => {
    const exported = {
      id: "export-1", job_id: "job-export-1", candidate_id: "clip-1", candidate_title: "A complete joke",
      source_id: "source-1", source_name: "Comedy special.mp4",
      profile_id: "comic", profile_name: "Comedy", is_draft: true, type: "export", label: "Draft export",
      status: "running", progress: .45, output_path: "C:\\outputs\\comic\\clip.mp4", completed_at: "2026-07-20T14:31:12Z",
      timeline_revision: 4, template_id: "template-pop", template_name: "Comic Pop", style_source: "export_snapshot",
      render_style: { provenance_version: 1, fingerprint: "a".repeat(64), template_id: "template-pop", template_name: "Comic Pop", font_family: "Impact", font_size: 72, uppercase: true, primary_color: "#FFFFFF", highlight_color: "#FFE14A", outline_color: "#111111", outline_width: 6, vertical_position: 76, max_words_per_card: 5, animation: "pop", animation_duration_ms: 120, animation_intensity: 1.1, format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", crop_x: .5, crop_y: .48, zoom: 1.05, quality: 19, folder_template: "{profile}/{source}", filename_template: "{candidate}.mp4" },
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => [exported] })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => exported })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Found one export.", requires_confirmation: false,
        export_status: { profile_id: "comic", profile_name: "Comedy", candidate_id: "clip-1", exports: [exported], count: 1, read_only: true, folder_opened: false },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const listResult = await api.exports("comic", "clip-1", 10);
    expect(listResult[0]).toMatchObject({ id: "job-export-1", exportId: "export-1", candidateTitle: "A complete joke", sourceId: "source-1", sourceName: "Comedy special.mp4", profileId: "comic", isDraft: true, progress: 45, completedAt: "2026-07-20T14:31:12Z", timelineRevision: 4, templateId: "template-pop", templateName: "Comic Pop", styleSource: "export_snapshot", renderStyle: { provenanceVersion: 1, fingerprint: "a".repeat(64), fontFamily: "Impact", fontSize: 72, uppercase: true, primaryColor: "#FFFFFF", highlightColor: "#FFE14A", outlineColor: "#111111", outlineWidth: 6, verticalPosition: 76, maxWordsPerCard: 5, animation: "pop", animationDurationMs: 120, animationIntensity: 1.1, format: "portrait_9_16", width: 1080, height: 1920, fps: 30, layout: "center", cropX: .5, cropY: .48, zoom: 1.05, quality: 19, folderTemplate: "{profile}/{source}", filenameTemplate: "{candidate}.mp4" } });
    const direct = await api.exportStatus("export-1");
    expect(direct).toMatchObject({ exportId: "export-1", outputPath: "C:\\outputs\\comic\\clip.mp4" });
    const agent = await api.agentCommand("Show export status for this clip", false, [], "comic", "clip-1");
    expect(agent).toMatchObject({ requiresConfirmation: false, exportStatus: { profileId: "comic", candidateId: "clip-1", count: 1, readOnly: true, folderOpened: false, exports: [{ exportId: "export-1", status: "running" }] } });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/exports?limit=10&profile_id=comic&candidate_id=clip-1", expect.any(Object));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/exports/export-1", expect.any(Object));
  });

  it("normalizes an agent-created draft job without implying final export", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
      message: "Queued a local draft export.", draft_only: true, requires_confirmation: false,
      job: { id: "job-draft", kind: "export", label: "Draft export", status: "queued", progress: 0 },
    }) }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.agentCommand("Queue a draft export of this clip", false, [], "comic", "clip-1");
    expect(response).toMatchObject({ draftOnly: true, requiresConfirmation: false, job: { id: "job-draft", status: "queued" } });
  });

  it("previews and confirms exact human-approved final exports through dedicated routes", async () => {
    const previewPayload = {
      profile_id: "comic", profile_name: "Comedy", template_id: "template-pop", template_name: "Comic Pop",
      counts: { approved: 2, ready: 1, already_queued: 1, already_exported: 0, blocked: 0, attention: 1 },
      items: [{ candidate_id: "clip-1", candidate_title: "The opener", source_name: "Episode.mp4", template_id: "template-pop", template_name: "Comic Pop", timeline_revision: 4, timeline_fingerprint: "b".repeat(64), state: "ready", attention: ["No captions"], blocked_reasons: [] }],
      fingerprint: "a".repeat(64), read_only: true, requires_confirmation: true, message: "One is ready.",
    };
    const resultPayload = {
      profile_id: "comic", template_id: "template-pop", requested_count: 1, queued_count: 1, failed_count: 0,
      queued: [{ candidate_id: "clip-1", candidate_title: "The opener", export: { id: "export-1", job_id: "job-1", status: "queued", progress: 0 }, job: { id: "job-1", kind: "export", status: "queued", progress: 0 } }],
      failures: [], publishing_enabled: false, message: "Queued 1 final local export.",
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => previewPayload })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => resultPayload });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.approvedExportPreview("comic", "template-pop")).resolves.toMatchObject({
      profileId: "comic", templateId: "template-pop", readOnly: true, requiresConfirmation: true,
      counts: { approved: 2, ready: 1, alreadyQueued: 1, blocked: 0 },
      items: [{ candidateId: "clip-1", state: "ready", timelineRevision: 4, attention: ["No captions"] }],
    });
    await expect(api.queueApprovedExports("comic", "a".repeat(64), "template-pop")).resolves.toMatchObject({
      queuedCount: 1, failedCount: 0, publishingEnabled: false,
      queued: [{ candidateId: "clip-1", export: { exportId: "export-1" }, job: { id: "job-1" } }],
    });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/profiles/comic/approved-export-preview?template_id=template-pop", expect.any(Object));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/profiles/comic/approved-exports", expect.objectContaining({
      method: "POST", body: JSON.stringify({ fingerprint: "a".repeat(64), template_id: "template-pop" }),
    }));
  });

  it("normalizes transcript-reuse candidate reprocessing preview and confirmation", async () => {
    const details = {
      profile_id: "profile-stories", profile_name: "Stories", default_template_name: "Stories — Gold Story",
      sources: [{ source_id: "source-1", filename: "Episode.mp4", proposed_count: 12, new_count: 10, existing_count: 2 }],
      proposed_count: 12, new_count: 10, existing_count: 2, transcript_reused: true, local_only: true,
      preserves: ["existing_candidates", "timelines", "review_decisions", "exports", "templates", "page_default"],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this plan.", plan_id: "plan-reprocess", requires_confirmation: true,
        job_preview: { goal: "Reprocess", profile: "Stories", sources: ["Episode.mp4"], expected_videos: 1 },
        candidate_reprocessing: { ...details, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Created 10 suggestions.", requires_confirmation: false,
        candidate_reprocessing: { ...details, phase: "applied" },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Reprocess these clips using Stories", false, ["source-1"], "profile-stories");
    expect(preview).toMatchObject({
      planId: "plan-reprocess", requiresConfirmation: true,
      candidateReprocessing: {
        phase: "preview", profileId: "profile-stories", profileName: "Stories", defaultTemplateName: "Stories — Gold Story",
        proposedCount: 12, newCount: 10, existingCount: 2, transcriptReused: true, localOnly: true,
        sources: [{ sourceId: "source-1", filename: "Episode.mp4", newCount: 10 }],
      },
    });
    const applied = await api.confirmAgentPlan("plan-reprocess");
    expect(applied).toMatchObject({ requiresConfirmation: false, candidateReprocessing: { phase: "applied", newCount: 10 } });
  });

  it("normalizes an inspectable transcript-only Agent plan", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true, headers: { get: () => "application/json" }, json: async () => ({
        plan_id: "plan-transcript", requires_confirmation: true,
        job_preview: {
          goal: "Transcribe without clips", profile: "Stories", expected_videos: 2,
          target_stage: "transcript", processing: "Local transcription; no candidate ranking",
          output: "Word-timed transcripts ready; no clip candidates created",
        },
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.agentCommand("Transcribe without clips", false, ["one", "two"], "profile-stories")).resolves.toMatchObject({
      planId: "plan-transcript", requiresConfirmation: true,
      jobPreview: { targetStage: "transcript", expectedVideos: 2 },
    });
  });

  it("normalizes a confirmation-first agent template rollout", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this rollout.", plan_id: "plan-template", requires_confirmation: true,
        template_rollout: {
          phase: "preview", profile_name: "Comedy", scope: "current_clip",
          candidate_id: "clip-1", candidate_title: "The open joke",
          template: { id: "template-comic", profile_id: "comic", slug: "comic", name: "Comic Clean Pop", config: {} },
          statuses: ["approved"], candidate_count: 1, status_counts: { approved: 1 }, already_applied: 0,
          approved_return_to_review: 1, changes: ["caption_style"], preserves: ["trim", "caption_text"],
        },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Applied the template.", requires_confirmation: false,
        template_rollout: {
          phase: "applied", profile_name: "Comedy", scope: "current_clip",
          candidate_id: "clip-1", candidate_title: "The open joke",
          template: { id: "template-comic", profile_id: "comic", slug: "comic", name: "Comic Clean Pop", config: {} },
          statuses: ["approved"], candidate_count: 1, status_counts: { approved: 1 }, already_applied: 0,
          approved_return_to_review: 1, changes: ["caption_style"], preserves: ["trim", "caption_text"],
          updated: 1, unchanged: 0, returned_to_review: 1,
        },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Apply this page's template to this clip", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-template", requiresConfirmation: true, templateRollout: { phase: "preview", scope: "current_clip", candidateId: "clip-1", candidateTitle: "The open joke", profileName: "Comedy", candidateCount: 1, approvedReturnToReview: 1 } });
    const applied = await api.confirmAgentPlan("plan-template");
    expect(applied).toMatchObject({ planId: "plan-template", requiresConfirmation: false, templateRollout: { phase: "applied", scope: "current_clip", candidateId: "clip-1", updated: 1, returnedToReview: 1 } });
    expect(fetchMock.mock.calls[1]).toEqual(["/api/agent/plans/plan-template/confirm", expect.objectContaining({ method: "POST" })]);
  });

  it("normalizes a future-clip default-template preview and confirmation", async () => {
    const current = { id: "template-current", profile_id: "comic", slug: "current", name: "Comic Clean Pop", config: {} };
    const selected = { id: "template-story", profile_id: "comic", slug: "story", name: "Comic Gold Story", config: {} };
    const change = {
      profile_id: "comic", profile_name: "Comedy", template: selected, previous_template: current,
      changed: true, future_clips_only: true, existing_clips_changed: 0,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this page default change.", plan_id: "plan-default", requires_confirmation: true,
        template_default_change: { ...change, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Comic Gold Story is now the default.", requires_confirmation: false,
        template_default_change: { ...change, phase: "applied" },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Use the selected template as the default for future clips", false, [], "comic", undefined, "template-story");
    expect(preview).toMatchObject({
      planId: "plan-default", requiresConfirmation: true,
      templateDefaultChange: {
        phase: "preview", profileId: "comic", profileName: "Comedy",
        template: { id: "template-story", name: "Comic Gold Story" },
        previousTemplate: { id: "template-current", name: "Comic Clean Pop" },
        changed: true, futureClipsOnly: true, existingClipsChanged: 0,
      },
    });
    const applied = await api.confirmAgentPlan("plan-default");
    expect(applied).toMatchObject({ requiresConfirmation: false, templateDefaultChange: { phase: "applied", template: { id: "template-story" } } });
    expect(fetchMock.mock.calls[0][1]).toEqual(expect.objectContaining({ body: JSON.stringify({
      text: "Use the selected template as the default for future clips", use_ollama: false, source_ids: [],
      profile_id: "comic", candidate_id: undefined, template_id: "template-story",
    }) }));
  });

  it("normalizes exact reusable-template setting changes and the saved history version", async () => {
    const previous = { id: "template-comic", profile_id: "comic", slug: "comic", name: "Comic Clean Pop", config: { captions: { font_family: "Arial Black" } } };
    const proposed = { ...previous, config: { captions: { font_family: "Impact" }, output: { format: "portrait_4_5" } } };
    const update = {
      profile_id: "comic", profile_name: "Comedy", previous_template: previous, template: proposed,
      changes: [
        { key: "captions.font_family", label: "Font", before: "Arial Black", after: "Impact" },
        { key: "output.format", label: "Screen format", before: "Vertical 9:16", after: "Portrait 4:5" },
      ],
      change_count: 2, changed: true, is_default: true, affects_future_clips: true, existing_clips_changed: 0,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review these changes.", plan_id: "plan-settings", requires_confirmation: true,
        template_update: { ...update, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Saved template version 2.", requires_confirmation: false,
        template_update: { ...update, phase: "applied", created_revision: 2 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Customize the selected template: Impact font and 4:5 format", false, [], "comic", undefined, "template-comic");
    expect(preview).toMatchObject({
      planId: "plan-settings", requiresConfirmation: true,
      templateUpdate: {
        phase: "preview", profileId: "comic", template: { id: "template-comic" },
        changes: [
          { key: "captions.font_family", label: "Font", before: "Arial Black", after: "Impact" },
          { key: "output.format", label: "Screen format", before: "Vertical 9:16", after: "Portrait 4:5" },
        ],
        changeCount: 2, changed: true, isDefault: true, affectsFutureClips: true, existingClipsChanged: 0,
      },
    });
    const applied = await api.confirmAgentPlan("plan-settings");
    expect(applied).toMatchObject({ templateUpdate: { phase: "applied", createdRevision: 2 } });
  });

  it("normalizes clip-look template capture preview and independent creation", async () => {
    const capture = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_id: "comic", profile_name: "Comedy",
      name: "Podcast Green", config: { captions: { font_family: "Impact" } }, source_revision: 4,
      settings: [{ key: "font", label: "Font", value: "Impact · 74" }], will_create: true,
      existing_clip_changed: false, page_default_changed: false,
    };
    const created = { id: "template-green", profile_id: "comic", slug: "podcast-green", name: "Podcast Green", config: capture.config };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this snapshot.", plan_id: "plan-capture", requires_confirmation: true,
        template_capture: { ...capture, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Created Podcast Green.", requires_confirmation: false,
        template_capture: { ...capture, phase: "created", will_create: false, template: created, created_revision: 1 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Save this clip's style as a reusable template named \"Podcast Green\"", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({
      planId: "plan-capture", requiresConfirmation: true,
      templateCapture: {
        phase: "preview", candidateId: "clip-1", candidateTitle: "The joke", profileId: "comic",
        name: "Podcast Green", sourceRevision: 4, willCreate: true, existingClipChanged: false,
        pageDefaultChanged: false, settings: [{ key: "font", label: "Font", value: "Impact · 74" }],
      },
    });
    const applied = await api.confirmAgentPlan("plan-capture");
    expect(applied).toMatchObject({ templateCapture: { phase: "created", template: { id: "template-green" }, createdRevision: 1 } });
  });

  it("normalizes a frozen agent clip-timing preview and applied revision", async () => {
    const adjustment = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_name: "Comedy", status_before: "approved",
      before: { start: 12, end: 42, duration: 30 }, after: { start: 10, end: 45, duration: 35 },
      setup_added_seconds: 2, reaction_added_seconds: 3, source_boundary_limited: false,
      returns_to_review: true, preserves: ["caption_text", "crop"],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this adjustment.", plan_id: "plan-timing", requires_confirmation: true,
        clip_adjustment: { ...adjustment, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Adjustment saved.", requires_confirmation: false,
        clip_adjustment: { ...adjustment, phase: "applied", status_after: "reviewing", revision: 4 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Give this clip more setup and reaction", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-timing", requiresConfirmation: true, clipAdjustment: {
      phase: "preview", candidateId: "clip-1", statusBefore: "approved", setupAddedSeconds: 2,
      reactionAddedSeconds: 3, returnsToReview: true, after: { duration: 35 },
    } });
    const applied = await api.confirmAgentPlan("plan-timing");
    expect(applied).toMatchObject({ requiresConfirmation: false, clipAdjustment: { phase: "applied", statusAfter: "reviewing", revision: 4 } });
  });

  it("normalizes a local crop-analysis preview and confirmed reversible revision", async () => {
    const suggestion = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_name: "Comedy",
      analyzer_version: "opencv-haar-scene-v2", media_kind: "proxy", confidence: "high",
      sample_count: 100, face_samples: 82, face_coverage: .82, multiple_face_samples: 12,
      scene_changes: 3, scene_markers: [{ time: 12, visual_distance: .73 }, { time: 18.5, visual_distance: .64 }], keyframe_count: 8, existing_keyframe_count: 2,
      replaces_existing_keyframes: true, usable: true, changed: true, returns_to_review: true,
      keyframes: [{ id: "crop-auto-1", time: 12, x: .2, y: .5, zoom: 1 }],
      warnings: ["Does not identify a person."], preserves: ["trim", "captions"], read_only: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this crop path.", plan_id: "plan-crop", requires_confirmation: true,
        crop_suggestion: { ...suggestion, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Crop path saved.", requires_confirmation: false,
        crop_suggestion: { ...suggestion, phase: "applied", read_only: false, status_after: "reviewing", revision: 5 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Suggest a smooth face-aware crop for this clip", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-crop", requiresConfirmation: true, cropSuggestion: {
      phase: "preview", candidateId: "clip-1", mediaKind: "proxy", confidence: "high",
      faceCoverage: .82, keyframeCount: 8, replacesExistingKeyframes: true,
      sceneMarkers: [{ time: 12, visualDistance: .73 }, { time: 18.5, visualDistance: .64 }],
      keyframes: [{ time: 12, x: .2, y: .5, zoom: 1 }], readOnly: true,
    } });
    const applied = await api.confirmAgentPlan("plan-crop");
    expect(applied).toMatchObject({ cropSuggestion: { phase: "applied", statusAfter: "reviewing", revision: 5, readOnly: false } });
  });

  it("normalizes waveform-verified dead-air previews and confirmed cuts", async () => {
    const suggestion = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_name: "Comedy",
      analyzer_version: "waveform-transcript-silence-v1", existing_cut_count: 1, new_cut_count: 2,
      examined_gap_count: 4, audible_gap_count: 2, removed_seconds: 1.4,
      duration_before: 32, duration_after: 30.6,
      new_cuts: [{ id: "cut-auto-1", start: 12.2, end: 12.9, source: "agent" }],
      usable: true, changed: true, returns_to_review: true,
      warnings: ["Audible reactions are preserved."], preserves: ["trim", "captions"], read_only: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review these cuts.", plan_id: "plan-silence", requires_confirmation: true,
        dead_air_suggestion: { ...suggestion, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Cuts saved.", requires_confirmation: false,
        dead_air_suggestion: { ...suggestion, phase: "applied", read_only: false, status_after: "reviewing", revision: 6 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Remove dead air from this clip", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-silence", requiresConfirmation: true, deadAirSuggestion: {
      phase: "preview", candidateId: "clip-1", newCutCount: 2, audibleGapCount: 2,
      removedSeconds: 1.4, durationAfter: 30.6, newCuts: [{ source: "agent", start: 12.2, end: 12.9 }], readOnly: true,
    } });
    const applied = await api.confirmAgentPlan("plan-silence");
    expect(applied).toMatchObject({ deadAirSuggestion: { phase: "applied", statusAfter: "reviewing", revision: 6, readOnly: false } });
  });

  it("normalizes waveform-evidenced reaction-tail previews and confirmation", async () => {
    const suggestion = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_name: "Comedy",
      analyzer_version: "waveform-reaction-tail-v1", before_end: 30, proposed_end: 31.4,
      extension_seconds: 1.4, audible_seconds: 1.2, inspected_seconds: 4,
      next_speech_seconds: 4.2, speech_boundary_limited: true, source_boundary_limited: false,
      usable: true, changed: true, returns_to_review: true,
      warnings: ["Audio is not automatically labelled as laughter."], preserves: ["start", "captions"], read_only: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this ending.", plan_id: "plan-reaction", requires_confirmation: true,
        reaction_tail_suggestion: { ...suggestion, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Ending saved.", requires_confirmation: false,
        reaction_tail_suggestion: { ...suggestion, phase: "applied", read_only: false, status_after: "reviewing", revision: 7 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Suggest an audible reaction ending for this clip", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-reaction", requiresConfirmation: true, reactionTailSuggestion: {
      phase: "preview", candidateId: "clip-1", extensionSeconds: 1.4, audibleSeconds: 1.2,
      nextSpeechSeconds: 4.2, speechBoundaryLimited: true, readOnly: true,
    } });
    const applied = await api.confirmAgentPlan("plan-reaction");
    expect(applied).toMatchObject({ reactionTailSuggestion: { phase: "applied", statusAfter: "reviewing", revision: 7, readOnly: false } });
  });

  it("normalizes transcript-boundary setup previews and confirmation", async () => {
    const suggestion = {
      candidate_id: "clip-1", candidate_title: "The answer", profile_name: "Comedy",
      analyzer_version: "transcript-previous-exchange-v1", current_start: 10, proposed_start: 6.85,
      extension_seconds: 3.15, gap_seconds: .5, segment_start: 7, segment_end: 9.5,
      speaker: "Speaker 2", excerpt: "Are you sure about that?", added_word_count: 5,
      usable: true, changed: true, returns_to_review: true,
      warnings: ["Review the approximate segment boundary."], preserves: ["end", "captions"], read_only: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Review this setup.", plan_id: "plan-setup", requires_confirmation: true,
        setup_suggestion: { ...suggestion, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Setup saved.", requires_confirmation: false,
        setup_suggestion: { ...suggestion, phase: "applied", read_only: false, status_after: "reviewing", revision: 8 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Include the previous exchange", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-setup", requiresConfirmation: true, setupSuggestion: {
      phase: "preview", candidateId: "clip-1", extensionSeconds: 3.15, proposedStart: 6.85,
      speaker: "Speaker 2", excerpt: "Are you sure about that?", addedWordCount: 5, readOnly: true,
    } });
    const applied = await api.confirmAgentPlan("plan-setup");
    expect(applied).toMatchObject({ setupSuggestion: { phase: "applied", statusAfter: "reviewing", revision: 8, readOnly: false } });
  });

  it("normalizes transcript hook previews and confirmation", async () => {
    const suggestion = {
      candidate_id: "clip-1", candidate_title: "The answer", profile_name: "Comedy",
      analyzer_version: "transcript-hook-cues-v1", current_start: 10, proposed_start: 13.7,
      trimmed_seconds: 3.7, removed_word_count: 12, current_hook_score: 0,
      proposed_hook_score: 7, score_improvement: 7, current_reasons: [],
      proposed_reasons: ["direct question", "conflict cue"], segment_start: 13.8,
      speaker: "Speaker 2", excerpt: "Why does Rishi Sunak hate poor people?",
      usable: true, changed: true, returns_to_review: false, warnings: [],
      preserves: ["clip_end", "captions"], read_only: true,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "A stronger literal opening is available.", requires_confirmation: true, plan_id: "plan-hook",
        hook_suggestion: { ...suggestion, phase: "preview" },
      }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({
        message: "Hook opening saved.", requires_confirmation: false,
        hook_suggestion: { ...suggestion, phase: "applied", read_only: false, status_after: "reviewing", revision: 9 },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    const preview = await api.agentCommand("Start on hook", false, [], "comic", "clip-1");
    expect(preview).toMatchObject({ planId: "plan-hook", requiresConfirmation: true, hookSuggestion: {
      phase: "preview", candidateId: "clip-1", trimmedSeconds: 3.7, proposedStart: 13.7,
      currentHookScore: 0, proposedHookScore: 7, scoreImprovement: 7,
      proposedReasons: ["direct question", "conflict cue"], speaker: "Speaker 2", readOnly: true,
    } });
    const applied = await api.confirmAgentPlan("plan-hook");
    expect(applied).toMatchObject({ hookSuggestion: { phase: "applied", statusAfter: "reviewing", revision: 9, readOnly: false } });
  });

  it("normalizes read-only candidate version comparisons for API and Agent", async () => {
    const comparison = {
      candidate_id: "clip-1", candidate_title: "The joke", profile_id: "comic", profile_name: "Comedy",
      revision_count: 3,
      from_version: { revision: 1, author: "system", reason: "Initial candidate timeline", created_at: "2026-07-10 10:00:00" },
      to_version: { revision: 3, author: "human_ui", reason: "Trim and captions", created_at: "2026-07-10 10:05:00" },
      changes: [
        { kind: "timing", label: "Timing", before: "10.0s–40.0s · 30.0s", after: "8.0s–43.0s · 35.0s", details: ["Start -2.0s", "End +3.0s"] },
      ],
      change_count: 1, read_only: true, message: "Compared versions. I changed nothing.",
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => comparison })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ message: comparison.message, version_comparison: comparison, requires_confirmation: false }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.compareCandidateVersions("clip-1", 1, 3)).resolves.toMatchObject({
      candidateId: "clip-1", revisionCount: 3, fromVersion: { revision: 1, author: "system" },
      toVersion: { revision: 3, author: "human_ui" }, changeCount: 1, readOnly: true,
      changes: [{ kind: "timing", details: ["Start -2.0s", "End +3.0s"] }],
    });
    await expect(api.agentCommand("What changed on this clip?", false, [], "comic", "clip-1")).resolves.toMatchObject({
      requiresConfirmation: false, versionComparison: { candidateTitle: "The joke", changeCount: 1, readOnly: true },
    });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/candidates/clip-1/versions/compare?from_revision=1&to_revision=3");
  });

  it("records a manual performance snapshot with the typed metrics contract", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      headers: { get: () => "application/json" },
      json: async () => ({ id: "performance-2", candidate_id: "clip-2", candidate_title: "Published", export_id: "export-2", platform: "YouTube Shorts", observed_at: "2026-07-10T11:00:00Z", metrics: { views: 2500, likes: 200 } }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.recordPerformance("clip-2", "YouTube Shorts", { views: 2500, likes: 200 })).resolves.toMatchObject({ candidateId: "clip-2", platform: "YouTube Shorts", metrics: { views: 2500, likes: 200 } });
    expect(fetchMock).toHaveBeenCalledWith("/api/candidates/clip-2/performance", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ platform: "YouTube Shorts", views: 2500, likes: 200 }),
    }));
  });

  it("normalizes metadata monitors and discovered items", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ([{ id: "monitor-1", profile_id: "comic", name: "Official", kind: "rss_atom", locator: "https://example.com/feed.xml", permission_basis: "official_api", enabled: 1, schedule_enabled: 0, check_interval_minutes: 360 }]) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ([{ id: "item-1", monitor_id: "monitor-1", monitor_name: "Official", profile_id: "comic", external_id: "episode-1", title: "Episode", description: "Metadata", status: "local_file_required" }]) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.monitors("comic")).resolves.toMatchObject([{ profileId: "comic", permissionBasis: "official_api", enabled: true, scheduleEnabled: false, checkIntervalMinutes: 360 }]);
    await expect(api.discoveredItems("comic")).resolves.toMatchObject([{ monitorId: "monitor-1", externalId: "episode-1", status: "local_file_required" }]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/monitors?profile_id=comic");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/discovered-items?limit=100&profile_id=comic");
  });

  it("creates a monitor without implicitly checking it", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "monitor-2", profile_id: "comic", name: "Feed", kind: "rss_atom", locator: "https://example.com/feed.xml", permission_basis: "public_feed", enabled: true, check_interval_minutes: 60 }) }));
    vi.stubGlobal("fetch", fetchMock);
    await api.createMonitor("comic", "Feed", "https://example.com/feed.xml", "public_feed", 60);
    expect(fetchMock).toHaveBeenCalledWith("/api/monitors", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ profile_id: "comic", name: "Feed", kind: "rss_atom", locator: "https://example.com/feed.xml", permission_basis: "public_feed", check_interval_minutes: 60 }),
    }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("links and unlinks discovered metadata through explicit human UI routes", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "item-2", monitor_id: "monitor-2", monitor_name: "Official", profile_id: "comic", external_id: "episode-2", title: "Episode", description: "", status: "linked", local_source_id: "source-2" }) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "item-2", monitor_id: "monitor-2", monitor_name: "Official", profile_id: "comic", external_id: "episode-2", title: "Episode", description: "", status: "local_file_required", local_source_id: null }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.linkDiscoveredSource("item-2", "source-2")).resolves.toMatchObject({ status: "linked", localSourceId: "source-2" });
    await expect(api.unlinkDiscoveredSource("item-2")).resolves.toMatchObject({ status: "local_file_required", localSourceId: undefined });
    expect(fetchMock.mock.calls[0]).toEqual(["/api/discovered-items/item-2/source", expect.objectContaining({ method: "PUT", body: JSON.stringify({ source_id: "source-2" }) })]);
    expect(fetchMock.mock.calls[1]).toEqual(["/api/discovered-items/item-2/source", expect.objectContaining({ method: "DELETE" })]);
  });

  it("opts into monitor scheduling through a separate route", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ id: "monitor-4", profile_id: "comic", name: "Feed", kind: "rss_atom", locator: "https://example.com/feed.xml", permission_basis: "public_feed", enabled: true, schedule_enabled: true, check_interval_minutes: 360, next_check_at: "2026-07-10T12:00:00Z" }) }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.setMonitorSchedule("monitor-4", true)).resolves.toMatchObject({ scheduleEnabled: true, nextCheckAt: "2026-07-10T12:00:00Z" });
    expect(fetchMock).toHaveBeenCalledWith("/api/monitors/monitor-4/schedule", expect.objectContaining({ method: "PUT", body: JSON.stringify({ enabled: true }) }));
  });

  it("lists and marks durable notifications without job actions", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ([{ id: "notification-2", kind: "monitor", severity: "info", title: "New metadata", message: "One item", action_view: "discovery", read: false }]) })
      .mockResolvedValueOnce({ ok: true, headers: { get: () => "application/json" }, json: async () => ({ updated: 1, unread: 0 }) });
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.notifications()).resolves.toMatchObject([{ id: "notification-2", actionView: "discovery", read: false }]);
    await expect(api.markNotificationsRead(["notification-2"])).resolves.toEqual({ updated: 1, unread: 0 });
    expect(fetchMock.mock.calls[1]).toEqual(["/api/notifications/read", expect.objectContaining({ method: "POST", body: JSON.stringify({ ids: ["notification-2"] }) })]);
  });
});
