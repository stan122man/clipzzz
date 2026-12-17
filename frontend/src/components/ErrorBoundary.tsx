import { Component, type ErrorInfo, type ReactNode } from "react";
import { CircleAlert, RefreshCcw } from "lucide-react";

// Browsers can remember a rejected import for the lifetime of the document.
// Retrying a normal API request is fine; retrying the same old module URL isn't.
export function isModuleLoadError(message: string): boolean {
  return /failed to fetch dynamically imported module|error loading dynamically imported module|importing a module script failed|unable to preload CSS for/i.test(message);
}

export function ReloadScreen({ clip = false }: { clip?: boolean }) {
  return (
    <div className="editor-state error" role="alert">
      <CircleAlert size={24} />
      <strong>{clip ? "The clip editor couldn’t load" : "This screen couldn’t load"}</strong>
      <p>Clipzzz may have updated while this window was open. Reload to get the latest version.</p>
      {/* Keep the full URL, including the selected clip. Never force a reload over unsaved work. */}
      <button className="secondary-button" onClick={() => window.location.reload()} type="button">
        <RefreshCcw size={14} /> {clip ? "Reload and reopen clip" : "Reload Clipzzz"}
      </button>
    </div>
  );
}

interface ErrorBoundaryProps {
  /** What stopped working, for the message: "The editor", "This page". */
  area: string;
  /** Changing this (opening another clip, another page) clears a shown error. */
  resetKey?: string;
  /** Render fallback as a fixed overlay modal so crashed dialogs never break outer flex shells. */
  modal?: boolean;
  /** Called when the user dismisses a modal error boundary. */
  onDismiss?: () => void;
  children: ReactNode;
}

interface ErrorBoundaryState {
  error: Error | null;
  resetKey?: string;
}

/** Keeps one broken screen from blanking the whole window.
 *
 * Without it, an error while drawing any part of the editor replaced the
 * entire app with an empty window, taking unsaved edits and the undo history
 * with it. The edit state lives above this boundary, so it survives: "Try
 * again" redraws the same clip with the same edits.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null, resetKey: this.props.resetKey };

  static getDerivedStateFromError(error: Error): Partial<ErrorBoundaryState> {
    return { error };
  }

  static getDerivedStateFromProps(props: ErrorBoundaryProps, state: ErrorBoundaryState): Partial<ErrorBoundaryState> | null {
    return props.resetKey !== state.resetKey ? { error: null, resetKey: props.resetKey } : null;
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`${this.props.area} failed to draw`, error, info.componentStack);
  }

  private dismiss = (): void => {
    this.setState({ error: null });
    this.props.onDismiss?.();
  };

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    const isChunkError = isModuleLoadError(error.message);
    if (!this.props.modal) {
      if (isChunkError) return <ReloadScreen />;
      return (
        <div className="editor-state error" role="alert">
          <CircleAlert size={24} />
          <strong>{this.props.area} hit a problem and stopped drawing</strong>
          <p>Your edits are still here. Try again; if it keeps happening, use Report a problem and include what you were doing.</p>
          <small>{error.message}</small>
          <div>
            <button className="secondary-button" onClick={() => this.setState({ error: null })} type="button"><RefreshCcw size={14} /> Try again</button>
          </div>
        </div>
      );
    }
    return (
      <div
        aria-modal="true"
        role="dialog"
        style={{
          position: "fixed",
          inset: 0,
          zIndex: 1200,
          display: "grid",
          placeItems: "center",
          padding: 20,
          background: "rgba(4, 8, 16, 0.72)",
          backdropFilter: "blur(6px)",
        }}
      >
        <div className="editor-state error" role="alert" style={{ maxWidth: 460, width: "100%", borderRadius: 16 }}>
          <CircleAlert size={24} />
          <strong>{isChunkError ? `${this.props.area} couldn’t load` : `${this.props.area} hit a problem`}</strong>
          <p>
            {isChunkError
              ? "Clipzzz may have updated while this window was open. Reload to get the latest version, or close this dialog to keep working."
              : "Your work is still safe. You can try again or close this dialog."}
          </p>
          {!isChunkError && <small>{error.message}</small>}
          <div style={{ display: "flex", gap: 8, justifyContent: "center", flexWrap: "wrap" }}>
            {isChunkError ? (
              <button className="secondary-button" onClick={() => window.location.reload()} type="button">
                <RefreshCcw size={14} /> Reload Clipzzz
              </button>
            ) : (
              <button className="secondary-button" onClick={() => this.setState({ error: null })} type="button">
                <RefreshCcw size={14} /> Try again
              </button>
            )}
            <button className="secondary-button" onClick={this.dismiss} type="button">
              Close
            </button>
          </div>
        </div>
      </div>
    );
  }
}
