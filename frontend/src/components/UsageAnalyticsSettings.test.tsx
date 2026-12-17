import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { UsageAnalyticsSettings, formatTokenCount, type UsageSummaryData } from "./UsageAnalyticsSettings";

const SAMPLE_USAGE: UsageSummaryData = {
  range: "7d",
  summary: {
    runs: 12,
    input_tokens: 45_000,
    fresh_tokens: 82_000,
    cache_read_tokens: 610_000,
    cache_write_tokens: 25_000,
    output_tokens: 12_000,
    thinking_tokens: 4_000,
    total_tokens: 692_000,
    cache_hit_pct: 89.7,
    avg_tokens_per_run: 57_667,
    avg_fresh_per_run: 6_833,
    duration_ms: 95_000,
    estimated_api_usd: 1.42,
    covered_api_usd: 1.42,
  },
  by_provider: [
    {
      provider: "codex",
      billing_mode: "subscription",
      account_label: "sample@example.com",
      runs: 8,
      fresh_tokens: 52_000,
      cache_read_tokens: 420_000,
      output_tokens: 8_000,
      total_tokens: 472_000,
      estimated_api_usd: 0.72,
    },
    {
      provider: "claude",
      billing_mode: "subscription",
      account_label: "Default Claude",
      runs: 4,
      fresh_tokens: 30_000,
      cache_read_tokens: 190_000,
      output_tokens: 4_000,
      total_tokens: 220_000,
      estimated_api_usd: 0.7,
    },
  ],
  by_task: [
    {
      task_kind: "chat",
      label: "Studio Chat",
      runs: 9,
      fresh_tokens: 42_000,
      cache_read_tokens: 360_000,
      output_tokens: 7_500,
      total_tokens: 402_000,
      avg_tokens_per_run: 44_667,
      estimated_api_usd: 0.62,
    },
    {
      task_kind: "visual_framing",
      label: "Visual Framing",
      runs: 3,
      fresh_tokens: 40_000,
      cache_read_tokens: 250_000,
      output_tokens: 4_500,
      total_tokens: 290_000,
      avg_tokens_per_run: 96_667,
      estimated_api_usd: 0.8,
    },
  ],
  by_model: [],
  recent: [
    {
      id: "usage-1",
      created_at: "2026-12-05T14:00:00Z",
      provider: "codex",
      billing_mode: "subscription",
      account_label: "sample@example.com",
      model: "gpt-6.2-sol",
      task_kind: "chat",
      task_label: "Studio Chat",
      subject: "Interviews Clips",
      fresh_tokens: 8_400,
      cache_read_tokens: 52_000,
      output_tokens: 1_200,
      total_tokens: 60_400,
      cache_hit_pct: 87.8,
      duration_ms: 4_200,
      estimated_api_usd: 0.04,
      status: "completed",
    },
  ],
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("UsageAnalyticsSettings", () => {
  it("formats token counts cleanly", () => {
    expect(formatTokenCount(420)).toBe("420");
    expect(formatTokenCount(14_200)).toBe("14.2k");
    expect(formatTokenCount(240_000)).toBe("240k");
    expect(formatTokenCount(2_450_000)).toBe("2.45M");
  });

  it("loads KPI summary, switches timeframes, and clears history with two-step confirm", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === "DELETE") {
        return new Response(JSON.stringify({ cleared: 12 }), { status: 200 });
      }
      if (url.includes("range=today")) {
        return new Response(
          JSON.stringify({
            ...SAMPLE_USAGE,
            range: "today",
            summary: { ...SAMPLE_USAGE.summary, runs: 0, fresh_tokens: 0, total_tokens: 0 },
            by_provider: [],
            by_task: [],
            recent: [],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify(SAMPLE_USAGE), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<UsageAnalyticsSettings />);

    await waitFor(() => {
      expect(screen.getByText("82.0k")).toBeInTheDocument();
    });
    expect(screen.getByText("89.7%")).toBeInTheDocument();
    expect(screen.getByText("$1.42")).toBeInTheDocument();
    expect(screen.getAllByText("ChatGPT / Codex").length).toBeGreaterThan(0);
    expect(screen.getByText("gpt-6.2-sol")).toBeInTheDocument();

    // Two-step clear confirmation
    fireEvent.click(screen.getByRole("button", { name: /Clear history/i }));
    const confirmBtn = screen.getByRole("button", { name: /Confirm clear history/i });
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/analytics/usage"), { method: "DELETE" });
    });

    // Switch timeframe to Today -> shows empty state
    fireEvent.click(screen.getByRole("button", { name: "Today" }));
    await waitFor(() => {
      expect(screen.getByText(/No AI usage recorded in this timeframe yet/i)).toBeInTheDocument();
    });
  });
});
