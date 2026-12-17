import { describe, expect, it } from "vitest";
import type { AppNotification } from "../types";
import { newestUnseenNotification } from "./notificationUpdates";

const alert = (id: string, read = false): AppNotification => ({
  id,
  kind: "job",
  severity: "success",
  title: `Alert ${id}`,
  message: "Ready",
  actionView: "activity",
  read,
});

describe("newestUnseenNotification", () => {
  it("does not replay unread history on initial load", () => {
    expect(newestUnseenNotification(null, [alert("old")])).toBeUndefined();
  });

  it("returns the newest unread alert that appeared after the last refresh", () => {
    expect(newestUnseenNotification(new Set(["old"]), [alert("new"), alert("old")])?.id).toBe("new");
  });

  it("ignores newly observed alerts that are already read", () => {
    expect(newestUnseenNotification(new Set(["old"]), [alert("read", true), alert("old")])).toBeUndefined();
  });
});
