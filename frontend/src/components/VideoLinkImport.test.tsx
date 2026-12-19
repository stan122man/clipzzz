import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { api, ApiError, type VideoLinkTransfer } from "../api";
import { renderApp } from "../test/renderApp";
import type { BootstrapData, ClipTemplate, Profile } from "../types";
import { CodexChatPanel } from "./CodexChatPanel";
import VideoLinkImport from "./VideoLinkImport";

const profiles: Profile[] = [
  { id: "a", name: "News", defaultTemplateId: "blue" },
  { id: "b", name: "Conversation", defaultTemplateId: "green" },
];
const templates: ClipTemplate[] = [
  { id: "old", name: "Old", profileId: "a", slug: "old", config: {}, archived: true },
  { id: "blue", name: "Blue", profileId: "a", slug: "blue", config: {} },
  { id: "red", name: "Red", profileId: "a", slug: "red", config: {} },
  { id: "green", name: "Green", profileId: "b", slug: "green", config: {} },
];
const url = "https://youtu.be/A-bc_123Zxy?si=never-store-this";
const task: VideoLinkTransfer = {
  id: "one", mode: "auto", state: "working", profileId: "a", templateId: "blue", model: "gpt-sol",
  received: 2500, total: 5000, speed: 1000, stage: "Downloading video", title: "Episode",
  directory: "D:\\Media\\Clipzzz Imports",
};

