import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ExportDestinationDialog } from "./ExportDestinationDialog";

describe("Export quality picker", () => {
  it("defaults to 1080p, hides X format, and sends the chosen resolution on folder click", () => {
    const onExport = vi.fn();
    render(
      <ExportDestinationDialog
        busy={false}
        destinations={[{ id: "travel", name: "Travel", path: "C:/exports/travel" }]}
        error={null}
        loading={false}
        onClose={vi.fn()}
        onExport={onExport}
        onRefresh={vi.fn()}
        outputFormat="portrait_9_16"
        outputHeight={1920}
        outputWidth={1080}
        root="C:/exports"
      />,
    );

    expect(screen.queryByRole("button", { name: /Export X version/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /1080p/i })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/1080×1920/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /720p/i }));
    expect(onExport).not.toHaveBeenCalled();
    expect(screen.getByText(/720×1280/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Export to Travel" }));
    expect(onExport).toHaveBeenLastCalledWith("travel", "720p");

    fireEvent.click(screen.getByRole("button", { name: /4K/i }));
    expect(screen.getByText(/2160×3840/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Export to Travel" }));
    expect(onExport).toHaveBeenLastCalledWith("travel", "4k");
  });
});
