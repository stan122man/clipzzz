import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import type { CandidateDetail } from "../types";
import { createDefaultTimeline } from "./timeline";
import { usePreparedPlayback } from "./usePreparedPlayback";
import { setPlaybackMedia, type PreparedPlayback } from "./playbackMedia";
import { seekVideo } from "./videoSeek";
const candidate={id:"clip-1",mediaUrl:"/source.mp4"} as CandidateDetail;
const timeline=createDefaultTimeline(100,110,[]);
const ready:PreparedPlayback={key:"key",media_url:"/preview",duration:10,segments:[{sourceStart:100,sourceEnd:110,mediaStart:0,mediaEnd:10}],status:"ready",progress:1};
beforeEach(()=>{vi.spyOn(api,"renewPlaybackLease").mockResolvedValue();vi.useFakeTimers();vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(()=>{});});
afterEach(()=>{vi.useRealTimers();vi.restoreAllMocks();});
it("preserves the newest queued scrub when a prepared file becomes ready", async () => {
 vi.spyOn(api,"prepareEditPreview").mockResolvedValue(ready);
 const video=document.createElement("video");Object.defineProperty(video,"readyState",{value:4});
 Object.defineProperty(video,"seeking",{value:true,configurable:true});video.currentTime=100;
 seekVideo(video,103);seekVideo(video,108);
 const onTime=vi.fn();const {unmount}=renderHook(()=>usePreparedPlayback(candidate,timeline,false,{current:video},onTime));
 await tick(); expect(onTime).toHaveBeenLastCalledWith(108); unmount();
});
it("restores a cached pre-delete preview immediately on undo without another request", async () => {
 const shortened = {...ready, key:"short", media_url:"/short", segments:[{sourceStart:100,sourceEnd:105,mediaStart:0,mediaEnd:5}]};
 const call=vi.spyOn(api,"prepareEditPreview").mockResolvedValueOnce(ready).mockResolvedValue(shortened);
 const ref={current:null}; const onTime=vi.fn();
 const {result,rerender,unmount}=renderHook(({t})=>usePreparedPlayback(candidate,t,false,ref,onTime),{initialProps:{t:timeline}});
 await tick(); rerender({t:{...timeline,clip_end:105}}); await tick();
 expect(result.current.playback?.key).toBe("short");
 rerender({t:timeline}); expect(result.current.playback?.key).toBe("key");
 expect(result.current.preparing).toBe(false); await tick(); expect(call).toHaveBeenCalledTimes(2); unmount();
});
it("does not reuse cached footage after the source URL changes", async () => {
 vi.spyOn(api,"prepareEditPreview").mockResolvedValue(ready); const ref={current:null}; const onTime=vi.fn();
 const {result,rerender,unmount}=renderHook(({c})=>usePreparedPlayback(c,timeline,false,ref,onTime),{initialProps:{c:candidate}});
 await tick(); rerender({c:{...candidate,mediaUrl:"/replaced-source.mp4"}});
 expect(result.current.playback).toBeUndefined(); unmount();
});
async function tick(ms=400){await act(()=>vi.advanceTimersByTimeAsync(ms));}
it("debounces preparation, polls, and never replaces the cold-load position with zero",async()=>{
 const call=vi.spyOn(api,"prepareEditPreview").mockResolvedValueOnce({...ready,status:"preparing",progress:.5}).mockResolvedValue(ready);
 const onTime=vi.fn();const ref={current:document.createElement("video")};
 const {result,unmount}=renderHook(()=>usePreparedPlayback(candidate,timeline,false,ref,onTime));
 expect(result.current.preparing).toBe(true);expect(call).not.toHaveBeenCalled();await tick();expect(result.current.progress).toBe(.5);
 await tick(750);expect(result.current.playback).toEqual(ready);expect(result.current.preparing).toBe(false);expect(onTime).not.toHaveBeenCalled();unmount();
});
it("does not rebuild for caption or framing changes with the same kept footage",async()=>{
 const call=vi.spyOn(api,"prepareEditPreview").mockResolvedValue(ready);const ref={current:null};const onTime=vi.fn();
 const {rerender,unmount}=renderHook(({t})=>usePreparedPlayback(candidate,t,false,ref,onTime),{initialProps:{t:timeline}});
 await tick();rerender({t:{...timeline,caption_overrides:{word:"fixed"}} as typeof timeline});await tick();expect(call).toHaveBeenCalledTimes(1);unmount();
});
it("ignores an older response after a cut changes and switches only while paused",async()=>{
 let resolve!:(v:PreparedPlayback)=>void;
 const call=vi.spyOn(api,"prepareEditPreview").mockImplementationOnce(()=>new Promise(r=>{resolve=r})).mockResolvedValue({...ready,key:"new"});
 const ref={current:null};const onTime=vi.fn();const {result,rerender,unmount}=renderHook(({t,playing})=>usePreparedPlayback(candidate,t,playing,ref,onTime),{initialProps:{t:timeline,playing:false}});
 await tick();rerender({t:{...timeline,cuts:[{id:"cut",start:104,end:105}]},playing:true});await act(async()=>resolve(ready));expect(result.current.playback).toBeUndefined();await tick();expect(call).toHaveBeenCalledTimes(2);expect(result.current.playback).toBeUndefined();
 rerender({t:{...timeline,cuts:[{id:"cut",start:104,end:105}]},playing:false});expect(result.current.playback?.key).toBe("new");unmount();
});
it("pauses invalidated playback but does not carry its clock into a different clip",async()=>{
 vi.spyOn(api,"prepareEditPreview").mockResolvedValue(ready);const video=document.createElement("video");Object.defineProperty(video,"readyState",{value:4});video.currentTime=5;
 const ref={current:video};const onTime=vi.fn();const {rerender,unmount}=renderHook(({c})=>usePreparedPlayback(c,timeline,false,ref,onTime),{initialProps:{c:candidate}});
 await tick();setPlaybackMedia(video,ready);onTime.mockClear();rerender({c:{...candidate,id:"clip-2"}});expect(onTime).not.toHaveBeenCalled();expect(video.pause).toHaveBeenCalled();unmount();
});
it("retries an error explicitly, then resumes normal polling",async()=>{
 const call=vi.spyOn(api,"prepareEditPreview").mockResolvedValueOnce({...ready,status:"failed",error:"Temporary encoder failure"}).mockResolvedValueOnce({...ready,status:"preparing"}).mockResolvedValue(ready);
 const {result,unmount}=renderHook(()=>usePreparedPlayback(candidate,timeline,false,{current:null},vi.fn()));
 await tick();expect(result.current.error).toContain("encoder");expect(result.current.preparing).toBe(false);act(()=>result.current.retry());await tick();expect(call.mock.calls[1][2]).toBe(true);await tick(750);expect(call.mock.calls[2][2]).toBe(false);expect(result.current.playback).toEqual(ready);unmount();
});

