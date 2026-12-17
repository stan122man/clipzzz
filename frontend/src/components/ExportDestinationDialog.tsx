import { useEffect, useState } from "react";
import { FolderOpen, LoaderCircle, RefreshCcw, X } from "lucide-react";
import type { EditTimeline, ExportDestination } from "../types";

export type ExportResolution = "720p" | "1080p" | "4k";

const FORMAT_DIMENSIONS: Record<ExportResolution, Record<string, readonly [number, number]>> = {
  "720p": {
    portrait_9_16: [720, 1280],
    portrait_4_5: [720, 900],
    square_1_1: [720, 720],
    landscape_16_9: [1280, 720],
  },
  "1080p": {
    portrait_9_16: [1080, 1920],
    portrait_4_5: [1080, 1350],
    square_1_1: [1080, 1080],
    landscape_16_9: [1920, 1080],
  },
  "4k": {
    portrait_9_16: [2160, 3840],
    portrait_4_5: [2160, 2700],
    square_1_1: [2160, 2160],
    landscape_16_9: [3840, 2160],
  },
};

function dimensionsFor(
  resolution: ExportResolution,
  format?: EditTimeline["output"]["format"],
  currentWidth?: number,
  currentHeight?: number,
): readonly [number, number] {
  if (format && format !== "source" && FORMAT_DIMENSIONS[resolution][format]) {
    return FORMAT_DIMENSIONS[resolution][format];
  }
  if (format === "source" && currentWidth && currentHeight) {
    const targetShort = resolution === "720p" ? 720 : resolution === "4k" ? 2160 : 1080;
    const scale = targetShort / Math.max(1, Math.min(currentWidth, currentHeight));
    const w = Math.max(2, Math.round((currentWidth * scale) / 2) * 2);
    const h = Math.max(2, Math.round((currentHeight * scale) / 2) * 2);
    return [w, h];
  }
  return FORMAT_DIMENSIONS[resolution].portrait_9_16;
}

const QUALITY_OPTIONS: Array<{ id: ExportResolution; label: string; subtitle: string }> = [
  { id: "720p", label: "720p", subtitle: "Faster · smaller file" },
  { id: "1080p", label: "1080p", subtitle: "Standard · best for socials" },
  { id: "4k", label: "4K", subtitle: "Ultra · best for 4K sources" },
];

interface ExportDestinationDialogProps {
  busy: boolean;
  destinations: ExportDestination[];
  error: string | null;
  loading: boolean;
  onClose: () => void;
  onExport: (destinationId: string, resolution: ExportResolution) => void;
  onRefresh: () => void;
  outputFormat?: EditTimeline["output"]["format"];
  outputWidth?: number;
  outputHeight?: number;
  root: string;
}

function initialResolutionFor(outputFormat?: EditTimeline["output"]["format"], outputWidth?: number, outputHeight?: number): ExportResolution {
  if (outputFormat === "source" || !outputWidth || !outputHeight) return "1080p";
  const shortSide = Math.min(outputWidth, outputHeight);
  if (shortSide <= 720) return "720p";
  if (shortSide >= 2160) return "4k";
  return "1080p";
}

export function ExportDestinationDialog({
  busy,
  destinations,
  error,
  loading,
  onClose,
  onExport,
  onRefresh,
  outputFormat,
  outputWidth,
  outputHeight,
  root,
}: ExportDestinationDialogProps) {
  const [resolution, setResolution] = useState<ExportResolution>(() => initialResolutionFor(outputFormat, outputWidth, outputHeight));
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dimW, dimH] = dimensionsFor(resolution, outputFormat, outputWidth, outputHeight);
  useEffect(() => {
    if (!busy) setSelectedId(null);
  }, [busy]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== "Escape" || busy) return;
      event.preventDefault();
      onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, onClose]);
  return (
    <div className="modal-backdrop export-destination-backdrop" onMouseDown={(event) => {
      if (!busy && event.target === event.currentTarget) onClose();
    }} role="presentation">
      <div aria-labelledby="export-destination-title" aria-modal="true" className="export-destination-dialog" role="dialog">
        <header>
          <div>
            <strong id="export-destination-title">Choose export folder</strong>
            <span>Changes saved. Choose export quality and where to save your finished clip.</span>
          </div>
          <button aria-label="Close export folders" className="icon-button subtle" disabled={busy} onClick={onClose} type="button"><X size={16} /></button>
        </header>

        <div className="export-version-options" role="group" aria-label="Export quality">
          {QUALITY_OPTIONS.map((option) => {
            const [optW, optH] = dimensionsFor(option.id, outputFormat, outputWidth, outputHeight);
            return (
              <button
                aria-pressed={resolution === option.id}
                disabled={busy}
                key={option.id}
                onClick={() => setResolution(option.id)}
                title={`Export at ${optW}×${optH}`}
                type="button"
              >
                <strong>{option.label}</strong>
                <small>{option.subtitle}</small>
              </button>
            );
          })}
        </div>
        <p className="export-version-help">
          Exports your current edit at {dimW}×{dimH} (standard FFmpeg scaling). Any changes are saved automatically before export.
        </p>

        <div className="export-destination-root"><FolderOpen size={15} /><span>{root || "Loading export folder…"}</span></div>

        <div className="export-destination-list">
          {loading ? <div className="export-destination-state"><LoaderCircle className="spin" size={20} /> Finding folders…</div> : error ? (
            <div className="export-destination-state error"><span>{error}</span><button className="secondary-button" onClick={onRefresh} type="button"><RefreshCcw size={14} /> Try again</button></div>
          ) : destinations.length ? destinations.map((destination) => (
            <button aria-label={`Export to ${destination.name}`} className="export-destination-option" disabled={busy} key={destination.id} onClick={() => { setSelectedId(destination.id); onExport(destination.id, resolution); }} type="button">
              <span className="export-destination-icon"><FolderOpen size={20} /></span>
              <span><strong>{destination.name}</strong><small>{destination.path}</small></span>
              {busy && selectedId === destination.id ? <LoaderCircle className="spin" size={16} /> : <span className="export-destination-arrow">→</span>}
            </button>
          )) : <div className="export-destination-state">Add a folder inside this location, then refresh.</div>}
        </div>

        <footer>
          <span>New folders appear automatically whenever you open this chooser.</span>
          <button className="secondary-button" disabled={busy || loading} onClick={onRefresh} type="button"><RefreshCcw size={14} /> Refresh folders</button>
        </footer>
      </div>
    </div>
  );
}
