import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ErrorBoundary } from "./ErrorBoundary";
import { ModelPicker } from "./ModelPicker";
import { reviewGroups } from "../lib/clipReview";
import type { CandidateSummary } from "../types";

function Crasher(): null {
  throw new Error("Boom inside dialog");
}

describe("Deep-dive regression checks", () => {
  it("renders ErrorBoundary with modal prop as a dismissible fixed dialog", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    const onDismiss = vi.fn();
    try {
      render(
        <ErrorBoundary area="This dialog" modal onDismiss={onDismiss}>
          <Crasher />
        </ErrorBoundary>,
      );
      const dialog = screen.getByRole("dialog");
      expect(dialog.getAttribute("aria-modal")).toBe("true");
      expect(screen.getByText(/This dialog hit a problem/i)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Close" }));
      expect(onDismiss).toHaveBeenCalledTimes(1);
    } finally {
      spy.mockRestore();
    }
  });

  it("closes ModelPicker when disabled changes to true and ignores unrelated scroll events", () => {
    const onChange = vi.fn();
    const models = [
      { id: "gpt-5", label: "GPT-5", provider: "codex" as const },
      { id: "claude-sonnet", label: "Claude Sonnet", provider: "claude" as const },
    ];
    const { rerender } = render(
      <div>
        <div data-testid="unrelated-scroller" />
        <ModelPicker ariaLabel="AI model" models={models} onChange={onChange} value="gpt-5" />
      </div>,
    );
    const trigger = screen.getByRole("button", { name: "AI model" });
    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");

    // Scrolling an unrelated sibling container must not close the menu.
    fireEvent.scroll(screen.getByTestId("unrelated-scroller"));
    expect(trigger.getAttribute("aria-expanded")).toBe("true");

    // Disabling the picker closes an open menu cleanly.
    rerender(
      <div>
        <div data-testid="unrelated-scroller" />
        <ModelPicker ariaLabel="AI model" disabled models={models} onChange={onChange} value="gpt-5" />
      </div>,
    );
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
  });

  it("keeps valid group createdAt when a later clip lacks createdAt", () => {
    const clipA = {
      id: "c1",
      sourceId: "s1",
      sourceName: "Ep 1",
      profileId: "p1",
      title: "First",
      start: 0,
      end: 10,
      duration: 10,
      status: "new",
      requestId: "req-1",
      createdAt: "2026-12-13 10:00:00",
      scores: { overall: 80, hook: 80, clarity: 80, payoff: 80, context: 80, relevance: 80 },
    } as CandidateSummary;
    const clipB = {
      ...clipA,
      id: "c2",
      title: "Second",
      createdAt: undefined,
    } as CandidateSummary;

    const groups = reviewGroups("p1", [clipA, clipB], []);
    expect(groups).toHaveLength(1);
    expect(groups[0].createdAt).toBe("2026-12-13 10:00:00");
  });
});
