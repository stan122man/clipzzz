import { LoaderCircle } from "lucide-react";
import type { CandidateSummary } from "../types";

/**
 * A clip is in the library the moment it is made, but an AI chat can keep
 * editing it and a framing pass can run for minutes after that. Until that
 * work has finished and saved, the clip's card cannot be opened and says why.
 */
export function clipProcessingProps(candidate: Pick<CandidateSummary, "processing">) {
  return candidate.processing
    ? { "aria-busy": true as const, disabled: true, title: `${candidate.processing}. It opens when it is finished.` }
    : {};
}

/** Replaces a card's "Open editor" hint while the clip is still being worked on. */
export function ClipProcessingNote({ candidate }: { candidate: Pick<CandidateSummary, "processing"> }) {
  if (!candidate.processing) return null;
  return <span className="clip-processing-note" role="status"><LoaderCircle className="spin" size={12} /> Still processing</span>;
}

/** What to tell someone who tries to open such a clip another way (a shortcut, a link). */
export function clipProcessingMessage(candidate: Pick<CandidateSummary, "processing" | "title">): string {
  return `"${candidate.title}" is not ready yet. ${candidate.processing}. It opens when it is finished.`;
}
