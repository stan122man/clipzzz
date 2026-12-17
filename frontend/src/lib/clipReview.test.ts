import { describe, expect, it } from "vitest";
import { normalizeCandidateSummary, normalizeJob } from "../api";
import { newestClipFirst, reviewGroups, reviewReason, reviewSeams } from "./clipReview";
import { createDefaultTimeline, formatRuntime } from "./timeline";

const clip = (n: number, fields: Record<string, unknown> = {}) => normalizeCandidateSummary({
  id: `clip-${n}`, source_id: n % 2 ? "episode-a" : "episode-b", profile_id: "show", start: 30 - n, end: 50,
  created_at: "2026-12-01 12:00:00", creation_order: n, ...fields,
});
const job = (fields: Record<string, unknown> = {}) => normalizeJob({
  id: "pass", profile_id: "show", target_stage: "codex_auto_clip", created_at: "2026-12-02T10:00:00Z", status: "completed", ...fields,
});

describe("reviewing one request", () => {
  it("keeps five new picks in their returned order, not the other 20 or the last clip edited", () => {
    const older = Array.from({ length: 20 }, (_, i) => clip(i, { request_id: "turn-one", updated_at: "2026-12-12" }));
    const latest = [24, 21, 23, 20, 22].map((i) => clip(i, { request_id: "turn-two" }));
    const groups = reviewGroups("show", [
      ...older, ...latest, clip(25, { profile_id: "other", request_id: "turn-two" }), clip(26),
    ], []);
    expect(groups.map((group) => [group.id, group.clips.length])).toEqual([["chat:turn-two", 5], ["chat:turn-one", 20]]);
    expect(groups[0].clips.map((item) => item.id)).toEqual(["clip-20", "clip-21", "clip-22", "clip-23", "clip-24"]);
    expect([older[0], latest[0]].sort(newestClipFirst)[0].id).toBe("clip-24");
  });

  it("uses Auto Clip's returned IDs, ignores deleted clips and keeps a genuinely empty pass", () => {
    const pass = job({ created_count: 3, created_candidate_ids: ["clip-8", "gone", "clip-4"], directed_count: 2, framing_review_ids: ["clip-8"] });
    const groups = reviewGroups("show", [clip(4, { run_id: "pass" }), clip(8, { run_id: "pass" }), clip(2, { run_id: "old" })], [
      pass, job({ id: "empty", created_at: "2026-12-03 11:05:33", created_count: 0 }),
      job({ id: "all-deleted", created_count: 1 }), job({ id: "other", profile_id: "another", created_count: 0 }),
      job({ id: "cancelled", status: "cancelled" }), job({ id: "proxy", target_stage: "proxy", status: "running" }),
    ]);
    expect(groups.map((group) => group.id)).toEqual(["run:empty", "run:pass", "run:old"]);
    expect(groups[0].clips).toEqual([]);
    expect(groups[1].clips.map((item) => item.id)).toEqual(["clip-8", "clip-4"]);
    expect(groups[1].job?.framingReviewIds).toEqual(["clip-8"]);
  });

  it("uses the finished clock for cuts, excluding edge trims and continuous camera changes", () => {
    const timeline = createDefaultTimeline(10, 30, []);
    timeline.cuts = [{ id: "trim", start: 10, end: 11 }, { id: "a", start: 15, end: 17 }, { id: "b", start: 24, end: 25 }];
    expect(reviewSeams(timeline)).toEqual([4, 11]);
    const scenes = ["a", "b", "c"].map((id, index) => ({
      id, start: index * 5, end: (index + 1) * 5, crop: timeline.crop, source: "agent" as const,
    }));
    const reordered = { ...createDefaultTimeline(0, 15, []), camera_scenes: scenes, scene_order: ["c", "a", "b"] };
    expect(reviewSeams(reordered)).toEqual([5]);
  });

  it("shows useful context instead of an internal rank and keeps precise edited durations", () => {
    const item = clip(1, {
      start: 0, end: 14.749, duration: 9.749, cut_count: 1, timeline_revision: 7,
      transcript_excerpt: "Punchline", selection_reason: "Refreshed from the saved edit. Deterministic rule score: 72",
    });
    expect([item.duration, item.sourceSpan, item.cutCount, item.timelineRevision]).toEqual([9.749, 14.749, 1, 7]);
    expect(reviewReason(item)).toEqual({ heading: "From the clip", text: "Punchline" });
    expect(formatRuntime(item.duration, true)).toBe("0:09.75");
    expect(formatRuntime(59.999, true)).toBe("1:00");
    expect(formatRuntime(3601.234, true)).toBe("1:00:01.23");
  });
});
