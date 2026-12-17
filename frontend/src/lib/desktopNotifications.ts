import type { AppNotification } from "../types";

const STORAGE_KEY = "stanley.windowsAlertsEnabled";

interface DesktopNotificationApi {
  notification_capabilities: () => Promise<{ available?: boolean; provider?: string; local_only?: boolean }>;
  show_notification: (title: string, message: string, severity: AppNotification["severity"]) => Promise<{ shown?: boolean }>;
}

interface PywebviewWindow extends Window {
  pywebview?: { api?: Partial<DesktopNotificationApi> };
}

function desktopApi(): Partial<DesktopNotificationApi> | undefined {
  return (window as PywebviewWindow).pywebview?.api;
}

export function windowsAlertsEnabled(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

export function setWindowsAlertsEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(enabled));
  } catch {
    // The durable in-app notification list remains available if storage is blocked.
  }
}

export async function windowsAlertCapability(): Promise<{ available: boolean; enabled: boolean }> {
  const api = desktopApi();
  if (!api?.notification_capabilities || !api.show_notification) return { available: false, enabled: false };
  try {
    const capability = await api.notification_capabilities();
    return { available: capability.available === true, enabled: windowsAlertsEnabled() };
  } catch {
    return { available: false, enabled: false };
  }
}

export async function showWindowsAlert(notification: AppNotification): Promise<boolean> {
  if (!windowsAlertsEnabled()) return false;
  const api = desktopApi();
  if (!api?.show_notification) return false;
  try {
    const result = await api.show_notification(notification.title, notification.message, notification.severity);
    return result.shown === true;
  } catch {
    return false;
  }
}
