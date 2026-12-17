import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Sparkles } from "lucide-react";
import type { EditorAgentActivity, EditorAgentTarget } from "../lib/useEditorAgent";
import "./EditorAiCursor.css";

interface EditorAiCursorProps {
  activity: EditorAgentActivity | null;
  pulseTarget: { target: EditorAgentTarget; seq: number } | null;
}

interface TargetBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

const TARGET_SELECTORS: Record<EditorAgentTarget, string> = {
  preview: ".preview-selection-stage, .portrait-preview, .preview-canvas-wrap",
  transcript: ".transcript-panel",
  timeline: ".timeline-panel",
  export: ".export-button",
};

// Gentle anchor offsets (fraction of target box) so repeated tool steps in the
// same panel feel alive instead of frozen on one pixel.
const CURSOR_ANCHORS: Record<EditorAgentTarget, Array<{ x: number; y: number }>> = {
  preview: [
    { x: 0.62, y: 0.34 },
    { x: 0.38, y: 0.44 },
    { x: 0.54, y: 0.28 },
  ],
  transcript: [
    { x: 0.68, y: 0.32 },
    { x: 0.56, y: 0.48 },
    { x: 0.72, y: 0.58 },
  ],
  timeline: [
    { x: 0.42, y: 0.52 },
    { x: 0.58, y: 0.48 },
    { x: 0.32, y: 0.56 },
  ],
  export: [{ x: 0.5, y: 0.75 }],
};

function measureTarget(target: EditorAgentTarget): TargetBox | null {
  if (typeof document === "undefined") return null;
  const element = document.querySelector<HTMLElement>(TARGET_SELECTORS[target]);
  if (!element) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
}

export function EditorAiCursor({ activity, pulseTarget }: EditorAiCursorProps) {
  const [cursorPos, setCursorPos] = useState<{ x: number; y: number } | null>(null);
  const [pulseBox, setPulseBox] = useState<{ box: TargetBox; seq: number } | null>(null);

  useEffect(() => {
    if (!activity) {
      setCursorPos(null);
      return;
    }
    const update = () => {
      const box = measureTarget(activity.target);
      if (!box) {
        setCursorPos({ x: window.innerWidth * 0.55, y: window.innerHeight * 0.38 });
        return;
      }
      const anchors = CURSOR_ANCHORS[activity.target];
      const anchor = anchors[activity.seq % anchors.length];
      const x = Math.max(24, Math.min(window.innerWidth - 190, box.left + box.width * anchor.x));
      const y = Math.max(24, Math.min(window.innerHeight - 64, box.top + box.height * anchor.y));
      setCursorPos({ x, y });
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [activity]);

  useEffect(() => {
    if (!pulseTarget) {
      setPulseBox(null);
      return;
    }
    const box = measureTarget(pulseTarget.target);
    if (!box) return;
    setPulseBox({ box, seq: pulseTarget.seq });
    const timer = window.setTimeout(() => {
      setPulseBox((current) => (current?.seq === pulseTarget.seq ? null : current));
    }, 950);
    return () => window.clearTimeout(timer);
  }, [pulseTarget]);

  if (!activity && !pulseBox) return null;

  return createPortal(
    <div aria-hidden="true" className="editor-ai-overlay">
      {pulseBox && (
        <div
          className="editor-ai-pulse-ring"
          key={pulseBox.seq}
          style={{
            left: `${pulseBox.box.left}px`,
            top: `${pulseBox.box.top}px`,
            width: `${pulseBox.box.width}px`,
            height: `${pulseBox.box.height}px`,
          }}
        />
      )}

      {activity && cursorPos && (
        <div
          className={`editor-ai-cursor is-${activity.phase}`}
          style={{ transform: `translate3d(${Math.round(cursorPos.x)}px, ${Math.round(cursorPos.y)}px, 0)` }}
        >
          <svg
            className="editor-ai-pointer"
            fill="none"
            height="22"
            viewBox="0 0 22 22"
            width="22"
          >
            <path
              d="M3.2 2.4L18.4 9.1L11.7 11.4L9.2 18.2L3.2 2.4Z"
              fill={activity.phase === "applied" ? "#34d399" : "#38bdf8"}
              stroke="#ffffff"
              strokeLinejoin="round"
              strokeWidth="1.6"
            />
          </svg>
          <span className="editor-ai-pill">
            {activity.phase === "applied" ? (
              <Check size={12} />
            ) : (
              <Sparkles className="editor-ai-sparkle" size={12} />
            )}
            <strong>AI</strong>
            <span>{activity.label}</span>
          </span>
        </div>
      )}
    </div>,
    document.body,
  );
}
