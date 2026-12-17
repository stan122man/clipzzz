import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useEditorAgent, type EditorAgentSnapshot, type EditorChatContext } from "./useEditorAgent";
import { createDefaultTimeline } from "./timeline";
import type { CandidateDetail } from "../types";

function setup() {
  const timeline = createDefaultTimeline(10, 30, []);
  const detail = { id: "clip-a", profileId: "show-a", timelineRevision: 4, timeline } as CandidateDetail;
  let snapshot: EditorAgentSnapshot | null = { candidate: detail, timeline, sourceTime: 15, clipTime: 5, sceneIds: ["scene-a"] };
  const save = vi.fn(async () => 4);
  const read = vi.fn(async () => detail);
  const apply = vi.fn();
  const hook = renderHook(() => useEditorAgent({ snapshot: () => snapshot, save, read, apply }));
  return { ...hook, detail, save, read, apply, setSnapshot: (value: EditorAgentSnapshot | null) => { snapshot = value; }, snapshot: () => snapshot! };
}

describe("editor AI synchronization", () => {
  it("saves before handing over exact clip/playhead/scene context and applies one returned revision", async () => {
    const state = setup(); let context!: EditorChatContext | undefined;
    state.read.mockImplementation(async () => { expect(state.save).toHaveBeenCalledTimes(1); return state.detail; });
    await act(async () => { context = await state.result.current.beforeSend("show-a"); });
    expect(context).toEqual({ candidate_id: "clip-a", expected_revision: 4, source_time: 15, clip_time: 5, selected_scene_ids: ["scene-a"] });
    expect(state.result.current.locked.current).toBe(true);
    const changed = { ...state.detail, timelineRevision: 5, timeline: { ...state.detail.timeline, clip_end: 29 } };
    state.read.mockResolvedValue(changed);
    await act(() => state.result.current.complete(context));
    expect(state.apply).toHaveBeenCalledWith(changed);
    expect(state.result.current.locked.current).toBe(false);
  });
  it("does not start an edit when saving fails or the chat belongs to a different show", async () => {
    const state = setup();
    await act(async () => { await expect(state.result.current.beforeSend("show-b")).rejects.toThrow("show"); });
    expect(state.save).not.toHaveBeenCalled();
    state.save.mockRejectedValue(new Error("Save failed"));
    await act(async () => { await expect(state.result.current.beforeSend("show-a")).rejects.toThrow("Save failed"); });
    expect(state.read).not.toHaveBeenCalled();
    expect(state.result.current.locked.current).toBe(false);
  });
  it("detects an external revision before submitting and blocks duplicate handovers", async () => {
    const state = setup();
    state.read.mockResolvedValue({ ...state.detail, timelineRevision: 5 });
    await act(async () => { await expect(state.result.current.beforeSend("show-a")).rejects.toThrow("elsewhere"); });
    expect(state.result.current.locked.current).toBe(false);
    state.read.mockResolvedValue(state.detail);
    await act(async () => { await state.result.current.beforeSend("show-a"); });
    await act(async () => { await expect(state.result.current.beforeSend("show-a")).rejects.toThrow("finish"); });
  });
  it("keeps unsaved local changes rather than replacing them with an AI result", async () => {
    const state = setup(); let context: EditorChatContext | undefined;
    await act(async () => { context = await state.result.current.beforeSend("show-a"); });
    state.setSnapshot({ ...state.snapshot(), timeline: { ...state.detail.timeline, clip_start: 12 } });
    await act(() => state.result.current.complete(context));
    expect(state.apply).not.toHaveBeenCalled();
    expect(state.result.current.error).toContain("kept");
    expect(state.result.current.locked.current).toBe(true);
  });
  it("keeps the editor safe after a failed refresh and retries without re-sending the AI command", async () => {
    const state = setup(); let context: EditorChatContext | undefined;
    await act(async () => { context = await state.result.current.beforeSend("show-a"); });
    state.read.mockRejectedValueOnce(new Error("Disconnected"));
    await act(() => state.result.current.complete(context));
    expect(state.result.current.error).toBe("Disconnected");
    expect(state.result.current.locked.current).toBe(true);
    await act(() => state.result.current.retry());
    expect(state.save).toHaveBeenCalledTimes(1);
    expect(state.apply).toHaveBeenCalledTimes(1);
    expect(state.result.current.locked.current).toBe(false);
  });
  it("never replaces another clip and keeps normal Studio messages context-free", async () => {
    const state = setup(); let context: EditorChatContext | undefined;
    await act(async () => { context = await state.result.current.beforeSend("show-a"); });
    state.setSnapshot({ ...state.snapshot(), candidate: { ...state.detail, id: "clip-b" } });
    await act(() => state.result.current.complete(context));
    expect(state.apply).not.toHaveBeenCalled();
    state.setSnapshot(null);
    await act(async () => { expect(await state.result.current.beforeSend("show-a")).toBeUndefined(); });
    expect(state.save).toHaveBeenCalledTimes(1);
  });

  it("streams live mid-turn updates, tracks cursor activity, and commits with original undo base", async () => {
    const timeline = createDefaultTimeline(10, 30, []);
    const detail = { id: "clip-a", profileId: "show-a", timelineRevision: 4, timeline } as CandidateDetail;
    let snapshot: EditorAgentSnapshot = { candidate: detail, timeline, sourceTime: 15, clipTime: 5, sceneIds: [] };
    const save = vi.fn(async () => 4);
    const read = vi.fn(async () => detail);
    const readLive = vi.fn(async () => detail);
    const apply = vi.fn();
    const applyLive = vi.fn((liveDetail: CandidateDetail) => {
      snapshot = { ...snapshot, candidate: liveDetail, timeline: liveDetail.timeline };
    });

    const hook = renderHook(() => useEditorAgent({
      snapshot: () => snapshot,
      save,
      read,
      readLive,
      apply,
      applyLive,
    }));

    let context!: EditorChatContext | undefined;
    await act(async () => { context = await hook.result.current.beforeSend("show-a"); });
    expect(hook.result.current.activity?.phase).toBe("working");

    // Tool starts -> cursor targets preview
    act(() => hook.result.current.reportTool("queue_visual_framing", "start", context));
    expect(hook.result.current.activity).toMatchObject({ target: "preview", label: "Reframing camera…", phase: "working" });

    // Tool completes with updated framing -> live sync updates preview & sets pulse target
    const midDetail = {
      ...detail,
      timelineRevision: 5,
      timeline: { ...timeline, crop: { x: 0.72, y: 0.48, zoom: 1.3 } },
    };
    readLive.mockResolvedValueOnce(midDetail);
    await act(async () => {
      hook.result.current.reportTool("queue_visual_framing", "done", context);
      await Promise.resolve();
    });
    expect(applyLive).toHaveBeenCalledWith(midDetail);
    expect(hook.result.current.pulseTarget?.target).toBe("preview");

    // Turn finishes -> final apply receives original pre-turn timeline as undo base
    const finalDetail = { ...midDetail, timelineRevision: 6 };
    read.mockResolvedValueOnce(finalDetail);
    await act(() => hook.result.current.complete(context));
    expect(apply).toHaveBeenCalledWith(finalDetail, timeline);
    expect(hook.result.current.locked.current).toBe(false);
  });
});
