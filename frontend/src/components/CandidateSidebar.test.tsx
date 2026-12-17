import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { ExportJob, ProcessingJob } from "../types";
import { CandidateSidebar } from "./CandidateSidebar";

const exportJob: ExportJob = {
  id: "job-export-1",
  jobId: "job-export-1",
  exportId: "export-1",
  candidateId: "clip-1",
  candidateTitle: "A complete joke",
  type: "export",
  label: "Final export",
  status: "completed",
  progress: 100,
  outputPath: "C:\\outputs\\clip.mp4",
  templateId: "template-pop",
  templateName: "Comic Pop",
  renderStyle: { fontFamily: "Impact", animation: "pop", format: "portrait_9_16", layout: "center" },
  styleSource: "export_snapshot",
};

const duplicateProcessingJob: ProcessingJob = {
  id: "job-export-1",
  type: "export",
  label: "Export clip",
  status: "completed",
  progress: 100,
};

afterEach(() => vi.restoreAllMocks());

describe("CandidateSidebar export jobs", () => {
  it("deduplicates export processing jobs and opens the file or folder by export id", async () => {
    const openFile = vi.spyOn(api, "openExport").mockResolvedValue();
    const openFolder = vi.spyOn(api, "openExportFolder").mockResolvedValue();
    render(
      <CandidateSidebar
        candidates={[]}
        exports={[exportJob]}
        importBusy={false}
        jobs={[duplicateProcessingJob]}
        onImport={vi.fn()}
        onJobAction={vi.fn()}
        onSelectCandidate={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("tab", { name: /Jobs/ }));
    expect(screen.getByText(/Final export · completed/)).toBeInTheDocument();
    expect(screen.getByText("Comic Pop")).toBeInTheDocument();
    expect(screen.getByText("Impact · Word pop · 9:16")).toBeInTheDocument();
    expect(screen.getByTitle("Style captured when this export was queued")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open file" }));
    await waitFor(() => expect(openFile).toHaveBeenCalledWith("export-1"));
    fireEvent.click(screen.getByRole("button", { name: "Open folder" }));
    await waitFor(() => expect(openFolder).toHaveBeenCalledWith("export-1"));
  });

  it("offers distinct pause, resume, and cancel controls for durable jobs", () => {
    const onJobAction = vi.fn();
    const running: ProcessingJob = { id: "job-running", type: "process_source", label: "Transcribing", status: "running", progress: 45 };
    const paused: ProcessingJob = { id: "job-paused", type: "process_source", label: "Paused", status: "paused", progress: 25 };
    render(<CandidateSidebar candidates={[]} exports={[]} importBusy={false} jobs={[running, paused]} onImport={vi.fn()} onJobAction={onJobAction} onSelectCandidate={vi.fn()} />);
    fireEvent.click(screen.getByRole("tab", { name: /Jobs/ }));

    fireEvent.click(screen.getByRole("button", { name: "Pause job" }));
    expect(onJobAction).toHaveBeenCalledWith(running, "pause");
    fireEvent.click(screen.getByRole("button", { name: "Resume job" }));
    expect(onJobAction).toHaveBeenCalledWith(paused, "resume");
    fireEvent.click(screen.getAllByRole("button", { name: "Cancel job" })[1]);
    expect(onJobAction).toHaveBeenCalledWith(paused, "cancel");
  });
});
