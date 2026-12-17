import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useAppUpdates } from "./AppUpdates";

function Shell({ save = async () => {} }: { save?: () => Promise<void> }) {
  const updates = useAppUpdates(save, () => {});
  return <>{updates.indicator}{updates.dialog}
    {updates.show && <button onClick={updates.show}>Check for updates</button>}
  </>;
}

const ready = {
  enabled: true, automatic: true, current: "2.0.9", version: "2.0.10", phase: "ready", notes: "Faster captions.",
  size: 2820000, received: 2820000, message: "", checked: 123,
};

function bridge(initial = ready) {
  const api = {
    update_status: vi.fn(async () => initial),
    check_for_updates: vi.fn(async () => ({ ...initial, phase: "latest" })),
    download_update: vi.fn(async () => ({ ...initial, phase: "downloading", received: 1410000 })),
    update_preferences: vi.fn(async (automatic: boolean) => ({ ...initial, automatic })),
    install_update: vi.fn(async () => ({ ...initial, phase: "installing" })),
  };
  vi.stubGlobal("pywebview", { api });
  return api;
}

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("native updates", () => {
  it("doesn't check GitHub or show desktop controls in browser mode", () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    render(<Shell />);
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("waits for the native bridge and does not interrupt editing with a popup", async () => {
    render(<Shell />);
    const api = bridge();
    await act(async () => { window.dispatchEvent(new Event("pywebviewready")); });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /Update ready/ }));
    expect(screen.getByText("Clipzzz 2.0.9 → 2.0.10")).toBeInTheDocument();
    expect(screen.getByText("Faster captions.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Later" }));
    expect(api.install_update).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("only asks the native app to restart after saving edits", async () => {
    const api = bridge();
    const save = vi.fn(async () => {});
    render(<Shell save={save} />);
    fireEvent.click(await screen.findByRole("button", { name: /Update ready/ }));
    fireEvent.click(screen.getByRole("button", { name: "Update & restart" }));
    expect(await screen.findByText("Restarting Clipzzz…")).toBeInTheDocument();
    expect(save).toHaveBeenCalledBefore(api.install_update);
    expect(api.install_update).toHaveBeenCalledWith();
    expect(api.install_update).toHaveBeenCalledTimes(1);
  });

  it("keeps the editor open on a save conflict", async () => {
    const api = bridge();
    render(<Shell save={async () => { throw new Error("Conflict"); }} />);
    fireEvent.click(await screen.findByRole("button", { name: /Update ready/ }));
    fireEvent.click(screen.getByRole("button", { name: "Update & restart" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("aren’t saved");
    expect(api.install_update).not.toHaveBeenCalled();
  });

  it("shows download size, progress and a choice to keep editing", async () => {
    const api = bridge({ ...ready, phase: "available", received: 0 });
    render(<Shell />);
    fireEvent.click(await screen.findByRole("button", { name: "Clipzzz update available" }));
    expect(api.download_update).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Download update · 2.8 MB" }));
    expect(await screen.findByRole("progressbar")).toHaveAttribute("value", "50");
    fireEvent.click(screen.getByRole("button", { name: "Later" }));
    expect(api.download_update).toHaveBeenCalledWith();
    expect(api.install_update).not.toHaveBeenCalled();
  });

  it("quietly handles a repository with no public release and checks on demand", async () => {
    const api = bridge({ ...ready, phase: "unpublished", version: "", notes: "" });
    render(<Shell />);
    const settings = await screen.findByRole("button", { name: "Check for updates" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(settings);
    expect(await screen.findByText("You’re up to date")).toBeInTheDocument();
    expect(api.check_for_updates).toHaveBeenCalledTimes(1);
    const toggle = screen.getByRole("checkbox", { name: /Check for updates automatically/ });
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(api.update_preferences).toHaveBeenCalledWith(false);
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.install_update).not.toHaveBeenCalled();
  });
});
