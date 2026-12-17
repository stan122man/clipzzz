import { useMemo, useRef } from "react";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Handlers = Record<string, ((...args: any[]) => any) | undefined>;

/** Callbacks whose identity never changes but which always call the latest version.
 *
 * A parent that re-renders many times a second (the editor does, with the
 * playhead) hands its children new inline callbacks every time, which defeats
 * `memo` on those children. Passing callbacks through this keeps the child's
 * props equal, so it only re-renders when something it shows has changed.
 * The set of names must stay the same between renders.
 */
export function useStableHandlers<T extends Handlers>(handlers: T): T {
  const latest = useRef(handlers);
  latest.current = handlers;
  return useMemo(() => {
    const stable: Handlers = {};
    for (const name of Object.keys(latest.current)) {
      stable[name] = (...args: unknown[]) => latest.current[name]?.(...args);
    }
    return stable as T;
  }, []);
}
