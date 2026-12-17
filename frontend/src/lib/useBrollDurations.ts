import { useEffect, useState } from "react";
import { api } from "../api";
import type { TimelineOverlay } from "../types";
import { isVideoBroll } from "./brollEditing";

const pending = new Map<string, Promise<number>>();
export function loadBrollDuration(asset: string): Promise<number> {
  let request = pending.get(asset);
  if (!request) {
    request = api.editorVideoDuration(asset).catch(error => { pending.delete(asset); throw error; });
    pending.set(asset, request);
  }
  return request;
}

/** Old saved layers can acquire limits without auto-saving or changing the edit. */
export function useBrollDurations(overlays: TimelineOverlay[] | undefined) {
  const [durations,setDurations] = useState<Record<string,number>>({});
  const missing = JSON.stringify([...new Set((overlays ?? []).filter(o => isVideoBroll(o) && !o.asset_duration).map(o => o.asset))]);
  useEffect(() => {
    let alive = true;
    for (const asset of JSON.parse(missing) as string[]) {
      void loadBrollDuration(asset).then(duration => {
        if (alive) setDurations(current => ({...current,[asset]:duration}));
      }).catch(() => { /* Unknown length stays non-extendable; re-add reports the error. */ });
    }
    return () => { alive = false; };
  },[missing]);
  return durations;
}
