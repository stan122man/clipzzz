import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { HelpCenter } from "./HelpCenter";

type Info = { links?: Record<string,string>; report_to: string; can_send: boolean; installed: boolean; fix_agent: "claude" | "codex" | null; fix_app?: { name: string; installed: boolean; get: string } | null; version: string; recording: { active: boolean; seconds_left: number } };

function server(info: Partial<Info> = {}, replies: Record<string, unknown> = {}) {
  const posts: Array<{ path: string; body: unknown }> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input).split("/support/")[1];
    if (path === "info") {
      return new Response(JSON.stringify({ report_to: "Support", can_send: true, installed: false, fix_agent: null, version: "1.0.0", recording: { active: false, seconds_left: 0 }, ...info }));
    }
    posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return new Response(JSON.stringify(replies[path] ?? {}), { status: 200 });
  }));
  return posts;
}

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); delete (window as unknown as { pywebview?: unknown }).pywebview; });

describe("Report a problem", () => {
  it("sends what happened with the screenshot and an AI first look", async () => {
    const posts = server({ fix_agent: "claude" }, { screenshot: { id: "0123456789ab" }, report: { sent: true, to: "Support", summary: "Export ran out of disk space.", path: "x.zip" } });
    render(<HelpCenter onClose={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Send to Support" })).toBeDisabled();
    expect(screen.queryByAltText("Screenshot of Clipzzz")).not.toBeInTheDocument();
    expect(posts).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Take screenshot" }));
    expect(await screen.findByAltText("Screenshot of Clipzzz")).toHaveAttribute("src", "/api/support/captures/0123456789ab.png");
    fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "Export does nothing" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Let my AI take a first look" }));
    fireEvent.click(screen.getByRole("button", { name: "Send to Support" }));
    expect(await screen.findByRole("heading", { name: "Sent to Support" })).toBeInTheDocument();
    expect(screen.getByText("Export ran out of disk space.")).toBeInTheDocument();
    expect(posts).toContainEqual({ path: "report", body: { description: "Export does nothing", screenshot_id: "0123456789ab", recording_id: null, ai: true } });
  });

  it("saves the report as a file when there is nowhere to send it", async () => {
    server({ can_send: false }, { report: { sent: false, to: "Support", path: "C:/Users/Example/Desktop/Clipzzz problem report.zip" } });
    render(<HelpCenter onClose={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Take screenshot" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "Crash" } });
    expect(await screen.findByText("Save diagnostics as a ZIP on this PC.")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Save report" }));
    expect(await screen.findByRole("heading", { name: "Report saved" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Show the file/ })).toBeInTheDocument();
  });

  it("keeps links independent of the local report and never opens a message or captures on mount", async () => {
    const links = {
      issue: "https://github.com/example/project/issues/new?template=bug_report.yml&version=2.0.16",
      feature: "https://github.com/example/project/discussions/new?category=ideas",
      message: "https://x.com/messages/compose?recipient_id=42", profile: "https://x.com/example", handle: "@example",
    };
    const posts = server({ can_send: false, links });
    render(<HelpCenter onClose={vi.fn()} />);
    await screen.findByRole("link", { name: /Message on X/ });
    fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "Private project title" } });
    for (const [name, href] of [[/Report a bug/, links.issue], [/Request a feature/, links.feature], [/Message on X/, links.message], [/View X profile/, links.profile]] as const) {
      const link = screen.getByRole("link", { name });
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
      expect(link).toHaveAttribute("href", href);
    }
    expect(posts).toEqual([]);
    expect(screen.getByText("@example")).toBeInTheDocument();
  });

  it("saves only the requested attachments and no AI summary by default", async () => {
    const posts = server({ can_send: false }, {
      screenshot: { id: "0123456789ab" },
      report: { sent: false, to: "Support", path: "Example report.zip" },
    });
    render(<HelpCenter onClose={vi.fn()} />);
    await screen.findByText("Save diagnostics as a ZIP on this PC.");
    fireEvent.click(screen.getByRole("button", { name: "Take screenshot" }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove screenshot" }));
    fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "Test" } });
    fireEvent.click(screen.getByRole("button", { name: "Save report" }));
    expect(await screen.findByText("Example report.zip")).toBeInTheDocument();
    expect(posts).toEqual([
      { path: "screenshot", body: {} },
      { path: "captures/0123456789ab/discard", body: {} },
      { path: "report", body: { description: "Test", screenshot_id: null, recording_id: null, ai: false } },
    ]);
  });

  it("records the window and attaches the recording", async () => {
    const posts = server({}, { "recording/start": { active: true, seconds_left: 30 }, "recording/stop": { id: "fedcba987654", seconds: 12 }, report: { sent: true, to: "Support", path: "x" } });
    render(<HelpCenter onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Record" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Recording");
    fireEvent.click(screen.getByRole("button", { name: /Stop/ }));
    expect(await screen.findByText("12-second recording added.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send to Support" }));
    await waitFor(() => expect(posts.find((post) => post.path === "report")?.body).toMatchObject({ recording_id: "fedcba987654" }));
  });

  it("opens the AI helper from the desktop window in installed copies", async () => {
    const posts = server({ installed: true, fix_agent: "codex" }, { fix: { agent: "codex", script: "C:/Clipzzz/support/fix-1/open-ai-helper.cmd" } });
    const openSupportFile = vi.fn(async () => ({ opened: true }));
    (window as unknown as { pywebview?: unknown }).pywebview = { api: { open_support_file: openSupportFile } };
    render(<HelpCenter onClose={vi.fn()} />);
    const fixMode = await screen.findByRole("radio", { name: /Fix it with AI/ });
    await waitFor(() => expect(fixMode).toBeEnabled());
    fireEvent.click(fixMode);
    expect(screen.getByText("Codex")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("What should it look at?"), { target: { value: "Exports fail" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /Open AI helper/ })); });
    expect(await screen.findByRole("heading", { name: "Codex is opening" })).toBeInTheDocument();
    expect(posts).toContainEqual({ path: "fix", body: { description: "Exports fail" } });
    expect(openSupportFile).toHaveBeenCalledWith("C:/Clipzzz/support/fix-1/open-ai-helper.cmd");
  });

  it("opens a new chat in their ChatGPT or Claude app when it's installed", async () => {
    const link = "codex://threads/new?path=C%3A%5CClipzzz&prompt=Exports%20fail";
    const posts = server(
      { installed: true, fix_agent: "codex", fix_app: { name: "ChatGPT", installed: true, get: "ms-windows-store://pdp/?productid=X" } },
      { fix: { agent: "codex", app: "ChatGPT", link, script: "C:/Clipzzz/support/fix-1/open-ai-helper.cmd" } });
    const openSupportFile = vi.fn(async () => ({ opened: true }));
    (window as unknown as { pywebview?: unknown }).pywebview = { api: { open_support_file: openSupportFile } };
    render(<HelpCenter onClose={vi.fn()} />);
    const fixMode = await screen.findByRole("radio", { name: /Fix it with AI/ });
    await waitFor(() => expect(fixMode).toBeEnabled());
    fireEvent.click(fixMode);
    expect(screen.getByText(/new chat in the/)).toHaveTextContent("ChatGPT app");
    fireEvent.change(screen.getByLabelText("What should it look at?"), { target: { value: "Exports fail" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /Open ChatGPT/ })); });
    expect(await screen.findByRole("heading", { name: "ChatGPT is opening" })).toBeInTheDocument();
    expect(screen.getByText(/press/)).toHaveTextContent("Send");
    expect(openSupportFile).toHaveBeenCalledTimes(1);
    expect(openSupportFile).toHaveBeenCalledWith(link);
    expect(posts).toContainEqual({ path: "fix", body: { description: "Exports fail" } });
  });

  it("offers the app from the Microsoft Store, with the terminal as a fallback", async () => {
    const store = "ms-windows-store://pdp/?productid=9P6K58THS811";
    server({ installed: true, fix_agent: "claude", fix_app: { name: "Claude", installed: false, get: store } });
    const openSupportFile = vi.fn(async () => ({ opened: true }));
    (window as unknown as { pywebview?: unknown }).pywebview = { api: { open_support_file: openSupportFile } };
    render(<HelpCenter onClose={vi.fn()} />);
    const fixMode = await screen.findByRole("radio", { name: /Fix it with AI/ });
    await waitFor(() => expect(fixMode).toBeEnabled());
    fireEvent.click(fixMode);
    expect(screen.getByText("Get the Claude app")).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Get it" })); });
    expect(openSupportFile).toHaveBeenCalledWith(store);
    expect(screen.getByRole("button", { name: /Use a terminal instead/ })).toHaveClass("secondary-button");
  });

  it("keeps Fix it with AI for installed copies", async () => {
    server({ installed: false });
    render(<HelpCenter onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole("radio", { name: /Fix it with AI/ })).toBeDisabled());
  });
});
