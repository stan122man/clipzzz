import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Captions,
  Check,
  Clock3,
  ExternalLink,
  Film,
  FolderOpen,
  Inbox,
  LoaderCircle,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCcw,
  Search,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { api } from "../api";
import type { CandidateStatus, CandidateSummary, ExportJob, ProcessingJob } from "../types";
import { formatTime } from "../lib/timeline";

type SidebarTab = "clips" | "jobs";

interface CandidateSidebarProps {
  candidates: CandidateSummary[];
  jobs: ProcessingJob[];
  exports: ExportJob[];
  activeCandidateId?: string;
  onSelectCandidate: (id: string) => void;
  onImport: () => void;
  importBusy: boolean;
  onJobAction: (job: ProcessingJob, action: "cancel" | "retry" | "pause" | "resume") => void;
}

const STATUS_LABELS: Record<CandidateStatus, string> = {
  new: "New",
  reviewing: "Reviewing",
  approved: "Approved",
  rejected: "Rejected",
  exported: "Exported",
};

function CandidateCard({ candidate, active, onClick }: { candidate: CandidateSummary; active: boolean; onClick: () => void }) {
  return (
    <button className={`candidate-card ${active ? "is-active" : ""}`} onClick={onClick} type="button">
      <div className="candidate-thumb">
        {candidate.thumbnailUrl ? <img alt="" src={candidate.thumbnailUrl} /> : <Film aria-hidden="true" size={19} />}
        <span className="candidate-duration">{formatTime(candidate.duration)}</span>
      </div>
      <div className="candidate-copy">
        <div className="candidate-title-row">
          <strong>{candidate.title}</strong>
          <span className={`status-dot status-${candidate.status}`} title={STATUS_LABELS[candidate.status]} />
        </div>
        <span className="candidate-source">{candidate.sourceName}</span>
        <p>{candidate.transcriptPreview || "Transcript is still being prepared."}</p>
        <div className="candidate-meta">
          <span className="score-pill"><Sparkles size={11} /> {candidate.scores.overall}</span>
          <span>{formatTime(candidate.start)} – {formatTime(candidate.end)}</span>
          <span className={`status-label status-${candidate.status}`}>{STATUS_LABELS[candidate.status]}</span>
        </div>
      </div>
    </button>
  );
}

function JobIcon({ status }: { status: ProcessingJob["status"] }) {
  if (status === "completed") return <Check size={15} />;
  if (status === "failed") return <AlertTriangle size={15} />;
  if (status === "cancelled") return <X size={15} />;
  if (status === "paused") return <Pause size={14} />;
  if (status === "running") return <LoaderCircle className="spin" size={15} />;
  return <Clock3 size={15} />;
}

function isExportJob(job: ProcessingJob | ExportJob): job is ExportJob {
  return "exportId" in job && Boolean(job.exportId);
}

const EXPORT_FORMAT_LABELS: Record<string, string> = {
  source: "Original",
  portrait_9_16: "9:16",
  portrait_4_5: "4:5",
  square_1_1: "1:1",
  landscape_16_9: "16:9",
};

function exportStyleSummary(job: ExportJob): string | undefined {
  if (!job.renderStyle) return undefined;
  return [
    job.renderStyle.fontFamily,
    job.renderStyle.animation ? (job.renderStyle.animation === "none" ? "Static captions" : `Word ${job.renderStyle.animation}`) : undefined,
    job.renderStyle.format ? EXPORT_FORMAT_LABELS[job.renderStyle.format] ?? job.renderStyle.format : undefined,
  ].filter(Boolean).join(" · ") || undefined;
}

