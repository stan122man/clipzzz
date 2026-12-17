import { afterEach, describe, expect, it } from "vitest";
import { generateLightCss, lightColor, readGeneratedCss } from "../../scripts/light-mode.mjs";
import { accentVariables, applyAppearance, currentAppearance, readAppearance, updateAppearance } from "./appearance";

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("style");
  delete document.documentElement.dataset.mode;
});

describe("light mode stylesheet", () => {
  it("is up to date with the stylesheets (run: node scripts/light-mode.mjs)", () => {
    expect(readGeneratedCss()).toBe(generateLightCss());
  });

  it("mirrors interface colours but leaves pictures, previews and the wallpaper alone", () => {
    expect(lightColor("#000000")).toBe("#f7f7f7");
    expect(lightColor("#cde5ff")).toMatch(/^#0/);  // light text becomes dark
    expect(lightColor("rgba(3, 8, 18, .58)", true)).toMatch(/0\.92\)$/);  // see-through panels become near-solid
    const css = generateLightCss();
    expect(css).toContain(':root[data-mode="light"] .preset-preview {\n  color: #cde5ff;\n  background: #08090c;');
    expect(css).not.toMatch(/url\(["']?\.\.\//);
  });
});

describe("appearance", () => {
  it("keeps Clipzzz's own palette for the default dark look", () => {
    applyAppearance({ mode: "dark", accent: "ice", backgroundColor: "default", chatTextSize: "normal", chatTextBold: false, agentTextColor: "standard", userTextColor: "standard", topBarCrab: true });
    expect(document.documentElement.dataset.mode).toBe("dark");
    expect(document.documentElement.style.getPropertyValue("--accent")).toBe("");
    expect(document.documentElement.style.getPropertyValue("--app-bg-color")).toBe("");
    expect(document.documentElement.style.getPropertyValue("--chat-text-size")).toBe("13px");
    expect(document.documentElement.style.getPropertyValue("--chat-text-weight")).toBe("");
    expect(document.documentElement.style.getPropertyValue("--user-text-color")).toBe("");
  });

  it("applies and remembers mode, highlight colour, background colour and chat text", () => {
    updateAppearance({ mode: "light", accent: "violet", backgroundColor: "navy", chatTextSize: "xlarge", chatTextBold: true, agentTextColor: "cream", userTextColor: "lavender" });
    const root = document.documentElement;
    expect(root.dataset.mode).toBe("light");
    expect(root.style.getPropertyValue("--accent")).toBe(accentVariables("#a98cff", "light")["--accent"]);
    expect(root.style.getPropertyValue("--accent-ink")).toBe("#ffffff");
    expect(root.style.getPropertyValue("--app-bg-color")).toBe("#e6effa");
    expect(root.style.getPropertyValue("--chat-text-size")).toBe("19px");
    expect(root.style.getPropertyValue("--chat-text-weight")).toBe("700");
    expect(root.style.getPropertyValue("--agent-text-color")).toBe("#6b4310");  // the cream that reads on white
    expect(root.style.getPropertyValue("--user-text-color")).toBe("#4c1d95");
    expect(readAppearance()).toEqual({ mode: "light", accent: "violet", backgroundColor: "navy", chatTextSize: "xlarge", chatTextBold: true, agentTextColor: "cream", userTextColor: "lavender", topBarCrab: true });
    updateAppearance({ mode: "dark" });
    expect(root.style.getPropertyValue("--app-bg-color")).toBe("#0b132b");
    expect(root.style.getPropertyValue("--agent-text-color")).toBe("#ffe9c4");
    expect(root.style.getPropertyValue("--user-text-color")).toBe("#e4d4ff");
    expect(root.style.getPropertyValue("--accent")).toBe("#a98cff");
    expect(currentAppearance().accent).toBe("violet");
    updateAppearance({ backgroundColor: "#123456" });
    expect(root.style.getPropertyValue("--app-bg-color")).toBe("#123456");
    updateAppearance({ accent: "#1e3a8a", agentTextColor: "#a7f3d0", userTextColor: "#fde68a" });
    expect(root.style.getPropertyValue("--accent")).toBe("#1e3a8a");
    expect(root.style.getPropertyValue("--accent-ink")).toBe("#ffffff");
    expect(root.style.getPropertyValue("--agent-text-color")).toBe("#a7f3d0");
    expect(root.style.getPropertyValue("--user-text-color")).toBe("#fde68a");
  });

  it("ignores damaged saved settings", () => {
    window.localStorage.setItem("stanley.appearance.prefs", JSON.stringify({ mode: "sepia", accent: "plaid", backgroundColor: "javascript:alert(1)", chatTextSize: 99 }));
    expect(readAppearance()).toEqual({ mode: "dark", accent: "ice", backgroundColor: "default", chatTextSize: "normal", chatTextBold: false, agentTextColor: "standard", userTextColor: "standard", topBarCrab: true });
    window.localStorage.setItem("stanley.appearance.prefs", "{not json");
    expect(readAppearance().mode).toBe("dark");
  });
});
