import { act, render } from "@testing-library/react";
import { vi } from "vitest";
import { App } from "../App";

/** Finish bootstrap first, then wait for the route it chose. Vitest may be
 * compiling that page on first use. Don't count compile time as UI latency. */
export async function renderApp() {
  await act(async () => { render(<App />); });
  await act(async () => { await vi.dynamicImportSettled(); });
}