function display() {
  const complete = vi.fn(), local = vi.fn(), refresh = vi.fn();
  function Harness() {
    const [open, setOpen] = useState(true);
    const [id, setId] = useState("");
    return open || id ? <VideoLinkImport profiles={profiles} templates={templates} open={open}
      initialProfileId="a" transferId={id} onOpen={setOpen} onTransfer={setId} onComplete={complete}
      onRefresh={refresh} onLocal={local} /> : null;
  }
  render(<Harness />);
  return { complete, local, refresh };
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const fill = (value = url) => fireEvent.change(screen.getByRole("textbox", { name: "Video link" }), { target: { value } });

afterEach(() => {
  window.history.replaceState({}, "", "/");
  window.sessionStorage.clear();
  window.localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Pasting a link into Clipzzz", () => {
  it("prefills a deliberate workspace paste, not a chat paste, and waits for confirmation", async () => {
    window.history.replaceState({}, "", "/?view=studio");
    window.localStorage.setItem("clipzzz.studio.tour.v1", "done");
    const bootstrap: BootstrapData = {
      profiles, templates, activeProfileId: "a", sources: [], jobs: [], candidates: [], notifications: [],
      batches: [], exports: [], unreadNotifications: 0, capabilities: { agentEnabled: true, ollamaAvailable: false },
    };
    vi.spyOn(api, "bootstrap").mockResolvedValue(bootstrap);
    vi.spyOn(api, "profilePresets").mockResolvedValue([]);
    vi.spyOn(api, "monitors").mockResolvedValue([]);
    vi.spyOn(api, "discoveredItems").mockResolvedValue([]);
    const start = vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue(task);
    await renderApp();
    const clip = { clipboardData: { getData: () => url } };
    const chat = document.querySelector("textarea")!;
    fireEvent.paste(chat, clip);
    expect(screen.queryByRole("dialog", { name: "Paste a link" })).not.toBeInTheDocument();
    fireEvent.paste(document.body, clip);
    const field = await screen.findByRole("textbox", { name: "Video link" });
    expect(field).toHaveValue(url);
    expect(start).not.toHaveBeenCalled();
    fireEvent.keyDown(field, { key: "Escape" });
    fireEvent.click(button(/Import video/i));
    fireEvent.click(screen.getByRole("menuitem", { name: /Paste a link/ }));
    expect(await screen.findByRole("textbox", { name: "Video link" })).toHaveValue("");
    fill();
    fireEvent.click(button("Import & clip"));
    await waitFor(() => expect(window.sessionStorage.getItem("clipzzz.linkImport")).toBe("one"));
    expect(JSON.stringify(window.sessionStorage) + JSON.stringify(window.localStorage)).not.toContain("never-store-this");
    expect(start).toHaveBeenCalledOnce();
  });

  it("uses the chosen show's saved template and agent, excludes archived templates and completes once", async () => {
    const start = vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue({ ...task, state: "completed", jobId: "j", sourceId: "s" });
    const { complete } = display();
    expect(button("Import & clip")).toBeDisabled();
    const template = screen.getByRole("combobox", { name: "Brand template" });
    expect(template).toHaveValue("blue");
    expect(within(template).queryByText("Old")).not.toBeInTheDocument();
    fireEvent.change(template, { target: { value: "red" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Page" }), { target: { value: "b" } });
    expect(template).toHaveValue("green");
    fill("  " + url + "  ");
    fireEvent.click(button("Import & clip"));
    await waitFor(() => expect(complete).toHaveBeenCalledOnce());
    expect(start).toHaveBeenCalledWith(url, "auto", "b", "green", expect.any(String));
    expect(complete).toHaveBeenCalledWith(expect.objectContaining({ jobId: "j", sourceId: "s" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each([
    ["Find a moment", "Import to Studio", "studio", undefined],
    ["Caption a clip", "Import & caption", "caption", "blue"],
    ["Auto reframe", "Import & reframe", "auto_reframe", "blue"],
  ])("can choose %s without starting an automatic clip pass", async (option, action, mode, template) => {
    const start = vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue(task);
    display();
    fill();
    fireEvent.click(button(new RegExp(option)));
    expect(screen.queryByRole("button", { name: "Clipping agent" })).toBeNull();
    fireEvent.click(button(action));
    await screen.findByRole("progressbar");
    expect(start).toHaveBeenCalledWith(url, mode, "a", template, undefined);
  });

  it("keeps the chosen clipping agent when the dialog is opened again", async () => {
    const start = vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue(task);
    const first = render(<VideoLinkImport profiles={profiles} templates={templates} open initialProfileId="a"
      transferId="" onOpen={vi.fn()} onTransfer={vi.fn()} onComplete={vi.fn()} onRefresh={vi.fn()} onLocal={vi.fn()} />);
    fireEvent.click(button("Clipping agent"));
    const providers = screen.getByRole("menu", { name: "Clipping agent providers" });
    fireEvent.click(within(providers).getByRole("menuitem", { name: /Claude/ }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Claude Opus/ }));
    first.unmount();
    display();
    fill();
    fireEvent.click(button("Import & clip"));
    await screen.findByRole("progressbar");
    expect(start).toHaveBeenCalledWith(url, "auto", "a", "blue", "claude-opus");
  });

  it("cancels an active transfer, keeps the input for retry and does not start processing", async () => {
    vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue(task);
    const cancel = vi.spyOn(api, "cancelLink").mockResolvedValue({ ...task, state: "cancelled" });
    const { complete } = display();
    fill();
    fireEvent.click(button("Import & clip"));
    expect(await screen.findByRole("progressbar")).toHaveValue(50);
    fireEvent.click(button("Cancel import"));
    await screen.findByText(/Import cancelled/);
    expect(screen.getByRole("textbox")).toHaveValue(url);
    expect(cancel).toHaveBeenCalledWith(task.id);
    expect(complete).not.toHaveBeenCalled();
  });

  it("never changes the active view when a background import finishes", async () => {
    let finish!: (result: VideoLinkTransfer) => void;
    vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockReturnValue(new Promise(resolve => { finish = resolve; }));
    const { complete, refresh } = display();
    fill();
    fireEvent.click(button("Import & clip"));
    fireEvent.click(await screen.findByText("Run in background"));
    finish({ ...task, state: "completed", stage: "Video imported", jobId: "j", sourceId: "s" });
    await screen.findByText("Video imported");
    expect(refresh).toHaveBeenCalledOnce();
    expect(complete).not.toHaveBeenCalled();
    fireEvent.click(button(/Video imported/));
    await waitFor(() => expect(complete).toHaveBeenCalledOnce());
  });

  it("doesn't open a modal over an edit if the server loses a background import", async () => {
    let expire!: (reason: Error) => void;
    const start = vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockReturnValue(new Promise((_, reject) => { expire = reject; }));
    const { complete } = display();
    fill();
    fireEvent.click(button("Import & clip"));
    fireEvent.click(await screen.findByText("Run in background"));
    expire(new ApiError("This import is no longer available.", 404));
    const chip = await screen.findByRole("button", { name: /Check import/ });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(chip);
    expect(screen.getByRole("alert")).toHaveTextContent("no longer available");
    expect(screen.getByRole("textbox", { name: "Video link" })).toHaveValue(url);
    expect(button("Import & clip")).toBeEnabled();
    expect(start).toHaveBeenCalledOnce();
    expect(complete).not.toHaveBeenCalled();
  });

  it("does not rerun a duplicate without a deliberate request", async () => {
    vi.spyOn(api, "importLink").mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue({ ...task, state: "duplicate", sourceId: "s" });
    const clip = vi.spyOn(api, "autoClipSource").mockResolvedValue({ id: "j" } as never);
    const { complete } = display();
    fill();
    fireEvent.click(button("Import & clip"));
    const rerun = await screen.findByText("Generate clips");
    expect(clip).not.toHaveBeenCalled();
    fireEvent.click(rerun);
    await waitFor(() => expect(complete).toHaveBeenCalledOnce());
    expect(clip).toHaveBeenCalledWith("s", "a", "blue", "gpt-sol");
  });

  it("shows a helpful failure and allows either a different link or the existing file picker", async () => {
    vi.spyOn(api, "importLink").mockRejectedValueOnce(new ApiError("Paste one video.", 400)).mockResolvedValue(task);
    vi.spyOn(api, "linkStatus").mockResolvedValue({ ...task, state: "failed", error: "Try a local file." });
    const { local } = display();
    fill();
    fireEvent.click(button("Import & clip"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Paste one video.");
    fill("https://example.org/retry");
    fireEvent.click(button("Import & clip"));
    await screen.findByText("Try a local file.");
    fill("https://example.org/other");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(button("Choose a file"));
    expect(local).toHaveBeenCalledWith("auto");
  });

  it("attaches a transcript to its own Studio chat, then detaches without changing the message", async () => {
    const requests: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const endpoint = String(input);
      if (endpoint.endsWith("/agent/codex/status")) return Response.json({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" });
      if (endpoint.includes("/agent/codex/sessions?")) return Response.json([]);
      if (endpoint.endsWith("/agent/codex/chat")) {
        requests.push(JSON.parse(String(init?.body)));
        return new Response('data: {"type":"done"}\n\n');
      }
      return Response.json({});
    }));
    const props = { activeProfileId: "a", brandTemplateId: "blue", inline: true, onActivity: vi.fn(), open: true, profiles, templates };
    const source = { id: "local-job", name: "Interview" };
    const view = render(<CodexChatPanel {...props} studioImport={{ ...source, status: "running" }} />);
    const text = await screen.findByPlaceholderText("Message Codex about News…");
    fireEvent.change(text, { target: { value: "Find the intro" } });
    expect(button("Send")).toBeDisabled();
    view.rerender(<CodexChatPanel {...props} studioImport={{ ...source, status: "completed" }} />);
    expect(screen.getByText("Attached · Interview")).toBeInTheDocument();
    fireEvent.click(button("Send"));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toMatchObject({ message: "Find the intro", import_job_id: source.id, profile_id: "a" });
    await waitFor(() => expect(button("Detach video")).toBeEnabled());
    fireEvent.click(button("Detach video"));
    fireEvent.change(text, { target: { value: "Ordinary message" } });
    fireEvent.click(button("Send"));
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[1]).not.toHaveProperty("import_job_id");
  });
});
