import { afterEach, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { AppearanceSettings } from "./AppearanceSettings";
import { updateAppearance } from "../lib/appearance";

afterEach(() => {
  updateAppearance({ mode: "dark", accent: "ice", backgroundColor: "default", chatTextSize: "normal", chatTextBold: false, agentTextColor: "standard", userTextColor: "standard" });
  window.localStorage.clear();
  delete document.documentElement.dataset.appTheme;
});

it("switches light mode, highlight colour, background colour and chat text from Settings", () => {
  render(<AppearanceSettings />);
  fireEvent.click(screen.getByRole("radio", { name: /Light/ }));
  expect(document.documentElement.dataset.mode).toBe("light");
  expect(screen.getByRole("radio", { name: /Light/ })).toHaveAttribute("aria-checked", "true");

  const highlightGroup = screen.getByRole("radiogroup", { name: "Highlight colour" });
  fireEvent.click(within(highlightGroup).getByRole("radio", { name: "Gold" }));
  expect(within(highlightGroup).getByRole("radio", { name: "Gold" })).toHaveAttribute("aria-checked", "true");

  const bgGroup = screen.getByRole("radiogroup", { name: "Background colour" });
  fireEvent.click(within(bgGroup).getByRole("radio", { name: "Midnight navy" }));
  expect(document.documentElement.dataset.appTheme).toBe("none");
  expect(document.documentElement.style.getPropertyValue("--app-bg-color")).toBe("#e6effa");

  fireEvent.click(screen.getByRole("radio", { name: /Extra large/ }));
  fireEvent.click(screen.getByRole("radio", { name: /Bold/ }));
  fireEvent.click(within(screen.getByRole("radiogroup", { name: "AI text colour" })).getByRole("radio", { name: /Mint/ }));
  fireEvent.click(within(screen.getByRole("radiogroup", { name: "Your text colour" })).getByRole("radio", { name: /Teal/ }));
  expect(document.documentElement.style.getPropertyValue("--chat-text-size")).toBe("19px");
  expect(document.documentElement.style.getPropertyValue("--chat-text-weight")).toBe("700");
  expect(document.documentElement.style.getPropertyValue("--user-text-color")).toBe("#115e59");
  expect(JSON.parse(window.localStorage.getItem("stanley.appearance.prefs") ?? "{}")).toEqual(
    { mode: "light", accent: "gold", backgroundColor: "navy", chatTextSize: "xlarge", chatTextBold: true, agentTextColor: "mint", userTextColor: "teal", topBarCrab: true });
  expect(screen.getByText(/I found 6 strong moments/)).toBeInTheDocument();
});

it("lets users pick any custom hex colour for highlight, AI text, your text, and background", () => {
  render(<AppearanceSettings />);
  fireEvent.change(screen.getByLabelText("Custom highlight colour"), { target: { value: "#ff33aa" } });
  expect(document.documentElement.style.getPropertyValue("--accent")).toBe("#ff33aa");

  fireEvent.change(screen.getByLabelText("Custom AI text colour"), { target: { value: "#88ffaa" } });
  expect(document.documentElement.style.getPropertyValue("--agent-text-color")).toBe("#88ffaa");

  fireEvent.change(screen.getByLabelText("Custom your text colour"), { target: { value: "#ffe066" } });
  expect(document.documentElement.style.getPropertyValue("--user-text-color")).toBe("#ffe066");

  fireEvent.change(screen.getByLabelText("Custom background colour"), { target: { value: "#101828" } });
  expect(document.documentElement.style.getPropertyValue("--app-bg-color")).toBe("#101828");
});
