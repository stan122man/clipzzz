import { afterEach, describe, expect, it } from "vitest";
import { act, fireEvent, render } from "@testing-library/react";
import { TopBarCrab } from "./TopBarCrab";
import { AppearanceSettings } from "./AppearanceSettings";
import { APPEARANCE_STORAGE_KEY, updateAppearance } from "../lib/appearance";

afterEach(() => {
  act(() => { updateAppearance({ topBarCrab: true }); });
  localStorage.removeItem(APPEARANCE_STORAGE_KEY);
});

describe("top bar crab", () => {
  it("walks along the top bar by default and hops when clicked", () => {
    const { container } = render(<TopBarCrab />);
    const crab = container.querySelector<HTMLButtonElement>(".topbar-crab");
    expect(crab).not.toBeNull();
    expect(container.querySelector(".topbar-crab-lane")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelector<HTMLElement>(".topbar-crab-sprite")?.style.backgroundImage).toContain("crab-walk");
    fireEvent.click(crab!);
    expect(container.querySelector(".topbar-crab-hop")).toHaveClass("hop");
  });

  it("can be hidden from Settings > Appearance, and that is remembered", () => {
    const { container, getByRole } = render(<><TopBarCrab /><AppearanceSettings /></>);
    expect(getByRole("radio", { name: /Walking/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(getByRole("radio", { name: /Hidden/ }));
    expect(container.querySelector(".topbar-crab")).toBeNull();
    expect(JSON.parse(localStorage.getItem(APPEARANCE_STORAGE_KEY) ?? "{}").topBarCrab).toBe(false);
    fireEvent.click(getByRole("radio", { name: /Walking/ }));
    expect(container.querySelector(".topbar-crab")).not.toBeNull();
  });
});
