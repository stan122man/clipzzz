// Generates src/light-mode.generated.css: the Light appearance of every
// interface colour in Clipzzz's stylesheets.
//
//   node scripts/light-mode.mjs          (after changing colours in any .css file)
//
// Each rule that sets a colour gets a twin, scoped to :root[data-mode="light"],
// with literal colours turned light-for-dark (same hue, mirrored lightness;
// vivid colours become deep enough to read on white). Twins keep the original
// rules' relative order and specificity, so the cascade behaves exactly as in
// Dark. Highlight colours are already var(--accent…) and are set by
// lib/appearance.ts. Pictures, video, thumbnails, caption samples and the
// wallpaper keep their original colours (MEDIA below): only the interface changes.
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUTPUT = join(FRONTEND, "src", "light-mode.generated.css");
const PREFIX = ':root[data-mode="light"]';

// Colours that belong to media or to a clip's own look, never to the interface.
const MEDIA = /brand-logo|\.preset-|template-preview-panel|template-safe-zone|home-template-stage|caption-preset-sample|main-video-frame|main-preview-video|main-playback-canvas|preview-canvas-wrap|canvas-ratio|crop-frame|reframe-(window|source|canvas)|portrait-preview|review-picture|template-preview-stage|template-card-stage|template-card-caption|template-caption-sample|caption-overlay|caption-animation-sample|sw-look-preview|sw-caption|startup-(beach-stage|sky-stars|sun|ocean|wave|sand|crab)|bts-(phone-shell|phone-screen|live-stage|live-caption|live-scrim|live-grid|live-pane|live-fallback|drag-guide|drag-hud|poster-media|poster-caption|poster-scrim|poster-top|social-)|artwork|media-thumb|filmstrip|source-frame-inset|split-lower-frame|preview-broll|transition-swatch|template-preview-ambient|template-live-preview|video|canvas\b|^\.app-shell$|^\.app-shell::before$/;
// Colour properties plus their whole shorthand families: a twin of `background: …`
// resets background-clip/size too, so every member of the family gets a twin
// (unchanged when it holds no colour) to keep the cascade exactly as in Dark.
const COLOR_PROPS = /^(-webkit-)?(color|background(-[a-z-]+)?|border(?!-(radius|top-left-radius|top-right-radius|bottom-left-radius|bottom-right-radius|collapse|spacing))(-[a-z-]+)?|outline(-[a-z-]+)?|fill|stroke|caret-color|text-decoration(-[a-z-]+)?|accent-color|column-rule(-[a-z-]+)?|scrollbar-color|text-fill-color|text-stroke(-color)?)$/;
const KEEP_VARS = /^--(accent|glow-accent|app-wallpaper|shadow)/;
const COLOR = /#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*(?:,\s*[\d.]+\s*)?\)|(?<![-\w])(?:white|black)(?![-\w])/g;

export function sourceFiles() {
  const components = readdirSync(join(FRONTEND, "src", "components")).filter((name) => name.endsWith(".css")).sort();
  return ["src/styles.css", "src/space-theme.css", ...components.map((name) => `src/components/${name}`)];
}

// -- colour maths -------------------------------------------------------------
function parse(token) {
  if (token === "white") return [255, 255, 255, 1];
  if (token === "black") return [0, 0, 0, 1];
  if (token.startsWith("#")) {
    let hex = token.slice(1);
    if (hex.length === 3) hex = [...hex].map((c) => c + c).join("");
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
    return [r, g, b, hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1];
  }
  const nums = token.match(/[\d.]+/g).map(Number);
  return [nums[0], nums[1], nums[2], nums.length > 3 ? nums[3] : 1];
}

function toHsl(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min, s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  const h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h / 6, s, l];
}

function toRgb(h, s, l) {
  if (s === 0) return [l, l, l].map((v) => Math.round(v * 255));
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
  const channel = (t) => {
    t = (t + 1) % 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  };
  return [channel(h + 1 / 3), channel(h), channel(h - 1 / 3)].map((v) => Math.round(v * 255));
}

