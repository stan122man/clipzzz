import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { AgentModel } from "../lib/agentModels";
import { ModelPicker, groupModelsByProvider } from "./ModelPicker";

const MODELS: AgentModel[] = [
  { id: "gpt-sol", label: "GPT Sol 6.2 (balanced)", provider: "chatgpt" },
  { id: "gpt-astra", label: "GPT Astra 6.2 (visual framing)", provider: "chatgpt" },
  { id: "claude-opus", label: "Claude Opus 5.5 (Anthropic)", provider: "claude" },
  { id: "gemini-4-neon", label: "Gemini 4 Neon (Antigravity)", provider: "gemini" },
  { id: "gemini-4-carbon", label: "Gemini 4 Carbon (Antigravity)", provider: "gemini" },
];

describe("ModelPicker", () => {
  it("groups models by provider in canonical order", () => {
    const groups = groupModelsByProvider(MODELS);
    expect(groups.map((g) => g.label)).toEqual(["OpenAI", "Claude", "Google"]);
    expect(groups.map((g) => g.models.length)).toEqual([2, 1, 2]);
  });

  it.each([
    { placement: "down", top: 120, side: "top", alignment: "flex-start" },
    { placement: "down", top: 640, side: "bottom", alignment: "flex-end" },
    { placement: "up", top: 560, side: "bottom", alignment: "flex-end" },
    { placement: "up", top: 80, side: "top", alignment: "flex-start" },
  ] as const)("pins the provider list to the $side edge when opening $placement at y=$top", ({ placement, top, side, alignment }) => {
    render(<ModelPicker ariaLabel="AI model" models={MODELS} placement={placement} onChange={vi.fn()} value="gpt-sol" />);
    const trigger = screen.getByRole("button", { name: "AI model" });
    // A measured trigger takes the real portal path, not the inline JSDOM fallback.
    vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(new DOMRect(90, top, 440, 39));
    fireEvent.click(trigger);
    const menu = screen.getByRole("menu", { name: "AI model providers" });
    expect(menu.parentElement).toBe(document.body);
    const offset = side === "top" ? top + 39 + 6 : window.innerHeight - top + 6;
    for (const name of [/OpenAI/, /Claude/, /Google/]) {
      fireEvent.mouseEnter(screen.getByRole("menuitem", { name }));
      expect(menu.style[side]).toBe(`${offset}px`);
      expect(getComputedStyle(menu).alignItems).toBe(alignment);
    }
  });

  it("keeps the provider list pinned on the right when the models open to its left", () => {
    render(<ModelPicker ariaLabel="AI model" models={MODELS} placement="down" onChange={vi.fn()} value="gpt-sol" />);
    const trigger = screen.getByRole("button", { name: "AI model" });
    vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(new DOMRect(window.innerWidth - 210, 100, 180, 39));
    fireEvent.click(trigger);
    const menu = screen.getByRole("menu", { name: "AI model providers" });
    expect(menu.style.right).toBe("30px");
    fireEvent.focus(screen.getByRole("menuitem", { name: /OpenAI/ }));
    expect(getComputedStyle(menu).flexDirection).toBe("row-reverse");
    expect(menu.style.right).toBe("30px");
    expect(screen.getByRole("menuitemradio", { name: "GPT Sol 6.2" })).toBeInTheDocument();
  });

  it("dismisses the open picker before Escape reaches the editor chat", () => {
    const onPanelKey = vi.fn();
    render(
      <div onKeyDown={onPanelKey}>
        <ModelPicker ariaLabel="AI model" models={MODELS} onChange={vi.fn()} value="gpt-sol" />
      </div>,
    );
    const trigger = screen.getByRole("button", { name: "AI model" });
    vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(new DOMRect(45, 580, 220, 30));
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("menuitem", { name: /OpenAI/ }));
    fireEvent.keyDown(screen.getByRole("menuitemradio", { name: "GPT Sol 6.2" }), { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(onPanelKey).not.toHaveBeenCalled();
    fireEvent.keyDown(trigger, { key: "Escape" });
    expect(onPanelKey).toHaveBeenCalledTimes(1);
  });

  it("opens condensed provider list first, then reveals a provider's models on hover or click", () => {
    const onChange = vi.fn();
    render(
      <ModelPicker
        ariaLabel="Studio clipping model"
        models={MODELS}
        onChange={onChange}
        value="gpt-sol"
      />,
    );

    // Closed initially
    expect(screen.queryByRole("menuitem", { name: /Google/i })).not.toBeInTheDocument();

    // Clicking trigger opens condensed providers only (submenu hidden until hover/click)
    fireEvent.click(screen.getByRole("button", { name: "Studio clipping model" }));
    expect(screen.getByRole("menuitem", { name: /OpenAI/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Claude/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Google/i })).toBeInTheDocument();
    expect(screen.queryByRole("menuitemradio", { name: /Gemini 4 Neon/i })).not.toBeInTheDocument();

    // Hovering Google reveals Google's models only
    fireEvent.mouseEnter(screen.getByRole("menuitem", { name: /Google/i }));
    expect(screen.getByRole("menuitemradio", { name: /Gemini 4 Neon/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitemradio", { name: /Gemini 4 Carbon/i })).toBeInTheDocument();
    expect(screen.queryByRole("menuitemradio", { name: /GPT Sol/i })).not.toBeInTheDocument();

    // Clicking a model selects it and closes the menu
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Gemini 4 Neon/i }));
    expect(onChange).toHaveBeenCalledWith("gemini-4-neon");
    expect(screen.queryByRole("menuitem", { name: /Google/i })).not.toBeInTheDocument();
  });
});
