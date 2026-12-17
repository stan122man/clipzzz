import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThemeSettings } from "./ThemeSettings";
import { applyTheme, initializeTheme, readTheme, THEME_STORAGE_KEY, THEMES } from "../lib/themes";

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.removeItem(THEME_STORAGE_KEY);
  document.documentElement.style.removeProperty("--app-wallpaper");
  delete document.documentElement.dataset.appTheme;
});

describe("background themes", () => {
  it("defaults to Midnight Ink and offers every image plus the original", () => {
    const stop = initializeTheme();
    render(<ThemeSettings />);
    expect(screen.getByRole("heading", { name: "Themes" })).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(49);
    expect(screen.getByRole("button", { name: /Midnight Ink/ })).toHaveAttribute("aria-pressed", "true");
    expect(document.documentElement.style.getPropertyValue("--app-wallpaper")).toContain("midnight-ink");
    stop();
  });
  it("supports No theme (solid background colour) and persists it", () => {
    render(<ThemeSettings />);
    const noThemeBtn = screen.getByRole("button", { name: /No theme/ });
    fireEvent.click(noThemeBtn);
    expect(noThemeBtn).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("none");
    expect(readTheme()).toBe("none");
    expect(document.documentElement.dataset.appTheme).toBe("none");
    expect(document.documentElement.style.getPropertyValue("--app-wallpaper")).toBe("none");
  });
  it("switches immediately, persists through reopen, and preserves unrelated preferences", () => {
    localStorage.setItem("stanley.codex.defaultModel", "my-existing-model");
    const { unmount } = render(<ThemeSettings />);
    fireEvent.click(screen.getByRole("button", { name: /Violet Nebula/ }));
    expect(screen.getByRole("button", { name: /Violet Nebula/ })).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("violet-nebula");
    expect(document.documentElement.style.getPropertyValue("--app-wallpaper")).toContain("violet-nebula");
    expect(localStorage.getItem("stanley.codex.defaultModel")).toBe("my-existing-model");
    unmount();
    delete document.documentElement.dataset.appTheme;
    const stop = initializeTheme();
    render(<ThemeSettings />);
    expect(screen.getByRole("button", { name: /Violet Nebula/ })).toHaveAttribute("aria-pressed", "true");
    localStorage.removeItem("stanley.codex.defaultModel");
    stop();
  });
  it("falls back safely for stale or untrusted preferences", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "https://untrusted.example/image.png");
    expect(readTheme()).toBe("midnight-ink");
    const stop = initializeTheme();
    expect(document.documentElement.style.getPropertyValue("--app-wallpaper")).not.toContain("untrusted");
    expect(new Set(THEMES.map(theme => theme.id)).size).toBe(48);
    stop();
  });
  it("applies even if storage is blocked and explains that saving failed", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(readTheme()).toBe("midnight-ink");
    render(<ThemeSettings />);
    fireEvent.click(screen.getByRole("button", { name: /Smoked Chrome/ }));
    expect(screen.getByRole("button", { name: /Smoked Chrome/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("status")).toHaveTextContent("could not save your choice");
  });
  it("syncs other windows without touching clips and cleans up listeners", () => {
    applyTheme("midnight-ink");
    const { unmount } = render(<ThemeSettings />);
    localStorage.setItem(THEME_STORAGE_KEY, "enchanted-woodland");
    fireEvent(window, new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
    expect(screen.getByRole("button", { name: /Enchanted Woodland/ })).toHaveAttribute("aria-pressed", "true");
    unmount();
    localStorage.setItem(THEME_STORAGE_KEY, "after-hours");
    fireEvent(window, new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
    expect(document.documentElement.dataset.appTheme).toBe("enchanted-woodland");
  });
  it("keeps the existing theme selected when the expanded gallery opens", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "after-hours");
    const stop = initializeTheme();
    render(<ThemeSettings />);
    expect(screen.getByRole("button", { name: /After Hours/ })).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("after-hours");
    stop();
  });
  it.each(THEMES.slice(8))("applies and remembers the new $name background", theme => {
    const { unmount } = render(<ThemeSettings />);
    const option = screen.getByRole("button", { name: new RegExp(`^${theme.name}`) });
    fireEvent.click(option);
    expect(option).toHaveAttribute("aria-pressed", "true");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe(theme.id);
    expect(readTheme()).toBe(theme.id);
    expect(document.documentElement.style.getPropertyValue("--app-wallpaper")).toContain(theme.image);
    expect(option.querySelector("img")).toHaveAttribute("loading", "lazy");
    unmount();
    delete document.documentElement.dataset.appTheme;
    const stop = initializeTheme();
    expect(document.documentElement.dataset.appTheme).toBe(theme.id);
    stop();
  });
});
