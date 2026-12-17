import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { EditorClipNavigation } from "./EditorClipNavigation";

describe("EditorClipNavigation", () => {
  it("moves between clips without exposing an approval workflow", () => {
    const onNext = vi.fn();
    render(<EditorClipNavigation canNext canPrevious={false} onNext={onNext} onPrevious={vi.fn()} />);

    expect(screen.getByRole("button", { name: "Previous clip" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next clip" }));
    expect(onNext).toHaveBeenCalledOnce();
    expect(screen.queryByText(/approve|reject/i)).not.toBeInTheDocument();
  });
});
