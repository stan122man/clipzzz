import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeft,
  ArrowRight,
  Clapperboard,
  FolderOpen,
  MessageSquareText,
  Palette,
  Settings2,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import "./StudioTour.css";

export const TOUR_STORAGE_KEY = "clipzzz.studio.tour.v1";
export const OPEN_TOUR_EVENT = "clipzzz-open-tour";

export function hasSeenStudioTour(): boolean {
  try {
    return window.localStorage.getItem(TOUR_STORAGE_KEY) === "done";
  } catch {
    return false;
  }
}

export function markStudioTourSeen(): void {
  try {
    window.localStorage.setItem(TOUR_STORAGE_KEY, "done");
  } catch {
    /* ignore storage failures */
  }
}

interface TourStep {
  id: string;
  selector: string;
  icon: "import" | "folder" | "chat" | "clips" | "templates" | "settings";
  eyebrow: string;
  title: string;
  body: string;
  tip?: string;
  prefer: "bottom" | "top" | "left" | "right";
}

const TOUR_STEPS: TourStep[] = [
  {
    id: "import-video",
    selector: '[data-tour="import-video"]',
    icon: "import",
    eyebrow: "Option 1 · Full Auto-Clip",
    title: "Import a full show here",
    body: "Drop in a full podcast, stand-up set, or TV episode. Clipzzz transcribes it locally and automatically finds, cuts, frames, and captions the best clips for you.",
    tip: "Already have a cut clip? Use the dropdown arrow to import just for captions.",
    prefer: "bottom",
  },
  {
    id: "show-folder",
    selector: '[data-tour="show-folder"]',
    icon: "folder",
    eyebrow: "Option 2 · Custom AI Control",
    title: "Or drag videos into your show folder",
    body: "Don't want to auto-clip the whole episode? Click Show folder to open this show's folder on your PC, drag in any episode, then tell the AI below exactly what to look for.",
    tip: "Great when you only want 2–3 specific moments or custom clip rules.",
    prefer: "bottom",
  },
  {
    id: "ai-composer",
    selector: '[data-tour="ai-composer"]',
    icon: "chat",
    eyebrow: "Your AI Clipping Director",
    title: "Ask the AI for specific clips or edits",
    body: "Type plain instructions like \"process the new episode and pull the 3 funniest moments\", \"find the bit about the travel story\", or \"keep every clip under 45 seconds\".",
    tip: "Switch between ChatGPT, Claude, Gemini, Grok, or Local AI right below.",
    prefer: "top",
  },
  {
    id: "clips-rail",
    selector: '[data-tour="clips-rail"]',
    icon: "clips",
    eyebrow: "Clips & Live Progress",
    title: "Your clips appear right here",
    body: "Your newest clips for this show appear first, whether you asked in chat or used Auto Clip. Pick one to preview, then choose Edit for captions, framing, B-roll and export.",
    tip: "Use the Recent clips dropdown to review one chat request or Auto Clip run.",
    prefer: "left",
  },
  {
    id: "nav-templates",
    selector: '[data-tour="nav-templates"]',
    icon: "templates",
    eyebrow: "Brand Templates",
    title: "Design templates — or build them with AI",
    body: "Customise fonts, colours, layouts, logos, and export folders here. Click Create with AI, drop example reels or screenshots, and AI builds a matching style for you.",
    prefer: "bottom",
  },
  {
    id: "nav-settings",
    selector: '[data-tour="nav-settings"]',
    icon: "settings",
    eyebrow: "Shows, AI & Themes",
    title: "Add more shows & make Clipzzz yours",
    body: "Open Settings anytime to add more shows, connect another AI provider, check token usage, or customise themes and colours.",
    tip: "You can replay this tour anytime from Settings.",
    prefer: "bottom",
  },
];

interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
}

type Placement = "bottom" | "top" | "left" | "right";

