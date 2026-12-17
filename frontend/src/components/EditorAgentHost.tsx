import { useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { GripHorizontal } from "lucide-react";

type Point = { left: number; top: number };

export function clampAgentPosition(point: Point, width: number, height: number, viewportWidth: number, viewportHeight: number): Point {
  return {
    left: Math.max(8, Math.min(point.left, viewportWidth - width - 8)),
    top: Math.max(8, Math.min(point.top, viewportHeight - height - 8)),
  };
}

/** Keep the Studio chat mounted: moving its window must not interrupt a turn. */
export function EditorAgentHost({ mode, children }: { mode: "studio" | "floating" | "hidden"; children: ReactNode }) {
  const host = useRef<HTMLDivElement>(null);
  const drag = useRef<{ pointerId: number; x: number; y: number; origin: Point } | null>(null);
  const savedPosition = useRef<Point | null>(null);
  const savedSize = useRef({ width: "", height: "" });
  const [position, setPosition] = useState<Point | null>(null);
  const [dragging, setDragging] = useState(false);
  const floating = mode === "floating";

  const move = (point: Point) => {
    const rect = host.current?.getBoundingClientRect();
    if (!rect) return;
    const next = clampAgentPosition(point, rect.width, rect.height, window.innerWidth, window.innerHeight);
    savedPosition.current = next;
    setPosition(current => current?.left === next.left && current.top === next.top ? current : next);
  };

  useLayoutEffect(() => {
    const element = host.current;
    if (!floating || !element) return;
    element.style.width = savedSize.current.width;
    element.style.height = savedSize.current.height;
    const keepVisible = () => {
      const rect = element.getBoundingClientRect();
      move(savedPosition.current ?? { left: rect.left, top: rect.top });
    };
    keepVisible();
    const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(keepVisible);
    observer?.observe(element);
    window.addEventListener("resize", keepVisible);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", keepVisible);
      savedSize.current = { width: element.style.width, height: element.style.height };
      element.style.removeProperty("width");
      element.style.removeProperty("height");
      drag.current = null;
      setDragging(false);
    };
  }, [floating]);

  const stopDrag = (event: PointerEvent<HTMLButtonElement>) => {
    if (drag.current?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };

  return <div ref={host} aria-hidden={mode === "hidden"}
    className={`studio-keepalive${floating ? " editor-agent-host" : mode === "hidden" ? " is-background" : ""}`}
    style={floating && position ? position : undefined}>
    <button hidden={!floating} type="button" className={`editor-agent-drag-handle${dragging ? " is-dragging" : ""}`}
      aria-label="Move AI chat" title="Drag to move · Arrow keys to move · Home to reset"
      onPointerDown={event => {
        if (event.button !== 0 || event.isPrimary === false || !host.current) return;
        const rect = host.current.getBoundingClientRect();
        drag.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, origin: { left: rect.left, top: rect.top } };
        event.currentTarget.setPointerCapture(event.pointerId);
        event.currentTarget.focus();
        event.preventDefault();
        setDragging(true);
      }}
      onPointerMove={event => {
        const current = drag.current;
        if (!current || current.pointerId !== event.pointerId) return;
        move({ left: current.origin.left + event.clientX - current.x, top: current.origin.top + event.clientY - current.y });
      }}
      onPointerUp={stopDrag} onPointerCancel={stopDrag} onLostPointerCapture={stopDrag}
      onDoubleClick={() => move({ left: 18, top: 76 })}
      onKeyDown={event => {
        const deltas: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
        if (event.key !== "Home" && !deltas[event.key]) return;
        event.preventDefault();
        event.stopPropagation(); // Do not also seek the editor video.
        const rect = host.current!.getBoundingClientRect();
        const origin = savedPosition.current ?? rect;
        const [x, y] = deltas[event.key] ?? [0, 0];
        const step = event.shiftKey ? 40 : 10;
        move(event.key === "Home" ? { left: 18, top: 76 } : { left: origin.left + x * step, top: origin.top + y * step });
      }}><GripHorizontal size={16} /><span>Drag to move</span></button>
    {children}
  </div>;
}
