import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail } from "../types";
import { addGeneratedImage, EditorImageMaker, imageTiming, type ImageMakerTurn } from "./EditorImageMaker";
import { EditorToolDock } from "./EditorToolDock";

const timeline=createDefaultTimeline(10,20,[{id:"w",text:"A tree",start:12,end:13}]);
const candidate={id:"images-clip",title:"A tiny seed",profileId:"show",timeline,words:[],segments:[],start:10,end:20,duration:10,mediaUrl:"/source",scores:{overall:80},sourceId:"s",sourceName:"test",status:"reviewing",transcriptPreview:"A tree",sourceDuration:30} as CandidateDetail;
const picture={id:"img",title:"Tree",asset:"C:/cache/broll/ai-image.png",url:"/api/broll/ai-image.png",clip_time:2,duration:3};
const completed:ImageMakerTurn={id:"a",candidate_id:candidate.id,message:"Make an image",status:"complete",progress:"Finished",response:"Created an image",images:[picture],word_count:2,timing:imageTiming(timeline),created_at:"now"};
afterEach(()=>{vi.restoreAllMocks();sessionStorage.clear();});

describe("AI Image Maker",()=>{
  it("opens from the right toolbar and sends the current unsaved transcript without editing",async()=>{
    vi.spyOn(api,"imageMakerHistory").mockResolvedValue([]);
    const send=vi.spyOn(api,"imageMakerSend").mockResolvedValue({...completed,status:"queued"});
    const onTimeline=vi.fn();
    const edit={...timeline,captions:{...timeline.captions,words:[{...timeline.captions.words[0],text:"An unsaved correction"}]}};
    render(<EditorToolDock candidate={candidate} timeline={edit} currentTime={12} onTimeline={onTimeline} onQuickAction={vi.fn()}/>);
    fireEvent.click(screen.getByRole("button",{name:"AI Image Maker"}));
    fireEvent.click(await screen.findByRole("button",{name:"5 images for key moments"}));
    fireEvent.click(screen.getByRole("button",{name:"Send"}));
    await waitFor(()=>expect(send).toHaveBeenCalledTimes(1));
    expect(send.mock.calls[0][0]).toBe(candidate.id);
    expect(send.mock.calls[0][1]).toMatchObject({timeline:edit,aspect:"9:16",include_video:true,source_time:12});
    expect(send.mock.calls[0][1].request_id).toMatch(/^[a-f0-9]{32}$/);
    expect(onTimeline).not.toHaveBeenCalled();
  });

  it("only adds an overlay when clicked, preserving every other edit",async()=>{
    vi.spyOn(api,"imageMakerHistory").mockResolvedValue([completed]);
    const onTimeline=vi.fn();
    render(<EditorImageMaker candidate={candidate} timeline={timeline} currentTime={15} onTimeline={onTimeline}/>);
    const add=await screen.findByRole("button",{name:"Add at suggested moment"});
    expect(screen.getByAltText("Tree")).toHaveAttribute("src",picture.url);
    expect(onTimeline).not.toHaveBeenCalled();
    fireEvent.click(add);
    const result=onTimeline.mock.calls[0][0];
    expect(result.overlays.at(-1)).toMatchObject({asset:picture.asset,start:12,end:15,placement:"fullscreen"});
    expect({...result,overlays:timeline.overlays}).toEqual(timeline);
  });

  it("disables old suggested times after cuts change but still permits adding at playhead",async()=>{
    vi.spyOn(api,"imageMakerHistory").mockResolvedValue([completed]);
    const onTimeline=vi.fn();
    const edit={...timeline,cuts:[{id:"removed",start:11,end:14}]};
    render(<EditorImageMaker candidate={candidate} timeline={edit} currentTime={16} onTimeline={onTimeline}/>);
    expect(await screen.findByRole("button",{name:"Add at suggested moment"})).toBeDisabled();
    fireEvent.click(screen.getByRole("button",{name:"Add at playhead"}));
    expect(onTimeline.mock.calls[0][0].overlays.at(-1)).toMatchObject({start:16,end:19});
  });

  it("maps reordered chunks and stops the image at the next removed span",()=>{
    const t={...timeline,camera_scenes:[{id:"a",start:10,end:15,crop:timeline.crop},{id:"b",start:15,end:20,crop:timeline.crop}],scene_order:["b","a"],cuts:[{id:"cut",start:12,end:14}]};
    expect(addGeneratedImage(t,picture,5).overlays?.at(-1)).toMatchObject({start:10,end:12});
    expect(()=>addGeneratedImage(t,picture,8)).toThrow("no room");
  });

  it("reuses a request ID after a network failure rather than duplicating generation",async()=>{
    vi.spyOn(api,"imageMakerHistory").mockResolvedValue([]);
    const send=vi.spyOn(api,"imageMakerSend").mockRejectedValueOnce(new Error("Network error")).mockResolvedValueOnce(completed);
    render(<EditorImageMaker candidate={candidate} timeline={timeline} currentTime={12} onTimeline={vi.fn()}/>);
    await screen.findByRole("button",{name:"An image for the hook"});
    fireEvent.change(screen.getByRole("textbox",{name:"Message AI Image Maker"}),{target:{value:"Make a tree"}});
    fireEvent.click(screen.getByRole("button",{name:"Send"}));
    await screen.findByRole("alert");
    await waitFor(()=>expect(screen.getByRole("button",{name:"Send"})).toBeEnabled());
    fireEvent.click(screen.getByRole("button",{name:"Send"}));
    await waitFor(()=>expect(send).toHaveBeenCalledTimes(2));
    expect(send.mock.calls[0][1].request_id).toBe(send.mock.calls[1][1].request_id);
  });

  it("keeps completed images available while a batch runs, with a stop action",async()=>{
    vi.spyOn(api,"imageMakerHistory").mockResolvedValue([{...completed,status:"running",progress:"Generating image 2 of 5"}]);
    const stop=vi.spyOn(api,"imageMakerStop").mockResolvedValue({stopped:true});
    render(<EditorImageMaker candidate={candidate} timeline={timeline} currentTime={12} onTimeline={vi.fn()}/>);
    expect(await screen.findByAltText("Tree")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button",{name:"Stop generation"}));
    await waitFor(()=>expect(stop).toHaveBeenCalledWith(candidate.id,completed.id));
  });

  it("does not apply a late reply to another clip when unmounted",async()=>{
    let resolve!:(rows:ImageMakerTurn[])=>void;
    vi.spyOn(api,"imageMakerHistory").mockImplementationOnce(()=>new Promise(r=>resolve=r)).mockResolvedValue([]);
    const view=render(<EditorImageMaker key="a" candidate={candidate} timeline={timeline} currentTime={12} onTimeline={vi.fn()}/>);
    view.rerender(<EditorImageMaker key="b" candidate={{...candidate,id:"other"}} timeline={timeline} currentTime={12} onTimeline={vi.fn()}/>);
    await act(async()=>resolve([completed]));
    expect(screen.queryByAltText("Tree")).not.toBeInTheDocument();
  });
});

it("can turn video screenshots off without changing the edit",async()=>{
  vi.spyOn(api,"imageMakerHistory").mockResolvedValue([]);
  const send=vi.spyOn(api,"imageMakerSend").mockResolvedValue(completed);
  const onTimeline=vi.fn();
  render(<EditorImageMaker candidate={candidate} timeline={timeline} currentTime={12} onTimeline={onTimeline}/>);
  const toggle=screen.getByRole("checkbox",{name:"Use people and scenes from this clip"});
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  expect(screen.getByText(/Video screenshots are off/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button",{name:"An image for the hook"}));
  fireEvent.click(screen.getByRole("button",{name:"Send"}));
  await waitFor(()=>expect(send).toHaveBeenCalledTimes(1));
  expect(send.mock.calls[0][1]).toMatchObject({include_video:false,source_time:12});
  expect(onTimeline).not.toHaveBeenCalled();
});