function StepIcon({ kind }: { kind: TourStep["icon"] }) {
  switch (kind) {
    case "import": return <Upload size={16} />;
    case "folder": return <FolderOpen size={16} />;
    case "chat": return <MessageSquareText size={16} />;
    case "clips": return <Clapperboard size={16} />;
    case "templates": return <Palette size={16} />;
    case "settings": return <Settings2 size={16} />;
  }
}

export function StudioTour({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [stepIndex, setStepIndex] = useState(0);
  const [spot, setSpot] = useState<Rect | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const [cardPos, setCardPos] = useState<{ top: number; left: number; side: Placement; arrowOffset: number }>({
    top: 120,
    left: 120,
    side: "bottom",
    arrowOffset: 28,
  });

  const step = TOUR_STEPS[stepIndex] ?? TOUR_STEPS[0];

  const finish = useCallback(() => {
    markStudioTourSeen();
    setStepIndex(0);
    onClose();
  }, [onClose]);

  const measure = useCallback(() => {
    if (!open) return;
    const el = document.querySelector(step.selector);
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 800;
    const cardW = Math.min(352, vw - 32);
    const cardH = Math.max(180, cardRef.current?.offsetHeight || 224);
    const pad = 7;

    if (!el) {
      setSpot(null);
      setCardPos({
        top: Math.max(24, (vh - cardH) / 2),
        left: Math.max(16, (vw - cardW) / 2),
        side: "bottom",
        arrowOffset: cardW / 2,
      });
      return;
    }

    const r = el.getBoundingClientRect();
    // For tall containers like the Clips rail, highlight the top portion cleanly so the card fits cleanly.
    const clippedHeight = step.id === "clips-rail" ? Math.min(r.height, Math.max(240, vh * 0.62)) : r.height;
    const target: Rect = {
      top: Math.max(4, r.top - pad),
      left: Math.max(4, r.left - pad),
      width: Math.min(vw - 8, r.width + pad * 2),
      height: Math.min(vh - 8, clippedHeight + pad * 2),
    };
    setSpot(target);

    const gap = 18;
    const targetCenterX = target.left + target.width / 2;
    const targetCenterY = target.top + target.height / 2;

    let side: Placement = step.prefer;
    if (side === "bottom" && target.top + target.height + gap + cardH > vh - 12 && target.top - gap - cardH > 12) {
      side = "top";
    } else if (side === "top" && target.top - gap - cardH < 12 && target.top + target.height + gap + cardH < vh - 12) {
      side = "bottom";
    } else if (side === "left" && target.left - gap - cardW < 12) {
      side = "bottom";
    }

    let top = 24;
    let left = 24;
    let arrowOffset = cardW / 2;

    if (side === "bottom") {
      top = Math.min(vh - cardH - 14, target.top + target.height + gap);
      left = Math.max(14, Math.min(vw - cardW - 14, targetCenterX - cardW / 2));
      arrowOffset = Math.max(24, Math.min(cardW - 24, targetCenterX - left));
    } else if (side === "top") {
      top = Math.max(14, target.top - cardH - gap);
      left = Math.max(14, Math.min(vw - cardW - 14, targetCenterX - cardW / 2));
      arrowOffset = Math.max(24, Math.min(cardW - 24, targetCenterX - left));
    } else if (side === "left") {
      left = Math.max(14, target.left - cardW - gap);
      top = Math.max(16, Math.min(vh - cardH - 16, targetCenterY - cardH / 2));
      arrowOffset = Math.max(28, Math.min(cardH - 28, targetCenterY - top));
    } else {
      left = Math.min(vw - cardW - 14, target.left + target.width + gap);
      top = Math.max(16, Math.min(vh - cardH - 16, targetCenterY - cardH / 2));
      arrowOffset = Math.max(28, Math.min(cardH - 28, targetCenterY - top));
    }

    setCardPos({ top, left, side, arrowOffset });
  }, [open, step]);

  useEffect(() => {
    if (!open) return;
    setStepIndex(0);
  }, [open]);

  useLayoutEffect(() => {
    if (!open) return;
    measure();
    let raf = window.requestAnimationFrame(() => {
      raf = 0;
      measure();
    });
    const onResizeOrScroll = () => {
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        raf = 0;
        measure();
      });
    };
    window.addEventListener("resize", onResizeOrScroll);
    window.addEventListener("scroll", onResizeOrScroll, true);
    return () => {
      if (raf) window.cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResizeOrScroll);
      window.removeEventListener("scroll", onResizeOrScroll, true);
    };
  }, [open, measure]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key === "Escape") { event.preventDefault(); finish(); }
      else if (event.key === "ArrowRight") {
        event.preventDefault();
        if (stepIndex < TOUR_STEPS.length - 1) setStepIndex((i) => i + 1);
        else finish();
      } else if (event.key === "Enter") {
        const target = event.target instanceof Element ? event.target : null;
        if (target?.closest("button, a, input, textarea, select")) return;
        event.preventDefault();
        if (stepIndex < TOUR_STEPS.length - 1) setStepIndex((i) => i + 1);
        else finish();
      } else if (event.key === "ArrowLeft" && stepIndex > 0) {
        event.preventDefault();
        setStepIndex((i) => i - 1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, stepIndex, finish]);

  if (!open || typeof document === "undefined") return null;

  const isLast = stepIndex === TOUR_STEPS.length - 1;

  return createPortal(
    <div className="stour-root" role="presentation">
      <div className="stour-clickshield" onClick={finish} />

      {spot ? (
        <div
          aria-hidden="true"
          className="stour-spotlight"
          style={{
            top: `${spot.top}px`,
            left: `${spot.left}px`,
            width: `${spot.width}px`,
            height: `${spot.height}px`,
          }}
        />
      ) : (
        <div aria-hidden="true" className="stour-dim" />
      )}

      <div
        aria-labelledby="stour-title"
        aria-modal="true"
        className={`stour-card side-${cardPos.side}`}
        ref={cardRef}
        role="dialog"
        style={{
          top: `${cardPos.top}px`,
          left: `${cardPos.left}px`,
          "--stour-arrow": `${cardPos.arrowOffset}px`,
        } as CSSProperties}
      >
        {spot && <span aria-hidden="true" className="stour-arrow" />}

        <header className="stour-head">
          <span className="stour-icon"><StepIcon kind={step.icon} /></span>
          <div className="stour-head-copy">
            <small>{step.eyebrow}</small>
            <h3 id="stour-title">{step.title}</h3>
          </div>
          <button aria-label="Skip tour" className="stour-close" onClick={finish} title="Skip tour" type="button">
            <X size={14} />
          </button>
        </header>

        <p className="stour-body">{step.body}</p>
        {step.tip && (
          <p className="stour-tip"><Sparkles size={12} /> <span>{step.tip}</span></p>
        )}

        <footer className="stour-foot">
          <div className="stour-dots" aria-label={`Step ${stepIndex + 1} of ${TOUR_STEPS.length}`}>
            {TOUR_STEPS.map((item, idx) => (
              <button
                aria-label={`Go to tip ${idx + 1}: ${item.title}`}
                className={`stour-dot${idx === stepIndex ? " active" : idx < stepIndex ? " done" : ""}`}
                key={item.id}
                onClick={() => setStepIndex(idx)}
                type="button"
              />
            ))}
            <span>{stepIndex + 1}/{TOUR_STEPS.length}</span>
          </div>

          <div className="stour-actions">
            {stepIndex > 0 ? (
              <button className="secondary-button" onClick={() => setStepIndex((i) => i - 1)} type="button">
                <ArrowLeft size={13} /> Back
              </button>
            ) : (
              <button className="stour-skip-link" onClick={finish} type="button">Skip</button>
            )}
            <button
              className="primary-button"
              onClick={() => { if (isLast) finish(); else setStepIndex((i) => i + 1); }}
              type="button"
            >
              {isLast ? "Got it!" : "Next"} {!isLast && <ArrowRight size={13} />}
            </button>
          </div>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
