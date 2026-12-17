import { describe, expect, it } from "vitest";

import editorStyles from "./styles.css?raw";

describe("Opus timeline proportions", () => {
  it("scrolls tall transcript menus without compressing and clipping their contents", () => {
    expect(editorStyles).toContain("align-items: flex-start; overflow-y: auto; overflow-x: hidden;");
    expect(editorStyles).toContain("overscroll-behavior: contain; pointer-events: auto;");
    expect(editorStyles).toContain(".transcript-floating-layer > * { min-width: 0; max-width: 100%; flex-shrink: 0;");
  });
  it("allows text controls to shrink inside the sidebar instead of pushing buttons offscreen", () => {
    expect(editorStyles).toContain(".text-tool-panel { min-width: 0; grid-template-columns: minmax(0, 1fr); }");
    expect(editorStyles).toContain(".text-tool-panel :is(input, select, textarea) { min-width: 0; max-width: 100%; box-sizing: border-box; }");
    expect(editorStyles).toContain(".text-size-row { display: grid; grid-template-columns: 62px minmax(0, 1fr);");
    expect(editorStyles).toContain(".text-timing-settings > div { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));");
  });

  it("keeps transcript selection readable under the pointer without changing word widths", () => {
    expect(editorStyles).toContain(".transcript-word.selected, .transcript-word.selected:hover {");
    expect(editorStyles).toContain(".transcript-body.dragging-words .transcript-word { transition: none; }");
    expect(editorStyles.match(/\.transcript-word\.active \{[^}]*\}/)?.[0]).not.toContain("font-weight");
  });

  it("keeps native selection menus readable against the dark editor", () => {
    expect(editorStyles).toContain("select { color-scheme: dark; }");
    expect(editorStyles).toContain("select option, select optgroup {\n  color: #f2f4f7;\n  background-color: #171b22;");
    expect(editorStyles).toContain("select option:checked {\n  color: var(--text);\n  background-color: #3a424e;");
  });

  it("keeps the same simple clip stack at desktop height", () => {
    expect(editorStyles).toContain(".timeline-track-area {\n  position: relative; height: 146px;");

    const desktopLaneRules = editorStyles.slice(editorStyles.lastIndexOf("@media (min-height: 850px)"));
    expect(editorStyles).toContain("top: 0; right: 0; bottom: 268px;");
    expect(editorStyles).toContain(".editor-focus-grid:has(.timeline-panel.is-collapsed) > .editor-tool-dock { bottom: 52px; }");
    expect(editorStyles).toContain(".timeline-panel.is-collapsed { height: 52px; }");
    expect(desktopLaneRules).toContain(".editor-focus-grid:has(.timeline-panel.is-expanded) > .editor-tool-dock { bottom: 268px; }");
    expect(desktopLaneRules).not.toContain(".timeline-track-area { height: 215px; }");
  });

  it("keeps the compact camera toolbar clear of the Tracker control", () => {
    expect(editorStyles).toContain("@media (max-width: 1360px)");
    expect(editorStyles).toContain(".tracker-command > button { width: 34px; padding: 0; justify-content: center; }");
    expect(editorStyles).toContain(".preview-quickbar .tracker-command > button > span { display: none; }");
    // Face tracker and Slow zoom switch to 34px icon buttons on laptops.
    // A blanket span rule here overrode the controls' own compact styles.
    expect(editorStyles).not.toMatch(/\.preview-quickbar > div:first-child span\s*\{[^}]*display:/);
  });

  it("reserves drawer space for the preview, not the timeline, for all editor tools", () => {
    expect(editorStyles).toMatch(/\.editor-focus-grid:has\(> \.editor-tool-dock > \.editor-tool-drawer\) \.script-and-preview \{\s*margin-right: calc\(72px \+ var\(--editor-drawer-width\)\)/);
    expect(editorStyles).toMatch(/\.preview-quickbar \.canvas-command-group \{[^}]*flex-wrap: wrap/);
  });

  it("lets the preview use the space recovered by collapsing the timeline", () => {
    expect(editorStyles).toContain("height: min(100%, 462px);");
    expect(editorStyles).toContain("max-height: min(100cqh, calc(100cqw / var(--output-ratio)));");
    expect(editorStyles).not.toMatch(/\.canvas-portrait_9_16\s*\{[^}]*min-height:\s*330px/);
    expect(editorStyles).not.toContain("height: min(100%, 48.5vh, 468px);");
  });

  it("uses Opus-neutral white for active timeline editing handles", () => {
    expect(editorStyles).toContain(".timeline-track-area .trim-handle:hover, .timeline-track-area .trim-handle.active { background: #eef1f4; }");
    expect(editorStyles).toContain(".scene-actions button.active { color: #f2f4f7; background: rgba(255,255,255,.08); }");
    expect(editorStyles).toContain(".camera-scene-strip button.active > .clip-chunk-header { color: #f4f6f8; background: rgba(7,9,12,.92); }");
  });

  it("matches the measured Opus desktop split and canvas bounds", () => {
    expect(editorStyles).toContain("grid-template-columns: minmax(390px, 42.4fr) minmax(430px, 57.6fr);");
    expect(editorStyles).toContain("padding: 8px 32px 14px 18px;");
    expect(editorStyles).toContain("height: min(100%, 462px);");
  });

  it("aligns transcript controls and words to Opus' flush left edge", () => {
    expect(editorStyles).toContain("height: 52px; flex-basis: 52px; padding: 0 20px 0 0;");
    expect(editorStyles).toContain(".transcript-body { padding: 18px 22px 28px 0;");
  });

  it("uses Opus' bare script actions and vertical rhythm", () => {
    expect(editorStyles).toContain("min-height: 36px; padding: 0 12px;");
    expect(editorStyles).toContain("transform: translateY(4px);");
    expect(editorStyles).toContain(".script-icon-button { color: #e7eaee; border-color: transparent; background: transparent;");
    expect(editorStyles).toContain(".script-extend-row { display: block; margin: 19px 0 0;");
    expect(editorStyles).toContain("font-size: 16px; line-height: 2;");
  });

  it("aligns the editor back control and title with the Opus command bar", () => {
    expect(editorStyles).toContain(".editor-command-bar { height: 62px; flex: 0 0 62px; padding: 0 14px 0 0;");
    expect(editorStyles).toContain(".editor-command-back { width: 28px; height: 34px;");
  });

  it("reserves Opus-sized edge controls around the timeline", () => {
    expect(editorStyles).toContain("min-height: 52px; padding: 0 12px 0 0; display: grid;");
    expect(editorStyles).toContain(".timeline-content { min-height: 0; flex: 1; padding: 0 2px 10px;");
    expect(editorStyles).toContain("grid-template-columns: 70px minmax(0, 1fr) 70px; gap: 14px;");
    expect(editorStyles).toContain("width: 70px; height: 46px; margin-top: 77px;");
  });

  it("puts camera scenes in a slim row directly above the clear filmstrip", () => {
    expect(editorStyles).toContain(".camera-scene-strip { position: absolute; z-index: 6; inset: 0 0 auto; height: 22px;");
    expect(editorStyles).toContain(".filmstrip-track {\n  position: absolute; z-index: 1; inset: 22px 0 auto; height: 72px;");
    expect(editorStyles).toContain(".timeline-track-area.has-media-lane .camera-scene-strip { inset-block-start: var(--scene-lane-top); }");
    expect(editorStyles).toContain(".timeline-track-area.has-media-lane .filmstrip-track { inset-block-start: var(--filmstrip-top); height: var(--filmstrip-height); }");
    expect(editorStyles).toContain(".timeline-track-area.has-media-lane .trim-handle { top: var(--filmstrip-top); height: var(--filmstrip-height); }");
    expect(editorStyles).not.toContain("repeating-linear-gradient");
  });

  it("visually separates draggable clip chunks without obscuring their frames", () => {
    expect(editorStyles).toContain(".camera-scene-strip > .clip-chunk-filmstrip-frame {");
    expect(editorStyles).toContain("pointer-events: none; border-inline: 2px solid #06080b;");
    expect(editorStyles).toContain("cursor: grab; touch-action: none;");
    expect(editorStyles).toContain(".camera-scene-strip > button.clip-chunk {\n  height: 94px;");
    expect(editorStyles).toContain("z-index: 8; opacity: .82; cursor: grabbing;");
    expect(editorStyles).toContain(".clip-chunk-drop-marker {");
  });

  it("grows to three asset rows and scrolls any additional stacked layers", () => {
    expect(editorStyles).toContain(".added-media-tracks {");
    expect(editorStyles).toContain("overflow-y: auto;");
    expect(editorStyles).toContain(".timeline-panel.is-expanded.asset-rows-2 { height: 298px; }");
    expect(editorStyles).toContain(".timeline-panel.is-expanded.asset-rows-3 { height: 328px; }");
  });

  it("keeps the compact camera toolbar clear of the top auto-select controls", () => {
    expect(editorStyles).toContain(".camera-edit-toolbar { top: 7px; right: 12px;");
    expect(editorStyles).toContain("width: 32px;\n  min-height: 35px;");
  });

  it("keeps the top Split camera inside its own half-height crop viewport", () => {
    expect(editorStyles).toContain(".layout-split_50_50 .main-video-frame { display: block; }");
  });
});
