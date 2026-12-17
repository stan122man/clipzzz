import { AlertTriangle, Bell, CheckCheck, CheckCircle2, CircleEllipsis, ExternalLink, Info, MonitorDot, X } from "lucide-react";
import { useEffect, useState } from "react";
import { setWindowsAlertsEnabled, windowsAlertCapability } from "../lib/desktopNotifications";
import type { AppNotification } from "../types";

interface NotificationsPanelProps {
  open: boolean;
  notifications: AppNotification[];
  unread: number;
  onClose: () => void;
  onMarkAllRead: () => void;
  onOpenNotification: (notification: AppNotification) => void;
}

export function NotificationsPanel({ open, notifications, unread, onClose, onMarkAllRead, onOpenNotification }: NotificationsPanelProps) {
  const [windowsAlerts, setWindowsAlerts] = useState<{ available: boolean; enabled: boolean }>({ available: false, enabled: false });
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open]);
  useEffect(() => {
    if (!open) return;
    let active = true;
    void windowsAlertCapability().then((status) => { if (active) setWindowsAlerts(status); });
    return () => { active = false; };
  }, [open]);
  if (!open) return null;
  return (
    <aside aria-label="Notifications" aria-modal="true" className="notification-drawer" role="dialog">
      <header><div><span><Bell size={16} /></span><div><strong>Notifications</strong><small>{unread ? `${unread} unread` : "You’re all caught up"}</small></div></div><button aria-label="Close notifications" className="icon-button" onClick={onClose} type="button"><X size={17} /></button></header>
      <div className="notification-toolbar"><span>Long-running work and discovery</span><button disabled={!unread} onClick={onMarkAllRead} type="button"><CheckCheck size={13} /> Mark all read</button></div>
      {windowsAlerts.available && <div className="windows-alert-setting"><span><MonitorDot size={16} /><span><strong>Windows alerts</strong><small>Show completions while Clipzzz is open</small></span></span><button aria-checked={windowsAlerts.enabled} aria-label="Windows alerts" className={windowsAlerts.enabled ? "enabled" : ""} onClick={() => { const enabled = !windowsAlerts.enabled; setWindowsAlertsEnabled(enabled); setWindowsAlerts((current) => ({ ...current, enabled })); }} role="switch" type="button"><i /></button></div>}
      <div className="notification-list">
        {notifications.length ? notifications.map((notification) => {
          const Icon = notification.severity === "error" ? AlertTriangle : notification.severity === "success" ? CheckCircle2 : Info;
          return <article className={`${notification.read ? "read" : "unread"} severity-${notification.severity}`} key={notification.id}><span><Icon size={15} /></span><div><div><strong>{notification.title}</strong>{!notification.read && <i>New</i>}</div><p>{notification.message}</p><small>{notification.createdAt ? new Date(notification.createdAt).toLocaleString("en-GB") : "Recent"}</small>{notification.actionView && <button onClick={() => onOpenNotification(notification)} type="button">Open {notification.actionView === "activity" ? "Activity" : notification.actionView === "discovery" ? "Discovery" : "Clips"} <ExternalLink size={11} /></button>}</div></article>;
        }) : <div className="notification-empty"><CircleEllipsis size={25} /><strong>No notifications yet</strong><p>Completed jobs, failed work and new feed metadata will appear here.</p></div>}
      </div>
      <footer>Navigation only · No automatic retry or approval</footer>
    </aside>
  );
}
