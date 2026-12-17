import { describe, expect, it } from "vitest";
import type { ExportJob, ProcessingJob } from "../types";
import { activityItemsForProfile, failedActivityCount, liveActivityCount, mergeActivityItems, pausedActivityCount } from "./activityScope";

const job = (id: string, profileId?: string, sourceId?: string): ProcessingJob => ({
  id,
  profileId,
  sourceId,
  type: "process_source",
  label: id,
  status: "running",
  progress: 30,
});

describe("activity page scoping", () => {
  it("keeps only the selected page's work and uses source ownership for legacy jobs", () => {
    const items = activityItemsForProfile(
      "profile-stories",
      [
        job("job-comic", "profile-comic"),
        job("job-stories", "profile-stories"),
        job("job-legacy-stories", undefined, "source-stories"),
        job("job-unknown", undefined, "source-unknown"),
      ],
      [],
      new Set(["source-stories"]),
    );

    expect(items.map((item) => item.id)).toEqual(["job-stories", "job-legacy-stories"]);
  });

  it("counts an export's processing row and richer export row once", () => {
    const exportJob: ExportJob = {
      ...job("job-export", "profile-stories"),
      type: "export",
      jobId: "job-export",
      exportId: "export-1",
      candidateTitle: "The ring joke",
    };

    const items = mergeActivityItems([job("job-export", "profile-stories")], [exportJob]);

    expect(items).toEqual([exportJob]);
    expect(liveActivityCount(items)).toBe(1);
  });

  it("counts failed work separately without double-counting an export twin", () => {
    const failedRow = { ...job("job-failed", "profile-stories"), status: "failed" as const };
    const failedExport: ExportJob = {
      ...failedRow,
      type: "export",
      jobId: failedRow.id,
      exportId: "export-failed",
      candidateTitle: "The failed render",
    };

    const items = mergeActivityItems([failedRow], [failedExport]);

    expect(failedActivityCount(items)).toBe(1);
    expect(liveActivityCount(items)).toBe(0);
  });

  it("keeps paused work active while identifying that it is not running", () => {
    const items = [{ ...job("job-paused", "profile-stories"), status: "paused" as const }];

    expect(liveActivityCount(items)).toBe(1);
    expect(pausedActivityCount(items)).toBe(1);
  });
});
