import type { ExportJob, ProcessingJob } from "../types";

export const LIVE_ACTIVITY_STATUSES = new Set(["queued", "running", "paused"]);

/**
 * Processing rows and export rows describe the same background render. Keep the
 * richer export row when both share a processing-job id.
 */
export function mergeActivityItems(
  jobs: ProcessingJob[],
  exports: ExportJob[],
): Array<ProcessingJob | ExportJob> {
  const unique = new Map<string, ProcessingJob | ExportJob>();
  jobs.forEach((job) => unique.set(job.id, job));
  exports.forEach((job) => unique.set(job.jobId || job.id, job));
  return [...unique.values()];
}

export function activityItemsForProfile(
  profileId: string,
  jobs: ProcessingJob[],
  exports: ExportJob[],
  profileSourceIds: ReadonlySet<string> = new Set(),
): Array<ProcessingJob | ExportJob> {
  const scopedJobs = jobs.filter((job) => (
    job.profileId === profileId
    || (!job.profileId && Boolean(job.sourceId) && profileSourceIds.has(job.sourceId!))
  ));
  const scopedExports = exports.filter((job) => job.profileId === profileId);
  return mergeActivityItems(scopedJobs, scopedExports);
}

export function liveActivityCount(items: Array<ProcessingJob | ExportJob>): number {
  return items.filter((item) => LIVE_ACTIVITY_STATUSES.has(item.status)).length;
}

export function pausedActivityCount(items: Array<ProcessingJob | ExportJob>): number {
  return items.filter((item) => item.status === "paused").length;
}

export function failedActivityCount(items: Array<ProcessingJob | ExportJob>): number {
  return items.filter((item) => item.status === "failed").length;
}
