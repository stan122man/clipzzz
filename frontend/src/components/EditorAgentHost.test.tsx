import { useEffect } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clampAgentPosition, EditorAgentHost } from "./EditorAgentHost";

let width = 420;
let height = 360;
let resized: () => void;

beforeEach(() => {
  width = 420; height = 360;
  vi.stubGlobal("innerWidth", 1280); vi.stubGlobal("innerHeight", 800);
  vi.stubGlobal("PointerEvent", MouseEvent);
  vi.stubGlobal("ResizeObserver", class { constructor(callback: () => void) { resized = callback; } observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function(this: HTMLElement) {
    return { left: Number.parseFloat(this.style.left) || 18, top: Number.parseFloat(this.style.top) || 76, width, height } as DOMRect;
  });
  HTMLElement.prototype.setPointerCapture = vi.fn();
  HTMLElement.prototype.releasePointerCapture = vi.fn();
  HTMLElement.prototype.hasPointerCapture = vi.fn(() => true);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("Movable editor chat", () => {
  it("drags from the handle, clamps edges, and stops on cancellation", () => {
    const { container } = render(<EditorAgentHost mode="floating"><textarea aria-label="Chat" /></EditorAgentHost>);
    const handle = screen.getByRole("button", { name: "Move AI chat" });
    const host = container.firstElementChild as HTMLElement;
    fireEvent.pointerDown(handle, { button: 0, clientX: 40, clientY: 90 });
    fireEvent.pointerMove(handle, { clientX: 440, clientY: 190 });
    expect(host.style.left).toBe("418px"); expect(host.style.top).toBe("176px");
    fireEvent.pointerMove(handle, { clientX: 4000, clientY: 4000 });
    expect(host.style.left).toBe("852px"); expect(host.style.top).toBe("432px");
    fireEvent.pointerCancel(handle);
    fireEvent.pointerMove(handle, { clientX: 1, clientY: 1 });
    expect(host.style.left).toBe("852px");
    fireEvent.doubleClick(handle);
    expect(host.style.left).toBe("18px"); expect(host.style.top).toBe("76px");
  });

  it("keeps position and the existing chat mounted when hidden or back in Studio", () => {
    const mounted = vi.fn();
    function Chat() { useEffect(mounted, []); return <textarea aria-label="Chat" />; }
    const { container, rerender } = render(<EditorAgentHost mode="floating"><Chat /></EditorAgentHost>);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Unsent edit" } });
    fireEvent.keyDown(screen.getByRole("button"), { key: "ArrowRight", shiftKey: true });
    const host = container.firstElementChild as HTMLElement;
    expect(host.style.left).toBe("58px");
    host.style.width = "500px";
    rerender(<EditorAgentHost mode="studio"><Chat /></EditorAgentHost>);
    expect(host.style.left).toBe(""); expect(host.style.width).toBe("");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    rerender(<EditorAgentHost mode="hidden"><Chat /></EditorAgentHost>);
    rerender(<EditorAgentHost mode="floating"><Chat /></EditorAgentHost>);
    expect(host.style.left).toBe("58px"); expect(host.style.width).toBe("500px");
    expect(screen.getByRole("textbox")).toHaveValue("Unsent edit");
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it("keeps the chat visible after a window or panel resize", () => {
    const { container } = render(<EditorAgentHost mode="floating">Chat</EditorAgentHost>);
    const handle = screen.getByRole("button"); const host = container.firstElementChild as HTMLElement;
    fireEvent.pointerDown(handle, { button: 0, clientX: 20, clientY: 80 });
    fireEvent.pointerMove(handle, { clientX: 700, clientY: 350 }); fireEvent.pointerUp(handle);
    vi.stubGlobal("innerWidth", 900); vi.stubGlobal("innerHeight", 600);
    fireEvent(window, new Event("resize"));
    expect(host.style.left).toBe("472px"); expect(host.style.top).toBe("232px");
    width = 700; height = 500; act(() => resized());
    expect(host.style.left).toBe("192px"); expect(host.style.top).toBe("92px");
    expect(clampAgentPosition({left:-100,top:-100},400,350,200,150)).toEqual({left:8,top:8});
  });

  it("does not drag when selecting chat text or pass move keys to video shortcuts", () => {
    const shortcut = vi.fn();
    const { container } = render(<div onKeyDown={shortcut}><EditorAgentHost mode="floating"><textarea aria-label="Chat" /></EditorAgentHost></div>);
    fireEvent.pointerDown(screen.getByRole("textbox"), { button: 0, clientX: 30 });
    fireEvent.pointerMove(screen.getByRole("textbox"), { clientX: 900 });
    expect(container.querySelector<HTMLElement>(".editor-agent-host")!.style.left).toBe("18px");
    fireEvent.keyDown(screen.getByRole("button"), { key: "ArrowDown" });
    expect(shortcut).not.toHaveBeenCalled();
  });
});
