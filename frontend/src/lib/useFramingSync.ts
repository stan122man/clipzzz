import { useEffect, useRef, useState } from "react";
import type { CandidateDetail } from "../types";

export interface FramingStatus {
  revision: number;
  active: boolean;
  /** `editor` names the model doing the pass, e.g. "Astra" or "Claude Opus 5.5". */
  job: { id: string; status: string; stage: string; error?: string | null; editor?: string } | null;
}

const editorName = (state: FramingStatus) => state.job?.editor || "Astra";

function framingReviewMessage(state: FramingStatus): string {
  if (state.job?.status === "failed" || state.job?.status === "cancelled") {
    return `${editorName(state)} framing stopped early. Review the saved work before exporting.`;
  }
  return state.job?.status === "completed" && state.job.stage === "Needs attention"
    ? `${editorName(state)} editing is complete and saved. Some scenes need review before exporting.`
    : "";
}

/** Other windows and Studio can launch workers independently of this editor. */
export function useFramingSync(options: {
  candidateId?: string;
  status: (id: string) => Promise<FramingStatus>;
  read: (id: string) => Promise<CandidateDetail>;
  revision: () => number | undefined;
  clean: () => boolean;
  ownAgentBusy: () => boolean;
  apply: (detail: CandidateDetail) => void;
}) {
  const latest = useRef(options); latest.current = options;
  const locked = useRef(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const id = options.candidateId;
    let cancelled = false;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    locked.current = Boolean(id);
    setMessage(id ? "Checking whether visual framing is still running…" : "");
    const poll = async () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      if (timer !== undefined) { clearTimeout(timer); timer = undefined; }
      let nextDelay = 2000;
      try {
        const state = await latest.current.status(id!);
        if (cancelled) return;
        if (state.active) {
          locked.current = true;
          setMessage(`${editorName(state)} is still framing this clip. You can preview it; editing unlocks after the final save.`);
        } else if (!latest.current.ownAgentBusy() && state.revision > (latest.current.revision() ?? 0)) {
          if (!latest.current.clean()) {
            locked.current = false;
            setMessage(`${editorName(state)} has stopped. Your unsaved changes were kept—use Save changes to resolve the two versions.`);
          } else {
            locked.current = true;
            setMessage("Loading the final saved framing…");
            const detail = await latest.current.read(id!);
            const check = await latest.current.status(id!);
            if (cancelled) return;
            // Recheck after the asynchronous read: never load a partial result,
            // another clip, or replace edits made while the request was pending.
            if (!check.active && check.revision === detail.timelineRevision && latest.current.clean() && !latest.current.ownAgentBusy()) {
              latest.current.apply(detail);
              locked.current = false;
              setMessage(framingReviewMessage(check));
              nextDelay = 8000;
            } else if (!check.active && !latest.current.clean()) {
              locked.current = false;
              setMessage(`${editorName(check)} has stopped. Your unsaved changes were kept—use Save changes to resolve the two versions.`);
            }
          }
        } else {
          locked.current = false;
          setMessage(framingReviewMessage(state));
          if (!latest.current.ownAgentBusy()) {
            nextDelay = 8000;
          }
        }
      } catch {
        if (!cancelled) {
          locked.current = true;
          setMessage("Cannot confirm whether visual framing has finished. Reconnecting; your on-screen edit is kept.");
        }
      } finally {
        inFlight = false;
        if (!cancelled && document.visibilityState !== "hidden") {
          if (timer !== undefined) clearTimeout(timer);
          timer = setTimeout(poll, nextDelay);
        }
      }
    };
    const onVisibility = () => {
      if (cancelled || !id) return;
      if (document.visibilityState === "hidden") {
        if (timer !== undefined) { clearTimeout(timer); timer = undefined; }
      } else if (!inFlight) {
        if (timer !== undefined) { clearTimeout(timer); timer = undefined; }
        void poll();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    if (id) void poll();
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (timer !== undefined) clearTimeout(timer);
      locked.current = false;
    };
  }, [options.candidateId]);
  return { locked, message };
}
