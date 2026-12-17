import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { OPEN_SETUP_EVENT, openShowSetup, SetupWizardHost, type SetupStatus } from "./SetupWizard";

function status(overrides: Partial<SetupStatus> = {}): SetupStatus {
  return {
    offer: true,
    completed: false,
    pc: { nvidia_gpu: null, free_gb: 12 },
    folders: { episodes: "C:\\Users\\Example\\Videos\\Clipzzz Episodes", clips: "C:\\Users\\Example\\Videos\\Clipzzz Clips" },
    chatgpt: { connected: false, task: null },
    claude: { installed: false, connected: false, install_task: null, sign_in_task: null },
    ...overrides,
  };
}

function mockServer(current: { value: SetupStatus }) {
  const posts: Array<{ path: string; body: unknown }> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/setup/status")) return new Response(JSON.stringify(current.value), { status: 200 });
    const path = url.split("/setup/")[1];
    posts.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path === "show") return new Response(JSON.stringify({ name: "Pub Quiz", profile_id: "show-pub-quiz" }), { status: 200 });
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  }));
  return posts;
}

afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); });

describe("first-run setup", () => {
  it("jumps straight to naming the first show when opened from an empty workspace", async () => {
    mockServer({ value: status({ offer: false, shows: [] }) });
    render(<><button type="button" onClick={openShowSetup}>Create a show</button><SetupWizardHost initialOffer={false} /></>);
    fireEvent.click(screen.getByRole("button", { name: "Create a show" }));
    expect(await screen.findByPlaceholderText("Show name")).toBeVisible();
    expect(screen.queryByRole("button", { name: /Let's start/ })).toBeNull();
  });

  it("stays hidden unless the install offers it, and Settings can open it", async () => {
    const current = { value: status({ offer: false }) };
    mockServer(current);
    render(<SetupWizardHost />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    window.dispatchEvent(new Event(OPEN_SETUP_EVENT));
    expect(await screen.findByRole("dialog", { name: "Set up Clipzzz" })).toBeInTheDocument();
  });

  it("does not claim the disk is full if free space is unavailable", async () => {
    mockServer({ value: status({ pc: { nvidia_gpu: null, free_gb: null } }) });
    render(<SetupWizardHost />);
    expect(await screen.findByText("Storage")).toBeVisible();
    expect(screen.queryByText(/GB free/)).not.toBeInTheDocument();
    expect(screen.getByText("Leave space for your videos.")).toBeVisible();
  });

  it("walks a new user through the PC check, linking Claude, a first show, its look and finishing", async () => {
    const current = { value: status() };
    const posts = mockServer(current);
    const created = vi.fn();
    render(<SetupWizardHost onShowCreated={created} />);

    expect(await screen.findByText("No NVIDIA graphics card found")).toBeInTheDocument();
    expect(screen.getByText("12 GB free").closest("li")).not.toHaveClass("warn");
    expect(screen.getByText("Leave space for your videos.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /Let's start/ }));

    // Nothing linked yet: the way forward says it can be skipped.
    expect(screen.getByRole("button", { name: /Skip for now/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Install Claude (about 1 minute)" }));
    await waitFor(() => expect(posts.map((post) => post.path)).toContain("claude/install"));

    current.value = status({ claude: { installed: true, connected: false, install_task: { state: "done" }, sign_in_task: { state: "running", url: "https://claude.ai/oauth/authorize?x" } } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in with ChatGPT" }));  // triggers a refresh too
    expect(await screen.findByText("Finish signing in on the page that opened in your browser.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Open the sign-in page/ }));
    await waitFor(() => expect(posts).toContainEqual({ path: "open-link", body: { task: "claude-login" } }));

    current.value = status({ claude: { installed: true, connected: true, plan: "pro", install_task: null, sign_in_task: { state: "done" } } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in with ChatGPT" }));
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));

    // A show is required before going on.
    expect(screen.getByRole("button", { name: /Next/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Show name/), { target: { value: "Pub Quiz" } });
    current.value = { ...current.value, shows: [{ id: "show-pub-quiz", name: "Pub Quiz", look: null }] };
    fireEvent.click(screen.getByRole("button", { name: "Create show" }));
    expect(await screen.findByText(/is set up/)).toBeInTheDocument();
    expect(screen.getByText("Pub Quiz")).toBeInTheDocument();
    // One show is enough; another is optional and the form is out of the way.
    expect(screen.queryByLabelText(/Show name/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add another show (optional)" })).toBeInTheDocument();
    expect(created).toHaveBeenCalledWith("show-pub-quiz");
    expect(posts).toContainEqual({ path: "open-folder", body: { which: "episodes" } });
    await waitFor(() => expect(screen.getByRole("button", { name: /Next/ })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));

    expect(screen.getByRole("heading", { name: "Brand template for Pub Quiz" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /TV show/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: /Make a template with examples & AI/i })).toBeInTheDocument();
    current.value = { ...current.value, shows: [{ id: "show-pub-quiz", name: "Pub Quiz", look: "podcast" }] };
    fireEvent.click(screen.getByRole("radio", { name: /Podcast/ }));
    await waitFor(() => expect(posts).toContainEqual({ path: "look", body: { profile_id: "show-pub-quiz", look: "podcast" } }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /Podcast/ })).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));

    fireEvent.click(screen.getByRole("button", { name: /Start clipping/ }));
    await waitFor(() => expect(posts).toContainEqual({ path: "complete", body: { completed: true } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // Claude only: the AI editor starts on Claude, not ChatGPT.
    expect(window.localStorage.getItem("stanley.codex.defaultModel")).toBe("claude-opus");
  });

  it("hands over to the brand template editor to customise fonts and sizes", async () => {
    const current = { value: status({ shows: [{ id: "show-open-mic", name: "Open Mic", look: "stand-up" }] }) };
    const posts = mockServer(current);
    const openEditor = vi.fn();
    render(<SetupWizardHost onOpenBrandTemplate={openEditor} />);
    fireEvent.click(await screen.findByRole("button", { name: /Let's start/ }));
    fireEvent.click(screen.getByRole("button", { name: /Skip for now/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Next/ })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(screen.getByRole("radio", { name: /Stand-up comedy/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: /Customise fonts, sizes and layout/ }));
    await waitFor(() => expect(openEditor).toHaveBeenCalledWith("show-open-mic"));
    expect(posts).toContainEqual({ path: "complete", body: { completed: true } });
  });

  it("opens folders from the desktop window so they appear in front", async () => {
    const current = { value: status({ shows: [{ id: "show-a", name: "A", look: null }] }) };
    const posts = mockServer(current);
    const openFolder = vi.fn(async () => ({ opened: true }));
    (window as unknown as { pywebview?: unknown }).pywebview = { api: { open_folder: openFolder } };
    try {
      render(<SetupWizardHost />);
      fireEvent.click(await screen.findByRole("button", { name: /Let's start/ }));
      fireEvent.click(screen.getByRole("button", { name: /Skip for now/ }));
      fireEvent.click(screen.getAllByRole("button", { name: /Open/ })[1]);
      await waitFor(() => expect(openFolder).toHaveBeenCalledWith("clips"));
      expect(posts.map((post) => post.path)).not.toContain("open-folder");
    } finally {
      delete (window as unknown as { pywebview?: unknown }).pywebview;
    }
  });

  it("shows why a sign-in failed and lets them try again", async () => {
    const current = { value: status({ chatgpt: { connected: false, task: { state: "failed", message: "Login cancelled" } } }) };
    mockServer(current);
    render(<SetupWizardHost />);
    fireEvent.click(await screen.findByRole("button", { name: /Let's start/ }));
    expect(screen.getByText("Login cancelled")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in with ChatGPT" })).toBeEnabled();
  });

  it("opens immediately when initialOffer is true and shows all 5 AI choices", async () => {
    const current = { value: status() };
    mockServer(current);
    render(<SetupWizardHost initialOffer={true} />);
    expect(screen.getByRole("dialog", { name: "Set up Clipzzz" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Let's start/ }));
    expect(screen.getByText("ChatGPT")).toBeInTheDocument();
    expect(screen.getByText("Claude")).toBeInTheDocument();
    expect(screen.getByText("Google Gemini")).toBeInTheDocument();
    expect(screen.getByText("Grok")).toBeInTheDocument();
    expect(screen.getByText("Local AI")).toBeInTheDocument();
  });
});
