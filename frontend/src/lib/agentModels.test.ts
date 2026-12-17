import { describe, expect, it } from "vitest";
import { FALLBACK_AGENT_MODELS, effortSpecForModel, normalizeEffortForModel, readSavedAgentModel, setAgentModels, upgradeAgentModel } from "./agentModels";

describe("agent model choices", () => {
  it("moves pinned older models onto the family that always runs the newest", () => {
    expect(upgradeAgentModel("gpt-5.6-sol")).toBe("gpt-sol");
    expect(upgradeAgentModel("gpt-6-astra")).toBe("gpt-astra");
    expect(upgradeAgentModel("claude-opus-5-5")).toBe("claude-opus");
    expect(upgradeAgentModel("claude-fable-5-1")).toBe("claude-fable");
    expect(upgradeAgentModel("claude-haiku-5-5")).toBe("claude-haiku-5-5");
    expect(upgradeAgentModel("gpt-sol")).toBe("gpt-sol");
  });

  it("keeps the last good list when the backend sends nothing usable", () => {
    setAgentModels(undefined);
    setAgentModels([{ nope: true }]);
    expect(upgradeAgentModel("gpt-5.6-luna")).toBe("gpt-luna");
    setAgentModels([...FALLBACK_AGENT_MODELS, { id: "gpt-nova", label: "GPT Nova 6 (new)" }], { "gpt-6-nova": "gpt-nova" });
    expect(upgradeAgentModel("gpt-6-nova")).toBe("gpt-nova");
  });

  it("re-saves an upgraded default so every picker agrees", () => {
    window.localStorage.setItem("stanley.codex.defaultModel", "claude-sonnet-5-5");
    expect(readSavedAgentModel()).toBe("claude-sonnet");
    expect(window.localStorage.getItem("stanley.codex.defaultModel")).toBe("claude-sonnet");
    window.localStorage.clear();
    expect(readSavedAgentModel()).toBe("gpt-sol");
  });

  it("returns provider-native effort levels and normalizes legacy saved values", () => {
    const list = {
      models: [
        ...FALLBACK_AGENT_MODELS,
        { id: "gemini:gemini-4-neon-high", label: "Gemini 4 Neon (Antigravity)", provider: "gemini", efforts: ["low", "medium", "high", "xhigh"], default_effort: "high" },
        { id: "gemini:gemini-4-carbon-medium", label: "Gemini 4 Carbon (Antigravity)", provider: "gemini", efforts: ["low", "medium", "high"], default_effort: "medium" },
        { id: "gemini:gemini-pro-orchestrator-neon", label: "Gemini Orchestrator (Neon) (Antigravity)", provider: "gemini", efforts: [], default_effort: null },
        { id: "local:ollama:qwen3", label: "Ollama qwen3", provider: "local", efforts: [], default_effort: null },
      ],
      upgrades: {},
    };

    expect(effortSpecForModel("gpt-sol", list).options.map((o) => o.shortLabel)).toEqual(["Low", "Medium", "High", "Extra High"]);
    expect(effortSpecForModel("claude-opus", list).options.map((o) => o.shortLabel)).toEqual(["Low", "Medium", "High", "XHigh", "Max"]);
    expect(effortSpecForModel("gemini:gemini-4-carbon-medium", list).options.map((o) => o.shortLabel)).toEqual(["Low", "Medium", "High"]);
    expect(effortSpecForModel("gemini:gemini-pro-orchestrator-neon", list).options).toEqual([]);
    expect(effortSpecForModel("local:ollama:qwen3", list).options).toEqual([]);

    // Legacy "normal" / "think" / "hard" migrate seamlessly
    expect(normalizeEffortForModel("normal", "gpt-sol", list)).toBe("medium");
    expect(normalizeEffortForModel("think", "claude-opus", list)).toBe("high");
    expect(normalizeEffortForModel("hard", "gpt-sol", list)).toBe("xhigh");
    // Switching from Claude "max" to Gemini Carbon clamps to closest ("high")
    expect(normalizeEffortForModel("max", "gemini:gemini-4-carbon-medium", list)).toBe("high");
  });
});
