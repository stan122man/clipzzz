import { describe, expect, it } from "vitest";
import casesJson from "../test/money-caption-cases.json?raw";
import { groupMoneyCaptions } from "./moneyCaptions";
import { activeCaptionWindow } from "./timeline";
import type { CaptionWord, ClipCut } from "../types";

const cases = JSON.parse(casesJson) as {name:string;texts:string[];originals?:string[];speakers?:string[];gap?:number;cuts?:ClipCut[];expected:string[]}[];
describe("money display",()=>{
  it.each(cases)("$name",c=>{
    const words: CaptionWord[]=c.texts.map((text,i)=>({id:String(i),text,originalText:(c.originals??c.texts)[i],start:i*(.22+(c.gap??0)),end:i*(.22+(c.gap??0))+.2,lineBreakAfter:false,speaker:c.speakers?.[i]}));
    const before=structuredClone(words);
    const grouped=groupMoneyCaptions(words,c.cuts);
    expect(grouped.map(w=>w.text)).toEqual(c.expected);
    expect(words).toEqual(before);
    expect(groupMoneyCaptions(grouped,c.cuts)).toEqual(grouped);
    if(grouped.length===1){ expect(grouped[0].start).toBe(words[0].start); expect(grouped[0].end).toBe(words.at(-1)!.end); }
  });
  it("reveals one complete price at onset and holds through its last part, then clears",()=>{
    const words=groupMoneyCaptions([{id:"a",text:"£65",originalText:"£65",start:1,end:1.4,lineBreakAfter:false},{id:"b",text:",500",originalText:",500",start:1.42,end:2,lineBreakAfter:false}]);
    expect(activeCaptionWindow(words,.999,1)).toEqual([]);
    for(const t of [1,1.41,1.8,2]) expect(activeCaptionWindow(words,t,1).map(w=>w.text)).toEqual(["£65,500"]);
    expect(activeCaptionWindow(words,2.151,1)).toEqual([]);
  });
});
