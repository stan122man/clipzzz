import { useEffect, useRef, useState } from "react";
import crabWalk from "../assets/branding/crab-walk.png";
import "./StartupSplash.css";

const FRAMES = 4;
const REST_FRAME = 3;
const STEP_MS = 95;
const CRAB_WIDTH = 56;
const SPEED = 92; // lively funky scuttle across the sunset beach

const STATUS_LINES = [
  "Connecting to the local media engine…",
  "Scuttling into the studio…",
  "Warming up the caption engine…",
  "Polishing the clip scissors…",
];

export function StartupSplash() {
  const laneRef = useRef<HTMLDivElement>(null);
  const crabRef = useRef<HTMLDivElement>(null);
  const spriteRef = useRef<HTMLSpanElement>(null);
  const [lineIndex, setLineIndex] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setLineIndex((index) => (index + 1) % STATUS_LINES.length);
    }, 2400);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const lane = laneRef.current;
    const crab = crabRef.current;
    const sprite = spriteRef.current;
    if (!lane || !crab || !sprite) return undefined;

    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let width = lane.clientWidth || 320;
    let x = Math.max(0, (width - CRAB_WIDTH) * 0.2);
    let direction = 1;
    let frame = REST_FRAME;
    let lastStep = 0;
    let last = performance.now();
    let bobPhase = 0;
    let raf = 0;

    const draw = (bobY = 0, tilt = 0) => {
      crab.style.transform = `translate3d(${x.toFixed(1)}px, ${bobY.toFixed(1)}px, 0) rotate(${tilt.toFixed(1)}deg)`;
      sprite.style.transform = direction < 0 ? "scaleX(-1)" : "";
      sprite.style.backgroundPosition = `${(frame * 100) / (FRAMES - 1)}% 0`;
    };

    if (reduced) {
      x = Math.max(0, (width - CRAB_WIDTH) / 2);
      draw(0, 0);
      return undefined;
    }

    const tick = (now: number) => {
      const dt = Math.min(0.08, (now - last) / 1000);
      last = now;
      const room = Math.max(20, (lane.clientWidth || width) - CRAB_WIDTH);
      width = lane.clientWidth || width;
      x += direction * SPEED * dt;
      if (x >= room) {
        x = room;
        direction = -1;
      } else if (x <= 0) {
        x = 0;
        direction = 1;
      }
      if (now - lastStep >= STEP_MS) {
        frame = (frame + 1) % FRAMES;
        lastStep = now;
      }
      bobPhase += dt * 11;
      const bobY = -Math.abs(Math.sin(bobPhase)) * 5.5;
      const tilt = Math.sin(bobPhase) * 4.5;
      draw(bobY, tilt);
      raf = requestAnimationFrame(tick);
    };

    draw(0, 0);
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  return (
    <main aria-busy="true" className="startup-screen startup-funky">
      <div aria-hidden="true" className="startup-aurora startup-aurora-a" />
      <div aria-hidden="true" className="startup-aurora startup-aurora-b" />

      <div className="startup-card">
        <div aria-hidden="true" className="startup-beach-stage">
          <div className="startup-sky-stars" />
          <div className="startup-sun" />
          <div className="startup-ocean">
            <span className="startup-wave startup-wave-1" />
            <span className="startup-wave startup-wave-2" />
          </div>
          <div className="startup-sand" />
          <div className="startup-crab-lane" ref={laneRef}>
            <div className="startup-crab-actor" ref={crabRef}>
              <span
                className="startup-crab-sprite"
                ref={spriteRef}
                style={{ backgroundImage: `url(${crabWalk})` }}
              />
            </div>
          </div>
        </div>

        <div className="startup-copy">
          <div className="startup-wordmark">CLIPZZZ</div>
          <strong>Opening Clipzzz</strong>
          <span className="startup-status-line">{STATUS_LINES[lineIndex]}</span>
          <div aria-hidden="true" className="startup-progress-track">
            <div className="startup-progress-bar" />
          </div>
        </div>
      </div>
    </main>
  );
}
