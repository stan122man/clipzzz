import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useBackgroundRefresh } from "./useBackgroundRefresh";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe("background refresh budget", () => {
  it("does not overlap a slow request, and cancels its next timer on unmount", async () => {
    vi.useFakeTimers();
    let finish!: () => void;
    const refresh = vi.fn(() => new Promise<void>((resolve) => { finish = resolve; }));
    const { unmount } = renderHook(() => useBackgroundRefresh(refresh, true, false, () => false));
    await act(() => vi.advanceTimersByTimeAsync(14000));
    expect(refresh).toHaveBeenCalledTimes(1);
    await act(async () => { finish(); });
    unmount();
    await act(() => vi.advanceTimersByTimeAsync(60000));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it.each([[false, false, 30000], [true, true, 15000], [true, false, 3500]])(
    "uses a bounded interval (active=%s, playing=%s)", async (active, playing, delay) => {
      vi.useFakeTimers();
      const refresh = vi.fn().mockResolvedValue(undefined);
      const { unmount } = renderHook(() => useBackgroundRefresh(refresh, active as boolean, playing as boolean, () => false));
      await act(() => vi.advanceTimersByTimeAsync((delay as number) - 1));
      expect(refresh).not.toHaveBeenCalled();
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(refresh).toHaveBeenCalledOnce();
      unmount();
    },
  );

  it("yields to an explicit refresh already in flight", async () => {
    vi.useFakeTimers();
    const refresh = vi.fn().mockResolvedValue(undefined);
    const { unmount } = renderHook(() => useBackgroundRefresh(refresh, true, false, () => true));
    await act(() => vi.advanceTimersByTimeAsync(14000));
    expect(refresh).not.toHaveBeenCalled();
    unmount();
  });
});
