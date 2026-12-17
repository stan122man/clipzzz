import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeTemplate } from "../api";
import { normalizeCameraScenes } from "../lib/timeline";
import { EMPTY_HISTORY, historyReducer } from "../lib/timelineHistory";
import type { EditTimeline } from "../types";
import { ExportDestinationDialog } from "./ExportDestinationDialog";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function sampleTimeline(): EditTimeline {
  return {
    clip_start: 10,
    clip_end: 20,
    layout: "center",
    crop: { x: 0.5, y: 0.5, zoom: 1 },
    crop_keyframes: [],
    camera_scenes: [],
    cuts: [],
    keep_pauses: false,
    volume: 1,
    output: { format: "portrait_9_16", width: 1080, height: 1920, fps: 30 },
    captions: {
      words: [],
      style: {
        enabled: true,
        fontFamily: "Montserrat",
        fontSize: 64,
        fontWeight: 900,
        italic: false,
        underline: false,
        color: "#ffffff",
        highlightColor: "#ffe14a",
        outlineColor: "#000000",
        outlineWidth: 4,
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowX: 1,
        shadowY: 1,
        shadowBlur: 4,
        verticalPosition: 75,
        uppercase: false,
        maxWordsPerCard: 4,
        animation: "highlight",
        animationDurationMs: 120,
        animationIntensity: 1.1,
        speakerColors: false,
      },
    },
    export: { quality: 19, folderTemplate: "{profile}", filenameTemplate: "{title}" },
  };
}

describe("Audit v2 frontend regressions", () => {
  it("reverts to pre-drag state when undo runs mid-preview", () => {
    const initial = sampleTimeline();
    const dragged = { ...initial, crop: { x: 0.2, y: 0.5, zoom: 1 } };
    let state = historyReducer(EMPTY_HISTORY, { type: "reset", timeline: initial });
    state = historyReducer(state, { type: "preview", timeline: dragged });
    expect(state.previewing).toBe(true);
    expect(state.present?.crop.x).toBe(0.2);

    const undone = historyReducer(state, { type: "undo" });
    expect(undone.previewing).toBeFalsy();
    expect(undone.present?.crop.x).toBe(0.5);
  });

  it("never produces negative-duration camera scenes when inputs overlap", () => {
    const base: EditTimeline = {
      ...sampleTimeline(),
      camera_scenes: [
        { id: "a", start: 10, end: 16, crop: { x: 0.2, y: 0.5, zoom: 1 } },
        { id: "b", start: 12, end: 14, crop: { x: 0.5, y: 0.5, zoom: 1 } },
        { id: "c", start: 15, end: 20, crop: { x: 0.8, y: 0.5, zoom: 1 } },
      ],
    };
    const normalized = normalizeCameraScenes(base) ?? [];
    expect(normalized.length).toBeGreaterThanOrEqual(2);
    for (const scene of normalized) {
      expect(scene.end).toBeGreaterThan(scene.start);
    }
  });

  it("normalizes archived templates when only archived_at timestamp is provided", () => {
    const tpl = normalizeTemplate({
      id: "tpl-1",
      profile_id: "show-1",
      slug: "clean",
      name: "Clean",
      config: {},
      archived_at: "2026-12-10T10:00:00Z",
    });
    expect(tpl.archived).toBe(true);
    expect(tpl.archivedAt).toBe("2026-12-10T10:00:00Z");
  });

  it("initializes ExportDestinationDialog resolution from output dimensions and closes on Escape", () => {
    const onClose = vi.fn();
    render(
      <ExportDestinationDialog
        busy={false}
        destinations={[{ id: "d1", name: "Reels", path: "D:/Reels" }]}
        error={null}
        loading={false}
        onClose={onClose}
        onExport={vi.fn()}
        onRefresh={vi.fn()}
        outputFormat="portrait_9_16"
        outputHeight={3840}
        outputWidth={2160}
        root="D:/"
      />,
    );

    expect(screen.getByRole("button", { name: /4K/i })).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
