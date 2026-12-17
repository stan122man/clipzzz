import { useEffect, useRef, useState } from "react";

export interface FilmstripFrame {
  slot: number;
  time: number;
  url: string;
}

const MAX_SHARED_SAMPLES = 720;
const sharedSampleCache = new Map<string, string>();

/** Capture frames sampled from finished-clip time, so removed footage never
 * occupies space in the filmstrip.
 */
export function useFilmstrip(
  mediaUrl: string | undefined,
  sourceSampleTimes: number[],
  playing: boolean,
  options?: { debounceMs?: number; persist?: boolean },
): FilmstripFrame[] {
  const debounceMs = options?.debounceMs ?? 60;
  const persist = options?.persist ?? true;
  const [frames, setFrames] = useState<FilmstripFrame[]>([]);
  const cacheRef = useRef(new Map<string, FilmstripFrame[]>());
  const sampleCacheRef = useRef(sharedSampleCache);
  const previousMediaRef = useRef(mediaUrl);
  const rememberFrames = (key: string, value: FilmstripFrame[]) => {
    cacheRef.current.set(key, value);
    while (cacheRef.current.size > 6) {
      const oldest = cacheRef.current.keys().next().value;
      if (oldest === undefined) break;
      cacheRef.current.delete(oldest);
    }
  };
  // Keep samples distinct at deep zoom. Quarter-second rounding made several
  // neighbouring thumbnails show the same frame just when precise cutting
  // mattered most.
  const sampleKey = sourceSampleTimes.map((time) => (Math.round(time * 1000) / 1000).toFixed(3)).join(",");

  useEffect(() => {
    if (previousMediaRef.current !== mediaUrl) {
      previousMediaRef.current = mediaUrl;
      setFrames([]);
    }
    if (!mediaUrl || !sampleKey || typeof document === "undefined") {
      setFrames([]);
      return;
    }
    const sampleTimes = sampleKey.split(",").map(Number);
    const cacheKey = `${mediaUrl}:${sampleKey}`;
    const cached = cacheRef.current.get(cacheKey);
    if (cached) {
      setFrames(cached);
      return;
    }
    const sessionKey = `stanley-filmstrip:${cacheKey}`;
    if (persist) {
      try {
        const stored = window.sessionStorage.getItem(sessionKey);
        if (stored) {
          const restored = JSON.parse(stored) as FilmstripFrame[];
          if (restored.length === sampleTimes.length && restored.every((frame) => typeof frame.url === "string")) {
            rememberFrames(cacheKey, restored);
            setFrames(restored);
            return;
          }
        }
      } catch {
        // Storage can be unavailable in privacy mode; frame capture still works.
      }
    }
    // Re-map cached source frames to the NEW slots immediately after a cut or
    // reorder. Keeping the previous slots would show removed footage until
    // playback stops. Missing samples use the ordinary artwork placeholders.
    const knownFrames = sampleTimes.flatMap((time, slot) => {
      const url = sampleCacheRef.current.get(`${mediaUrl}:${time.toFixed(3)}`);
      return url ? [{ slot, time, url }] : [];
    });
    setFrames(knownFrames);
    if (knownFrames.length === sampleTimes.length) {
      rememberFrames(cacheKey, knownFrames);
      return;
    }
    // Background seeks contend for the same decoder/disk as the preview.
    // Keep captured samples visible and resume missing samples when paused.
    if (playing) return;
    let cancelled = false;
    const controller = new AbortController();
    const activeVideo = document.createElement("video");
    activeVideo.muted = true;
    activeVideo.preload = "auto";
    activeVideo.src = mediaUrl;
    let released = false;
    const releaseVideo = () => {
      if (released) return;
      released = true;
      activeVideo.removeAttribute("src");
      activeVideo.load();
    };

    const capture = async () => {
      if (cancelled) return;
      const canvas = document.createElement("canvas");
      const context = canvas.getContext("2d");
      if (!context) return;
      const waitForMedia = (event: "loadeddata" | "seeked", action?: () => void) => new Promise<void>((resolve, reject) => {
        const finish = (error?: Error) => {
          window.clearTimeout(timeout);
          activeVideo.removeEventListener(event, ready);
          activeVideo.removeEventListener("error", failed);
          controller.signal.removeEventListener("abort", aborted);
          if (error) reject(error); else resolve();
        };
        const ready = () => finish();
        const failed = () => finish(new Error("proxy unavailable"));
        const aborted = () => finish(new Error("thumbnail capture cancelled"));
        const timeout = window.setTimeout(() => finish(new Error("thumbnail capture timed out")), 8000);
        activeVideo.addEventListener(event, ready, { once: true });
        activeVideo.addEventListener("error", failed, { once: true });
        controller.signal.addEventListener("abort", aborted, { once: true });
        if (controller.signal.aborted) { aborted(); return; }
        try { action?.(); } catch { failed(); }
      });

      const collected: FilmstripFrame[] = [];
      try {
        if (activeVideo.readyState < 2 && !activeVideo.error) {
          await waitForMedia("loadeddata");
        }
        if (activeVideo.error) throw new Error("proxy unavailable");
        canvas.width = 128;
        canvas.height = Math.max(1, Math.round(128 * (activeVideo.videoHeight / Math.max(1, activeVideo.videoWidth))));
        const maxSeek = Number.isFinite(activeVideo.duration) && activeVideo.duration > 0
          ? Math.max(0, activeVideo.duration - .02)
          : Number.POSITIVE_INFINITY;
        const knownBySlot = new Map(knownFrames.map((frame) => [frame.slot, frame]));
        for (let slot = 0; slot < sampleTimes.length; slot += 1) {
          if (cancelled) return;
          const time = Math.min(Math.max(0, sampleTimes[slot]), maxSeek);
          const frameKey = `${mediaUrl}:${sampleTimes[slot].toFixed(3)}`;
          let url = sampleCacheRef.current.get(frameKey);
          if (!url) {
            if (Math.abs(activeVideo.currentTime - time) > .0005 || activeVideo.seeking) {
              await waitForMedia("seeked", () => { activeVideo.currentTime = time; });
            }
            if (cancelled) return;
            context.drawImage(activeVideo, 0, 0, canvas.width, canvas.height);
            url = canvas.toDataURL("image/jpeg", 0.55);
            sampleCacheRef.current.set(frameKey, url);
            if (sampleCacheRef.current.size > MAX_SHARED_SAMPLES) {
              const oldest = sampleCacheRef.current.keys().next().value;
              if (oldest) sampleCacheRef.current.delete(oldest);
            }
          }
          const entry = { slot, time, url };
          collected.push(entry);
          knownBySlot.set(slot, entry);
          if (!cancelled && (slot === 0 || slot % 4 === 3)) {
            setFrames([...knownBySlot.values()].sort((a, b) => a.slot - b.slot));
          }
        }
        if (!cancelled) {
          rememberFrames(cacheKey, collected);
          if (persist) {
            try {
              const keys = Object.keys(window.sessionStorage).filter((key) => key.startsWith("stanley-filmstrip:") && key !== sessionKey);
              while (keys.length >= 4) window.sessionStorage.removeItem(keys.shift()!);
              window.sessionStorage.setItem(sessionKey, JSON.stringify(collected));
            } catch {
              // A full storage quota must never block the editor timeline.
            }
          }
          setFrames(collected);
        }
      } catch {
        if (!cancelled) setFrames(collected.length ? collected : knownFrames);
      } finally {
        releaseVideo();
      }
    };
    const timer = window.setTimeout(() => void capture(), debounceMs);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller.abort();
      releaseVideo();
    };
  }, [debounceMs, mediaUrl, persist, sampleKey, playing]);

  return frames;
}
