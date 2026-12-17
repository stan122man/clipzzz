import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "../lib/timeline";
import { useStableHandlers } from "../lib/useStableHandlers";
import type { CandidateDetail, TranscriptWord } from "../types";
import { EditorToolDock } from "./EditorToolDock";
import { ErrorBoundary } from "./ErrorBoundary";
import { StudioHome } from "./StudioHome";

// The chat panel talks to the server; what matters here is how often it is redrawn.
const chatRenders = vi.hoisted(() => ({ count: 0 }));
vi.mock("./CodexChatPanel", () => ({ CodexChatPanel: () => { chatRenders.count += 1; return <div>chat</div>; } }));

const words: TranscriptWord[] = [{ id: "w1", text: "A", start: 10, end: 10.3 }, { id: "w2", text: "moment", start: 10.5, end: 11 }];
const timeline = createDefaultTimeline(10, 13, words);
const candidate = {
  id: "clip", sourceId: "source", sourceName: "episode.mp4", title: "Clip", start: 10, end: 13, duration: 3, transcriptPreview: "A moment",
  status: "reviewing", scores: { overall: 82, hook: 80 }, mediaUrl: "/proxy.mp4", sourceDuration: 100, words, segments: [], timeline,
} as CandidateDetail;

afterEach(() => { chatRenders.count = 0; });

/** A stand-in for the editor: its playhead time changes many times a second. */
function Playing({ children }: { children: (time: number, handlers: { onSelect: (id: string) => void }, calls: string[]) => React.ReactNode }) {
  const [time, setTime] = useState(0);
  const [calls] = useState<string[]>([]);
  // Written inline, as the editor writes its callbacks: a new function every render.
  const handlers = useStableHandlers({ onSelect: (id: string) => { calls.push(`${id}@${time}`); } });
  return <><button onClick={() => setTime((value) => value + 0.25)} type="button">tick</button>{children(time, handlers, calls)}</>;
}

describe("the editor stays light while the playhead moves", () => {
  it("does not redraw the chat when only the playhead moved", () => {
    const props = { profiles: [], candidates: [], sources: [], templates: [], importBusy: false, onActivity: noop, onImport: noop, onOpenLibrary: noop, onOpenSetup: noop };
    render(<Playing>{(_time, handlers) => (
      // onOpenCandidate and onProfileChange are written inline in the editor;
      // they reach the chat through useStableHandlers.
      <StudioHome {...props} active={false} editorOpen={false} onOpenCandidate={handlers.onSelect} onProfileChange={handlers.onSelect} />
    )}</Playing>);
    const afterMount = chatRenders.count;
    expect(afterMount).toBeGreaterThan(0);
    for (let index = 0; index < 20; index += 1) fireEvent.click(screen.getByRole("button", { name: "tick" }));
    expect(chatRenders.count).toBe(afterMount);
  });

  it("would redraw the chat on every tick if its callbacks were passed inline", () => {
    // The control for the test above: this is what the editor used to do.
    const props = { profiles: [], candidates: [], sources: [], templates: [], importBusy: false, onActivity: noop, onImport: noop, onOpenLibrary: noop, onOpenSetup: noop };
    render(<Playing>{() => <StudioHome {...props} active={false} editorOpen={false} onOpenCandidate={() => undefined} onProfileChange={() => undefined} />}</Playing>);
    const afterMount = chatRenders.count;
    for (let index = 0; index < 20; index += 1) fireEvent.click(screen.getByRole("button", { name: "tick" }));
    expect(chatRenders.count).toBe(afterMount + 20);
  });

  it("only redraws the tool dock when one of its props changes", () => {
    // memo compares props; the editor gives a closed dock a constant time and
    // stable callbacks, so nothing it receives changes while the clip plays.
    expect((EditorToolDock as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
    expect((StudioHome as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
    const { container } = render(<EditorToolDock activeTool={null} candidate={candidate} currentTime={0} onActiveTool={noop} onQuickAction={noop} onSeek={noop} onTimeline={noop} timeline={timeline} />);
    expect(container.querySelector(".editor-tool-rail")).not.toBeNull();   // it still draws as before
  });
  it("keeps a stable callback identity that always reaches the newest function", () => {
    const seen: Array<(id: string) => void> = [];
    let calls: string[] = [];
    render(<Playing>{(_time, handlers, recorded) => { seen.push(handlers.onSelect); calls = recorded; return null; }}</Playing>);
    fireEvent.click(screen.getByRole("button", { name: "tick" }));
    fireEvent.click(screen.getByRole("button", { name: "tick" }));
    expect(new Set(seen).size).toBe(1);                 // the child's prop never changes
    act(() => seen[0]("clip-a"));
    expect(calls).toEqual(["clip-a@0.5"]);              // yet it ran with the current time
  });
});

const noop = () => undefined;

function Fragile({ broken }: { broken: boolean }) {
  if (broken) throw new Error("Cannot read properties of undefined (reading 'words')");
  return <p>Timeline and preview</p>;
}

describe("a broken screen does not blank the window", () => {
  it.each([
    "Failed to fetch dynamically imported module: http://localhost/assets/WorkspacePages-old.js",
    "error loading dynamically imported module: http://localhost/assets/App-old.js",
    "Importing a module script failed.",
    "Unable to preload CSS for /assets/EditorPanels-old.css",
  ])("offers a reload rather than retrying a cached import failure: %s", (message) => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    function StalePage(): never { throw new TypeError(message); }
    render(<ErrorBoundary area="This page"><StalePage /></ErrorBoundary>);
    expect(screen.getByRole("button", { name: "Reload Clipzzz" })).toBeVisible();
    expect(screen.getByRole("alert")).not.toHaveTextContent(message);
    quiet.mockRestore();
  });

  it("shows what happened, keeps the rest of the app, and recovers", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    function Editor() {
      const [broken, setBroken] = useState(false);
      const [clip, setClip] = useState("clip-a");
      return <>
        <header>Top bar with Undo and Save</header>
        <button onClick={() => setBroken(true)} type="button">break</button>
        <button onClick={() => setBroken(false)} type="button">fix</button>
        <button onClick={() => { setBroken(false); setClip("clip-b"); }} type="button">open another clip</button>
        <ErrorBoundary area="The editor" resetKey={clip}><Fragile broken={broken} /></ErrorBoundary>
      </>;
    }
    render(<Editor />);
    expect(screen.getByText("Timeline and preview")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "break" }));
    expect(screen.getByRole("alert")).toHaveTextContent("The editor hit a problem and stopped drawing");
    expect(screen.getByRole("alert")).toHaveTextContent("reading 'words'");
    expect(screen.getByText("Top bar with Undo and Save")).toBeVisible();   // the app around it is still there

    // Trying again while it is still broken shows the message again, not a blank window.
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByRole("alert")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "fix" }));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("Timeline and preview")).toBeVisible();

    // Opening another clip clears an error without pressing anything.
    fireEvent.click(screen.getByRole("button", { name: "break" }));
    expect(screen.getByRole("alert")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "open another clip" }));
    expect(screen.getByText("Timeline and preview")).toBeVisible();
    quiet.mockRestore();
  });
});