it("keeps Play available immediately after repeated deletes even if preparation takes a minute",async()=>{
 const call=vi.spyOn(api,"prepareEditPreview").mockResolvedValueOnce(ready).mockResolvedValue({...ready,key:"pending",status:"preparing",progress:.2});
 const ref={current:null}; const onTime=vi.fn();
 const {result,rerender,unmount}=renderHook(({t,playing})=>usePreparedPlayback(candidate,t,playing,ref,onTime),{initialProps:{t:timeline,playing:false}});
 await tick(); const cut={...timeline,cuts:[{id:"cut",start:104,end:105}]};rerender({t:cut,playing:false});
 expect(result.current.preparing).toBe(false);expect(result.current.updating).toBe(true);expect(result.current.playback?.media_url).toBe(ready.media_url);expect(result.current.playback?.dynamicCuts).toBe(true);
 rerender({t:{...cut,cuts:[...cut.cuts,{id:"cut2",start:106,end:107}]},playing:true});await tick(60000);
 expect(call).toHaveBeenCalled();expect(result.current.preparing).toBe(false);expect(result.current.playback?.media_url).toBe(ready.media_url);unmount();
});
it("retains the working video until playback pauses, then adopts the seamless replacement",async()=>{
 vi.spyOn(api,"prepareEditPreview").mockResolvedValueOnce(ready).mockResolvedValue({...ready,key:"new",media_url:"/new"});
 const ref={current:null};const onTime=vi.fn();const cut={...timeline,cuts:[{id:"cut",start:104,end:105}]};
 const {result,rerender,unmount}=renderHook(({t,playing})=>usePreparedPlayback(candidate,t,playing,ref,onTime),{initialProps:{t:timeline,playing:false}});
 await tick();rerender({t:cut,playing:true});await tick();expect(result.current.playback?.media_url).toBe("/preview");
 rerender({t:cut,playing:false});expect(result.current.playback?.media_url).toBe("/new");expect(result.current.playback?.dynamicCuts).toBeUndefined();unmount();
});
it("never reuses a preview for restored or extended footage it does not contain",async()=>{
 vi.spyOn(api,"prepareEditPreview").mockResolvedValue(ready);const ref={current:null};const onTime=vi.fn();
 const {result,rerender,unmount}=renderHook(({t})=>usePreparedPlayback(candidate,t,false,ref,onTime),{initialProps:{t:timeline}});
 await tick();rerender({t:{...timeline,clip_start:90}});expect(result.current.preparing).toBe(true);expect(result.current.playback).toBeUndefined();unmount();
});
