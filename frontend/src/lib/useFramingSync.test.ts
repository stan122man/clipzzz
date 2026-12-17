import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useFramingSync, type FramingStatus } from "./useFramingSync";
import type { CandidateDetail } from "../types";
afterEach(() => vi.useRealTimers());
function setup() {
  vi.useFakeTimers();
  const state: FramingStatus = { active: true, revision: 4, job: { id: "job", status: "running", stage: "Framing" } };
  const status = vi.fn(async () => state);
  const detail = { id: "clip", timelineRevision: 33 } as CandidateDetail;
  const read = vi.fn(async () => detail);
  const apply = vi.fn();
  const clean = vi.fn(() => true);
  const hook = renderHook(({ id }) => useFramingSync({ candidateId: id, status, read, apply, clean, revision: () => 4, ownAgentBusy: () => false }), { initialProps: { id: "clip" } });
  return { ...hook, status, read, apply, clean, state, detail };
}
it("keeps intermediate revisions locked, then loads the final version before unlocking", async () => {
  const s=setup(); await act(async()=>{});
  expect(s.result.current.locked.current).toBe(true);
  expect(s.read).not.toHaveBeenCalled();
  s.status.mockResolvedValue({ ...s.state, active: false, revision: 33, job: { ...s.state.job!, status: "completed" } });
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.apply).toHaveBeenCalledWith(s.detail);
  expect(s.result.current.locked.current).toBe(false);
});
it("never replaces unsaved human changes", async () => {
  const s=setup(); await act(async()=>{}); s.clean.mockReturnValue(false);
  s.status.mockResolvedValue({ ...s.state, active:false, revision:33 });
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.apply).not.toHaveBeenCalled();
  expect(s.result.current.message).toContain("unsaved changes were kept");
  expect(s.result.current.locked.current).toBe(false);
});
it("does not apply a final read when a new worker starts during it", async () => {
  const s=setup(); await act(async()=>{});
  s.status.mockResolvedValueOnce({ ...s.state, active:false, revision:33 }).mockResolvedValue(s.state);
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.apply).not.toHaveBeenCalled(); expect(s.result.current.locked.current).toBe(true);
});
it("keeps edits safe on connection failure, then reconnects", async () => {
  const s=setup(); await act(async()=>{}); s.status.mockRejectedValueOnce(new Error("offline"));
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.message).toContain("Reconnecting");
  expect(s.result.current.locked.current).toBe(true);
  s.status.mockResolvedValue({ ...s.state, active:false, revision:4 });
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.locked.current).toBe(false);
});
it("discards late responses after navigation", async () => {
  const s=setup(); await act(async()=>{});
  let resolve!: (value: CandidateDetail)=>void;
  s.read.mockImplementation(()=>new Promise(r=>{resolve=r;}));
  s.status.mockResolvedValue({ ...s.state, active:false, revision:33 });
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  s.unmount(); await act(async()=>{resolve(s.detail);});
  expect(s.apply).not.toHaveBeenCalled();
});

it.each([4,33])("unlocks completed review flags without claiming editing stopped early (revision %s)", async revision => {
  const s=setup(); await act(async()=>{});
  s.status.mockResolvedValue({active:false,revision,job:{id:"job",status:"completed",stage:"Needs attention"}});
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.locked.current).toBe(false);
  expect(s.result.current.message).toContain("complete and saved");
  expect(s.result.current.message).not.toContain("stopped early");
  expect(s.apply).toHaveBeenCalledTimes(revision===33 ? 1 : 0);
});

it.each(["failed","cancelled"])("still reports genuinely %s jobs as incomplete", async status => {
  const s=setup(); await act(async()=>{});
  s.status.mockResolvedValue({active:false,revision:33,job:{id:"job",status,stage:"Needs attention"}});
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.message).toContain("stopped early");
  expect(s.result.current.locked.current).toBe(false);
});

it("names the model that is doing the framing instead of always saying Astra", async () => {
  const s=setup(); await act(async()=>{});
  expect(s.result.current.message).toContain("Astra is still framing");
  s.status.mockResolvedValue({ ...s.state, job: { ...s.state.job!, editor: "Claude Opus 5.5" } });
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.message).toContain("Claude Opus 5.5 is still framing");
  s.status.mockResolvedValue({active:false,revision:4,job:{id:"job",status:"completed",stage:"Needs attention",editor:"Claude Opus 5.5"}});
  await act(()=>vi.advanceTimersByTimeAsync(2000));
  expect(s.result.current.message).toBe("Claude Opus 5.5 editing is complete and saved. Some scenes need review before exporting.");
});
