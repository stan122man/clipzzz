import { describe, expect, it } from "vitest";
import { createDefaultTimeline } from "./timeline";
import { canSplitBroll, splitBroll, trimBroll } from "./brollEditing";

describe("B-roll splitting", () => {
  it("stops both video edges at the original media bounds, including after splitting", () => {
    const movie={id:"v",asset:"cow.mp4",start:12,end:17,asset_start:2,asset_duration:7,placement:"fullscreen" as const};
    expect(trimBroll(movie,"end",25,0,30).end).toBe(17);
    expect(trimBroll(movie,"start",0,0,30)).toMatchObject({start:10,asset_start:0,end:17});
    const shorter=trimBroll(movie,"start",14,0,30);
    expect(shorter.asset_start).toBe(4);
    expect(trimBroll(shorter,"end",29,0,30).end).toBe(17);
    const split=splitBroll({...createDefaultTimeline(0,30,[]),overlays:[movie]},"v",14);
    expect(trimBroll(split.overlays![1],"end",25,0,30).end).toBe(17);
  });
  it("keeps image lengths flexible, safely resolves legacy video lengths, and holds unknown videos", () => {
    const image={id:"i",asset:"cow.png",start:2,end:4,placement:"fullscreen" as const};
    expect(trimBroll(image,"end",20,0,30).end).toBe(20);
    const video={...image,asset:"old.mp4"};
    expect(trimBroll(video,"end",20,0,30)).toBe(video);
    expect(trimBroll(video,"end",20,0,30,{"old.mp4":5})).toMatchObject({end:7,asset_duration:5});
    expect(trimBroll({...video,end:28},"start",3,0,30,{"old.mp4":5})).toMatchObject({start:3,end:7,asset_start:1});
  });
  const base = { ...createDefaultTimeline(10, 20, []), overlays: [
    {id:"movie",asset:"movie.mp4",start:11,end:19,asset_start:7,placement:"free" as const,x:12,y:24,width:66},
    {id:"other",asset:"picture.png",start:11,end:19,placement:"fullscreen" as const},
  ] };
  it("preserves framing and other layers, and advances the second movie's offset", () => {
    const result=splitBroll(base,"movie",14);
    expect(result.overlays).toHaveLength(3);
    expect(result.overlays![0]).toEqual({...base.overlays[0],end:14});
    expect(result.overlays![1]).toMatchObject({...base.overlays[0],id:expect.any(String),start:14,asset_start:10});
    expect(result.overlays![1].id).not.toBe("movie");
    expect(result.overlays![2]).toBe(base.overlays[1]);
    expect({...result,overlays:base.overlays}).toEqual(base);
    expect(base.overlays).toHaveLength(2);
  });
  it("splits images and rejects edges, missing selections and removed footage", () => {
    expect(splitBroll(base,"other",15).overlays).toHaveLength(3);
    for(const at of [NaN,10,11,11.1,18.9,19,20]) expect(splitBroll(base,"movie",at)).toBe(base);
    expect(canSplitBroll(base,"missing",15)).toBe(false);
    expect(canSplitBroll({...base,cuts:[{id:"cut",start:14,end:16}]},"movie",15)).toBe(false);
  });
  it("retains source-clock offsets after cuts or reordering", () => {
    const edited={...base,cuts:[{id:"cut",start:12,end:14}],camera_scenes:[
      {id:"a",start:10,end:15,crop:base.crop},{id:"b",start:15,end:20,crop:base.crop}],scene_order:["b","a"]};
    expect(splitBroll(edited,"movie",16).overlays![1].asset_start).toBe(12);
  });
});
