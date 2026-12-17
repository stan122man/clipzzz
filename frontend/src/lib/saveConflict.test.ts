import { expect,it } from "vitest";
import { ApiError } from "../api";
import { timelineSaveConflict, updateSaveConflict } from "./saveConflict";
it("reads structured conflicts and old-server messages without treating unrelated 409s as replace permission", () => {
  expect(timelineSaveConflict(new ApiError("Changed",409,{code:"timeline_revision_conflict",current_revision:29,recovery_saved:true}))).toEqual({currentRevision:29,recoverySaved:true});
  expect(timelineSaveConflict(new ApiError("timeline changed: expected revision 12, current revision 29",409))).toEqual({currentRevision:29,recoverySaved:false});
  expect(timelineSaveConflict(new ApiError("Another request is running",409))).toBeNull();
  expect(timelineSaveConflict(new Error("timeline changed: expected revision 12, current revision 29"))).toBeNull();
});


it("keeps repeated backed-up autosave conflicts dismissed but reopens for an explicit save or a new version", () => {
  const incoming = { candidateId: "clip", currentRevision: 33, recoverySaved: true };
  const first = updateSaveConflict(null, incoming, false);
  expect(first.open).toBe(true);
  const dismissed = { ...first, open: false };
  expect(updateSaveConflict(dismissed, incoming, false).open).toBe(false);
  expect(updateSaveConflict(dismissed, incoming, true).open).toBe(true);
  expect(updateSaveConflict(dismissed, { ...incoming, currentRevision: 34 }, false).open).toBe(true);
  expect(updateSaveConflict(dismissed, { ...incoming, candidateId: "other" }, false).open).toBe(true);
  expect(updateSaveConflict(dismissed, { ...incoming, recoverySaved: false }, false).open).toBe(true);
});