export function lightColor(token, isBackground = false) {
  const [r, g, b, alpha] = parse(token);
  const [h, s, l] = toHsl(r, g, b);
  // A see-through dark panel over the wallpaper would turn murky grey once
  // lightened; in light mode it becomes a near-solid light panel instead.
  const a = isBackground && l < 0.25 && alpha >= 0.3 && alpha < 0.95 ? 0.92 : alpha;
  const vivid = s > 0.45 && l > 0.35 && l < 0.86;
  const next = vivid ? Math.min(0.46, Math.max(0.26, 1 - l)) : 0.03 + 0.94 * (1 - l);
  const [nr, ng, nb] = toRgb(h, s, next);
  if (a < 0.999) return `rgba(${nr}, ${ng}, ${nb}, ${+a.toFixed(3)})`;
  return `#${[nr, ng, nb].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

const flipValue = (value, prop = "") => value.replace(COLOR, (token) => lightColor(token, /^background(-color)?$/.test(prop)));

// -- a small CSS reader (plain CSS: rules, @media/@supports, no nesting) ----------
function stripComments(css) {
  // Line endings differ between checkouts; the output must not.
  return css.replace(/\r\n?/g, "\n").replace(/\/\*[\s\S]*?\*\//g, "");
}

function splitDeclarations(body) {
  const out = [];
  let depth = 0, quote = "", start = 0;
  for (let i = 0; i < body.length; i += 1) {
    const c = body[i];
    if (quote) { if (c === quote) quote = ""; continue; }
    if (c === '"' || c === "'") quote = c;
    else if (c === "(") depth += 1;
    else if (c === ")") depth -= 1;
    else if (c === ";" && depth === 0) { out.push(body.slice(start, i)); start = i + 1; }
  }
  out.push(body.slice(start));
  return out.map((text) => text.trim()).filter(Boolean).map((text) => {
    const colon = text.indexOf(":");
    if (colon < 0) return null;
    let value = text.slice(colon + 1).trim();
    const important = /!important\s*$/i.test(value);
    if (important) value = value.replace(/\s*!important\s*$/i, "");
    return { prop: text.slice(0, colon).trim(), value, important };
  }).filter(Boolean);
}

function matchingBrace(css, open) {
  let depth = 0, quote = "";
  for (let i = open; i < css.length; i += 1) {
    const c = css[i];
    if (quote) { if (c === quote) quote = ""; continue; }
    if (c === '"' || c === "'") quote = c;
    else if (c === "{") depth += 1;
    else if (c === "}") { depth -= 1; if (depth === 0) return i; }
  }
  return css.length;
}

function parseBlocks(css) {
  const nodes = [];
  let i = 0;
  while (i < css.length) {
    const open = css.indexOf("{", i);
    const semicolon = css.indexOf(";", i);
    if (open < 0) break;
    if (semicolon >= 0 && semicolon < open && css.slice(i, semicolon).trim().startsWith("@")) { i = semicolon + 1; continue; }
    const head = css.slice(i, open).trim();
    const close = matchingBrace(css, open);
    const body = css.slice(open + 1, close);
    if (head.startsWith("@")) {
      if (/^@(media|supports|container|layer)\b/.test(head)) nodes.push({ at: head, children: parseBlocks(body) });
    } else {
      nodes.push({ selector: head, declarations: splitDeclarations(body) });
    }
    i = close + 1;
  }
  return nodes;
}

function scopeSelector(selector) {
  return selector.split(/,(?![^(]*\))/).map((part) => {
    const s = part.trim();
    if (s.startsWith(":root")) return PREFIX + s.slice(5);
    if (/^html\b/.test(s)) return `html[data-mode="light"]${s.slice(4)}`;
    return `${PREFIX} ${s}`;
  }).join(",\n");
}

// Clipzzz's Dark palette, so previews can keep it even when they use theme variables.
let darkVars = {};

function keepDark(value) {
  return value.replace(/var\((--[\w-]+)\)/g, (match, name) => (darkVars[name] && !/^--accent|^--glow/.test(name) ? darkVars[name] : match));
}

function twin(rule) {
  // Never invert rules that already target light mode explicitly — otherwise
  // hand-written light-mode overrides get double-prefixed and flipped dark.
  if (/\[data-mode=["']?light["']?\]/i.test(rule.selector)) return "";
  const media = rule.selector.split(/,(?![^(]*\))/).some((part) => MEDIA.test(part.trim()));
  const isRoot = rule.selector.trim() === ":root";
  const lines = [];
  for (const { prop, value, important } of rule.declarations) {
    const custom = prop.startsWith("--");
    if (custom ? KEEP_VARS.test(prop) || !(COLOR.test(value) || /var\(|color-mix/.test(value)) : !COLOR_PROPS.test(prop)) {
      COLOR.lastIndex = 0;
      continue;
    }
    COLOR.lastIndex = 0;
    if (isRoot && !custom) continue;
    const next = media ? keepDark(value) : flipValue(value, prop);
    lines.push(`  ${prop}: ${next}${important ? " !important" : ""};`);
  }
  return lines.length ? `${scopeSelector(rule.selector)} {\n${lines.join("\n")}\n}` : "";
}

function render(nodes, indent = "") {
  const out = [];
  for (const node of nodes) {
    if (node.at) {
      const inner = render(node.children, indent + "  ");
      if (inner) out.push(`${indent}${node.at} {\n${inner}\n${indent}}`);
    } else {
      const text = twin(node);
      if (text) out.push(text.split("\n").map((line) => indent + line).join("\n"));
    }
  }
  return out.join("\n");
}

export function generateLightCss() {
  darkVars = {};
  for (const node of parseBlocks(stripComments(readFileSync(join(FRONTEND, "src/styles.css"), "utf-8")))) {
    if (node.selector === ":root") for (const { prop, value } of node.declarations) if (prop.startsWith("--")) darkVars[prop] = value;
  }
  const parts = ["/* Generated by scripts/light-mode.mjs - do not edit. Hand-tuned fixes go in light-mode.css. */"];
  for (const file of sourceFiles()) {
    let body = render(parseBlocks(stripComments(readFileSync(join(FRONTEND, file), "utf-8"))));
    // The twins live in src/, so a component stylesheet's relative urls move with them.
    if (file.startsWith("src/components/")) {
      body = body.replace(/url\((["']?)(\.\.?)\//g, (_match, quote, dots) => `url(${quote}${dots === ".." ? "./" : "./components/"}`);
    }
    if (body) parts.push(`/* ${file} */\n${body}`);
  }
  return parts.join("\n\n") + "\n";
}

/** The committed file, so a test can check it matches generateLightCss(). */
export function readGeneratedCss() {
  // Checkouts may use Windows line endings.
  return readFileSync(OUTPUT, "utf-8").replace(/\r\n/g, "\n");
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  writeFileSync(OUTPUT, generateLightCss(), "utf-8");
  console.log(`wrote ${OUTPUT}`);
}
