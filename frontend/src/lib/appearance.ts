// How Clipzzz's interface looks: Dark or Light mode, the highlight colour, the
// size and colour of chat text, and the top-bar crab. Appearance only: pictures, video, clips and
// exports are never touched, and nothing here reaches the backend.
//
// Light mode is CSS (light-mode.generated.css + light-mode.css) keyed off
// <html data-mode="light">. The highlight colour sets the --accent… variables
// every highlight in the stylesheets uses.

export type AppMode = "dark" | "light";
export type ChatTextSize = "small" | "normal" | "large" | "xlarge";

export interface Appearance {
  mode: AppMode;
  accent: string;
  backgroundColor: string;
  chatTextSize: ChatTextSize;
  chatTextBold: boolean;
  agentTextColor: string;
  userTextColor: string;
  /** The little logo crab that wanders along the top bar. */
  topBarCrab: boolean;
}

/** Solid background colours (used when "No theme" is selected). */
export const BACKGROUND_COLORS = [
  { id: "default", name: "Default", dark: "#090c12", light: "#eef2f7" },
  { id: "black", name: "Pitch black", dark: "#000000", light: "#ffffff" },
  { id: "slate", name: "Deep slate", dark: "#111827", light: "#e2e8f0" },
  { id: "navy", name: "Midnight navy", dark: "#0b132b", light: "#e6effa" },
  { id: "charcoal", name: "Charcoal", dark: "#171717", light: "#f4f4f5" },
  { id: "plum", name: "Deep plum", dark: "#160f24", light: "#f3ecfa" },
  { id: "forest", name: "Deep forest", dark: "#0a1a14", light: "#e9f5ef" },
  { id: "espresso", name: "Warm espresso", dark: "#18120e", light: "#f6f1ea" },
] as const;

const HEX_COLOR = /^#[0-9a-f]{6}$/i;

export function resolveBackgroundColor(id: string, mode: AppMode): string {
  if (HEX_COLOR.test(id)) return id;
  const preset = BACKGROUND_COLORS.find((item) => item.id === id) ?? BACKGROUND_COLORS[0];
  return mode === "light" ? preset.light : preset.dark;
}

export function resolveAccentColor(id: string): string {
  if (HEX_COLOR.test(id)) return id;
  return (ACCENTS.find((item) => item.id === id) ?? ACCENTS[0]).hex;
}

export function resolveChatTextColor(id: string, mode: AppMode, fallbackHex: string): string {
  if (HEX_COLOR.test(id)) return id;
  const preset = CHAT_TEXT_COLORS.find((item) => item.id === id);
  const val = preset ? (mode === "light" ? preset.light : preset.dark) : null;
  if (val && HEX_COLOR.test(val)) return val;
  return fallbackHex;
}

export const ACCENTS = [
  { id: "ice", name: "Ice blue", hex: "#64e0ff" },
  { id: "cobalt", name: "Cobalt", hex: "#4f8cff" },
  { id: "teal", name: "Teal", hex: "#2dd4bf" },
  { id: "mint", name: "Mint", hex: "#3dffb4" },
  { id: "emerald", name: "Emerald", hex: "#34d399" },
  { id: "lime", name: "Lime", hex: "#b8ff3d" },
  { id: "gold", name: "Gold", hex: "#ffd23f" },
  { id: "orange", name: "Orange", hex: "#ff9a3d" },
  { id: "coral", name: "Coral", hex: "#ff7a6b" },
  { id: "red", name: "Red", hex: "#ff5c6c" },
  { id: "pink", name: "Pink", hex: "#ff6fb5" },
  { id: "magenta", name: "Magenta", hex: "#e879f9" },
  { id: "violet", name: "Violet", hex: "#a98cff" },
  { id: "silver", name: "Silver", hex: "#cbd5e1" },
] as const;

export const CHAT_TEXT_SIZES: ReadonlyArray<{ id: ChatTextSize; name: string; px: number }> = [
  { id: "small", name: "Small", px: 12 },
  { id: "normal", name: "Normal", px: 13 },
  { id: "large", name: "Large", px: 16 },
  { id: "xlarge", name: "Extra large", px: 19 },
];

