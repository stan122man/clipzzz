import type { AppNotification } from "../types";

export function newestUnseenNotification(
  observedIds: ReadonlySet<string> | null,
  notifications: AppNotification[],
): AppNotification | undefined {
  if (!observedIds) return undefined;
  return notifications.find((item) => !item.read && !observedIds.has(item.id));
}
