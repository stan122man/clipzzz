import { ShieldCheck } from "lucide-react";
import { useEffect, useRef } from "react";

export function SaveConflictDialog({ currentRevision, recoverySaved, busy, onKeep, onClose }: {
  currentRevision: number; recoverySaved: boolean; busy: boolean; onKeep: () => void; onClose: () => void;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  useEffect(() => { dialogRef.current?.focus(); }, []);
  return <div className="modal-backdrop save-conflict-backdrop" onKeyDown={(event) => event.stopPropagation()}>
    <section ref={dialogRef} tabIndex={-1} className="save-conflict-dialog" role="dialog" aria-modal="true" aria-labelledby="save-conflict-title">
      <ShieldCheck size={24} />
      <h2 id="save-conflict-title">Keep your finished edit</h2>
      <p>Another editor or AI saved version {currentRevision} while this window was open. There is no limit on how many changes you can make.</p>
      <p><strong>Your on-screen changes are still here.</strong> {recoverySaved ? "A recovery copy has also been saved." : "Keep this window open until saving succeeds."}</p>
      <p>Keep your on-screen edit as a new version. The other saved version stays in <strong>Versions</strong>, so neither is lost.</p>
      <p>Choose <strong>Keep my on-screen edit</strong> to resolve this. <strong>Keep editing</strong> hides this warning; use <strong>Resolve save</strong> when you are ready. Keep this window open until then.</p>
      <footer>
        <button className="secondary-button" disabled={busy} onClick={onClose} type="button">Keep editing</button>
        <button className="primary-button" disabled={busy} onClick={onKeep} type="button">{busy ? "Saving your edit…" : "Keep my on-screen edit"}</button>
      </footer>
      <small>After saving, click Export again. Nothing is exported automatically.</small>
    </section>
  </div>;
}
