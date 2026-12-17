import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { api } from "../api";
import type { CandidateDetail, EditTimeline } from "../types";
import { visibleSourceSegments } from "./timeline";
import { playbackCovers, type PreparedPlayback } from "./playbackMedia";
import { cancelVideoSeek, requestedVideoTime } from "./videoSeek";

export function usePreparedPlayback(candidate: CandidateDetail | null, timeline: EditTimeline | null, playing: boolean, videoRef: RefObject<HTMLVideoElement | null>, onTime: (time:number)=>void) {
  useEffect(() => {
    if (!candidate?.id) return;
    const renew = () => { void api.renewPlaybackLease(candidate.id).catch(() => undefined); };
    renew(); const timer = window.setInterval(renew, 30_000);
    return () => window.clearInterval(timer);
  }, [candidate?.id]);
  const segments = useMemo(() => timeline ? visibleSourceSegments(timeline).map(({sourceStart,sourceEnd})=>({sourceStart,sourceEnd})) : [], [timeline]);
  const signature = useMemo(
    () => (candidate && segments.length ? JSON.stringify([candidate.id, candidate.mediaUrl, segments]) : ""),
    [candidate?.id, candidate?.mediaUrl, segments],
  );
  const [result,setResult] = useState<{signature:string; value:PreparedPlayback}>();
  const [active,setActive] = useState<{signature:string; value:PreparedPlayback}>();
  // URLs/maps only, not decoded video buffers. Keep recent versions for undo
  // and restoring deleted footage without waiting for another encoder job.
  const readyCache = useRef(new Map<string, PreparedPlayback>());
  const activeMeta = useMemo(() => {
    if (!active?.signature) return null;
    try {
      const [id, mediaUrl] = JSON.parse(active.signature) as [string, string];
      return { id, mediaUrl };
    } catch {
      return null;
    }
  }, [active?.signature]);
  const reusable = useMemo(
    () => Boolean(active && signature && activeMeta && activeMeta.id === candidate?.id
      && activeMeta.mediaUrl === candidate?.mediaUrl && playbackCovers(active.value, segments)),
    [active, signature, activeMeta, candidate?.id, candidate?.mediaUrl, segments],
  );
  // Effects clear the old player after paint. Never offer its media to a
  // different clip, even for the first render after Next / Previous.
  const workingPlayback = useMemo(() => active?.signature === signature ? active.value
    : active && reusable ? {...active.value,dynamicCuts:true} : undefined, [active,signature,reusable]);
  const [error,setError] = useState("");
  const [retry,setRetry] = useState(0);
  const currentSignature = useRef(signature); currentSignature.current = signature;
  useEffect(() => {
    if (active && active.signature !== signature && !reusable) {
      const video=videoRef.current;
      if (video) {
        // Never copy the previous clip's position into a newly opened clip.
        if (video.readyState >= 1 && activeMeta?.id === candidate?.id) onTime(requestedVideoTime(video));
        video.pause(); cancelVideoSeek(video);
      }
      const cached = [...readyCache.current.entries()].reverse().find(([key, value]) => {
        const [id, url] = JSON.parse(key);
        return id === candidate?.id && url === candidate?.mediaUrl && playbackCovers(value, segments);
      });
      setActive(cached ? { signature: cached[0], value: cached[1] } : undefined);
    }
  }, [active,activeMeta?.id,signature,videoRef,onTime,candidate?.id,candidate?.mediaUrl,reusable,segments]);
  useEffect(() => {
    setError("");
    if (!signature) { setResult(undefined); return; }
    const cached = readyCache.current.get(signature);
    if (cached) { setResult({ signature, value: cached }); return; }
    const [id,,ranges] = JSON.parse(signature) as [string,string,{sourceStart:number;sourceEnd:number}[]];
    let cancelled=false; let timer=0; let retryOnce=retry > 0;
    const prepare=async()=>{
      try {
        const value=await api.prepareEditPreview(id,ranges,retryOnce);
        retryOnce=false;
        if(cancelled || currentSignature.current !== signature) return;
        if (value.status === "ready") {
          readyCache.current.set(signature, value);
          while (readyCache.current.size > 8) readyCache.current.delete(readyCache.current.keys().next().value!);
        }
        setResult({signature,value});
        if(value.status === "failed" || value.status === "cancelled") { setError(value.error || "Could not prepare smooth playback"); return; }
        if(value.status !== "ready") timer=window.setTimeout(prepare,750);
      } catch(e) { if(!cancelled) setError(e instanceof Error?e.message:"Could not prepare smooth playback"); }
    };
    timer=window.setTimeout(prepare,350);
    return()=>{cancelled=true;window.clearTimeout(timer)};
  },[signature,retry]);
  useEffect(()=>{
    if (!playing && result?.signature === signature && result.value.status === "ready" && active?.signature !== signature) {
      const video=videoRef.current;
      if(video) { if (video.readyState >= 1) onTime(requestedVideoTime(video)); cancelVideoSeek(video); }
      setActive(result);
    }
  },[result,signature,active,playing,videoRef,onTime]);
  const onPlaybackError = () => {
    const current = active;
    if (!current) return;
    readyCache.current.delete(current.signature);
    setActive(undefined);
    setResult((prev) => (prev?.signature === current.signature ? undefined : prev));
  };
  return { playback: workingPlayback, preparing: Boolean(signature && active?.signature !== signature && !reusable && !error),
    updating: Boolean(signature && active?.signature !== signature && reusable && !error), error,
    progress: result?.signature === signature ? result.value.progress : 0, retry:()=>setRetry(v=>v+1), onPlaybackError };
}
