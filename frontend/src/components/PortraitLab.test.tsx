import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PortraitLab } from "./PortraitLab";

const scene = { id: "shot-a", start: 10, end: 20, crop: { x: .5, y: .5, zoom: 1 }, signature: "sig", review: "unreviewed", note: "Not checked", excerpt: "Look at the tractor." };
const detail = { candidate_id: "clip-one", title: "The tractor", source_name: "Farm episode", profile_id: "farm", revision: 7, clip_start: 10, clip_end: 30, layout: "center", media_url: "/media", preferences: "", scenes: [scene, { ...scene, id: "shot-b", start: 20, end: 30 }] };

function setup(options: { isolated?: boolean; multiple?: boolean } = {}) {
  const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (init?.body) { writes.push({ path, body: JSON.parse(String(init.body)) }); return new Response(JSON.stringify({ id: "job-one", revision: 8 })); }
    if (path.endsWith("/library")) return new Response(JSON.stringify({ isolated: options.isolated ?? true, sources: [{ id: "source", filename: "Farm episode" }, ...(options.multiple ? [{ id: "source-two", filename: "Comedy episode" }] : [])], clips: [{ id: "clip-one", title: "The tractor", source_id: "source", start_ms: 10000, end_ms: 30000 }, ...(options.multiple ? [{ id: "clip-two", title: "Comedy moment", source_id: "source-two", start_ms: 0, end_ms: 10000 }] : [])] }));
    if (path.endsWith("/jobs")) return new Response(JSON.stringify({ paused: false, jobs: [] }));
    if (path.endsWith("/clips/clip-two")) return new Response(JSON.stringify({ ...detail, candidate_id: "clip-two", title: "Comedy moment", profile_id: "comedy", profile_name: "Comedy show" }));
    if (path.endsWith("/clips/clip-one")) return new Response(JSON.stringify(detail));
    throw new Error(`Unexpected fetch ${path}`);
  }));
  return writes;
}
afterEach(() => { vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

describe("PortraitLab", () => {
  it("queues only the selected scene for framing, not clip generation", async () => {
    const writes = setup(); render(<PortraitLab />);
    await screen.findByRole("heading", { name: "The tractor" });
    fireEvent.click(screen.getByRole("button", { name: "Fix this scene" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toEqual({ path: "/api/portrait/jobs", body: { candidate_id: "clip-one", kind: "direct", scene_ids: ["shot-a"] } });
    expect(screen.getByText("Isolated test library")).toBeInTheDocument();
  });
  it("sends a layout-only change with the current revision", async () => {
    const writes = setup(); render(<PortraitLab />);
    await screen.findByRole("heading", { name: "The tractor" });
    fireEvent.click(screen.getByRole("button", { name: "Fit" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({ scene_ids: ["shot-a"], framing: { layout: "background" }, revision: 7 });
  });
  it("does not allow marking unloaded proof images checked", async () => {
    const writes = setup(); render(<PortraitLab />);
    await screen.findByRole("heading", { name: "The tractor" });
    const check = screen.getByRole("button", { name: "Looks right · next" });
    expect(check).toBeDisabled();
    fireEvent.load(screen.getByAltText("Original widescreen frame"));
    fireEvent.load(screen.getByAltText("Current portrait framing with captions"));
    expect(check).toBeEnabled();
    fireEvent.click(check);
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ scene_id: "shot-a", revision: 7, status: "checked" });
  });
  it("saves show direction only on an explicit save", async () => {
    const writes = setup(); render(<PortraitLab />);
    await screen.findByRole("heading", { name: "The tractor" });
    fireEvent.click(screen.getByRole("button", { name: "Show direction" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Saved show framing preferences" }), { target: { value: "Keep the tractor visible." } });
    expect(writes).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Save show direction" }));
    await waitFor(() => expect(writes[0]).toEqual({ path: "/api/portrait/preferences/farm", body: { instructions: "Keep the tractor visible." } }));
  });
});

it("opens the exact main-editor clip from its deep link", async () => {
  window.history.replaceState({}, "", "/portrait?candidate=clip-two");
  const writes = setup({ isolated: false, multiple: true }); render(<PortraitLab />);
  await screen.findByRole("heading", { name: "Comedy moment" });
  expect(screen.getByText("Main clip library")).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Framing episode" })).toHaveValue("source-two");
  expect(screen.getByRole("link", { name: "Full editor" })).toHaveAttribute("href", "/?view=editor&candidate=clip-two");
  fireEvent.click(screen.getByRole("button", { name: "Show direction" }));
  expect(screen.getByRole("heading", { name: "Comedy show · visual direction" })).toBeInTheDocument();
  expect(writes).toHaveLength(0);
});

it("switches episodes without automatically editing or queuing clips", async () => {
  const writes = setup({ isolated: false, multiple: true }); render(<PortraitLab />);
  await screen.findByRole("heading", { name: "The tractor" });
  fireEvent.change(screen.getByRole("combobox", { name: "Framing episode" }), { target: { value: "source-two" } });
  await screen.findByRole("heading", { name: "Comedy moment" });
  fireEvent.click(screen.getByRole("button", { name: "Fix this scene" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0].body).toMatchObject({ candidate_id: "clip-two", kind: "direct" });
});
