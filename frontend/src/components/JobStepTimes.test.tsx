import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { normalizeJob } from "../api";
import type { ProcessingJob } from "../types";
import { JobCard, JobStepTimes, formatStepTime } from "./CandidateSidebar";

const job = (extra: Partial<ProcessingJob> = {}): ProcessingJob => ({
  id: "job-1", type: "process_source", label: "Codex Auto Clip Ready — 10 Clips", status: "completed", progress: 100, ...extra,
});

// The nine-hour episode: nearly all of it was one step.
const nineHours = [
  { step: "Creating 720p proxy", seconds: 2100, running: false },
  { step: "Transcribing speech", seconds: 28512, running: false },
  { step: "Checking word timings", seconds: 706, running: false },
  { step: "Claude is scanning the full episode", seconds: 60, running: false },
];

describe("time per step on a job card", () => {
  it("writes a step's time the short way", () => {
    expect(formatStepTime(0.2)).toBe("1 s");
    expect(formatStepTime(42)).toBe("42 s");
    expect(formatStepTime(2100)).toBe("35 min");
    expect(formatStepTime(28512)).toBe("7 h 55 min");
    expect(formatStepTime(3600)).toBe("1 h 0 min");
  });

  it("reads the steps the app reports and leaves older jobs alone", () => {
    const loaded = normalizeJob({ id: "job-1", status: "running", step_timings: [
      { step: "Transcribing speech", started_at: "2026-11-13 21:55:00", seconds: 28512, running: false },
      { step: "Cut off", started_at: "2026-11-14 05:00:00", seconds: null, running: false },
      { step: "Checking word timings", started_at: "2026-11-14 05:50:21", seconds: null, running: true },
    ] });
    expect(loaded.stepTimings).toEqual([
      { step: "Transcribing speech", startedAt: "2026-11-13 21:55:00", seconds: 28512, running: false },
      { step: "Cut off", startedAt: "2026-11-14 05:00:00", running: false },
      { step: "Checking word timings", startedAt: "2026-11-14 05:50:21", running: true },
    ]);
    expect(normalizeJob({ id: "old", status: "completed" })).not.toHaveProperty("stepTimings");
  });

  it("shows where a finished job's time went and marks the longest step", () => {
    render(<JobCard job={job({ stepTimings: nineHours })} onAction={() => undefined} />);
    const summary = screen.getByText("Time per step · 8 h 43 min in all");
    fireEvent.click(summary);
    const rows = [...summary.closest("details")!.querySelectorAll("li")];
    expect(rows.map((row) => row.textContent)).toEqual([
      "Creating 720p proxy35 min", "Transcribing speech7 h 55 min", "Checking word timings12 min", "Claude is scanning the full episode1 min",
    ]);
    expect(rows.filter((row) => row.className === "longest").map((row) => row.textContent)).toEqual(["Transcribing speech7 h 55 min"]);
  });

  it("says which step is running now and which one a restart cut off", () => {
    render(<JobStepTimes job={job({ status: "running", stepTimings: [
      { step: "Creating 720p proxy", seconds: 2100, running: false },
      { step: "Transcribing speech", running: false },
      { step: "Transcribing speech", running: true },
    ] })} />);
    expect(screen.getByText("Time per step · 35 min so far")).toBeInTheDocument();
    expect(screen.getByText("interrupted")).toBeInTheDocument();
    expect(screen.getByText("running now")).toBeInTheDocument();
  });

  it("stays out of the way for jobs with nothing worth showing", () => {
    const { container, rerender } = render(<JobStepTimes job={job()} />);
    expect(container).toBeEmptyDOMElement();                      // a job from before step times were kept
    rerender(<JobStepTimes job={job({ stepTimings: [{ step: "Rendering 1080x1920 captions", seconds: 14, running: false }] })} />);
    expect(container).toBeEmptyDOMElement();                      // one quick step
    rerender(<JobStepTimes job={job({ stepTimings: [{ step: "Transcribing speech", seconds: 900, running: false }] })} />);
    expect(container).not.toBeEmptyDOMElement();                  // one long step is worth showing
  });
});
