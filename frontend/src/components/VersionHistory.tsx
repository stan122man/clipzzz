import { useEffect, useState } from "react";
import { api } from "../api";
import { formatRuntime } from "../lib/timeline";
import type { TimelineRevisionSummary } from "../types";

interface Props {
  id: string;
  busy: number | null;
  flush: () => Promise<void>;
  onClose: () => void;
  onRestore: (revision: number) => void;
}

const pageSize = 30;

export function VersionHistory({ id, busy, flush, onClose, onRestore }: Props) {
  const [versions, setVersions] = useState<TimelineRevisionSummary[]>([]);
  const [hideAutosaves, setHideAutosaves] = useState(false);
  const [before, setBefore] = useState<number>();
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    void (async () => {
      if (!before) {
        // Still open Versions even when an autosave flush fails (e.g., 409 conflict)
        // so the user can always inspect and restore saved revisions.
        await flush().catch(() => undefined);
      }
      if (!active) return;
      const page = await api.timelineRevisions(id, { before, hideAutosaves, limit: pageSize + 1 });
      if (!active) return;
      setMore(page.length > pageSize);
      setVersions((items) => [...(before ? items : []), ...page.slice(0, pageSize)]);
    })().catch((caught) => {
      if (active) setError(caught instanceof Error ? caught.message : "Couldn’t load versions.");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [before, flush, hideAutosaves, id, retry]);

  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && busy === null) {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [busy, onClose]);

  return <>
    <div className="version-history-backdrop" onMouseDown={() => { if (busy === null) onClose(); }} />
    <div aria-label="Version history" className="version-history-menu" role="dialog" aria-modal="true">
      <header>
        <strong>Versions</strong>
        <span>Restoring creates a new version. Your edits stay in history.</span>
        <label><input type="checkbox" checked={hideAutosaves} disabled={busy !== null} onChange={(event) => {
          setVersions([]);
          setBefore(undefined);
          setHideAutosaves(event.target.checked);
        }} /> Hide autosaves</label>
      </header>
      <div className="version-history-list" key={String(hideAutosaves)}>
        {versions.map((item) => <div className="version-history-row" key={item.revision}>
          <div>
            <strong>v{item.revision} · {(() => {
              const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(item.createdAt) ? item.createdAt.replace(" ", "T") : `${item.createdAt.replace(" ", "T")}Z`;
              const date = new Date(iso);
              return Number.isNaN(date.getTime()) ? item.createdAt : date.toLocaleString([], {
                day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
              });
            })()}{item.author === "agent" ? " · AI edit" : ""}</strong>
            <small>{item.sceneCount} chunk{item.sceneCount === 1 ? "" : "s"} · {item.cutCount} cut{item.cutCount === 1 ? "" : "s"} · {formatRuntime(item.duration, true)}
              {item.cutCount > 0 && item.sourceSpan ? ` (from ${formatRuntime(item.sourceSpan, true)})` : ""} · {item.reason}</small>
          </div>
          <button disabled={busy !== null} onClick={() => onRestore(item.revision)} type="button">{busy === item.revision ? "Restoring…" : "Restore"}</button>
        </div>)}
        {loading ? <p className="version-history-empty" role="status">Loading versions…</p>
          : error ? <div className="version-history-row"><small role="alert">{error}</small><button type="button" onClick={() => setRetry((n) => n + 1)}>Retry</button></div>
          : !versions.length ? <p className="version-history-empty">No saved versions here.</p>
          : more && <div className="version-history-row"><button type="button" disabled={busy !== null} onClick={() => setBefore(versions.at(-1)?.revision)}>Show older versions</button></div>}
      </div>
    </div>
  </>;
}
