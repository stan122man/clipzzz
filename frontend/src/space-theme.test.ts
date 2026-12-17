import { describe, expect, it } from "vitest";
import styles from "./space-theme.css?raw";

describe("static space wallpaper", () => {
  it("shares a bundled image across workspaces without moving particles", () => {
    expect(styles).toContain('var(--app-wallpaper, url("./assets/themes/midnight-ink.webp"))');
    expect(styles).toContain("center / cover no-repeat #030811");
    expect(styles).toContain(".app-shell::before { content: none; animation: none; }");
    expect(styles).not.toContain("@keyframes");
  });
  it("reveals the wallpaper behind the editor and libraries, not inside media", () => {
    expect(styles).toContain(".app-shell .primary-workspace-page,");
    expect(styles).toContain(".app-shell .editor-column,");
    expect(styles).toContain(".app-shell .studio-chat");
    expect(styles).not.toMatch(/\.portrait-preview|\.main-preview-video|\.template-preview-stage/);
  });
});
