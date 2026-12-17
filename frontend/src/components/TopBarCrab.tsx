import { useEffect, useRef, useSyncExternalStore } from "react";
import crabWalk from "../assets/branding/crab-walk.png";
import { currentAppearance, subscribeAppearance } from "../lib/appearance";
import "./TopBarCrab.css";

// The little logo crab that wanders along the empty middle of the top bar: it
// scuttles somewhere, has a rest, then picks a new spot. Click it and it hops.
// Settings > Appearance turns it off; with "reduce motion" on it just sits still.
// Sprite: scripts/make_crab_sprite.py.

const FRAMES = 4;
const REST_FRAME = 3; // standing upright
const SPEED = 24; // pixels per second: a calm stroll
const STEP_MS = 125; // time per leg pose
const CRAB_WIDTH = 24;
const MIN_ROOM = 70; // narrower than this, the crab stays home

export function TopBarCrab() {
  const enabled = useSyncExternalStore(subscribeAppearance, () => currentAppearance().topBarCrab);
  return enabled ? <CrabWalker /> : null;
}

function CrabWalker() {
  const lane = useRef<HTMLDivElement>(null);
  const crab = useRef<HTMLButtonElement>(null);
  const sprite = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const laneEl = lane.current, crabEl = crab.current, spriteEl = sprite.current;
    if (!laneEl || !crabEl || !spriteEl) return undefined;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let width = laneEl.clientWidth;
    let x = Math.random() * Math.max(0, width - CRAB_WIDTH);
    let target = x, facing = 1, frame = REST_FRAME, lastStep = 0;
    let restUntil = performance.now() + 1200 + Math.random() * 2500;
    let last = performance.now();
    let raf = 0;
    let restTimer = 0;
    let lastDrawKey = "";

    const draw = () => {
      const visible = width >= MIN_ROOM;
      const roundedX = x.toFixed(1);
      const key = `${visible ? 1 : 0}:${roundedX}:${facing}:${frame}`;
      if (key === lastDrawKey) return;
      lastDrawKey = key;
      crabEl.style.visibility = visible ? "visible" : "hidden";
      crabEl.style.transform = `translateX(${roundedX}px)`;
      spriteEl.style.transform = facing < 0 ? "scaleX(-1)" : "";
      spriteEl.style.backgroundPosition = `${(frame * 100) / (FRAMES - 1)}% 0`;
    };

    const pickTarget = () => {
      const room = Math.max(0, width - CRAB_WIDTH);
      let next = Math.random() * room;
      if (Math.abs(next - x) < 60) next = x < room / 2 ? Math.min(room, x + 60 + Math.random() * room / 2) : Math.max(0, x - 60 - Math.random() * room / 2);
      return next;
    };

    const scheduleWake = (delayMs: number) => {
      if (still || restTimer) return;
      restTimer = window.setTimeout(() => {
        restTimer = 0;
        if (width < MIN_ROOM || document.hidden) return;
        last = performance.now();
        raf = requestAnimationFrame(tick);
      }, Math.max(50, Math.round(delayMs)));
    };

    const tick = (now: number) => {
      raf = 0;
      if (width < MIN_ROOM || document.hidden) return;
      const seconds = Math.min(0.1, (now - last) / 1000);
      last = now;
      if (now < restUntil) {
        draw();
        scheduleWake(restUntil - now);
        return;
      }
      const gap = target - x;
      if (Math.abs(gap) < 0.5) {
        x = target;
        frame = REST_FRAME;
        const restMs = 1500 + Math.random() * 5000;
        restUntil = now + restMs;
        target = pickTarget();
        draw();
        scheduleWake(restMs);
        return;
      }
      facing = gap > 0 ? 1 : -1;
      x += Math.sign(gap) * Math.min(Math.abs(gap), SPEED * seconds);
      if (now - lastStep >= STEP_MS) { frame = (frame + 1) % FRAMES; lastStep = now; }
      draw();
      raf = requestAnimationFrame(tick);
    };

    const wakeIfNeeded = () => {
      if (still || raf || restTimer || width < MIN_ROOM || document.hidden) return;
      last = performance.now();
      if (last < restUntil) scheduleWake(restUntil - last);
      else raf = requestAnimationFrame(tick);
    };

    const resize = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
      width = laneEl.clientWidth;
      const room = Math.max(0, width - CRAB_WIDTH);
      x = Math.min(x, room);
      target = Math.min(target, room);
      draw();
      wakeIfNeeded();
    }) : undefined;
    resize?.observe(laneEl);
    document.addEventListener("visibilitychange", wakeIfNeeded);
    draw();
    wakeIfNeeded();
    return () => {
      if (raf) cancelAnimationFrame(raf);
      if (restTimer) window.clearTimeout(restTimer);
      document.removeEventListener("visibilitychange", wakeIfNeeded);
      resize?.disconnect();
    };
  }, []);

  const hop = () => {
    const el = sprite.current?.parentElement;
    if (!el) return;
    el.classList.remove("hop");
    void el.offsetWidth; // restart the hop if it's already hopping
    el.classList.add("hop");
  };

  return <div aria-hidden="true" className="topbar-crab-lane" ref={lane}>
    <button className="topbar-crab" onClick={hop} ref={crab} tabIndex={-1} title="Hi!" type="button">
      <span className="topbar-crab-hop" onAnimationEnd={(event) => event.currentTarget.classList.remove("hop")}>
        <span className="topbar-crab-sprite" ref={sprite} style={{ backgroundImage: `url(${crabWalk})` }} />
      </span>
    </button>
  </div>;
}
