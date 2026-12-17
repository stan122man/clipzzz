import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppNotification } from "../types";
import { setWindowsAlertsEnabled, showWindowsAlert, windowsAlertCapability, windowsAlertsEnabled } from "./desktopNotifications";

const notification: AppNotification = {
  id: "notification-1",
  kind: "job",
  severity: "success",
  title: "Processing complete",
  message: "The clips are ready.",
  read: false,
};

function installBridge(available = true) {
  const notification_capabilities = vi.fn().mockResolvedValue({ available, local_only: true });
  const show_notification = vi.fn().mockResolvedValue({ shown: true });
  Object.defineProperty(window, "pywebview", { configurable: true, value: { api: { notification_capabilities, show_notification } } });
  return { notification_capabilities, show_notification };
}

describe("desktop notifications", () => {
  beforeEach(() => {
    window.localStorage.clear();
    Reflect.deleteProperty(window, "pywebview");
  });

  it("stays unavailable in an ordinary browser", async () => {
    await expect(windowsAlertCapability()).resolves.toEqual({ available: false, enabled: false });
    await expect(showWindowsAlert(notification)).resolves.toBe(false);
  });

  it("requires an explicit persisted opt-in before showing an alert", async () => {
    const bridge = installBridge();
    await expect(windowsAlertCapability()).resolves.toEqual({ available: true, enabled: false });
    await expect(showWindowsAlert(notification)).resolves.toBe(false);
    expect(bridge.show_notification).not.toHaveBeenCalled();

    setWindowsAlertsEnabled(true);

    expect(windowsAlertsEnabled()).toBe(true);
    await expect(showWindowsAlert(notification)).resolves.toBe(true);
    expect(bridge.show_notification).toHaveBeenCalledWith("Processing complete", "The clips are ready.", "success");
  });

  it("does not report an unavailable native provider as usable", async () => {
    installBridge(false);
    setWindowsAlertsEnabled(true);
    await expect(windowsAlertCapability()).resolves.toEqual({ available: false, enabled: true });
  });
});
