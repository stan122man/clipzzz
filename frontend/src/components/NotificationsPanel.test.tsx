import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppNotification } from "../types";
import { NotificationsPanel } from "./NotificationsPanel";

const notification: AppNotification = {
  id: "notification-1",
  kind: "job",
  severity: "success",
  title: "Processing complete",
  message: "Episode.mp4: Clips are ready for review.",
  actionView: "activity",
  read: false,
  createdAt: "2026-07-10T10:00:00Z",
};

describe("NotificationsPanel", () => {
  beforeEach(() => {
    window.localStorage.clear();
    Reflect.deleteProperty(window, "pywebview");
  });

  it("shows durable status and only exposes navigation/read actions", () => {
    const onMarkAllRead = vi.fn();
    const onOpenNotification = vi.fn();
    render(<NotificationsPanel notifications={[notification]} onClose={vi.fn()} onMarkAllRead={onMarkAllRead} onOpenNotification={onOpenNotification} open unread={1} />);

    expect(screen.getByText("1 unread")).toBeInTheDocument();
    expect(screen.getByText("Processing complete")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /retry|approve|cancel/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Activity" }));
    expect(onOpenNotification).toHaveBeenCalledWith(notification);
    fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    expect(onMarkAllRead).toHaveBeenCalled();
  });

  it("renders nothing while closed", () => {
    render(<NotificationsPanel notifications={[]} onClose={vi.fn()} onMarkAllRead={vi.fn()} onOpenNotification={vi.fn()} open={false} unread={0} />);
    expect(screen.queryByRole("dialog", { name: "Notifications" })).not.toBeInTheDocument();
  });

  it("offers an opt-in switch only inside the native app", async () => {
    Object.defineProperty(window, "pywebview", { configurable: true, value: { api: {
      notification_capabilities: vi.fn().mockResolvedValue({ available: true, local_only: true }),
      show_notification: vi.fn().mockResolvedValue({ shown: true }),
    } } });
    render(<NotificationsPanel notifications={[]} onClose={vi.fn()} onMarkAllRead={vi.fn()} onOpenNotification={vi.fn()} open unread={0} />);

    const toggle = await screen.findByRole("switch", { name: "Windows alerts" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText("Show completions while Clipzzz is open")).toBeInTheDocument();
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    expect(window.localStorage.getItem("stanley.windowsAlertsEnabled")).toBe("true");
  });
});
