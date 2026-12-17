import { ApiError } from "../api";

export interface SaveConflictState {
  candidateId: string;
  currentRevision: number;
  recoverySaved: boolean;
  open: boolean;
}

/** Dismissing a conflict is not permission to overwrite the saved timeline. */
export function updateSaveConflict(
  previous: SaveConflictState | null,
  incoming: Omit<SaveConflictState, "open">,
  explicitSave: boolean,
): SaveConflictState {
  const same = previous?.candidateId === incoming.candidateId
    && previous.currentRevision === incoming.currentRevision;
  return { ...incoming, open: explicitSave || !same || previous.open || !incoming.recoverySaved };
}

export function timelineSaveConflict(error: unknown): { currentRevision: number; recoverySaved: boolean } | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const details = error.details;
  if (details?.code !== "timeline_revision_conflict" && !/^timeline changed: expected revision/.test(error.message)) return null;
  const currentRevision = Number(details?.current_revision ?? error.message.match(/current revision (\d+)/)?.[1]);
  return Number.isInteger(currentRevision) && currentRevision > 0
    ? { currentRevision, recoverySaved: details?.recovery_saved === true } : null;
}
