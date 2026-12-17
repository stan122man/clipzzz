import { useEffect } from "react";

/** One refresh at a time; paused work is not active work. Give the video
 * decoder priority without hiding completion/error notifications indefinitely. */
export function useBackgroundRefresh(
  refresh: () => Promise<unknown>,
  hasLiveWork: boolean,
  playing: boolean,
  isBusy: () => boolean,
): void {
  useEffect(() => {
    let cancelled = false;
    let timer = 0;
    const schedule = () => {
      if (cancelled) return;
      const delay = document.hidden ? 60000 : hasLiveWork ? (playing ? 15000 : 3500) : 30000;
      timer = window.setTimeout(async () => {
        try { if (!isBusy()) await refresh(); }
        finally { schedule(); }
      }, delay);
    };
    schedule();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [refresh, hasLiveWork, playing, isBusy]);
}