/** Colours for AI & user chat text, each with a version that reads well in each mode. */
export const CHAT_TEXT_COLORS = [
  { id: "standard", name: "Standard", dark: null, light: null },
  { id: "bright", name: "High contrast", dark: "#ffffff", light: "#05070b" },
  { id: "highlight", name: "Highlight colour", dark: "var(--accent-bright)", light: "var(--accent)" },
  { id: "cream", name: "Cream", dark: "#ffe9c4", light: "#6b4310" },
  { id: "gold", name: "Gold", dark: "#fef08a", light: "#713f12" },
  { id: "peach", name: "Peach", dark: "#fed7aa", light: "#7c2d12" },
  { id: "coral", name: "Coral", dark: "#fecaca", light: "#881337" },
  { id: "rose", name: "Rose", dark: "#ffd6ea", light: "#7a1f4d" },
  { id: "lavender", name: "Lavender", dark: "#e4d4ff", light: "#4c1d95" },
  { id: "sky", name: "Sky", dark: "#cfe8ff", light: "#0d3f73" },
  { id: "teal", name: "Teal", dark: "#99f6e4", light: "#115e59" },
  { id: "mint", name: "Mint", dark: "#c2ffe0", light: "#0d5c3a" },
  { id: "lime", name: "Lime", dark: "#d9f99d", light: "#365314" },
] as const;

export const AGENT_TEXT_COLORS = CHAT_TEXT_COLORS;
export const USER_TEXT_COLORS = CHAT_TEXT_COLORS;

export const DEFAULT_APPEARANCE: Appearance = {
  mode: "dark",
  accent: "ice",
  backgroundColor: "default",
  chatTextSize: "normal",
  chatTextBold: false,
  agentTextColor: "standard",
  userTextColor: "standard",
  topBarCrab: true,
};
export const APPEARANCE_STORAGE_KEY = "stanley.appearance.prefs";
const CHANGE_EVENT = "stanley-appearance-changed";
const ACCENT_VARS = ["--accent", "--accent-bright", "--accent-dim", "--accent-ink", "--accent-soft", "--glow-accent", "--glow-accent-soft"];

function valid(value: Partial<Appearance> | null | undefined): Appearance {
  const prefs = { ...DEFAULT_APPEARANCE, ...(value ?? {}) };
  const validAccent = typeof prefs.accent === "string"
    && (ACCENTS.some((item) => item.id === prefs.accent) || HEX_COLOR.test(prefs.accent));
  const validBg = typeof prefs.backgroundColor === "string"
    && (BACKGROUND_COLORS.some((item) => item.id === prefs.backgroundColor) || HEX_COLOR.test(prefs.backgroundColor));
  const validAgentText = typeof prefs.agentTextColor === "string"
    && (AGENT_TEXT_COLORS.some((item) => item.id === prefs.agentTextColor) || HEX_COLOR.test(prefs.agentTextColor));
  const validUserText = typeof prefs.userTextColor === "string"
    && (USER_TEXT_COLORS.some((item) => item.id === prefs.userTextColor) || HEX_COLOR.test(prefs.userTextColor));
  return {
    mode: prefs.mode === "light" ? "light" : "dark",
    accent: validAccent ? prefs.accent : DEFAULT_APPEARANCE.accent,
    backgroundColor: validBg ? prefs.backgroundColor : DEFAULT_APPEARANCE.backgroundColor,
    chatTextSize: CHAT_TEXT_SIZES.some((item) => item.id === prefs.chatTextSize) ? prefs.chatTextSize : "normal",
    chatTextBold: prefs.chatTextBold === true,
    agentTextColor: validAgentText ? prefs.agentTextColor : "standard",
    userTextColor: validUserText ? prefs.userTextColor : "standard",
    topBarCrab: prefs.topBarCrab !== false,
  };
}

export function readAppearance(): Appearance {
  try {
    return valid(JSON.parse(localStorage.getItem(APPEARANCE_STORAGE_KEY) || "null"));
  } catch {
    return DEFAULT_APPEARANCE;
  }
}

// -- colour helpers -------------------------------------------------------------
function hexToHsl(hex: string): [number, number, number] {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min, s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  const h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, s, l];
}

const hsl = (h: number, s: number, l: number, a = 1) =>
  a < 1 ? `hsl(${h.toFixed(1)} ${(s * 100).toFixed(1)}% ${(Math.min(1, Math.max(0, l)) * 100).toFixed(1)}% / ${a})`
    : `hsl(${h.toFixed(1)} ${(s * 100).toFixed(1)}% ${(Math.min(1, Math.max(0, l)) * 100).toFixed(1)}%)`;

function relativeLuminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** The --accent… values for one highlight colour in one mode. */
export function accentVariables(hex: string, mode: AppMode): Record<string, string> {
  const [h, s, l] = hexToHsl(hex);
  if (mode === "light") {
    // Deep enough to read on white; buttons carry white text.
    const sat = Math.min(s, 0.9);
    return {
      "--accent": hsl(h, sat, 0.38), "--accent-bright": hsl(h, sat, 0.31), "--accent-dim": hsl(h, sat, 0.46),
      "--accent-ink": "#ffffff", "--accent-soft": hsl(h, sat, 0.38, 0.12),
      "--glow-accent": `0 0 14px ${hsl(h, sat, 0.38, 0.22)}`, "--glow-accent-soft": `0 0 8px ${hsl(h, sat, 0.38, 0.12)}`,
    };
  }
  const ink = relativeLuminance(hex) < 0.28 ? "#ffffff" : hsl(h, Math.min(s, 0.8), 0.07);
  return {
    "--accent": hex, "--accent-bright": hsl(h, s, Math.min(0.88, l + 0.08)), "--accent-dim": hsl(h, s, l - 0.13),
    "--accent-ink": ink, "--accent-soft": hsl(h, s, l, 0.13),
    "--glow-accent": `0 0 18px ${hsl(h, s, l, 0.35)}`, "--glow-accent-soft": `0 0 10px ${hsl(h, s, l, 0.18)}`,
  };
}

let lightModeCssLoaded = false;

function ensureLightModeCss(): void {
  if (lightModeCssLoaded) return;
  lightModeCssLoaded = true;
  void import("../light-mode.generated.css")
    .then(() => import("../light-mode.css"))
    .catch(() => { lightModeCssLoaded = false; });
}

export function applyAppearance(value: Appearance): void {
  const root = document.documentElement;
  const prefs = valid(value);
  if (prefs.mode === "light") ensureLightModeCss();
  root.dataset.mode = prefs.mode;
  const accentHex = resolveAccentColor(prefs.accent);
  if (prefs.mode === "dark" && prefs.accent === "ice") {
    // Clipzzz's own palette, exactly as designed.
    ACCENT_VARS.forEach((name) => root.style.removeProperty(name));
  } else {
    Object.entries(accentVariables(accentHex, prefs.mode)).forEach(([name, val]) => root.style.setProperty(name, val));
  }
  if (prefs.backgroundColor === "default") root.style.removeProperty("--app-bg-color");
  else root.style.setProperty("--app-bg-color", resolveBackgroundColor(prefs.backgroundColor, prefs.mode));
  const size = CHAT_TEXT_SIZES.find((item) => item.id === prefs.chatTextSize) ?? CHAT_TEXT_SIZES[1];
  root.style.setProperty("--chat-text-size", `${size.px}px`);
  if (prefs.chatTextBold) root.style.setProperty("--chat-text-weight", "700");
  else root.style.removeProperty("--chat-text-weight");
  if (HEX_COLOR.test(prefs.agentTextColor)) {
    root.style.setProperty("--agent-text-color", prefs.agentTextColor);
  } else {
    const color = AGENT_TEXT_COLORS.find((item) => item.id === prefs.agentTextColor) ?? AGENT_TEXT_COLORS[0];
    const chosen = prefs.mode === "light" ? color.light : color.dark;
    if (chosen) root.style.setProperty("--agent-text-color", chosen);
    else root.style.removeProperty("--agent-text-color");
  }
  if (HEX_COLOR.test(prefs.userTextColor)) {
    root.style.setProperty("--user-text-color", prefs.userTextColor);
  } else {
    const userColor = USER_TEXT_COLORS.find((item) => item.id === prefs.userTextColor) ?? USER_TEXT_COLORS[0];
    const chosenUser = prefs.mode === "light" ? userColor.light : userColor.dark;
    if (chosenUser) root.style.setProperty("--user-text-color", chosenUser);
    else root.style.removeProperty("--user-text-color");
  }
}

let current: Appearance | null = null;

export function currentAppearance(): Appearance {
  if (!current) current = readAppearance();
  return current;
}

/** Apply now and remember on this device; returns false when it could not be saved. */
export function updateAppearance(change: Partial<Appearance>): boolean {
  current = valid({ ...currentAppearance(), ...change });
  applyAppearance(current);
  let saved = true;
  try { localStorage.setItem(APPEARANCE_STORAGE_KEY, JSON.stringify(current)); } catch { saved = false; }
  window.dispatchEvent(new Event(CHANGE_EVENT));
  return saved;
}

export function subscribeAppearance(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => {
    if (event.key === APPEARANCE_STORAGE_KEY || event.key === null) {
      current = readAppearance();
      applyAppearance(current);
      listener();
    }
  };
  window.addEventListener(CHANGE_EVENT, listener);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(CHANGE_EVENT, listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function initializeAppearance(): () => void {
  current = readAppearance();
  applyAppearance(current);
  return subscribeAppearance(() => undefined);
}
