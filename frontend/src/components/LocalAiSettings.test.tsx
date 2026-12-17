import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocalAiSettings } from "./LocalAiSettings";

describe("LocalAiSettings", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays detected local providers/models and saves a custom endpoint", async () => {
    const onSelectModel = vi.fn();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/agent/local-llm/test") && init?.method === "POST") {
        return new Response(
          JSON.stringify({ ok: true, message: "Connected — found 1 chat model." }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/agent/local-llm") && init?.method === "PUT") {
        return new Response(
          JSON.stringify({
            custom_url: "http://127.0.0.1:8080/v1",
            has_api_key: true,
            ollama_url: "http://127.0.0.1:11434",
            lmstudio_url: "http://127.0.0.1:1234",
            providers: [
              { key: "custom", label: "Local API", base_url: "http://127.0.0.1:8080/v1", reachable: true, model_count: 1 },
              { key: "ollama", label: "Ollama", base_url: "http://127.0.0.1:11434/v1", reachable: true, model_count: 1 },
            ],
            models: [
              { id: "local:custom:qwen3:14b", runs: "qwen3:14b", label: "Local API · qwen3:14b (local)", provider: "local", local_provider: "custom", base_url: "http://127.0.0.1:8080/v1" },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/agent/local-llm")) {
        return new Response(
          JSON.stringify({
            custom_url: "",
            has_api_key: false,
            ollama_url: "http://127.0.0.1:11434",
            lmstudio_url: "http://127.0.0.1:1234",
            providers: [
              { key: "ollama", label: "Ollama", base_url: "http://127.0.0.1:11434/v1", reachable: true, model_count: 1 },
              { key: "lmstudio", label: "LM Studio", base_url: "http://127.0.0.1:1234/v1", reachable: false, model_count: 0 },
            ],
            models: [
              { id: "local:ollama:qwen3:14b", runs: "qwen3:14b", label: "Ollama · qwen3:14b (local)", provider: "local", local_provider: "ollama", base_url: "http://127.0.0.1:11434/v1" },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ models: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    });

    render(<LocalAiSettings onSelectModel={onSelectModel} selectedModel="gpt-sol" />);

    expect(await screen.findByText("Ollama")).toBeInTheDocument();
    const chip = await screen.findByRole("button", { name: /qwen3:14b/i });
    fireEvent.click(chip);
    expect(onSelectModel).toHaveBeenCalledWith("local:ollama:qwen3:14b");

    fireEvent.change(screen.getByLabelText("Custom OpenAI-compatible base URL"), {
      target: { value: "http://127.0.0.1:8080/v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Test connection/i }));
    expect(await screen.findByText(/Connected — found 1 chat model/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Save endpoint/i }));
    await waitFor(() => {
      expect(screen.getByText(/Saved endpoint — 1 local model available/i)).toBeInTheDocument();
    });
    expect(fetchMock).toHaveBeenCalled();
  });
});
