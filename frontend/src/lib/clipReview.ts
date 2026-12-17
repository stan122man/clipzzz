import type { CandidateSummary, EditTimeline, ProcessingJob } from "../types";
import { visibleSourceSegments } from "./timeline";

export interface ReviewGroup {
  id: string;
  createdAt: string;
  clips: CandidateSummary[];
  job?: ProcessingJob;
}

// SQLite writes seconds with a space; chat messages can have a T and milliseconds.
const timestamp = (value?: string) => (value ?? "").replace("T", " ").replace(/Z$/, "");

const dateFormat = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** Studio and the library show the same local day. SQLite's unzoned
 * CURRENT_TIMESTAMP is UTC; a date without a time is already a calendar day. */
export function clipDay(value?: string) {
  if (!value) return "";
  let iso = value.replace(" ", "T");
  if (!iso.includes("T")) iso += "T00:00:00";
  else if (!/(Z|[+-]\d\d:\d\d)$/.test(iso)) iso += "Z";
  const date = new Date(iso);
  return Number.isFinite(date.valueOf()) ? dateFormat.format(date) : "";
}

export function newestClipFirst(a: CandidateSummary, b: CandidateSummary) {
  return timestamp(b.createdAt ?? b.updatedAt).localeCompare(timestamp(a.createdAt ?? a.updatedAt))
    || (b.creationOrder ?? 0) - (a.creationOrder ?? 0);
}

export function inRequestOrder(clips: CandidateSummary[], job?: ProcessingJob) {
  const order = new Map(job?.createdCandidateIds?.map((id, index) => [id, index]));
  return [...clips].sort((a, b) =>
    (order.get(a.id) ?? order.size) - (order.get(b.id) ?? order.size)
    || (a.creationOrder ?? 0) - (b.creationOrder ?? 0)
    || timestamp(a.createdAt).localeCompare(timestamp(b.createdAt))
    || a.start - b.start);
}

/** One user turn or Auto Clip pass, never "all clips on this episode".
 * A finished empty pass is meaningful too. Old jobs can fall off the activity
 * feed; their surviving clips still know which run they belong to. */
export function reviewGroups(profileId: string, candidates: CandidateSummary[], jobs: ProcessingJob[]): ReviewGroup[] {
  const groups = new Map<string, ReviewGroup>();
  const byJob = new Map(jobs
    .filter((job) => job.profileId === profileId && job.targetStage === "codex_auto_clip")
    .map((job) => [job.id, job]));
  for (const job of byJob.values()) {
    // Only explicitly empty results get an empty completed group. A user
    // deleting the last clip of a successful pass shouldn't bring it back.
    if (job.status === "cancelled" || (job.status === "completed" && job.createdCount !== 0)) continue;
    const id = `run:${job.id}`;
    groups.set(id, { id, createdAt: timestamp(job.createdAt), clips: [], job });
  }
  for (const clip of candidates) {
    if (clip.profileId !== profileId || (!clip.requestId && !clip.runId)) continue;
    const id = clip.requestId ? `chat:${clip.requestId}` : `run:${clip.runId}`;
    const job = !clip.requestId && clip.runId ? byJob.get(clip.runId) : undefined;
    const createdAt = timestamp(job?.createdAt ?? clip.createdAt);
    const group = groups.get(id) ?? { id, createdAt, clips: [], job };
    if (createdAt && (!group.createdAt || createdAt < group.createdAt)) group.createdAt = createdAt;
    group.clips.push(clip);
    groups.set(id, group);
  }
  return [...groups.values()]
    .map((group) => ({ ...group, clips: inRequestOrder(group.clips, group.job) }))
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt)
      || (b.clips[0]?.creationOrder ?? 0) - (a.clips[0]?.creationOrder ?? 0));
}

/** Seams are on the finished clock. Ignore a trim right at the edges and
 * consecutive camera shots that still play adjacent source frames. */
export function reviewSeams(timeline: EditTimeline): number[] {
  const parts = visibleSourceSegments(timeline);
  return parts.flatMap((part, index) =>
    index && Math.abs(part.sourceStart - parts[index - 1].sourceEnd) > .001 ? [part.clipStart] : []);
}

export function reviewReason(clip: CandidateSummary) {
  const why = clip.selectionReason?.trim();
  if (why && !/^(?:Created from project transcript\. |Refreshed from the saved edit\. )?Deterministic rule score:/i.test(why)) {
    return { heading: "Why this moment", text: why };
  }
  return { heading: "From the clip", text: clip.transcriptPreview || clip.sourceName };
}
