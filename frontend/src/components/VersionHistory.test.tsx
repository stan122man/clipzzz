import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { VersionHistory } from "./VersionHistory";

const version = (revision: number) => ({
  revision, author: revision === 2 ? "agent" : "human_ui", reason: revision === 2 ? "Tighten opening" : "Autosave",
  createdAt: "2026-12-11 14:30:00", duration: 9.749, sourceSpan: 14.749, sceneCount: 3, cutCount: 1,
});
const props = () => ({ id: "clip-one", busy: null, flush: vi.fn().mockResolvedValue(undefined), onRestore: vi.fn(), onClose: vi.fn() });
afterEach(() => vi.restoreAllMocks());

it("reaches a saved AI edit past the first page and restores by revision, not by list position", async () => {
  const options = props();
  const list = vi.spyOn(api, "timelineRevisions")
    .mockResolvedValueOnce(Array.from({ length: 31 }, (_, i) => version(32 - i)))
    .mockResolvedValueOnce([version(2), version(1)]);
  render(<VersionHistory {...options} />);
  fireEvent.click(await screen.findByRole("button", { name: "Show older versions" }));
  const label = await screen.findByText(/v2 · .*AI edit/);
  expect(list).toHaveBeenLastCalledWith("clip-one", { before: 3, hideAutosaves: false, limit: 31 });
  expect(options.flush).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button", { name: "Show older versions" })).toBeNull();
  const row = label.closest(".version-history-row")!;
  expect(row).toHaveTextContent("1 cut · 0:09.75 (from 0:14.75) · Tighten opening");
  fireEvent.click(row.querySelector("button")!);
  expect(options.onRestore).toHaveBeenCalledWith(2);
});

it("filters across the whole history, reports a failed load and allows retry", async () => {
  const options = props();
  const list = vi.spyOn(api, "timelineRevisions").mockRejectedValueOnce(new Error("Offline"))
    .mockResolvedValueOnce([version(33), version(2)]).mockResolvedValueOnce([version(2)]);
  render(<VersionHistory {...options} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Offline");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText(/v33 ·/);
  fireEvent.click(screen.getByRole("checkbox", { name: "Hide autosaves" }));
  await waitFor(() => expect(list).toHaveBeenLastCalledWith("clip-one", { before: undefined, hideAutosaves: true, limit: 31 }));
  expect(await screen.findByText(/AI edit/)).toBeVisible();
  expect(screen.queryByText(/v33 ·/)).toBeNull();
  fireEvent.keyDown(window, { key: "Escape" });
  expect(options.onClose).toHaveBeenCalled();
});