/** "35 min", "7 h 55 min", "42 s": short enough to sit beside a step name. */
export function formatStepTime(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s`;
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/**
 * Where a job's time went, step by step. A long episode can run for hours;
 * this is what shows which step took them, during the run and afterwards.
 */
export function JobStepTimes({ job }: { job: ProcessingJob | ExportJob }) {
  const steps = job.stepTimings ?? [];
  // One quick step says nothing the card does not already show.
  if (steps.length < 2 && !steps.some((step) => (step.seconds ?? 0) >= 60)) return null;
  const total = steps.reduce((sum, step) => sum + (step.seconds ?? 0), 0);
  const longest = Math.max(...steps.map((step) => step.seconds ?? 0));
  return <details className="job-step-times">
    <summary>Time per step{total >= 1 ? ` · ${formatStepTime(total)} ${steps.some((step) => step.running) ? "so far" : "in all"}` : ""}</summary>
    <ol>{steps.map((step, index) => <li className={step.seconds !== undefined && step.seconds === longest && steps.length > 1 ? "longest" : undefined} key={`${step.step}-${index}`}>
      <span>{step.step}</span>
      <strong>{step.running ? "running now" : step.seconds === undefined ? "interrupted" : formatStepTime(step.seconds)}</strong>
    </li>)}</ol>
  </details>;
}

export function JobCard({ job, onAction, onOpenProject }: { job: ProcessingJob | ExportJob; onAction: (action: "cancel" | "retry" | "pause" | "resume") => void; onOpenProject?: (sourceId: string) => void }) {
  const canCancel = job.status === "queued" || job.status === "running" || job.status === "paused";
  const canPause = job.status === "queued" || job.status === "running";
  const canResume = job.status === "paused";
  const canRetry = job.status === "failed" || job.status === "cancelled";
  const completedExport = isExportJob(job) && job.status === "completed";
  const completedProject = !isExportJob(job) && job.status === "completed" && Boolean(job.sourceId && onOpenProject);
  const exportStyle = isExportJob(job) ? exportStyleSummary(job) : undefined;
  const [opening, setOpening] = useState<"file" | "folder" | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);

  const openOutput = async (target: "file" | "folder") => {
    if (!isExportJob(job) || !job.exportId || opening) return;
    setOpening(target);
    setOpenError(null);
    try {
      if (target === "file") await api.openExport(job.exportId);
      else await api.openExportFolder(job.exportId);
    } catch (caught) {
      setOpenError(caught instanceof Error ? caught.message : "The exported file could not be opened.");
    } finally {
      setOpening(null);
    }
  };

  return (
    <article className="job-card">
      <div className={`job-icon job-${job.status}`}><JobIcon status={job.status} /></div>
      <div className="job-main">
        <div className="job-title-row">
          <strong>{isExportJob(job) && job.candidateTitle ? job.candidateTitle : job.label}</strong>
          <span>{Math.round(job.progress)}%</span>
        </div>
        <span className="job-type">{isExportJob(job) ? job.label : job.type.replaceAll("_", " ")} · {job.status}</span>
        {isExportJob(job) && (job.sourceName || job.profileName || job.timelineRevision) && <div className="job-export-context">
          {job.sourceName && <span title={job.sourceName}>{job.sourceName}</span>}
          {job.profileName && <span title={job.profileName}>{job.profileName}</span>}
          {job.timelineRevision && <span>Revision {job.timelineRevision}</span>}
        </div>}
        {isExportJob(job) && (job.templateName || exportStyle) && <div className="job-export-style" title={job.styleSource === "export_snapshot" ? "Style captured when this export was queued" : "Style recovered from the immutable exported timeline revision"}><Captions aria-hidden="true" size={12} /><span><strong>{job.templateName ?? "Saved render style"}</strong>{exportStyle && <small>{exportStyle}</small>}</span></div>}
        <div className="progress-track"><span style={{ width: `${job.progress}%` }} /></div>
        <JobStepTimes job={job} />
        {(job.error || job.message) && <p className={job.error ? "job-error" : ""}>{job.error || job.message}</p>}
        {completedExport && (
          <div className="job-output-actions">
            <button disabled={opening !== null} onClick={() => void openOutput("file")} title={job.outputPath || "Open exported video"} type="button">
              {opening === "file" ? <LoaderCircle className="spin" size={12} /> : <ExternalLink size={12} />} Open file
            </button>
            <button disabled={opening !== null} onClick={() => void openOutput("folder")} type="button">
              {opening === "folder" ? <LoaderCircle className="spin" size={12} /> : <FolderOpen size={12} />} Open folder
            </button>
          </div>
        )}
        {completedProject && job.sourceId && <div className="job-output-actions"><button onClick={() => onOpenProject?.(job.sourceId!)} type="button"><FolderOpen size={12} /> {job.targetStage === "candidates" ? "Review clips" : "Open project"}</button></div>}
        {openError && <p className="job-error" role="alert">{openError}</p>}
      </div>
      {(canCancel || canRetry) && <div className="job-control-actions">
        {canRetry ? <button aria-label="Retry job" className="icon-button subtle" onClick={() => onAction("retry")} title="Retry" type="button"><RefreshCcw size={14} /></button> : <>
          <button aria-label={canResume ? "Resume job" : "Pause job"} className="icon-button subtle" onClick={() => onAction(canResume ? "resume" : "pause")} title={canResume ? "Resume" : "Pause"} type="button">{canResume ? <Play size={13} /> : <Pause size={13} />}</button>
          <button aria-label="Cancel job" className="icon-button subtle" onClick={() => onAction("cancel")} title="Cancel" type="button"><Square size={12} /></button>
        </>}
      </div>}
    </article>
  );
}

export function CandidateSidebar({
  candidates,
  jobs,
  exports,
  activeCandidateId,
  onSelectCandidate,
  onImport,
  importBusy,
  onJobAction,
}: CandidateSidebarProps) {
  const [tab, setTab] = useState<SidebarTab>("clips");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<CandidateStatus | "all">("all");
  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return candidates.filter((candidate) => {
      const statusMatches = status === "all" || candidate.status === status;
      const queryMatches = !normalized || `${candidate.title} ${candidate.sourceName} ${candidate.transcriptPreview}`.toLowerCase().includes(normalized);
      return statusMatches && queryMatches;
    });
  }, [candidates, query, status]);
  const queueItems = useMemo(() => {
    const unique = new Map<string, ProcessingJob | ExportJob>();
    jobs.forEach((job) => unique.set(job.id, job));
    // Prefer export records because they retain exportId/outputPath for open actions.
    exports.forEach((job) => unique.set(job.id, job));
    return [...unique.values()];
  }, [exports, jobs]);
  const activeJobs = queueItems.filter((job) => ["queued", "running", "paused"].includes(job.status)).length;

  return (
    <aside className="candidate-sidebar panel-surface">
      <div className="sidebar-tabs" role="tablist" aria-label="Workspace queue">
        <button className={tab === "clips" ? "active" : ""} onClick={() => setTab("clips")} role="tab" type="button">
          <Inbox size={15} /> Clips <span>{candidates.length}</span>
        </button>
        <button className={tab === "jobs" ? "active" : ""} onClick={() => setTab("jobs")} role="tab" type="button">
          <Clock3 size={15} /> Jobs {activeJobs > 0 && <span className="live-count">{activeJobs}</span>}
        </button>
      </div>

      {tab === "clips" ? (
        <>
          <div className="sidebar-tools">
            <label className="search-control">
              <Search size={14} />
              <input aria-label="Search clips" onChange={(event) => setQuery(event.target.value)} placeholder="Search candidates" value={query} />
            </label>
            <select aria-label="Filter by status" onChange={(event) => setStatus(event.target.value as CandidateStatus | "all")} value={status}>
              <option value="all">All</option>
              <option value="new">New</option>
              <option value="reviewing">Reviewing</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="exported">Exported</option>
            </select>
          </div>
          <div className="sidebar-section-heading">
            <span>{filtered.length} in queue</span>
            <button aria-label="Queue options" className="icon-button subtle" type="button"><MoreHorizontal size={16} /></button>
          </div>
          <div className="candidate-list">
            {filtered.map((candidate) => (
              <CandidateCard
                active={candidate.id === activeCandidateId}
                candidate={candidate}
                key={candidate.id}
                onClick={() => onSelectCandidate(candidate.id)}
              />
            ))}
            {!filtered.length && (
              <div className="compact-empty">
                <Inbox size={24} />
                <strong>{candidates.length ? "No clips match" : "Your review queue is clear"}</strong>
                <p>{candidates.length ? "Try another search or status." : "Import a local video to create the first candidates."}</p>
                {!candidates.length && <button className="secondary-button" disabled={importBusy} onClick={onImport} type="button">Import video</button>}
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="jobs-list">
          <div className="sidebar-section-heading"><span>Processing & exports</span><span>{queueItems.length}</span></div>
          {queueItems.map((job) => <JobCard job={job} key={job.id} onAction={(action) => onJobAction(job, action)} />)}
          {!queueItems.length && (
            <div className="compact-empty">
              <Clock3 size={24} />
              <strong>No background jobs</strong>
              <p>Imports, transcription, analysis, and exports will appear here.</p>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
