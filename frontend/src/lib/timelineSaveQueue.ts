import type { EditTimeline } from "../types";

export type TimelineWriter = (
  candidateId: string,
  timeline: EditTimeline,
  expectedRevision?: number,
) => Promise<number>;

export interface TimelineSaveResult {
  revision: number;
  serialized: string;
}

/**
 * Serializes timeline writes so every request is based on the revision returned
 * by the preceding request. Full timeline snapshots make a later queued save a
 * safe retry even when an earlier write failed.
 */
export class TimelineSaveQueue {
  private tail: Promise<void> = Promise.resolve();
  private readonly revisions = new Map<string, number>();
  private readonly pending = new Map<string, { serialized: string; promise: Promise<TimelineSaveResult> }>();

  constructor(private readonly writer: TimelineWriter) {}

  initialize(candidateId: string, revision?: number): void {
    if (revision !== undefined && Number.isFinite(revision)) this.revisions.set(candidateId, revision);
  }

  hasPending(candidateId: string): boolean {
    return this.pending.has(candidateId);
  }

  revisionFor(candidateId: string): number | undefined {
    return this.revisions.get(candidateId);
  }

  save(candidateId: string, timeline: EditTimeline, confirmedRevision?: number): Promise<TimelineSaveResult> {
    const serialized = JSON.stringify(timeline);
    const pending = this.pending.get(candidateId);
    if (confirmedRevision === undefined && pending?.serialized === serialized) return pending.promise;

    const promise = this.tail.catch(() => undefined).then(async () => {
      // Only an explicit conflict-resolution choice supplies this override.
      // Never advance the known revision until that compare-and-save succeeds.
      const revision = await this.writer(candidateId, timeline, confirmedRevision ?? this.revisions.get(candidateId));
      this.revisions.set(candidateId, revision);
      return { revision, serialized };
    });
    this.tail = promise.then(() => undefined, () => undefined);
    this.pending.set(candidateId, { serialized, promise });
    void promise.then(
      () => {
        if (this.pending.get(candidateId)?.promise === promise) this.pending.delete(candidateId);
      },
      () => {
        if (this.pending.get(candidateId)?.promise === promise) this.pending.delete(candidateId);
      },
    );
    return promise;
  }
}
