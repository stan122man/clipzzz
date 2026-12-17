import { useEffect, useState } from 'react';
import { HardDrive } from 'lucide-react';
import { api, type PlaybackStorageStatus } from '../api';

const gb = (bytes: number) => `${(bytes / 1e9).toFixed(1)} GB`;

export function StorageSettings() {
  const [data, setData] = useState<PlaybackStorageStatus>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  const run = async (work: () => Promise<PlaybackStorageStatus>, action = '') => {
    setBusy(true);
    setMessage('');
    try {
      const result = await work();
      setData(result);
      setMessage(
        result.deferred
          ? 'Cleanup deferred while work is running. It will retry automatically.'
          : action === 'clean'
            ? `Freed ${gb(result.freed_bytes || 0)}. Protected files were kept.`
            : action === 'save'
              ? 'Cache target saved. Old playback files are checked every five minutes.'
              : '',
      );
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'Storage information is unavailable.');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void run(() => api.playbackStorage());
  }, []);

  const limitBytes = Math.max(1e9, (data?.limit_gb ?? 20) * 1e9);
  const protectedPct = data ? Math.min(100, (data.protected_bytes / limitBytes) * 100) : 0;
  const reclaimablePct = data
    ? Math.min(100 - protectedPct, (data.reclaimable_bytes / limitBytes) * 100)
    : 0;

  return (
    <section className="settings-card settings-storage-card" aria-labelledby="storage-heading">
      <header>
        <span><HardDrive size={18} /></span>
        <div>
          <h2 id="storage-heading">Playback storage</h2>
          <p>Smooth previews without keeping every episode copy forever.</p>
        </div>
        {data && (
          <strong className="storage-usage-ratio">
            {gb(data.used_bytes)} / {data.limit_gb} GB
          </strong>
        )}
      </header>

      {data && (
        <>
          <div className="storage-meter" aria-hidden="true">
            <div className="storage-meter-protected" style={{ width: `${protectedPct}%` }} />
            <div className="storage-meter-reclaimable" style={{ width: `${reclaimablePct}%` }} />
          </div>

          <dl className="settings-facts storage-facts">
            <div><dt>Managed playback files</dt><dd>{gb(data.used_bytes)}</dd></div>
            <div><dt><i className="storage-dot is-protected" />Protected working files</dt><dd>{gb(data.protected_bytes)}</dd></div>
            <div><dt><i className="storage-dot is-reclaimable" />Safe to rebuild</dt><dd>{gb(data.reclaimable_bytes)}</dd></div>
          </dl>

          <div className="storage-controls-row">
            <label>
              <span>Playback cache target</span>
              <select
                aria-label="Playback cache target"
                disabled={busy}
                onChange={(e) => void run(() => api.setPlaybackStorageLimit(Number(e.target.value)), 'save')}
                value={data.limit_gb}
              >
                {[...new Set([10, 20, 40, 80, 120, data.limit_gb])].sort((a, b) => a - b).map((n) => (
                  <option key={n} value={n}>{n} GB{n === 20 ? ' — recommended' : ''}</option>
                ))}
              </select>
            </label>

            <button
              className="secondary-button"
              disabled={busy || !data}
              onClick={() => void run(() => api.cleanPlaybackStorage(), 'clean')}
              type="button"
            >
              {busy ? 'Checking storage…' : 'Clean old playback files to target'}
            </button>
          </div>

          <p className="storage-safety-note">
            Full episodes, exports, B-roll, music, images and saved edits are never removed.
          </p>
          {data.over_budget && (
            <p className="storage-over-note" role="status">
              Above target: protected or busy files stay safe, even when that means using more space.
            </p>
          )}
        </>
      )}

      {!data && (
        <button
          className="secondary-button settings-wide-action"
          disabled={busy || !data}
          onClick={() => void run(() => api.cleanPlaybackStorage(), 'clean')}
          type="button"
        >
          {busy ? 'Checking storage…' : 'Clean old playback files to target'}
        </button>
      )}

      {message && <p className="storage-status-message" role="status">{message}</p>}
    </section>
  );
}
