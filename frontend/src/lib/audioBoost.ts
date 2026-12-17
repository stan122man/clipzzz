/**
 * Lets the editor preview play a clip's sound above 100%.
 *
 * A media element's own volume stops at 1, so boosted parts are routed through
 * a Web Audio gain. Routing is permanent for an element and silent while the
 * audio context is not running, so it is only attached once the context is
 * confirmed running; until then (and wherever Web Audio is unavailable)
 * callers play everything proportionally quieter instead.
 */

interface Boost { context: AudioContext; gain: GainNode }

const boosts = new WeakMap<HTMLMediaElement, Boost>();
let sharedContext: AudioContext | null | undefined;

function audioContext(): AudioContext | null {
  if (sharedContext !== undefined && sharedContext?.state !== "closed") return sharedContext;
  const Context = typeof window === "undefined" ? undefined
    : window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  try {
    sharedContext = Context ? new Context() : null;
  } catch {
    sharedContext = null;
  }
  const current = sharedContext;
  // A device change can suspend a running context; routed media is silent
  // until it resumes.
  current?.addEventListener("statechange", () => {
    if (current.state === "closed") {
      if (sharedContext === current) sharedContext = undefined;
      return;
    }
    if (current.state !== "running") void current.resume().catch(() => undefined);
  });
  return sharedContext;
}

function boostFor(media: HTMLMediaElement): Boost | null {
  const existing = boosts.get(media);
  if (existing) return existing.context.state === "running" ? existing : null;
  const context = audioContext();
  if (!context) return null;
  if (context.state !== "running") {
    void context.resume().catch(() => undefined);
    return null;
  }
  try {
    const gain = context.createGain();
    context.createMediaElementSource(media).connect(gain).connect(context.destination);
    const boost = { context, gain };
    boosts.set(media, boost);
    return boost;
  } catch {
    return null;
  }
}

/**
 * Play `media` at `level` (1 = untouched source), where `peak` is the loudest
 * level the clip reaches. Returns the scale every other preview track must
 * apply to stay in balance: 1 when the true level is playing, below 1 when
 * the whole mix had to be turned down to fit.
 */
export function setMediaLevel(media: HTMLMediaElement, level: number, peak: number): number {
  const wanted = Number.isFinite(level) ? Math.max(0, level) : 1;
  const safePeak = Number.isFinite(peak) ? Math.max(0, peak) : 1;
  const routed = boosts.get(media);
  if (safePeak <= 1 && !routed) {
    media.volume = Math.min(1, wanted);
    return 1;
  }
  const boost = boostFor(media);
  if (boost) {
    media.volume = 1;
    boost.gain.gain.value = wanted;
    return 1;
  }
  if (routed) {
    // Routed but the context is not running: nothing is audible either way.
    // Keep the gain current so sound returns at the right level.
    routed.gain.gain.value = wanted;
    media.volume = 1;
    return 1;
  }
  const scale = 1 / Math.max(1, safePeak);
  media.volume = Math.min(1, wanted * scale);
  return scale;
}
