import { describe, expect, it } from "vitest";
import { playbackCovers, mediaTimeToSource, sourceTimeToMedia, setPlaybackMedia, videoSourceTime, videoMediaTime, hasPlaybackMedia, type PreparedPlayback } from "./playbackMedia";
import { seekVideo, requestedVideoTime, hasPendingVideoSeek } from "./videoSeek";
const segments = [{sourceStart:100,sourceEnd:110,mediaStart:0,mediaEnd:10},{sourceStart:300,sourceEnd:305,mediaStart:10,mediaEnd:15},{sourceStart:20,sourceEnd:25,mediaStart:15,mediaEnd:20}];
export const playback: PreparedPlayback = {key:"preview",media_url:"/preview.mp4",duration:20,segments,status:"ready",progress:1};
describe("continuous preview source clock",()=>{
  it.each([[0,100],[5,105],[10,300],[15,20],[20,25],[-1,100],[21,25]])("maps media %s to source %s across forward and reordered cuts",(media,source)=>expect(mediaTimeToSource(segments,media)).toBe(source));
  it.each([[100,0],[105,5],[300,10],[303,13],[20,15],[24,19]])("maps source %s to media %s",(source,media)=>expect(sourceTimeToMedia(segments,source)).toBe(media));
  it("resumes removed footage at the next kept source section",()=>expect(sourceTimeToMedia(segments,200)).toBe(10));
  it("accounts for frame-rounded sections without drifting at the seam",()=>{
    const s=[{sourceStart:100,sourceEnd:101.01,mediaStart:0,mediaEnd:1}];
    expect(mediaTimeToSource(s,.5)).toBeCloseTo(100.505);
    expect(sourceTimeToMedia(s,100.505)).toBeCloseTo(.5);
  });
  it("queues only native media seeks while publishing source positions",()=>{
    const v=document.createElement("video"); let time=0; let seeking=false; const writes:number[]=[];
    Object.defineProperties(v,{readyState:{value:4},duration:{value:20},seeking:{get:()=>seeking},currentTime:{get:()=>time,set:(t:number)=>{time=t;seeking=true;writes.push(t)}}});
    setPlaybackMedia(v,playback); expect(hasPlaybackMedia(v)).toBe(true);
    seekVideo(v,105); seekVideo(v,303); expect(writes).toEqual([5]); expect(requestedVideoTime(v)).toBe(303);
    seeking=false; v.dispatchEvent(new Event("seeked")); expect(writes).toEqual([5,13]);
    seeking=false; v.dispatchEvent(new Event("seeked")); expect(hasPendingVideoSeek(v)).toBe(false); expect(videoSourceTime(v)).toBe(303);
    setPlaybackMedia(v); expect(videoSourceTime(v)).toBe(13); expect(videoMediaTime(v,100)).toBe(100);
  });
  it("maps decoded frames exactly after a fractional deletion without stretching time",()=>{
    const s = [
      {sourceStart:0,sourceEnd:2.258827283481953,frameStart:0,mediaStart:0,mediaEnd:68/30},
      {sourceStart:4.420212679596603,sourceEnd:47.113,frameStart:133/30,mediaStart:68/30,mediaEnd:1348/30},
    ];
    expect(mediaTimeToSource(s,68/30)).toBeCloseTo(133/30,10);
    // First real camera cut: old proportional mapping was ~0.013s late.
    expect(mediaTimeToSource(s,3.3)).toBeCloseTo(164/30,10);
    expect(sourceTimeToMedia(s,164/30)).toBeCloseTo(3.3,10);
    for (const frame of [403,425,474,592,711,905,977,1278,1335]) {
      expect(mediaTimeToSource(s,(frame-65)/30)).toBeCloseTo(frame/30,10);
    }
    expect(sourceTimeToMedia(s,4.420212679596603)).toBeCloseTo(68/30,10);
  });
  it("does not stretch video timestamps to cover an audio-only tail",()=>{
    const s=[{sourceStart:0,sourceEnd:47.113,frameStart:0,mediaStart:0,mediaEnd:47.1}];
    expect(mediaTimeToSource(s,42.6)).toBeCloseTo(42.6,10);
    expect(sourceTimeToMedia(s,42.6)).toBeCloseTo(42.6,10);
  });
});

it("checks complete footage coverage, including adjacent ranges and reordered edits",()=>{
 expect(playbackCovers(playback,[{sourceStart:21,sourceEnd:24},{sourceStart:102,sourceEnd:104}])).toBe(true);
 expect(playbackCovers(playback,[{sourceStart:105,sourceEnd:302}])).toBe(false);
 expect(playbackCovers(playback,[])).toBe(false);
 expect(playbackCovers({...playback,segments:[{sourceStart:0,sourceEnd:1,mediaStart:0,mediaEnd:1},{sourceStart:1,sourceEnd:2,mediaStart:1,mediaEnd:2}]},[{sourceStart:.5,sourceEnd:1.5}])).toBe(true);
});
