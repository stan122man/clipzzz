import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FrontierAiSettings } from "./FrontierAiSettings";

const INITIAL_STATUS = {
  codex: {
    active_account_id: "default",
    connected: true,
    accounts: [
      { id: "default", label: "Default Codex", email: "codex1@example.com", plan: "prolite", config_dir: "C:/codex", connected: true, source: "system", active: true },
    ],
  },
  claude: {
    installed: true,
    active_account_id: "default",
    connected: true,
    accounts: [
      { id: "default", label: "Default Claude", email: "claude1@example.com", plan: "max", config_dir: "C:/claude", connected: true, source: "system", active: true },
      { id: "dir:claude-account2", label: "Claude (Account 2)", email: "claude2@example.com", plan: "pro", config_dir: "C:/claude2", connected: true, source: "discovered", active: false },
    ],
  },
  gemini: {
    configured: false,
    mode: "none",
    has_api_key: false,
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    models: [],
    cli: { installed: true, connected: false, email: null },
  },
  grok: {
    configured: true,
    mode: "cli",
    has_api_key: false,
    base_url: "https://api.x.ai/v1",
    models: [{ id: "grok:grok-4.6", provider: "grok", runs: "grok-4.6", label: "Grok 4.6 (xAI best)", via: "cli" }],
    cli: { installed: true, connected: true, default_model: "grok-4.6" },
  },
};

describe("FrontierAiSettings", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("lists multiple Claude accounts, switches accounts, and saves a Gemini API key", async () => {
    const onSelectModel = vi.fn();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/agent/frontier/account") && init?.method === "PUT") {
        return new Response(
          JSON.stringify({
            ...INITIAL_STATUS,
            claude: {
              ...INITIAL_STATUS.claude,
              active_account_id: "dir:claude-account2",
              accounts: INITIAL_STATUS.claude.accounts.map((a) => ({ ...a, active: a.id === "dir:claude-account2" })),
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/agent/frontier/api-key") && init?.method === "PUT") {
        return new Response(
          JSON.stringify({
            verified: true,
            message: "Saved & verified — 1 Gemini model ready.",
            status: {
              ...INITIAL_STATUS,
              gemini: {
                ...INITIAL_STATUS.gemini,
                configured: true,
                has_api_key: true,
                models: [{ id: "gemini:gemini-2.5-pro", provider: "gemini", runs: "gemini-2.5-pro", label: "Gemini 2.5 Pro (Google best)" }],
              },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/agent/frontier")) {
        return new Response(JSON.stringify(INITIAL_STATUS), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ models: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    });

    render(<FrontierAiSettings onSelectModel={onSelectModel} selectedModel="gpt-sol" />);

    expect(await screen.findByText("claude1@example.com · max")).toBeInTheDocument();
    expect(screen.getByText("claude2@example.com · pro")).toBeInTheDocument();

    // Switch to second Claude account
    const useBtn = screen.getByRole("radio", { name: "Use" });
    fireEvent.click(useBtn);
    expect(await screen.findByText(/Switched active account/i)).toBeInTheDocument();

    // Click Grok 4.6 subscription chip to select it as default model
    fireEvent.click(screen.getByRole("button", { name: /grok-4\.6/i }));
    expect(onSelectModel).toHaveBeenCalledWith("grok:grok-4.6");

    // Expand collapsed Advanced API disclosure for Gemini and save key
    fireEvent.click(screen.getByText(/Advanced: Use Google Gemini API key instead/i));
    fireEvent.change(screen.getByLabelText("Google Gemini API key"), { target: { value: "AIza-test-key" } });
    const saveButtons = screen.getAllByRole("button", { name: /^Save$/i });
    fireEvent.click(saveButtons[saveButtons.length - 1]);
    await waitFor(() => {
      expect(screen.getByText(/Saved & verified — 1 Gemini model ready/i)).toBeInTheDocument();
    });
  });

  it("auto-updates to connected when returning to the window after sign-in", async () => {
    let signedIn = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/agent/frontier/sign-in") && init?.method === "POST") {
        signedIn = true;
        return new Response(JSON.stringify({ launched: true }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/agent/frontier")) {
        return new Response(
          JSON.stringify({
            ...INITIAL_STATUS,
            claude: {
              ...INITIAL_STATUS.claude,
              accounts: [
                INITIAL_STATUS.claude.accounts[0],
                { ...INITIAL_STATUS.claude.accounts[1], connected: signedIn },
              ],
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ models: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    });

    render(<FrontierAiSettings onSelectModel={vi.fn()} selectedModel="gpt-sol" />);
    const signInButtons = await screen.findAllByRole("button", { name: /^Sign in$/i });
    fireEvent.click(signInButtons[0]);
    expect(await screen.findByText(/watching for your login automatically/i)).toBeInTheDocument();

    // Returning focus to the app triggers an immediate silent refresh and updates status automatically.
    fireEvent(window, new Event("focus"));
    await waitFor(() => {
      expect(screen.getByText(/Signed in and connected \(claude2@example\.com\)/i)).toBeInTheDocument();
    });
  });

  it("offers one-click Antigravity CLI install when Antigravity App is detected without CLI", async () => {
    const onSelectModel = vi.fn();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/agent/frontier/install") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            installed: true,
            connected: true,
            message: "Antigravity CLI installed & connected automatically — 1 Gemini models ready.",
            status: {
              ...INITIAL_STATUS,
              gemini: {
                ...INITIAL_STATUS.gemini,
                configured: true,
                mode: "cli",
                models: [
                  {
                    id: "gemini:gemini-4-neon-high",
                    provider: "gemini",
                    runs: "gemini-4-neon-high",
                    label: "Gemini 4 Neon (Antigravity)",
                    via: "antigravity",
                  },
                ],
                cli: { installed: true, app_installed: true, connected: true, via: "antigravity", email: null },
              },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/agent/frontier")) {
        return new Response(
          JSON.stringify({
            ...INITIAL_STATUS,
            gemini: {
              ...INITIAL_STATUS.gemini,
              cli: { installed: false, app_installed: true, connected: false, via: "antigravity", email: null },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ models: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    });

    render(<FrontierAiSettings onSelectModel={onSelectModel} selectedModel="gpt-sol" />);
    const installBtn = await screen.findByRole("button", { name: /Install Antigravity CLI/i });
    fireEvent.click(installBtn);

    expect(await screen.findByText(/Antigravity CLI installed & connected automatically/i)).toBeInTheDocument();
    const chip = await screen.findByRole("button", { name: /Gemini 4 Neon/i });
    fireEvent.click(chip);
    expect(onSelectModel).toHaveBeenCalledWith("gemini:gemini-4-neon-high");
  });
});
