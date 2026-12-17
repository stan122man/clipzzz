import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { SaveConflictDialog } from "./SaveConflictDialog";

it("keeps the on-screen edit only after an explicit choice and never exports automatically", () => {
  const keep=vi.fn(),close=vi.fn();
  render(<SaveConflictDialog currentRevision={29} recoverySaved busy={false} onKeep={keep} onClose={close} />);
  expect(screen.getByRole("dialog")).toHaveFocus();
  expect(screen.getByText(/recovery copy/)).toBeInTheDocument();
  expect(screen.getByText(/Nothing is exported automatically/)).toBeInTheDocument();
  expect(keep).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Keep my on-screen edit"}));
  expect(keep).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button",{name:"Keep editing"}));
  expect(close).toHaveBeenCalledTimes(1);
});
it("does not claim a backup on failure and disables duplicate choices while saving", () => {
  render(<SaveConflictDialog currentRevision={30} recoverySaved={false} busy onKeep={vi.fn()} onClose={vi.fn()} />);
  expect(screen.queryByText(/recovery copy/)).not.toBeInTheDocument();
  expect(screen.getByText(/Keep this window open until saving succeeds/)).toBeInTheDocument();
  for(const button of screen.getAllByRole("button")) expect(button).toBeDisabled();
});
