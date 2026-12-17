import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { createDefaultTimeline } from "../lib/timeline";
import type { BootstrapData, CandidateDetail, ClipTemplate, TranscriptWord } from "../types";
import { EditorTimeline } from "./EditorTimeline";
import { EditorToolDock } from "./EditorToolDock";

const words: TranscriptWord[] = [
  { id: "w1", text: "A", start: 10, end: 10.3 },
  { id: "w2", text: "moment", start: 10.5, end: 11 },
];
const timeline = createDefaultTimeline(10, 13, words);
const candidate: CandidateDetail = {
  id: "clip",
  sourceId: "source",
  sourceName: "episode.mp4",
  title: "Clip",
  start: 10,
  end: 13,
  duration: 3,
  transcriptPreview: "A moment",
  status: "reviewing",
  scores: { overall: 82, hook: 80 },
  mediaUrl: "/proxy.mp4",
  sourceDuration: 100,
  words,
  segments: [],
  timeline,
};

describe("focused editor workflow", () => {
  it.each([20,13])("adds a whole video, limited by the clip end %s", async end => {
    vi.spyOn(api,"editorMedia").mockResolvedValue([{id:"new.mp4",name:"new.mp4",kind:"video",asset:`whole-${end}.mp4`,url:"/api/broll/new.mp4",sizeBytes:1}]);
    vi.spyOn(api,"editorVideoDuration").mockResolvedValue(7.5);
    const onTimeline=vi.fn();
    render(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={{...timeline,clip_end:end}}/>);
    fireEvent.click(await screen.findByRole("button",{name:"Add new.mp4"}));
    await waitFor(()=>expect(onTimeline).toHaveBeenCalledOnce());
    expect(onTimeline.mock.calls[0][0].overlays[0]).toMatchObject({start:11,end:Math.min(end,18.5),asset_duration:7.5,asset_start:0});
  });
  it("does not insert a video with unknown duration", async () => {
    vi.spyOn(api,"editorMedia").mockResolvedValue([{id:"bad.mp4",name:"bad.mp4",kind:"video",asset:"bad-duration.mp4",url:"/api/broll/bad.mp4",sizeBytes:1}]);
    vi.spyOn(api,"editorVideoDuration").mockRejectedValue(new Error("Cannot read video length"));
    const commit=vi.fn();
    render(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={commit} timeline={timeline}/>);
    fireEvent.click(await screen.findByRole("button",{name:"Add bad.mp4"}));
    expect(await screen.findByText("Cannot read video length")).toBeVisible();
    expect(commit).not.toHaveBeenCalled();
  });
  it("limits the B-roll end field and timeline handle to the original video's end", async () => {
    vi.spyOn(api,"editorMedia").mockResolvedValue([]);
    const edit={...timeline,overlays:[{id:"v",asset:"short.mp4",start:10,end:11.5,asset_start:0,asset_duration:1.5,placement:"fullscreen" as const}]};
    const commit=vi.fn();
    const panel=render(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} selectedOverlayId="v" onQuickAction={vi.fn()} onTimeline={commit} timeline={edit}/>);
    const input=screen.getByRole("spinbutton",{name:"End short.mp4"});
    expect(input).toHaveAttribute("max","1.5");
    fireEvent.change(input,{target:{value:"9"}});
    expect(commit.mock.calls.at(-1)![0].overlays[0].end).toBe(11.5);
    panel.unmount();commit.mockClear();
    const geometry=vi.spyOn(HTMLElement.prototype,"getBoundingClientRect").mockReturnValue({x:0,y:0,left:0,top:0,width:100,height:100,right:100,bottom:100,toJSON:()=>({})});
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={commit} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={edit}/>);
    const handle=screen.getByLabelText("Trim B-roll end");
    fireEvent.pointerDown(handle,{button:0,clientX:50,pointerId:12});fireEvent.pointerMove(handle,{clientX:99,pointerId:12});fireEvent.pointerUp(handle,{clientX:99,pointerId:12});
    expect(commit.mock.calls.at(-1)![0].overlays[0].end).toBe(11.5);
    geometry.mockRestore();
  });
  it("click-selects B-roll at the clicked time despite tiny pointer jitter, without moving it", () => {
    const seek=vi.fn(), select=vi.fn(), commit=vi.fn(), preview=vi.fn();
    const geometry=vi.spyOn(HTMLElement.prototype,"getBoundingClientRect").mockReturnValue({x:0,y:0,left:0,top:0,width:300,height:100,right:300,bottom:100,toJSON:()=>({})});
    const edit={...timeline,overlays:[{id:"cow",asset:"cow.png",start:10,end:13,placement:"fullscreen" as const}]};
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={commit} onExtendClip={vi.fn()} onPreviewTimeline={preview} onSeek={seek} onSelectLayer={select} onTogglePlay={vi.fn()} playing={false} timeline={edit}/>);
    const block=screen.getByRole("button",{name:"B-roll cow.png"});
    fireEvent.pointerDown(block,{button:0,clientX:150,pointerId:1});
    fireEvent.pointerMove(block,{clientX:151,pointerId:1});
    fireEvent.pointerUp(block,{clientX:151,pointerId:1});
    expect(select).toHaveBeenCalledWith("overlay","cow");
    expect(seek).toHaveBeenCalledWith(11.5);
    expect(commit).not.toHaveBeenCalled();expect(preview).not.toHaveBeenCalled();
    geometry.mockRestore();
  });

  it.each(["button","keyboard"])("splits only the selected B-roll using the %s", method => {
    const commit=vi.fn(),select=vi.fn();
    const edit={...timeline,overlays:[{id:"cow",asset:"cow.mp4",start:10,end:13,asset_start:4,placement:"free" as const,x:20,y:30,width:50}]};
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={11.5} selectedItemKind="overlay" selectedOverlayId="cow" onActiveBoundary={vi.fn()} onCommitTimeline={commit} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectLayer={select} onTogglePlay={vi.fn()} playing={false} timeline={edit}/>);
    if(method==="button") fireEvent.click(screen.getByRole("button",{name:"Split"}));
    else fireEvent.keyDown(window,{key:"d"});
    expect(commit).toHaveBeenCalledOnce();
    const result=commit.mock.calls[0][0];
    expect(result.overlays).toHaveLength(2);
    expect(result.overlays[1]).toMatchObject({start:11.5,end:13,asset_start:5.5,x:20,y:30,width:50});
    expect({...result,overlays:edit.overlays}).toEqual(edit);
    expect(select).toHaveBeenCalledWith("overlay",result.overlays[1].id);
  });

  it("does not cut the main video when selected B-roll cannot be split", () => {
    const commit=vi.fn();
    const edit={...timeline,overlays:[{id:"cow",asset:"cow.png",start:11.5,end:13,placement:"fullscreen" as const}]};
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={11} selectedItemKind="overlay" selectedOverlayId="cow" onActiveBoundary={vi.fn()} onCommitTimeline={commit} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={edit}/>);
    expect(screen.getByRole("button",{name:"Split"})).toBeDisabled();
    fireEvent.keyDown(window,{key:"d"});
    expect(commit).not.toHaveBeenCalled();
  });
  it.each(["Simple", "Soft & steady"])("%s clears harsh inherited styling without changing words or edits", (preset) => {
    const edit = { ...timeline, captions: { ...timeline.captions, style: { ...timeline.captions.style, outlineWidth: 20, maxWordsPerCard: 1, speakerColors: true } } };
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={edit} activeTool="captions" />);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(preset) }));
    const result = onTimeline.mock.calls.at(-1)![0];
    expect(result.captions.style).toMatchObject({ outlineWidth: 4, maxWordsPerCard: 3, speakerColors: false, animation: preset === "Simple" ? "none" : "fade" });
    expect(result.captions.words).toEqual(edit.captions.words);
    expect({ ...result, captions: edit.captions }).toEqual(edit);
  });
  it("allows Play while the seamless preview is still being prepared", () => {
    const onTogglePlay = vi.fn();
    render(<EditorTimeline preparingPlayback activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={onTogglePlay} playing={false} timeline={timeline} />);
    const play = screen.getByRole("button", { name: "Play" });
    expect(play).toBeEnabled(); fireEvent.click(play); expect(onTogglePlay).toHaveBeenCalledOnce();
  });
  it("edits multiline headlines without dropping line breaks or changing the text style", () => {
    const edit = { ...timeline, text_overlays: [{ id: "title", text: "Galadriel's eyes\nChristmas lights", start: 10, end: 13, x: 10, y: 15, style: { ...timeline.text_style! } }] };
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={edit} activeTool="text" />);
    const input = screen.getByRole("textbox", { name: "Text content" });
    expect(input.tagName).toBe("TEXTAREA");
    expect(input).toHaveValue("Galadriel's eyes\nChristmas lights");
    fireEvent.change(input, { target: { value: "A new first line\nAnd a second line" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].text_overlays[0]).toEqual({ ...edit.text_overlays[0], text: "A new first line\nAnd a second line" });
  });

  it("keeps settings behind a contextual tool rail", () => {
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={vi.fn()} timeline={timeline} />);
    expect(screen.queryByText("Clip audio")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "AI enhance" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Brand template" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Captions" }));
    expect(screen.getByRole("button", { name: "No captions" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close editor tools" }));
    expect(screen.queryByRole("button", { name: "No captions" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    expect(screen.getByText("Clip audio")).toBeInTheDocument();
  });

  it("shows one editor brand per content type and can save or create from the open clip", async () => {
    const profiles = [
      { id: "field", name: "Field Notes Clips", defaultTemplateId: "template-field" },
      { id: "interviews", name: "Interviews Clips", defaultTemplateId: "template-interviews" },
      { id: "alley", name: "Studio Team Clips", defaultTemplateId: "template-alley" },
    ];
    const templates: ClipTemplate[] = profiles.map((profile, index) => ({ id: profile.defaultTemplateId, profileId: profile.id, slug: profile.id, name: `${profile.name} design`, config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: index ? "Arial Black" : "Futura PT", font_size: 64 }, layout: { mode: index === 2 ? "split_50_50" : "center" }, export: { quality_crf: 19 } } }));
    vi.spyOn(api, "bootstrap").mockResolvedValue({ profiles } as BootstrapData);
    vi.spyOn(api, "templates").mockResolvedValue(templates);
    const update = vi.spyOn(api, "updateTemplate").mockImplementation(async (template) => template);
    const created = { ...templates[0], id: "template-new", name: "New Farm Brand" };
    const create = vi.spyOn(api, "createTemplate").mockResolvedValue(created);
    const onTimeline = vi.fn();
    const brandedTimeline = { ...timeline, template_id: templates[0].id, output: { format: "source" as const, width: 1920, height: 1080, fps: 30 } };
    render(<EditorToolDock activeTool="brand" candidate={{ ...candidate, profileId: profiles[0].id, templateId: templates[0].id }} currentTime={10} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={brandedTimeline} />);

    expect(await screen.findByRole("button", { name: "Field Notes" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Interviews" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Studio Team" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Save to Field Notes/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Save to Field Notes/ }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(expect.objectContaining({ id: templates[0].id, config: expect.objectContaining({ captions: expect.objectContaining({ font_family: brandedTimeline.captions.style.fontFamily }), output: expect.objectContaining({ format: "landscape_16_9" }) }) })));
    expect(await screen.findByRole("status")).toHaveTextContent("Saved this clip's design to Field Notes");

    // Choosing a different brand card only re-targets save/apply — it must NOT
    // silently overwrite the open clip's current design (that clobber made
    // "Save to template" a no-op of the template's own old style).
    fireEvent.click(screen.getByRole("button", { name: "Interviews" }));
    expect(onTimeline).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Apply to clip" }));
    expect(onTimeline).toHaveBeenCalledTimes(1);
    expect(onTimeline.mock.calls[0][0].captions.style.fontFamily).toBe("Arial Black");
    fireEvent.click(screen.getByRole("button", { name: "Field Notes" }));

    fireEvent.click(screen.getByRole("button", { name: "Create new template" }));
    const dialog = screen.getByRole("dialog", { name: "Save this reel design" });
    fireEvent.change(within(dialog).getByLabelText("New brand template name"), { target: { value: created.name } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create template" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith(profiles[0].id, created.name, expect.objectContaining({ captions: expect.any(Object), layout: expect.any(Object), output: expect.any(Object) }), true));
  });

  it("creates a new content type and saves the open clip as its first template", async () => {
    const profile = { id: "field", name: "Field Notes Clips", defaultTemplateId: "template-field" };
    const template: ClipTemplate = { id: profile.defaultTemplateId, profileId: profile.id, slug: "field", name: "Farm design", config: { output: { format: "portrait_9_16", fps: 30 }, captions: { font_family: "Arial Black" }, layout: { mode: "center" }, export: { quality_crf: 19 } } };
    const newProfile = { id: "debate", name: "Debate Clips", defaultTemplateId: "template-debate" };
    const inherited: ClipTemplate = { ...template, id: "template-debate", profileId: newProfile.id, slug: "debate", name: "Debate default" };
    vi.spyOn(api, "bootstrap").mockResolvedValue({ profiles: [profile] } as BootstrapData);
    vi.spyOn(api, "templates").mockImplementation(async (profileId) => profileId === newProfile.id ? [inherited] : [template]);
    const createProfile = vi.spyOn(api, "createProfile").mockResolvedValue(newProfile);
    const update = vi.spyOn(api, "updateTemplate").mockImplementation(async (item) => item);
    render(<EditorToolDock activeTool="brand" candidate={{ ...candidate, profileId: profile.id, templateId: template.id }} currentTime={10} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onTimeline={vi.fn()} timeline={{ ...timeline, template_id: template.id }} />);

    fireEvent.click(await screen.findByRole("button", { name: "Create new template" }));
    const dialog = screen.getByRole("dialog", { name: "Save this reel design" });
    fireEvent.change(within(dialog).getByLabelText("New template content type"), { target: { value: "__new_content_type__" } });
    fireEvent.change(within(dialog).getByLabelText("New content type name"), { target: { value: "Debate" } });
    fireEvent.change(within(dialog).getByLabelText("New brand template name"), { target: { value: "Debate Green" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create content type & template" }));

    await waitFor(() => expect(createProfile).toHaveBeenCalledWith("Debate Clips", profile.id));
    await waitFor(() => expect(update).toHaveBeenCalledWith(expect.objectContaining({ id: inherited.id, name: "Debate Green", config: expect.objectContaining({ output: expect.objectContaining({ format: "portrait_9_16" }) }) })));
    expect(await screen.findByRole("button", { name: "Debate" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Created Debate and saved this clip's design");
  });

  it("closes an open tool drawer with Escape", () => {
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={vi.fn()} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Captions" }));
    expect(screen.getByRole("button", { name: "No captions" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("button", { name: "No captions" })).not.toBeInTheDocument();
  });

  it("matches the Opus AI enhance actions and opens camera scene tracking", () => {
    const onTimeline = vi.fn();
    const { rerender } = render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "AI enhance" }));
    expect(screen.getByRole("button", { name: /Remove filler words/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Speech enhancement" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].speech_enhance).toBe(true);
    fireEvent.click(screen.getByRole("switch", { name: "Auto speaker colors" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.speakerColors).toBe(true);

    rerender(<EditorToolDock activeTool="tracking" candidate={candidate} currentTime={10} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    expect(screen.getByRole("dialog", { name: "Camera scenes and tracking" })).toBeInTheDocument();
  });

  it("auto-censors profanity with reversible source-time ranges", () => {
    const rudeWords: TranscriptWord[] = [{ id: "bad", text: "fucking", start: 10.5, end: 10.9 }];
    const rudeTimeline = createDefaultTimeline(10, 13, rudeWords);
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={{ ...candidate, words: rudeWords, timeline: rudeTimeline }} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={rudeTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "AI enhance" }));
    fireEvent.click(screen.getByRole("switch", { name: "Auto censor" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].censor_ranges[0]).toMatchObject({ id: "censor-bad", start: 10.47, end: 10.93, source: "system" });
  });

  it("removes immediate repeated takes without flattening the transcript", () => {
    const repeated: TranscriptWord[] = [
      { id: "r1", text: "I", start: 10, end: 10.15 },
      { id: "r2", text: "I", start: 10.2, end: 10.35 },
      { id: "r3", text: "remember", start: 10.4, end: 10.8 },
    ];
    const repeatedTimeline = createDefaultTimeline(10, 13, repeated);
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={{ ...candidate, words: repeated, timeline: repeatedTimeline }} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={repeatedTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "AI enhance" }));
    fireEvent.click(screen.getByRole("button", { name: /Remove bad takes/ }));
    expect(onTimeline.mock.calls.at(-1)?.[0].cuts[0]).toMatchObject({ start: 10, end: 10.15 });
  });

  it("adds reversible timed emoji layers from transcript keywords", () => {
    const emojiWords: TranscriptWord[] = [{ id: "fire", text: "amazing", start: 10.5, end: 10.9 }];
    const emojiTimeline = createDefaultTimeline(10, 13, emojiWords);
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={{ ...candidate, words: emojiWords, timeline: emojiTimeline }} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={emojiTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "AI enhance" }));
    fireEvent.click(screen.getByRole("switch", { name: "AI emoji" }));
    const emoji = onTimeline.mock.calls.at(-1)?.[0].text_overlays[0];
    expect(emoji).toMatchObject({ id: "emoji-auto-fire", text: "🔥", start: 10.5 });
    expect(emoji.end).toBeCloseTo(11.7, 5);
  });

  it("applies Opus-style caption visibility, decoration, and animation controls", () => {
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Captions" }));
    fireEvent.click(screen.getByRole("button", { name: "No captions" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.enabled).toBe(false);

    fireEvent.click(screen.getByRole("tab", { name: "Font" }));
    expect(screen.getByRole("slider", { name: "Caption font size" })).toHaveAttribute("max", "160");
    expect(screen.getByRole("slider", { name: "Caption outline width" })).toHaveAttribute("max", "20");
    fireEvent.change(screen.getByRole("slider", { name: "Caption font size" }), { target: { value: "160" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.fontSize).toBe(160);
    fireEvent.change(screen.getByRole("slider", { name: "Caption outline width" }), { target: { value: "20" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.outlineWidth).toBe(20);
    fireEvent.click(screen.getByRole("button", { name: "Italic captions" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.italic).toBe(true);

    fireEvent.click(screen.getByRole("tab", { name: "Effects" }));
    fireEvent.click(screen.getByRole("button", { name: "Pop caption animation" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.animation).toBe("pop");
    fireEvent.click(screen.getByRole("button", { name: "Slide left caption animation" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style).toMatchObject({animation:"slide_left",animationDurationMs:120});

    fireEvent.change(screen.getByRole("slider", { name: "Caption animation duration" }), { target: { value: "900" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.animationDurationMs).toBe(900);

    fireEvent.click(screen.getByRole("button", { name: "One word" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.maxWordsPerCard).toBe(1);
  });

  it("passes the selected chunk to tracking even when playback is in another chunk", () => {
    const edit={...timeline,camera_scenes:[
      {id:"one",start:10,end:11.5,crop:{...timeline.crop},layout:"split_50_50" as const},
      {id:"two",start:11.5,end:13,crop:{...timeline.crop},layout:"center" as const},
    ]};
    render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={vi.fn()} selectedSceneIds={["two"]} timeline={edit} activeTool="tracking"/>);
    expect(screen.getByRole("combobox",{name:"Chunk to track"})).toHaveValue("two");
    expect(screen.getByRole("slider",{name:"Tracking selection frame"})).toHaveValue("11.5");
    expect(screen.getByRole("button",{name:"This chunk"})).toHaveAttribute("aria-pressed","true");
  });

  it("applies caption position controls to only the selected chunk", () => {
    const onTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 11.5, crop: { ...timeline.crop }, caption_position: 30 },
        { id: "two", start: 11.5, end: 13, crop: { ...timeline.crop }, caption_position: 76 },
      ],
    };
    render(<EditorToolDock candidate={{ ...candidate, timeline: sceneTimeline }} currentTime={12} onQuickAction={vi.fn()} onTimeline={onTimeline} selectedSceneIds={["two"]} timeline={sceneTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Captions" }));
    fireEvent.click(screen.getByRole("tab", { name: "Effects" }));
    expect(screen.getByText("Moves subtitles in this chunk only.")).toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Fine position" })).toHaveValue("76");
    fireEvent.change(screen.getByRole("slider", { name: "Fine position" }), { target: { value: "44" } });

    expect(onTimeline.mock.calls.at(-1)?.[0].camera_scenes).toEqual([
      expect.objectContaining({ id: "one", caption_position: 30 }),
      expect.objectContaining({ id: "two", caption_position: 44 }),
    ]);
    expect(onTimeline.mock.calls.at(-1)?.[0].captions.style.verticalPosition).toBe(72);
  });

  it("adds uploaded media at the playhead and exposes Opus transition presets", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValueOnce([{ id: "tree.png", name: "tree.png", kind: "image", asset: "C:\\media\\tree.png", url: "/api/broll/tree.png", sizeBytes: 10 }]);
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Media" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add tree.png" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ asset: "C:\\media\\tree.png", start: 11, end: 13, placement: "fullscreen" });

    fireEvent.click(screen.getByRole("button", { name: "Transitions" }));
    fireEvent.click(screen.getByRole("button", { name: "Cross zoom" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].transition).toMatchObject({ enabled: true, style: "cross_zoom" });
  });

  it("adds uploaded images at Opus' two-second default length", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValueOnce([{ id: "tree.png", name: "tree.png", kind: "image", asset: "C:\\media\\tree.png", url: "/api/broll/tree.png", sizeBytes: 10 }]);
    const onTimeline = vi.fn();
    const longTimeline = createDefaultTimeline(10, 20, words);
    render(<EditorToolDock candidate={{ ...candidate, end: 20, duration: 10, timeline: longTimeline }} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={longTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Media" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add tree.png" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ start: 11, end: 13 });
  });

  it("switches uploaded media between full screen and free canvas positioning", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValueOnce([]);
    const onTimeline = vi.fn();
    const mediaTimeline = { ...timeline, overlays: [{ id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 12, placement: "fullscreen" as const, asset_start: 0 }] };
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={mediaTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "B-Roll" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Layout C:\\media\\tree.png" }), { target: { value: "free" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ placement: "free", x: 12.5, y: 15, width: 75 });
  });

  it("selects newly added B-roll immediately so its controls are ready", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValueOnce([{ id: "tree.png", name: "tree.png", kind: "image", asset: "C:\\media\\tree.png", url: "/api/broll/tree.png", sizeBytes: 10 }]);
    const onTimeline = vi.fn();
    const onSelectedOverlayId = vi.fn();
    render(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onSelectedOverlayId={onSelectedOverlayId} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add tree.png" }));
    const addedId = onTimeline.mock.calls.at(-1)?.[0].overlays[0].id;
    expect(onSelectedOverlayId).toHaveBeenCalledWith(addedId);
  });

  it("keeps only the selected B-roll layer expanded", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValue([]);
    const onSelectedOverlayId = vi.fn();
    const brollTimeline = { ...timeline, overlays: [
      { id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 11, placement: "fullscreen" as const },
      { id: "cat", asset: "C:\\media\\cat.png", start: 11, end: 13, placement: "free" as const, x: 10, y: 15, width: 40 },
    ] };
    const view = render(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onSelectedOverlayId={onSelectedOverlayId} onTimeline={vi.fn()} selectedOverlayId="tree" timeline={brollTimeline} />);
    expect(await screen.findByRole("combobox", { name: "Layout C:\\media\\tree.png" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Layout C:\\media\\cat.png" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("cat.png"));
    expect(onSelectedOverlayId).toHaveBeenCalledWith("cat");
    view.rerender(<EditorToolDock activeTool="broll" candidate={candidate} currentTime={11} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onSelectedOverlayId={onSelectedOverlayId} onTimeline={vi.fn()} selectedOverlayId="cat" timeline={brollTimeline} />);
    expect(screen.getByRole("combobox", { name: "Layout C:\\media\\cat.png" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Layout C:\\media\\tree.png" })).not.toBeInTheDocument();
  });

  it("adds multiple independently timed text layers instead of overwriting the show tag", () => {
    const onTimeline = vi.fn();
    const view = render(<EditorToolDock candidate={candidate} currentTime={10.5} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Text" }));
    fireEvent.click(screen.getByRole("button", { name: "Add Text" }));
    const first = onTimeline.mock.calls.at(-1)?.[0];
    expect(first.text_overlays).toHaveLength(1);
    expect(first.text_overlays[0]).toMatchObject({ text: "Add Headings", start: 10.5, end: 13, x: 12.5, y: 15 });
    expect(first.tag).toBe(timeline.tag);
    view.rerender(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={first} />);
    fireEvent.click(screen.getByLabelText("Black text outline"));
    const outlined = onTimeline.mock.calls.at(-1)?.[0];
    expect(outlined.text_overlays[0].style.outlineWidth).toBe(4);
    view.rerender(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={outlined} />);
    fireEvent.change(screen.getByLabelText("Text outline thickness"), { target: { value: "8" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].text_overlays[0].style.outlineWidth).toBe(8);
    fireEvent.click(screen.getByRole("button", { name: "Move on canvas" }));
    expect(screen.queryByLabelText("Text outline thickness")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Text" }));

    view.rerender(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={first} />);
    fireEvent.click(screen.getByRole("button", { name: "Add Text" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].text_overlays).toHaveLength(2);
  });

  it("allows a sixth independently timed text layer", () => {
    const onTimeline = vi.fn();
    const fullTextTimeline = {
      ...timeline,
      text_overlays: Array.from({ length: 5 }, (_, index) => ({
        id: `text-${index}`,
        text: `Layer ${index + 1}`,
        start: 10,
        end: 13,
        x: 12.5,
        y: 15,
        style: { ...timeline.text_style! },
      })),
    };
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={fullTextTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Text" }));
    expect(screen.getByRole("button", { name: "Add Text" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Add Text" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].text_overlays).toHaveLength(6);
  });

  it("generates a local voiceover hook and attaches it to the clip start", async () => {
    vi.spyOn(api, "generateVoiceover").mockResolvedValueOnce({ id: "voice.wav", name: "voice.wav", kind: "audio", asset: "C:\\media\\voice.wav", url: "/api/broll/voice.wav", sizeBytes: 100, durationSeconds: 1.5 });
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    fireEvent.click(screen.getByRole("button", { name: "Voiceover" }));
    fireEvent.change(screen.getByRole("textbox", { name: "VOICEOVER HOOK SCRIPT" }), { target: { value: "Here is the hook." } });
    fireEvent.click(screen.getByRole("button", { name: "Generate voiceover hook" }));
    await waitFor(() => expect(onTimeline.mock.calls.at(-1)?.[0].voiceover).toMatchObject({ asset: "C:\\media\\voice.wav", start: 10, end: 11.5, volume: 1 }));
  });

  it("creates a real auto-SFX lane item at the playhead", async () => {
    vi.spyOn(api, "generateSoundEffect").mockResolvedValueOnce({ id: "pop.wav", name: "pop.wav", kind: "audio", asset: "C:\\media\\pop.wav", url: "/api/broll/pop.wav", sizeBytes: 100, durationSeconds: .28 });
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    fireEvent.click(screen.getByRole("button", { name: "Auto SFX" }));
    fireEvent.click(screen.getByRole("button", { name: "Pop" }));
    await waitFor(() => expect(onTimeline.mock.calls.at(-1)?.[0].sound_effects[0]).toMatchObject({ asset: "C:\\media\\pop.wav", start: 11, end: 11.28, volume: .55, style: "pop" }));
  });

  it("browses and applies a local royalty-free music track", async () => {
    const track = {
      id: "neon-drive", name: "Neon Drive", kind: "audio", asset: "C:\\music\\neon.wav", url: "/api/music/neon.wav",
      sizeBytes: 100, durationSeconds: 16, category: "Upbeat", mood: "Energetic pulse", bpm: 112, color: "#a95cff",
    } as const;
    vi.spyOn(api, "musicCatalog").mockResolvedValueOnce([track]);
    vi.spyOn(api, "prepareMusic").mockResolvedValueOnce(track);
    const onTimeline = vi.fn();
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    expect(await screen.findByRole("button", { name: "Use Neon Drive" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use Neon Drive" }));
    await waitFor(() => expect(onTimeline.mock.calls.at(-1)?.[0].music).toMatchObject({ asset: "C:\\music\\neon.wav", name: "Neon Drive", start: 10, end: 13, volume: .15, fade_in: .35, fade_out: .8, ducking: .55 }));
  });

  it("adds, selects, and splits multiple music segments at the playhead", async () => {
    const track = {
      id: "neon-drive", name: "Neon Drive", kind: "audio", asset: "C:\\music\\neon.wav", url: "/api/music/neon.wav",
      sizeBytes: 100, durationSeconds: 16, category: "Upbeat", mood: "Energetic pulse", bpm: 112, color: "#a95cff",
    } as const;
    vi.spyOn(api, "musicCatalog").mockResolvedValue([track]);
    vi.spyOn(api, "prepareMusic").mockResolvedValue(track);
    const onTimeline = vi.fn();
    const view = render(<EditorToolDock candidate={candidate} currentTime={10} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={timeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    fireEvent.click(await screen.findByRole("button", { name: "Use Neon Drive" }));
    await waitFor(() => expect(onTimeline).toHaveBeenCalled());
    const first = onTimeline.mock.calls.at(-1)?.[0];

    view.rerender(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={first} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Use Neon Drive" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Use Neon Drive" }));
    await waitFor(() => expect(onTimeline.mock.calls.at(-1)?.[0].music_tracks).toHaveLength(1));
    const twoSegments = onTimeline.mock.calls.at(-1)?.[0];
    expect(twoSegments.music_tracks[0]).toMatchObject({ start: 11, end: 13, asset_start: 0 });

    view.rerender(<EditorToolDock candidate={candidate} currentTime={12} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={twoSegments} />);
    expect(screen.getByRole("button", { name: "Select music segment 2 Neon Drive" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Select music segment 2 Neon Drive" }));
    fireEvent.click(screen.getByRole("button", { name: "Split music at playhead" }));
    const split = onTimeline.mock.calls.at(-1)?.[0];
    expect(split.music_tracks).toHaveLength(2);
    expect(split.music_tracks[0]).toMatchObject({ start: 11, end: 12, asset_start: 0, fade_out: 0 });
    expect(split.music_tracks[1]).toMatchObject({ start: 12, end: 13, asset_start: 1, fade_in: 0 });
  });

  it("exposes speech-aware music ducking as a reversible mixer control", async () => {
    vi.spyOn(api, "musicCatalog").mockResolvedValueOnce([]);
    const onTimeline = vi.fn();
    const musicTimeline = {
      ...timeline,
      music: { asset: "C:\\music\\theme.wav", name: "Theme", start: 10, end: 13, asset_start: 0, volume: .2, ducking: .55 },
    };
    render(<EditorToolDock candidate={candidate} currentTime={11} onQuickAction={vi.fn()} onTimeline={onTimeline} timeline={musicTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Audio" }));
    expect(screen.getByRole("switch", { name: "Auto ducking" })).toBeChecked();
    expect(screen.getByRole("slider", { name: "Music duck amount" })).toHaveValue("0.55");
    fireEvent.click(screen.getByRole("switch", { name: "Auto ducking" }));
    expect(onTimeline.mock.calls.at(-1)?.[0].music.ducking).toBe(0);
  });

  it("collapses the timeline while keeping the transport controls", () => {
    const onTogglePlay = vi.fn();
    const onExtendClip = vi.fn();
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={onExtendClip} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={onTogglePlay} playing={false} timeline={timeline} />);
    expect(screen.getByRole("button", { name: "Drag clip start" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Drag clip end" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Snap Editing" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Select all chunks by view")).toBeInTheDocument();
    const zoom = screen.getByRole("slider", { name: "Timeline zoom" });
    fireEvent.change(zoom, { target: { value: "1" } });
    // Adaptive frame-level max zoom expands canvas well past 100% and shows frame-accurate labels
    const canvasWidth = parseFloat((container.querySelector(".timeline-canvas") as HTMLElement).style.width);
    expect(canvasWidth).toBeGreaterThan(200);
    expect(zoom.getAttribute("aria-valuetext")).toMatch(/× zoom$/);
    expect(screen.getByRole("button", { name: "Zoom timeline in" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Zoom timeline out" }));
    expect(zoom).toHaveValue("0.9");
    fireEvent.click(screen.getByRole("button", { name: "Extend clip before" }));
    expect(onExtendClip).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(onTogglePlay).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Hide timeline" }));
    expect(screen.getByRole("button", { name: "Show timeline" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Drag clip start" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play" })).toBeInTheDocument();
  });

  it("trims the clip start by the distance dragged, however many times the pointer moves", async () => {
    // The live preview re-lays the track from the new start on every move.
    // Reading the pointer against that moving track made the start run away.
    const commit = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 300, height: 100, right: 300, bottom: 100, toJSON: () => ({}) });
    const nextFrame = () => act(async () => { await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve())); });
    function LiveEditor() {
      const [edit, setEdit] = useState(timeline);
      return <EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={commit} onExtendClip={vi.fn()} onPreviewTimeline={setEdit} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={edit} />;
    }
    render(<LiveEditor />);
    const handle = () => screen.getByRole("button", { name: "Drag clip start" });
    fireEvent.pointerDown(handle(), { button: 0, clientX: 0, pointerId: 7 });
    // 300 px shows the 3 s clip, so 40 px is 0.4 s (clear of the word edges
    // at 10.3 and 10.5 that Snap Editing would pull to).
    for (const clientX of [40, 41, 40, 41, 40]) {
      fireEvent.pointerMove(handle(), { clientX, pointerId: 7 });
      await nextFrame();
    }
    fireEvent.pointerUp(handle(), { clientX: 40, pointerId: 7 });
    expect(commit).toHaveBeenCalledOnce();
    expect(commit.mock.calls[0][0].clip_start).toBeCloseTo(10.4, 2);
    expect(commit.mock.calls[0][0].clip_end).toBe(13);
    geometry.mockRestore();
  });

  it("opens long clips fitted to the complete finished edit", () => {
    const longTimeline = createDefaultTimeline(0, 80, []);
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, id: "long-clip", start: 0, end: 80, duration: 80, timeline: longTimeline }} currentTime={0} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={longTimeline} />);

    expect(screen.getByRole("slider", { name: "Timeline zoom" })).toHaveValue("0");
    expect(container.querySelector(".timeline-canvas")).toHaveStyle({ width: "100%" });
  });

  it("keeps the point under the cursor anchored during Ctrl-wheel zoom", () => {
    let frame: FrameRequestCallback | undefined;
    const requestFrame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { frame = callback; return 44; });
    const cancelFrame = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={timeline} />);
    const viewport = container.querySelector(".timeline-scroll-viewport") as HTMLDivElement;
    let scrollWidth = 400;
    Object.defineProperty(viewport, "clientWidth", { configurable: true, value: 100 });
    Object.defineProperty(viewport, "scrollWidth", { configurable: true, get: () => scrollWidth });
    viewport.scrollLeft = 100;
    viewport.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 200, right: 100, bottom: 200, toJSON: () => ({}) }));

    fireEvent.wheel(viewport, { clientX: 50, ctrlKey: true, deltaY: -100 });
    expect(screen.getByRole("slider", { name: "Timeline zoom" })).toHaveValue("0.1");
    scrollWidth = 700;
    act(() => frame?.(0));
    expect(viewport.scrollLeft).toBeCloseTo(212.5);
    requestFrame.mockRestore();
    cancelFrame.mockRestore();
  });

  it("shows Opus-style minor ruler marks between labelled timecodes", () => {
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={timeline} />);
    const labels = container.querySelectorAll(".timeline-ruler > span");
    const minorMarks = container.querySelectorAll(".timeline-ruler > i.minor");
    expect(labels.length).toBeGreaterThan(1);
    expect(minorMarks.length).toBeGreaterThan(labels.length);
  });

  it("shows camera cuts as selectable scenes and splits only at the playhead", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10.75} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);

    expect(screen.getByRole("button", { name: /Clip chunk 1, Fill/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clip chunk 2, Fill/ })).toBeInTheDocument();
    expect(screen.getByText(/drag header to move/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Clip chunks").querySelectorAll(".clip-chunk-filmstrip-frame")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Split" }));
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes).toHaveLength(3);
  });

  it("moves an existing chunk boundary to the final frame instead of rejecting the cut", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, sourceFps: 30 }} currentTime={11.5 - (1 / 30)} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);

    const split = screen.getByRole("button", { name: "Split" });
    expect(split).toBeEnabled();
    fireEvent.click(split);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes).toHaveLength(2);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes[0].end).toBeCloseTo(11.5 - (1 / 30), 5);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes[1].start).toBeCloseTo(11.5 - (1 / 30), 5);
  });

  it("corrects an automatic chunk boundary when the real camera change is less than a frame away", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, sourceFps: 30 }} currentTime={11.51} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);

    const split = screen.getByRole("button", { name: "Split" });
    expect(split).toBeEnabled();
    fireEvent.click(split);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes).toHaveLength(2);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes[0].end).toBe(11.51);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes[1].start).toBe(11.51);
  });

  it("selects a camera scene from its full timeline block on pointer down", () => {
    const onSeek = vi.fn();
    const onSelectCamera = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onSelectCamera={onSelectCamera} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const scene = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    expect(scene).toHaveAttribute("aria-pressed", "false");
    fireEvent.pointerDown(scene, { button: 0, clientX: 42, pointerId: 51 });
    // Pointer-up bubbles through the timeline. It must not turn this exact
    // scene-start selection into a second, click-position seek.
    fireEvent.pointerUp(scene, { clientX: 88, pointerId: 51 });
    expect(onSelectCamera).toHaveBeenCalledTimes(1);
    expect(onSeek).toHaveBeenCalledTimes(1);
    expect(onSeek).toHaveBeenCalledWith(11.501);
  });

  it("opens the selected scene's reframe by double-clicking its timeline block", () => {
    const onReframeScene = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onReframeScene={onReframeScene} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);

    fireEvent.doubleClick(screen.getByRole("button", { name: /Clip chunk 2, Fill/ }));

    expect(onReframeScene).toHaveBeenCalledTimes(1);
  });

  it("shift-selects scenes and batch changes their layout from the right-click menu", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1.2 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1.4 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const second = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    fireEvent.pointerDown(first, { button: 0, pointerId: 1 });
    fireEvent.pointerDown(second, { button: 0, pointerId: 2, shiftKey: true });
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(second).toHaveAttribute("aria-pressed", "true");
    fireEvent.contextMenu(second, { clientX: 100, clientY: 100 });
    expect(screen.getByRole("menu", { name: "Change layout for 2 chunks" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: /Split/ }));
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "scene-one", layout: "split_50_50", crop: sceneTimeline.camera_scenes[0].crop }),
        expect.objectContaining({ id: "scene-two", layout: "split_50_50", crop: sceneTimeline.camera_scenes[1].crop }),
        expect.not.objectContaining({ layout: "split_50_50" }),
      ],
    }), sceneTimeline);
  });

  it("supports Command/Ctrl multi-selection and drag-highlighting across scenes", () => {
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const second = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    const third = screen.getByRole("button", { name: /Clip chunk 3, Fill/ });
    fireEvent.pointerDown(first, { button: 0, pointerId: 61 });
    fireEvent.pointerDown(second, { button: 0, ctrlKey: true, pointerId: 62 });
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(second).toHaveAttribute("aria-pressed", "true");

    const strip = first.parentElement as HTMLElement;
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 300, height: 72, right: 300, bottom: 72, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();
    first.hasPointerCapture = vi.fn(() => true);
    first.releasePointerCapture = vi.fn();
    fireEvent.pointerDown(first, { button: 0, clientX: 10, ctrlKey: true, pointerId: 63 });
    fireEvent.pointerMove(first, { clientX: 220, pointerId: 63 });
    expect(strip.querySelector(".scene-selection-marquee")).not.toBeNull();
    expect([first, second, third].every((item) => item.getAttribute("aria-pressed") === "true")).toBe(true);
    fireEvent.pointerUp(first, { clientX: 220, pointerId: 63 });
    expect(strip.querySelector(".scene-selection-marquee")).toBeNull();
  });

  it("drag-selects several chunks with the visible selection tool", () => {
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const selectTool = screen.getByRole("button", { name: "Box select chunks" });
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const second = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    const third = screen.getByRole("button", { name: /Clip chunk 3, Fill/ });
    const strip = screen.getByLabelText("Clip chunks");
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 300, height: 94, right: 300, bottom: 94, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();

    fireEvent.click(selectTool);
    expect(selectTool).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Drag a box over the chunks")).toBeInTheDocument();
    fireEvent.pointerDown(first, { button: 0, clientX: 10, pointerId: 64 });
    fireEvent.pointerMove(first, { clientX: 220, pointerId: 64 });
    expect([first, second, third].every((item) => item.getAttribute("aria-pressed") === "true")).toBe(true);
    fireEvent.pointerUp(first, { clientX: 220, pointerId: 64 });

    expect(selectTool).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText("3 selected")).toBeInTheDocument();
    expect(screen.getByText("Move, frame or join together")).toBeInTheDocument();
  });

  it("selects every chunk with the same Fill, Split, or Fit view in one click", () => {
    const onSeek = vi.fn();
    const onSelectCamera = vi.fn();
    const onSelectedSceneIdsChange = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "fill-one", start: 10, end: 10.75, crop: { x: .2, y: .5, zoom: 1 }, layout: "center" as const },
        { id: "split-one", start: 10.75, end: 11.5, crop: { x: .5, y: .5, zoom: 1 }, layout: "split_50_50" as const },
        { id: "fill-two", start: 11.5, end: 12.25, crop: { x: .8, y: .5, zoom: 1 }, layout: "center" as const },
        { id: "fit-one", start: 12.25, end: 13, crop: { x: .5, y: .5, zoom: 1 }, layout: "background" as const },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onSelectCamera={onSelectCamera} onSelectedSceneIdsChange={onSelectedSceneIdsChange} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);

    expect(screen.getByLabelText("Select all chunks by view")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Select all Split chunks (1)" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Select all Fit chunks (1)" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Select all Fill chunks (2)" }));

    expect(onSelectedSceneIdsChange).toHaveBeenLastCalledWith(["fill-one", "fill-two"]);
    expect(screen.getByRole("button", { name: /Clip chunk 1, Fill/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Clip chunk 2, Split/ })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: /Clip chunk 3, Fill/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    expect(onSeek).toHaveBeenCalledWith(10.001);
    expect(onSelectCamera).toHaveBeenCalledOnce();
  });

  it("draws a selection box directly across chunk thumbnails without enabling a tool", () => {
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const second = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    const third = screen.getByRole("button", { name: /Clip chunk 3, Fill/ });
    const strip = screen.getByLabelText("Clip chunks");
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 100, left: 0, top: 100, width: 300, height: 94, right: 300, bottom: 194, toJSON: () => ({}) }));
    first.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 100, left: 0, top: 100, width: 100, height: 94, right: 100, bottom: 194, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();

    fireEvent.pointerDown(first, { button: 0, clientX: 10, clientY: 150, pointerId: 65 });
    fireEvent.pointerMove(first, { clientX: 220, clientY: 180, pointerId: 65 });

    expect(strip.querySelector(".scene-selection-marquee")).not.toBeNull();
    expect(strip.querySelector(".scene-selection-marquee")).toHaveStyle({ top: "50px", height: "30px" });
    expect([first, second, third].every((item) => item.getAttribute("aria-pressed") === "true")).toBe(true);
    fireEvent.pointerUp(first, { clientX: 220, clientY: 150, pointerId: 65 });
    expect(strip.querySelector(".scene-selection-marquee")).toBeNull();
    expect(screen.getByText("3 selected")).toBeInTheDocument();
  });

  it("starts box selection from empty timeline space when the tool is active", () => {
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const selectTool = screen.getByRole("button", { name: "Box select chunks" });
    const track = screen.getByLabelText("Clip chunks").parentElement as HTMLElement;
    const strip = screen.getByLabelText("Clip chunks");
    const chunks = screen.getAllByRole("button", { name: /Clip chunk \d, Fill/ });
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 100, left: 0, top: 100, width: 300, height: 22, right: 300, bottom: 122, toJSON: () => ({}) }));
    track.setPointerCapture = vi.fn();

    fireEvent.click(selectTool);
    fireEvent.pointerDown(track, { button: 0, clientX: 5, clientY: 180, pointerId: 66 });
    fireEvent.pointerMove(track, { clientX: 205, clientY: 115, pointerId: 66 });

    expect(strip.querySelector(".scene-selection-marquee")).not.toBeNull();
    expect(chunks.every((item) => item.getAttribute("aria-pressed") === "true")).toBe(true);
    fireEvent.pointerUp(track, { clientX: 205, clientY: 115, pointerId: 66 });
    expect(screen.getByText("3 selected")).toBeInTheDocument();
  });

  it("deletes selected video scenes with Backspace-style reversible cuts", () => {
    const onCommitTimeline = vi.fn();
    const onSeek = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    fireEvent.pointerDown(screen.getByRole("button", { name: /Clip chunk 1, Fill/ }), { button: 0, pointerId: 71 });
    fireEvent.pointerDown(screen.getByRole("button", { name: /Clip chunk 2, Fill/ }), { button: 0, metaKey: true, pointerId: 72 });
    expect(screen.getByRole("button", { name: "Delete selected chunks" })).toBeEnabled();
    fireEvent.keyDown(window, { key: "Backspace" });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      cuts: [expect.objectContaining({ start: 10, end: 12 })],
    }), sceneTimeline);
    expect(onSeek).toHaveBeenLastCalledWith(12.001);
  });

  it("drags a scene to a new finished-video position without changing its source framing", () => {
    const onCommitTimeline = vi.fn();
    const onSeek = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1.2 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1.4 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const strip = screen.getByLabelText("Clip chunks");
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 300, height: 72, right: 300, bottom: 72, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();
    fireEvent.pointerDown(first, { button: 0, clientX: 10, pointerId: 84 });
    fireEvent.pointerMove(window, { clientX: 290, pointerId: 84 });
    expect(first).toHaveClass("is-dragging");
    expect(first).toHaveStyle({ transform: "translate3d(280px, -2px, 0)" });
    // Releasing on the chunk itself must commit the move even when the browser
    // does not forward the captured pointerup to the window.
    fireEvent.pointerUp(first, { clientX: 290, pointerId: 84 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({ scene_order: ["scene-two", "scene-three", "scene-one"] }), sceneTimeline);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes).toEqual(sceneTimeline.camera_scenes);
    expect(onSeek).toHaveBeenCalledWith(10.001);
  });

  it("moves a multi-selected chunk group together and keeps the group selected", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1.2 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1.4 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const second = screen.getByRole("button", { name: /Clip chunk 2, Fill/ });
    const strip = screen.getByLabelText("Clip chunks");
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 300, height: 94, right: 300, bottom: 94, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();
    second.setPointerCapture = vi.fn();

    fireEvent.pointerDown(first, { button: 0, clientX: 10, pointerId: 86 });
    fireEvent.pointerUp(first, { clientX: 10, pointerId: 86 });
    fireEvent.pointerDown(second, { button: 0, clientX: 110, ctrlKey: true, pointerId: 87 });
    fireEvent.pointerUp(second, { clientX: 110, pointerId: 87 });
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(second).toHaveAttribute("aria-pressed", "true");

    fireEvent.pointerDown(first, { button: 0, clientX: 10, pointerId: 88 });
    fireEvent.pointerMove(window, { clientX: 290, pointerId: 88 });
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(second).toHaveAttribute("aria-pressed", "true");
    expect(first).toHaveClass("is-dragging");
    expect(second).toHaveClass("is-dragging");
    fireEvent.pointerUp(first, { clientX: 290, pointerId: 88 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({ scene_order: ["scene-three", "scene-one", "scene-two"] }), sceneTimeline);
    expect(screen.getByText("2 selected")).toBeInTheDocument();
  });

  it("splits a receiving chunk so the dropped footage lands at the exact timeline point", () => {
    const onCommitTimeline = vi.fn();
    const exactDropTimeline = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "scene-one", start: 0, end: 1, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 1, end: 2, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-three", start: 2, end: 6, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, start: 0, end: 6, duration: 6, timeline: exactDropTimeline }} currentTime={0} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={exactDropTimeline} />);
    const first = screen.getByRole("button", { name: /Clip chunk 1, Fill/ });
    const strip = screen.getByLabelText("Clip chunks");
    strip.getBoundingClientRect = vi.fn(() => ({ x: 0, y: 0, left: 0, top: 0, width: 600, height: 94, right: 600, bottom: 94, toJSON: () => ({}) }));
    first.setPointerCapture = vi.fn();

    fireEvent.pointerDown(first, { button: 0, clientX: 50, pointerId: 85 });
    fireEvent.pointerMove(window, { clientX: 450, pointerId: 85 });
    expect(strip.querySelector(".clip-chunk-drop-marker")).toHaveStyle({ left: "75%" });
    fireEvent.pointerUp(first, { clientX: 450, pointerId: 85 });

    const committed = onCommitTimeline.mock.calls[0][0];
    expect(committed.camera_scenes).toEqual([
      exactDropTimeline.camera_scenes[0],
      exactDropTimeline.camera_scenes[1],
      expect.objectContaining({ id: "scene-three", start: 2, end: 4.5 }),
      expect.objectContaining({ id: "scene-4500", start: 4.5, end: 6 }),
    ]);
    expect(committed.scene_order).toEqual(["scene-two", "scene-three", "scene-one", "scene-4500"]);
  });

  it("keeps a whole-clip brand layer spanning the full timeline after chunks are reordered", () => {
    const reorderedTimeline = {
      ...timeline,
      tag: "Interviews",
      tag_start: 10,
      tag_end: 13,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11, end: 13, crop: { x: .8, y: .5, zoom: 1 } },
      ],
      scene_order: ["scene-two", "scene-one"],
    };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: reorderedTimeline }} currentTime={11} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={reorderedTimeline} />);

    expect(screen.getByRole("button", { name: "Brand Interviews" })).toHaveStyle({ left: "0%", width: "100%" });
  });

  it("drags a camera cut without changing either scene's framing", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, crop: { x: .3, y: .5, zoom: 1 }, layout: "center" as const },
        { id: "scene-two", start: 11.5, end: 13, crop: { x: .7, y: .5, zoom: 1.4 }, layout: "split_50_50" as const, secondary_crop: { x: .85, y: .45, zoom: 1.2 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={sceneTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Snap Editing" }));
    const boundary = screen.getByRole("button", { name: "Move cut between chunk 1 and chunk 2" });
    fireEvent.pointerDown(boundary, { button: 0, clientX: 50, pointerId: 81 });
    fireEvent.pointerMove(window, { clientX: 60, pointerId: 81 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    fireEvent.pointerUp(window, { clientX: 60, pointerId: 81 });

    const preview = onPreviewTimeline.mock.calls.at(-1)?.[0];
    expect(preview.camera_scenes[0].end).toBeCloseTo(11.8, 2);
    expect(preview.camera_scenes[1].start).toBeCloseTo(11.8, 2);
    expect(preview.camera_scenes[0]).toMatchObject({ crop: sceneTimeline.camera_scenes[0].crop, layout: "center" });
    expect(preview.camera_scenes[1]).toMatchObject({ crop: sceneTimeline.camera_scenes[1].crop, layout: "split_50_50", secondary_crop: sceneTimeline.camera_scenes[1].secondary_crop });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].camera_scenes[1].start).toBeCloseTo(11.8, 2);
    geometry.mockRestore();
  });

  it("numbers only finished-video scenes and hides camera handles across a removed range", () => {
    const cutTimeline = {
      ...createDefaultTimeline(10, 14, words),
      cuts: [{ id: "removed-middle", start: 11, end: 12 }],
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "scene-hidden", start: 11, end: 12, crop: { x: .4, y: .5, zoom: 1 } },
        { id: "scene-three", start: 12, end: 13, crop: { x: .6, y: .5, zoom: 1 } },
        { id: "scene-four", start: 13, end: 14, crop: { x: .8, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={cutTimeline} />);

    expect(screen.getByRole("button", { name: /Clip chunk 1, Fill/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clip chunk 2, Fill/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clip chunk 3, Fill/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Scene 4, Fill/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Move cut between chunk 1 and chunk 2" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Move cut between chunk 2 and chunk 3" })).toBeInTheDocument();
  });

  it("moves an added B-roll block directly on the timeline", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const mediaTimeline = { ...timeline, overlays: [{ id: "tree", asset: "C:\\tree.png", start: 10, end: 11, placement: "fullscreen" as const }] };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={mediaTimeline} />);
    const block = screen.getByRole("button", { name: "B-roll tree.png" });
    fireEvent.pointerDown(block, { button: 0, clientX: 50, pointerId: 4 });
    fireEvent.pointerMove(window, { clientX: 80, pointerId: 4 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    fireEvent.pointerUp(window, { clientX: 80, pointerId: 4 });
    expect(onPreviewTimeline.mock.calls.at(-1)?.[0].overlays[0].start).toBeCloseTo(10.9, 1);
    expect(onCommitTimeline).toHaveBeenCalledOnce();
    geometry.mockRestore();
  });

  it("batches dense timeline-layer movement to one visual update per frame", () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    let scheduledFrame: FrameRequestCallback | undefined;
    const requestFrame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { scheduledFrame = callback; return 77; });
    const cancelFrame = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const mediaTimeline = { ...timeline, overlays: [{ id: "tree", asset: "C:\\tree.png", start: 10, end: 11, placement: "fullscreen" as const }] };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={mediaTimeline} />);
    const block = screen.getByRole("button", { name: "B-roll tree.png" });
    fireEvent.pointerDown(block, { button: 0, clientX: 50, pointerId: 91 });
    fireEvent.pointerMove(block, { clientX: 60, pointerId: 91 });
    fireEvent.pointerMove(block, { clientX: 70, pointerId: 91 });
    fireEvent.pointerMove(block, { clientX: 80, pointerId: 91 });

    expect(onPreviewTimeline).not.toHaveBeenCalled();
    scheduledFrame?.(16);
    expect(onPreviewTimeline).toHaveBeenCalledOnce();
    expect(onPreviewTimeline.mock.calls[0][0].overlays[0].start).toBeCloseTo(10.9, 1);
    fireEvent.pointerUp(block, { clientX: 80, pointerId: 91 });
    expect(onCommitTimeline).toHaveBeenCalledOnce();
    requestFrame.mockRestore();
    cancelFrame.mockRestore();
    geometry.mockRestore();
  });

  it("keeps the real audio position when its left trim handle moves", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const musicTimeline = {
      ...timeline,
      music: { asset: "C:\\music.wav", name: "Music", start: 10, end: 13, asset_start: 2, volume: .2 },
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={musicTimeline} />);

    const handle = screen.getByLabelText("Trim music start");
    fireEvent.pointerDown(handle, { button: 0, clientX: 0, pointerId: 6 });
    fireEvent.pointerMove(handle, { clientX: 33.33, pointerId: 6 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    fireEvent.pointerUp(handle, { clientX: 33.33, pointerId: 6 });

    expect(onPreviewTimeline.mock.calls.at(-1)?.[0].music).toMatchObject({ start: 11, asset_start: 3 });
    expect(onCommitTimeline).toHaveBeenCalledOnce();
    geometry.mockRestore();
  });

  it("trims an additional music segment without changing the first one", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const musicTimeline = {
      ...timeline,
      music: { asset: "C:\\intro.wav", name: "Intro", start: 10, end: 11, asset_start: 0, volume: .2 },
      music_tracks: [{ id: "ending", asset: "C:\\ending.wav", name: "Ending", start: 11, end: 13, asset_start: 2, volume: .3 }],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={11} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={musicTimeline} />);
    const handle = screen.getByLabelText("Trim music segment 2 start");
    fireEvent.pointerDown(handle, { button: 0, clientX: 33.33, pointerId: 26 });
    fireEvent.pointerMove(handle, { clientX: 50, pointerId: 26 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    fireEvent.pointerUp(handle, { clientX: 50, pointerId: 26 });
    expect(onPreviewTimeline.mock.calls.at(-1)?.[0].music).toEqual(musicTimeline.music);
    expect(onPreviewTimeline.mock.calls.at(-1)?.[0].music_tracks[0]).toMatchObject({ start: 11.5, asset_start: 2.5 });
    expect(onCommitTimeline).toHaveBeenCalledOnce();
    geometry.mockRestore();
  });

  it("selects a soundtrack block from the timeline and exposes the same segment in Audio", async () => {
    vi.spyOn(api, "editorMedia").mockResolvedValueOnce([]);
    vi.spyOn(api, "musicCatalog").mockResolvedValueOnce([]);
    const onSelectMusic = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const musicTimeline = {
      ...timeline,
      music: { asset: "C:\\intro.wav", name: "Intro", start: 10, end: 11, asset_start: 0, volume: .2 },
      music_tracks: [{ id: "ending", asset: "C:\\ending.wav", name: "Ending", start: 11, end: 13, asset_start: 0, volume: .3 }],
    };
    const view = render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectMusic={onSelectMusic} onTogglePlay={vi.fn()} playing={false} selectedMusicId="ending" timeline={musicTimeline} />);
    const endingBlock = screen.getByRole("button", { name: "Music segment 2 Ending" });
    expect(endingBlock).toHaveAttribute("aria-pressed", "true");
    fireEvent.pointerDown(endingBlock, { button: 0, clientX: 50, pointerId: 31 });
    fireEvent.pointerUp(endingBlock, { clientX: 50, pointerId: 31 });
    expect(onSelectMusic).toHaveBeenCalledWith("ending");

    view.unmount();
    render(<EditorToolDock activeTool="audio" candidate={candidate} currentTime={12} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onSelectedMusicId={vi.fn()} onTimeline={vi.fn()} selectedMusicId="ending" timeline={musicTimeline} />);
    expect(screen.getByRole("button", { name: "Select music segment 2 Ending" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("SELECTED MUSIC · 2 OF 2")).toBeInTheDocument();
    geometry.mockRestore();
  });

  it("selects text and B-roll blocks from the timeline like editable Opus objects", () => {
    const onSelectLayer = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const layeredTimeline = {
      ...timeline,
      text_overlays: [{ id: "headline", text: "Headline", start: 10, end: 11.5, x: 15, y: 20, style: { fontFamily: "Impact", fontSize: 64, fontWeight: 900, italic: false, underline: false, color: "#ffffff", backgroundColor: "#000000", backgroundEnabled: false, borderRadius: 10, width: 75, align: "center" as const } }],
      overlays: [{ id: "tree", asset: "C:\\tree.png", start: 11.5, end: 13, placement: "fullscreen" as const }],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectLayer={onSelectLayer} onTogglePlay={vi.fn()} playing={false} selectedOverlayId="tree" selectedTextId="headline" timeline={layeredTimeline} />);
    const text = screen.getByRole("button", { name: "Text Headline" });
    const broll = screen.getByRole("button", { name: "B-roll tree.png" });
    expect(text).toHaveAttribute("aria-pressed", "true");
    expect(broll).toHaveAttribute("aria-pressed", "true");
    fireEvent.pointerDown(text, { button: 0, clientX: 10, pointerId: 41 }); fireEvent.pointerUp(text, { clientX: 10, pointerId: 41 });
    fireEvent.pointerDown(broll, { button: 0, clientX: 60, pointerId: 42 }); fireEvent.pointerUp(broll, { clientX: 60, pointerId: 42 });
    expect(onSelectLayer).toHaveBeenNthCalledWith(1, "text", "headline");
    expect(onSelectLayer).toHaveBeenNthCalledWith(2, "overlay", "tree");
    geometry.mockRestore();
  });

  it("shows the persistent show brand as a full-width selectable and resizable block", () => {
    const onSelectTag = vi.fn();
    const onSeek = vi.fn();
    const brandedTimeline = { ...timeline, tag: "Episode 12" };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: brandedTimeline }} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onSelectTag={onSelectTag} onTogglePlay={vi.fn()} playing={false} tagSelected timeline={brandedTimeline} />);

    const brand = screen.getByRole("button", { name: "Brand Episode 12" });
    expect(brand).toHaveAttribute("aria-pressed", "true");
    expect(brand).toHaveTextContent("Episode 12");
    expect(brand).toHaveStyle({ left: "0%", width: "100%" });
    expect(screen.getByLabelText("Trim brand start")).toBeInTheDocument();
    expect(screen.getByLabelText("Trim brand end")).toBeInTheDocument();
    fireEvent.pointerDown(brand, { button: 0, clientX: 50, pointerId: 77 });
    fireEvent.pointerUp(brand, { clientX: 50, pointerId: 77 });
    expect(onSelectTag).toHaveBeenCalledOnce();
    expect(onSeek).not.toHaveBeenCalled();
  });

  it("resizes brand timing from either timeline edge", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const brandedTimeline = { ...timeline, tag: "Episode 12", tag_start: 10, tag_end: 13 };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: brandedTimeline }} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={brandedTimeline} />);

    const handle = screen.getByLabelText("Trim brand start");
    fireEvent.pointerDown(handle, { button: 0, clientX: 0, pointerId: 78 });
    fireEvent.pointerMove(handle, { clientX: 33.33, pointerId: 78 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    fireEvent.pointerUp(handle, { clientX: 33.33, pointerId: 78 });

    expect(onPreviewTimeline.mock.calls.at(-1)?.[0]).toMatchObject({ tag_start: 11, tag_end: 13 });
    expect(onCommitTimeline).toHaveBeenCalledOnce();
    geometry.mockRestore();
  });

  it("stacks every overlapping asset on its own row and keeps extra rows available", () => {
    const layeredTimeline = {
      ...timeline,
      tag: "Episode 12",
      tag_start: 12,
      tag_end: 13,
      text_overlays: [{ id: "headline", text: "Headline", start: 10, end: 13, x: 15, y: 20, style: { ...timeline.text_style! } }],
      overlays: [
        { id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 13, placement: "fullscreen" as const },
        { id: "cat", asset: "C:\\media\\cat.png", start: 10, end: 13, placement: "fullscreen" as const },
      ],
    };
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: layeredTimeline }} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={layeredTimeline} />);

    const media = screen.getByLabelText("Added media");
    expect(media).toHaveAttribute("data-row-count", "4");
    expect(screen.getByRole("button", { name: "Brand Episode 12" })).toHaveAttribute("data-lane-row", "0");
    expect(screen.getByRole("button", { name: "Text Headline" })).toHaveAttribute("data-lane-row", "1");
    expect([
      screen.getByRole("button", { name: "B-roll tree.png" }).getAttribute("data-lane-row"),
      screen.getByRole("button", { name: "B-roll cat.png" }).getAttribute("data-lane-row"),
    ].sort()).toEqual(["2", "3"]);
    expect(container.querySelector(".asset-lane-spacer")).toHaveStyle({ height: "120px" });
    expect(container.querySelector(".timeline-panel")).toHaveClass("asset-rows-3");
  });

  it("shows only the clean finished filmstrip without removed-range seams", () => {
    const cutTimeline = {
      ...createDefaultTimeline(10, 20, words),
      cuts: [{ id: "removed", start: 12, end: 14 }],
    };
    const { container } = render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, start: 10, end: 20, duration: 10, timeline: cutTimeline }} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={vi.fn()} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={cutTimeline} />);

    expect(container.querySelector(".filmstrip-track")).toBeInTheDocument();
    expect(container.querySelector(".edit-seam")).not.toBeInTheDocument();
    expect(screen.getByText("0:00")).toBeInTheDocument();
    expect(screen.queryByText("0:10")).not.toBeInTheDocument();
  });

  it("deletes the selected timeline layer and promotes the next music segment", () => {
    const onCommitTimeline = vi.fn();
    const onSelectMusic = vi.fn();
    const layeredTimeline = {
      ...timeline,
      music: { asset: "C:\\intro.wav", name: "Intro", start: 10, end: 11, asset_start: 0, volume: .2 },
      music_tracks: [{ id: "ending", asset: "C:\\ending.wav", name: "Ending", start: 11, end: 13, asset_start: 1, volume: .3 }],
    };
    const view = render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectMusic={onSelectMusic} onTogglePlay={vi.fn()} playing={false} selectedItemKind="music" selectedMusicId="primary" timeline={layeredTimeline} />);
    fireEvent.keyDown(window, { key: "Delete" });
    const promoted = onCommitTimeline.mock.calls.at(-1)?.[0];
    expect(promoted.music).toMatchObject({ asset: "C:\\ending.wav", asset_start: 1, volume: .3 });
    expect(promoted.music).not.toHaveProperty("id");
    expect(promoted.music_tracks).toEqual([]);
    expect(onSelectMusic).toHaveBeenCalledWith("primary");

    view.rerender(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={10} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectLayer={vi.fn()} onTogglePlay={vi.fn()} playing={false} selectedItemKind="overlay" selectedOverlayId="tree" timeline={{ ...timeline, overlays: [{ id: "tree", asset: "C:\\tree.png", start: 10, end: 12, placement: "fullscreen" }] }} />);
    fireEvent.keyDown(window, { key: "Backspace" });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].overlays).toEqual([]);
  });

  it("deletes a selected brand asset instead of the camera chunk underneath it", () => {
    const onCommitTimeline = vi.fn();
    const onSelectTag = vi.fn();
    const brandedTimeline = {
      ...timeline,
      tag: "Episode 12",
      tag_start: 10,
      tag_end: 13,
      tag_position: { x: 4, y: 12 },
      camera_scenes: [
        { id: "scene-one", start: 10, end: 11.5, layout: "center" as const, source: "manual" as const, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "scene-two", start: 11.5, end: 13, layout: "center" as const, source: "manual" as const, crop: { x: .5, y: .5, zoom: 1 } },
      ],
    };
    render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: brandedTimeline }} currentTime={10.5} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectTag={onSelectTag} onTogglePlay={vi.fn()} playing={false} selectedItemKind="tag" selectedSceneIds={["scene-one"]} tagSelected timeline={brandedTimeline} />);

    fireEvent.keyDown(window, { key: "Delete" });

    const updated = onCommitTimeline.mock.calls.at(-1)?.[0];
    expect(updated).not.toHaveProperty("tag");
    expect(updated).not.toHaveProperty("tag_start");
    expect(updated).not.toHaveProperty("tag_end");
    expect(updated).not.toHaveProperty("tag_position");
    expect(updated.cuts).toEqual([]);
    expect(onSelectTag).toHaveBeenCalledWith(false);
  });

  describe("the join button", () => {
    const four = {
      ...timeline,
      camera_scenes: ["one", "two", "three", "four"].map((id, index) => ({
        id: `scene-${id}`, start: 10 + index * .75, end: 10.75 + index * .75, layout: "center" as const, source: "manual" as const, crop: { x: .2 + index * .2, y: .5, zoom: 1 },
      })),
    };
    const show = (selectedSceneIds: string[], currentTime = 10.2) => {
      const onCommitTimeline = vi.fn();
      const onSelectedSceneIdsChange = vi.fn();
      render(<EditorTimeline activeBoundary="start" candidate={{ ...candidate, timeline: four }} currentTime={currentTime} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={vi.fn()} onSelectedSceneIdsChange={onSelectedSceneIdsChange} onTogglePlay={vi.fn()} playing={false} selectedSceneIds={selectedSceneIds} timeline={four} />);
      return { onCommitTimeline, onSelectedSceneIdsChange };
    };

    it("joins all the highlighted chunks and leaves the joined chunk highlighted", () => {
      const { onCommitTimeline, onSelectedSceneIdsChange } = show(["scene-two", "scene-three", "scene-four"]);
      fireEvent.click(screen.getByRole("button", { name: "Join 3 highlighted chunks" }));

      const updated = onCommitTimeline.mock.calls.at(-1)?.[0];
      expect(updated.camera_scenes.map((scene: { start: number; end: number }) => [scene.start, scene.end])).toEqual([[10, 10.75], [10.75, 13]]);
      expect(onSelectedSceneIdsChange).toHaveBeenLastCalledWith([updated.camera_scenes[1].id]);
    });

    it("still joins the chunk under the playhead to the next one when one chunk is highlighted", () => {
      const { onCommitTimeline } = show(["scene-one"]);
      fireEvent.click(screen.getByRole("button", { name: "Join selected chunk" }));
      expect(onCommitTimeline.mock.calls.at(-1)?.[0].camera_scenes.map((scene: { start: number; end: number }) => [scene.start, scene.end])).toEqual([[10, 11.5], [11.5, 12.25], [12.25, 13]]);
    });

    it("is switched off when the highlighted chunks are not next to each other", () => {
      const { onCommitTimeline } = show(["scene-one", "scene-three"]);
      const button = screen.getByRole("button", { name: "Join 2 highlighted chunks" });
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("title", "The highlighted chunks are not next to each other, so they cannot be joined");
      fireEvent.click(button);
      expect(onCommitTimeline).not.toHaveBeenCalled();
    });
  });

  it("puts Opus-style delete and mute controls directly in the timeline toolbar", () => {
    const onCommitTimeline = vi.fn();
    const props = { activeBoundary: "start" as const, candidate, currentTime: 10, onActiveBoundary: vi.fn(), onCommitTimeline, onExtendClip: vi.fn(), onPreviewTimeline: vi.fn(), onSeek: vi.fn(), onTogglePlay: vi.fn(), playing: false };
    const overlayTimeline = { ...timeline, volume: .65, overlays: [{ id: "tree", asset: "C:\\tree.png", start: 10, end: 12, placement: "fullscreen" as const }] };
    const view = render(<EditorTimeline {...props} selectedItemKind="overlay" selectedOverlayId="tree" timeline={overlayTimeline} />);

    fireEvent.click(screen.getByRole("button", { name: "Delete selected asset" }));
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].overlays).toEqual([]);

    view.rerender(<EditorTimeline {...props} timeline={overlayTimeline} />);
    fireEvent.click(screen.getByRole("button", { name: "Mute clip" }));
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].volume).toBe(0);

    view.rerender(<EditorTimeline {...props} timeline={{ ...overlayTimeline, volume: 0 }} />);
    fireEvent.click(screen.getByRole("button", { name: "Unmute clip" }));
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].volume).toBe(.65);
  });

  it("shows layer timing on the finished clip instead of absolute episode time", () => {
    const onTimeline = vi.fn();
    const cutTimeline = {
      ...createDefaultTimeline(10, 20, words),
      cuts: [{ id: "removed", start: 12, end: 14 }],
      text_overlays: [{ id: "headline", text: "Headline", start: 14, end: 16, x: 15, y: 20, style: { fontFamily: "Impact", fontSize: 64, fontWeight: 900, italic: false, underline: false, color: "#ffffff", backgroundColor: "#000000", backgroundEnabled: false, borderRadius: 10, width: 75, align: "center" as const } }],
    };
    render(<EditorToolDock activeTool="text" candidate={{ ...candidate, start: 10, end: 20, duration: 10, timeline: cutTimeline }} currentTime={15} onActiveTool={vi.fn()} onQuickAction={vi.fn()} onTimeline={onTimeline} selectedTextId="headline" timeline={cutTimeline} />);
    expect(screen.getByRole("spinbutton", { name: "Text start" })).toHaveValue(2);
    expect(screen.getByRole("spinbutton", { name: "Text end" })).toHaveValue(4);
    fireEvent.change(screen.getByRole("spinbutton", { name: "Text start" }), { target: { value: "3" } });
    expect(onTimeline.mock.calls.at(-1)?.[0].text_overlays[0].start).toBe(15);
  });

  it("snaps a media trim to scene and layer edges with a visible guide", async () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const geometry = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100, toJSON: () => ({}) });
    const snapTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 11.5, crop: timeline.crop },
        { id: "two", start: 11.5, end: 13, crop: timeline.crop },
      ],
      overlays: [{ id: "tree", asset: "C:\\tree.png", start: 10.2, end: 10.8, placement: "fullscreen" as const }],
    };
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={12} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={onPreviewTimeline} onSeek={vi.fn()} onTogglePlay={vi.fn()} playing={false} timeline={snapTimeline} />);
    const handle = screen.getByLabelText("Trim B-roll end");
    fireEvent.pointerDown(handle, { button: 0, clientX: 26.7, pointerId: 21 });
    fireEvent.pointerMove(handle, { clientX: 49.5, pointerId: 21 });
    await waitFor(() => expect(onPreviewTimeline).toHaveBeenCalled());
    expect(onPreviewTimeline.mock.calls.at(-1)?.[0].overlays[0].end).toBe(11.5);
    expect(screen.getByLabelText(/Snapped at/)).toBeInTheDocument();
    fireEvent.pointerUp(handle, { clientX: 49.5, pointerId: 21 });
    expect(screen.queryByLabelText(/Snapped at/)).not.toBeInTheDocument();
    expect(onCommitTimeline).toHaveBeenCalledOnce();

    fireEvent.keyDown(window, { key: "s" });
    expect(screen.getByRole("button", { name: "Snap Editing" })).toHaveAttribute("aria-pressed", "false");
    geometry.mockRestore();
  });

  it("matches Opus timeline split, jump and zoom keyboard shortcuts", () => {
    const onCommitTimeline = vi.fn();
    const onSeek = vi.fn();
    render(<EditorTimeline activeBoundary="start" candidate={candidate} currentTime={11.5} onActiveBoundary={vi.fn()} onCommitTimeline={onCommitTimeline} onExtendClip={vi.fn()} onPreviewTimeline={vi.fn()} onSeek={onSeek} onTogglePlay={vi.fn()} playing={false} timeline={timeline} />);
    fireEvent.keyDown(window, { key: "d" });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].camera_scenes).toHaveLength(2);
    fireEvent.keyDown(window, { key: "Home" });
    fireEvent.keyDown(window, { key: "1" });
    fireEvent.keyDown(window, { key: "End" });
    expect(onSeek.mock.calls.map((call) => call[0])).toEqual([10, 10, 13]);
    fireEvent.keyDown(window, { key: "+" });
    expect(screen.getByRole("slider", { name: "Timeline zoom" })).toHaveValue("0.1");
    fireEvent.keyDown(window, { key: "0" });
    expect(screen.getByRole("slider", { name: "Timeline zoom" })).toHaveValue("0");
  });
});

it("toggles whole-clip captions from Font without changing words, styling or footage",()=>{
  const onTimeline=vi.fn();
  const props={candidate,currentTime:10,onQuickAction:vi.fn(),onTimeline,timeline};
  const view=render(<EditorToolDock {...props}/>);
  fireEvent.click(screen.getByRole('button',{name:'Captions'}));
  fireEvent.click(screen.getByRole('tab',{name:'Font'}));
  const control=screen.getByRole('switch',{name:'Show captions for this clip'});
  expect(control).toBeChecked();
  fireEvent.click(control);
  const hidden=onTimeline.mock.calls.at(-1)![0];
  expect(hidden).toEqual({...timeline,captions:{...timeline.captions,style:{...timeline.captions.style,enabled:false}}});
  view.rerender(<EditorToolDock {...props} timeline={hidden}/>);
  expect(screen.getByRole('switch',{name:'Show captions for this clip'})).not.toBeChecked();
  fireEvent.click(screen.getByRole('switch',{name:'Show captions for this clip'}));
  expect(onTimeline.mock.calls.at(-1)![0]).toEqual({...timeline,captions:{...timeline.captions,style:{...timeline.captions.style,enabled:true}}});
});
