import { describe, expect, it } from "vitest";
import { createDefaultTimeline } from "./timeline";
import { TimelineSaveQueue } from "./timelineSaveQueue";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, reject, resolve };
}

describe("TimelineSaveQueue", () => {
  it("serializes snapshots and advances expected revisions", async () => {
    const first = deferred<number>();
    const calls: Array<{ expected?: number; start: number }> = [];
    const queue = new TimelineSaveQueue(async (_candidateId, timeline, expectedRevision) => {
      calls.push({ expected: expectedRevision, start: timeline.clip_start });
      if (calls.length === 1) return first.promise;
      return 9;
    });
    queue.initialize("clip", 7);
    const original = createDefaultTimeline(10, 20, []);
    const saveOne = queue.save("clip", { ...original, clip_start: 11 });
    const saveTwo = queue.save("clip", { ...original, clip_start: 12 });

    expect(queue.hasPending("clip")).toBe(true);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(calls).toEqual([{ expected: 7, start: 11 }]);
    first.resolve(8);
    await saveOne;
    await saveTwo;
    expect(queue.hasPending("clip")).toBe(false);
    expect(calls).toEqual([
      { expected: 7, start: 11 },
      { expected: 8, start: 12 },
    ]);
  });

  it("deduplicates the same snapshot while it is pending", async () => {
    const write = deferred<number>();
    const queue = new TimelineSaveQueue(() => write.promise);
    const timeline = createDefaultTimeline(0, 2, []);
    const save = queue.save("clip", timeline);
    expect(save).toBe(queue.save("clip", timeline));
    write.resolve(1);
    await save;
  });

  it("continues with the latest full snapshot after a failed write", async () => {
    const expectedRevisions: Array<number | undefined> = [];
    const queue = new TimelineSaveQueue(async (_candidateId, _timeline, expectedRevision) => {
      expectedRevisions.push(expectedRevision);
      if (expectedRevisions.length === 1) throw new Error("temporary failure");
      return 4;
    });
    queue.initialize("clip", 3);
    const timeline = createDefaultTimeline(0, 2, []);
    const failed = queue.save("clip", { ...timeline, clip_start: 0.1 });
    const latest = queue.save("clip", { ...timeline, clip_start: 0.2 });

    await expect(failed).rejects.toThrow("temporary failure");
    await expect(latest).resolves.toMatchObject({ revision: 4 });
    expect(expectedRevisions).toEqual([3, 3]);
  });
});


it("only retries against a newer revision when the user explicitly confirms, and keeps the old revision on another conflict", async () => {
  const revisions: Array<number | undefined> = [];
  let accepts = false;
  const queue = new TimelineSaveQueue(async (_id,_timeline,revision) => {
    revisions.push(revision);
    if (!accepts) throw new Error("conflict");
    return 30;
  });
  queue.initialize("clip",12);
  const timeline=createDefaultTimeline(0,10,[]);
  await expect(queue.save("clip",timeline)).rejects.toThrow("conflict");
  await expect(queue.save("clip",timeline,29)).rejects.toThrow("conflict");
  expect(queue.revisionFor("clip")).toBe(12);
  accepts=true;
  await expect(queue.save("clip",timeline,29)).resolves.toMatchObject({revision:30});
  expect(queue.revisionFor("clip")).toBe(30);
  expect(revisions).toEqual([12,29,29]);
});
