import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StudioTour, TOUR_STORAGE_KEY, hasSeenStudioTour } from "./StudioTour";

function mountTargets() {
  const host = document.createElement("div");
  host.innerHTML = `
    <div data-tour="import-video"></div>
    <button data-tour="show-folder"></button>
    <form data-tour="ai-composer"></form>
    <aside data-tour="clips-rail"></aside>
    <button data-tour="nav-templates"></button>
    <button data-tour="nav-settings"></button>
  `;
  for (const el of Array.from(host.querySelectorAll<HTMLElement>("[data-tour]"))) {
    el.getBoundingClientRect = () => ({
      top: 60,
      left: 120,
      width: 140,
      height: 36,
      right: 260,
      bottom: 96,
      x: 120,
      y: 60,
      toJSON: () => ({}),
    });
  }
  document.body.appendChild(host);
  return host;
}

describe("StudioTour", () => {
  let targetsHost: HTMLElement | null = null;

  beforeEach(() => {
    window.localStorage.removeItem(TOUR_STORAGE_KEY);
    targetsHost = mountTargets();
  });

  afterEach(() => {
    targetsHost?.remove();
    targetsHost = null;
  });

  it("walks through all 6 spotlight steps and marks the tour seen when finished", () => {
    const onClose = vi.fn();
    render(<StudioTour open onClose={onClose} />);

    expect(screen.getByRole("dialog", { name: "Import a full show here" })).toBeInTheDocument();
    expect(screen.getByText("1/6")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText("Or drag videos into your show folder")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText("Ask the AI for specific clips or edits")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText("Your clips appear right here")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText("Design templates — or build them with AI")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText("Add more shows & make Clipzzz yours")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Got it!/i }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(hasSeenStudioTour()).toBe(true);
  });

  it("supports keyboard navigation and Escape to dismiss", () => {
    const onClose = vi.fn();
    render(<StudioTour open onClose={onClose} />);

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(screen.getByText("2/6")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(screen.getByText("1/6")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(hasSeenStudioTour()).toBe(true);
  });
});
