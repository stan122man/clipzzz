import { act, fireEvent, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createDefaultTimeline } from "../lib/timeline";
import type { CandidateDetail } from "../types";
import { seekVideo } from "../lib/videoSeek";
import { PreviewStage } from "./PreviewStage";

const timeline = createDefaultTimeline(10, 20, []);
const candidate: CandidateDetail = {
  id: "clip-preview",
  sourceId: "source",
  sourceName: "show.mp4",
  title: "Preview",
  start: 10,
  end: 20,
  duration: 10,
  transcriptPreview: "",
  status: "reviewing",
  scores: { overall: 80 },
  mediaUrl: "/media.mp4",
  sourceDuration: 30,
  sourceWidth: 1920,
  sourceHeight: 1080,
  words: [],
  segments: [],
  timeline,
};

beforeEach(() => vi.spyOn(HTMLMediaElement.prototype, "readyState", "get").mockReturnValue(2));
afterEach(() => vi.restoreAllMocks());

describe("PreviewStage", () => {
  it("keeps the text grab offset, hides controls during dragging and commits one undo step", () => {
    const edit = {...timeline,text_overlays:[{id:"text",text:"Hello",start:10,end:20,x:12,y:20,style:{fontFamily:"Impact",fontSize:64,fontWeight:900,italic:false,underline:false,color:"#fff",backgroundColor:"#000",backgroundEnabled:false,borderRadius:0,width:75,align:"center" as const,outlineWidth:4}}]};
    const commit=vi.fn(), select=vi.fn(), drag=vi.fn();
    const {container} = render(<PreviewStage candidate={candidate} timeline={edit} currentTime={11} videoRef={createRef<HTMLVideoElement>()} playing={false} onCommitTimeline={commit} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} onPlayingChange={vi.fn()} onSelectCanvasAsset={select} onCanvasDrag={drag}/>);
    const bounds={left:0,top:0,width:200,height:400} as DOMRect;
    vi.spyOn(container.querySelector(".portrait-preview")!,"getBoundingClientRect").mockReturnValue(bounds);
    const text=screen.getByLabelText("Text layer Hello");
    text.setPointerCapture=vi.fn();text.hasPointerCapture=vi.fn(()=>true);text.releasePointerCapture=vi.fn();
    expect(text.style.paintOrder).toBe("stroke fill");
    fireEvent.pointerDown(text,{button:0,pointerId:1,clientX:100,clientY:100});
    expect(select).not.toHaveBeenCalled();
    fireEvent.pointerMove(text,{pointerId:1,clientX:120,clientY:120});
    // A settings change in layout cannot change the stored coordinate space mid-drag.
    bounds.width=400;
    fireEvent.pointerUp(text,{pointerId:1,clientX:120,clientY:120});
    expect(commit).toHaveBeenCalledOnce();
    expect(commit.mock.calls[0][0].text_overlays[0]).toMatchObject({x:22,y:25});
    expect(commit.mock.calls[0][1]).toBe(edit);
    expect(select).not.toHaveBeenCalled();
    expect(drag.mock.calls).toEqual([[true],[false]]);
    fireEvent.pointerDown(text,{button:0,pointerId:2,clientX:100,clientY:100});
    fireEvent.pointerMove(text,{pointerId:2,clientX:130,clientY:110});
    fireEvent.pointerCancel(text,{pointerId:2});
    expect(commit).toHaveBeenCalledOnce();
  });
  it("targets only the chosen Interviews panel and bounds point picking to it", () => {
    const edit = { ...timeline, layout: "show_stack" as const, camera_scenes: [{ id: "zoom", start: 10, end: 20, crop: {x:.5,y:.5,zoom:1}, slow_zoom: { enabled:true,amount:1.4,x:.2,y:.3,target:"primary" as const } }] };
    const { container } = render(<PreviewStage candidate={candidate} currentTime={15} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={edit} videoRef={createRef<HTMLVideoElement>()} />);
    expect(container.querySelector<HTMLElement>('[data-slow-zoom-panel="primary"]')!.style.transform).toBe("scale(1.2)");
    expect(container.querySelector<HTMLElement>('[data-slow-zoom-panel="secondary"]')!.style.transform).toBe("scale(1)");
    fireEvent.click(screen.getByRole("button", {name:"Slow zoom: ON"}));
    fireEvent.click(screen.getByRole("button", {name:"Pick face / point"}));
    expect(screen.getByRole("button", {name:"Choose slow zoom target in picture"})).toHaveStyle({top:"24%",height:"76%",width:"100%"});
  });
  it("shows a whole price throughout both fragments in one-word caption mode", () => {
    const edit=createDefaultTimeline(10,20,[]);
    edit.captions.style.maxWordsPerCard=1;
    edit.captions.words=[{id:"money-a",text:"£65",originalText:"£65",start:11,end:11.4,lineBreakAfter:false},{id:"money-b",text:",500",originalText:",500",start:11.42,end:12,lineBreakAfter:false}];
    const props={candidate,currentTime:11.1,timeline:edit,videoRef:createRef<HTMLVideoElement>(),playing:false,onTimeChange:vi.fn(),onPlayingChange:vi.fn(),onPreviewTimeline:vi.fn(),onCommitTimeline:vi.fn()};
    const {rerender}=render(<PreviewStage {...props}/>);
    expect(screen.getByText("£65,500")).toBeInTheDocument();
    rerender(<PreviewStage {...props} currentTime={11.8}/>);
    expect(screen.getByText("£65,500")).toBeInTheDocument();
    expect(screen.queryByText(",500")).toBeNull();
    rerender(<PreviewStage {...props} currentTime={12.2}/>);
    expect(screen.queryByText("£65,500")).toBeNull();
    expect(props.onCommitTimeline).not.toHaveBeenCalled();
  });
  it("keeps movie footage in its muted lower panel and uses half-open shot boundaries", () => {
    const edit = { ...timeline, layout: "lotr_story" as const, overlays: [
      { id: "movie1", asset: "story1.mp4", start: 10, end: 15, placement: "story_bottom" as const },
      { id: "movie2", asset: "story2.mp4", start: 15, end: 20, placement: "story_bottom" as const },
    ] };
    const props = { candidate: { ...candidate, sourceWidth: 720, sourceHeight: 480, sourceDisplayRatio: 16/9 }, currentTime: 15, timeline: edit, videoRef: createRef<HTMLVideoElement>(), playing: false, onTimeChange: vi.fn(), onPlayingChange: vi.fn(), onPreviewTimeline: vi.fn(), onCommitTimeline: vi.fn() };
    const { container } = render(<PreviewStage {...props} />);
    expect(container.querySelector(".layout-lotr_story")).not.toBeNull();
    expect(screen.queryByLabelText("Select B-roll story1.mp4")).toBeNull();
    const movie = screen.getByLabelText("Select B-roll story2.mp4") as HTMLVideoElement;
    expect(movie.classList.contains("story-bottom")).toBe(true);
    expect(movie.muted).toBe(true);
    expect(movie.src).toContain("/api/broll/story2.mp4");
    const extras = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    expect(extras.style.width).toBe("100%");
    expect(parseFloat(extras.style.height)).toBeCloseTo(31.640625);
    expect(extras.style.objectFit).toBe("fill");
  });
  it("retains the current position when an upgraded preview replaces the media URL", () => {
    const onTimeChange = vi.fn();
    const props = { candidate, currentTime: 16, timeline, videoRef: createRef<HTMLVideoElement>(), playing: false, onTimeChange, onPlayingChange: vi.fn(), onPreviewTimeline: vi.fn(), onCommitTimeline: vi.fn() };
    const { rerender } = render(<PreviewStage {...props} />);
    rerender(<PreviewStage {...props} candidate={{ ...candidate, mediaUrl: "/upgraded?v=3" }} />);
    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    video.currentTime = 0;
    fireEvent.timeUpdate(video);
    expect(onTimeChange).not.toHaveBeenCalled();
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(16);
  });

  it("does not issue another boundary seek while the decoder is still seeking", () => {
    const edit = { ...createDefaultTimeline(0, 6, []), cuts: [{ id: "cut", start: 2, end: 4 }] };
    const onTimeChange = vi.fn();
    render(<PreviewStage candidate={candidate} currentTime={1} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={edit} videoRef={createRef<HTMLVideoElement>()} />);
    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    video.currentTime = 1;
    fireEvent.play(video);
    Object.defineProperties(video, { paused: { configurable: true, value: false }, seeking: { configurable: true, value: true } });
    video.currentTime = 2.1;
    fireEvent.timeUpdate(video);
    expect(video.currentTime).toBe(2.1);
    Object.defineProperty(video, "seeking", { configurable: true, value: false });
    fireEvent.timeUpdate(video);
    expect(video.currentTime).toBe(4);
  });

  it("rebases a reordered sequence after the human scrubs while playback is active", () => {
    const edit = {
      ...createDefaultTimeline(0, 9, []),
      camera_scenes: [0, 3, 6].map((start) => ({ id: `s${start}`, start, end: start + 3, crop: { x: .5, y: .5, zoom: 1 } })),
      scene_order: ["s6", "s0", "s3"],
    };
    render(<PreviewStage candidate={candidate} currentTime={6} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={edit} videoRef={createRef<HTMLVideoElement>()} />);
    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    vi.spyOn(video, "pause").mockImplementation(() => {});
    video.currentTime = 6;
    fireEvent.play(video);
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    // Human scrubs into the LAST playback segment, whose source is earlier.
    video.currentTime = 5;
    fireEvent.seeked(video);
    video.currentTime = 6.01;
    fireEvent.timeUpdate(video);
    expect(video.pause).toHaveBeenCalledOnce();
    expect(video.currentTime).toBe(6);
  });

  it("does not let the boundary monitor overtake a queued human seek", () => {
    const edit = { ...createDefaultTimeline(0, 9, []), cuts: [{ id: "cut", start: 2, end: 4 }] };
    render(<PreviewStage candidate={candidate} currentTime={1} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={edit} videoRef={createRef<HTMLVideoElement>()} />);
    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    video.currentTime = 1; fireEvent.play(video);
    seekVideo(video, 5); seekVideo(video, 7);
    // Browser has not delivered seeked yet, even though seeking reads false.
    video.currentTime = 2.1; fireEvent.timeUpdate(video);
    expect(video.currentTime).toBe(2.1);
    fireEvent.seeked(video);
    expect(video.currentTime).toBe(7);
  });
  it("keeps an unpainted playback canvas hidden until a real frame is available", () => {
    const { container } = render(<PreviewStage candidate={candidate} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={true} timeline={timeline} videoRef={createRef<HTMLVideoElement>()} />);
    expect(container.querySelector(".main-playback-canvas")).not.toHaveAttribute("data-ready");
  });
  it("reveals captions on speech while keeping the saved words-per-card grouping", () => {
    const words = ["Guys,", "just", "so", "you", "know,", "I'm"].map((text, index) => ({
      id: `word-${index}`,
      text,
      start: index * .2,
      end: index * .2 + .18,
    }));
    const shortCards = createDefaultTimeline(0, 2, words);
    shortCards.captions.style.maxWordsPerCard = 3;
    const props = {
      candidate: { ...candidate, start: 0, end: 2, duration: 2, timeline: shortCards },
      currentTime: .1,
      onCommitTimeline: vi.fn(),
      onPlayingChange: vi.fn(),
      onPreviewTimeline: vi.fn(),
      onTimeChange: vi.fn(),
      playing: false,
      videoRef: createRef<HTMLVideoElement>(),
    };
    const { container, rerender } = render(<PreviewStage {...props} timeline={shortCards} />);
    expect(container.querySelector(".caption-overlay")).toHaveTextContent("Guys,");
    expect(container.querySelectorAll('.caption-overlay [aria-hidden="true"]')).toHaveLength(2);
    expect(container.querySelector('.caption-overlay [aria-hidden="true"]')).not.toBeVisible();

    rerender(<PreviewStage {...props} currentTime={1.1} timeline={shortCards} />);
    expect(container.querySelector(".caption-overlay")).toHaveTextContent("you know, I'm");
    expect(container.querySelector(".caption-overlay")).not.toHaveTextContent("Guys,");

    const fullCards = { ...shortCards, captions: { ...shortCards.captions, style: { ...shortCards.captions.style, maxWordsPerCard: 6 } } };
    rerender(<PreviewStage {...props} candidate={{ ...props.candidate, timeline: fullCards }} currentTime={1.1} timeline={fullCards} />);
    expect(container.querySelector(".caption-overlay")).toHaveTextContent("Guys, just so you know, I'm");

    const oneWord = { ...shortCards, captions: { ...shortCards.captions, style: { ...shortCards.captions.style, maxWordsPerCard: 1, animation: "fade" as const, animationDurationMs: 900 } } };
    rerender(<PreviewStage {...props} candidate={{ ...props.candidate, timeline: oneWord }} currentTime={.45} timeline={oneWord} />);
    expect(container.querySelector(".caption-overlay")).toHaveTextContent("so");
    expect(container.querySelector(".caption-overlay")).not.toHaveTextContent("Guys,");
    expect(container.querySelector(".caption-overlay")).toHaveStyle({ "--caption-animation-duration": "900ms" });
  });

  it("plays moved chunks in finished-video order, including past the physical source end", () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const onTimeChange = vi.fn();
    const reordered = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "early", start: 0, end: 3, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "late", start: 3, end: 6, crop: { x: .75, y: .5, zoom: 1 } },
      ],
      scene_order: ["late", "early"],
    };
    render(<PreviewStage candidate={{ ...candidate, start: 0, end: 6, duration: 6, timeline: reordered }} currentTime={5.9} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={reordered} videoRef={createRef<HTMLVideoElement>()} />);

    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    video.currentTime = 5.9;
    fireEvent.play(video);
    fireEvent.ended(video);

    expect(video.currentTime).toBe(0);
    expect(onTimeChange).toHaveBeenLastCalledWith(0);
    expect(screen.getByLabelText("Scene 1, Fill")).toBeInTheDocument();
  });

  it("does not seek backwards between source-adjacent chunks", () => {
    const onTimeChange = vi.fn();
    const reordered = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "early", start: 0, end: 2, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "middle", start: 2, end: 4, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "late", start: 4, end: 6, crop: { x: .8, y: .5, zoom: 1 } },
      ],
      scene_order: ["middle", "late", "early"],
    };
    render(<PreviewStage candidate={{ ...candidate, start: 0, end: 6, duration: 6, timeline: reordered }} currentTime={3.9} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={reordered} videoRef={createRef<HTMLVideoElement>()} />);

    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    video.currentTime = 3.9;
    fireEvent.play(video);
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    video.currentTime = 4.2;
    fireEvent.timeUpdate(video);

    expect(video.currentTime).toBe(4.2);
    expect(onTimeChange).toHaveBeenLastCalledWith(4.2);
  });

  it("jumps once to the exact next source range after a moved chunk", () => {
    const onTimeChange = vi.fn();
    const reordered = {
      ...createDefaultTimeline(0, 6, []),
      camera_scenes: [
        { id: "early", start: 0, end: 3, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "late", start: 3, end: 6, crop: { x: .75, y: .5, zoom: 1 } },
      ],
      scene_order: ["late", "early"],
    };
    render(<PreviewStage candidate={{ ...candidate, start: 0, end: 6, duration: 6, timeline: reordered }} currentTime={5.9} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={reordered} videoRef={createRef<HTMLVideoElement>()} />);

    const video = screen.getByLabelText("Clip preview") as HTMLVideoElement;
    video.currentTime = 5.9;
    fireEvent.play(video);
    Object.defineProperty(video, "paused", { configurable: true, value: false });
    video.currentTime = 6;
    fireEvent.timeUpdate(video);

    expect(video.currentTime).toBe(0);
    expect(onTimeChange).toHaveBeenLastCalledWith(0);
  });

  it("loops local catalogue music through its real preview route", () => {
    const withMusic = {
      ...timeline,
      music: {
        asset: "C:\\Clipzzz\\cache\\music\\music-neon-drive.wav",
        name: "Neon Drive",
        start: 10,
        end: 20,
        asset_start: 0,
        volume: .2,
        fade_in: 2,
        fade_out: 0,
      },
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10.5}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={withMusic}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    const music = screen.getByLabelText("Music preview") as HTMLAudioElement;
    expect(music.getAttribute("src")).toBe("/api/music/music-neon-drive.wav");
    expect(music.loop).toBe(true);
    expect(music.volume).toBeCloseTo(.05);
  });

  it("smoothly lowers music while a captioned speaker is active", () => {
    const speechTimeline = createDefaultTimeline(10, 20, [
      { id: "spoken", text: "Hello", start: 10.4, end: 10.9 },
    ]);
    const withMusic = {
      ...speechTimeline,
      music: {
        asset: "C:\\Clipzzz\\cache\\music\\music-neon-drive.wav",
        name: "Neon Drive",
        start: 10,
        end: 20,
        asset_start: 0,
        volume: .2,
        fade_in: 0,
        fade_out: 0,
        ducking: .6,
      },
    };
    render(
      <PreviewStage
        candidate={{ ...candidate, timeline: withMusic }}
        currentTime={10.5}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={withMusic}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    expect((screen.getByLabelText("Music preview") as HTMLAudioElement).volume).toBeCloseTo(.08);
  });

  it("previews multiple independently timed music segments", () => {
    const withMusic = {
      ...timeline,
      music: { asset: "C:\\media\\intro.wav", name: "Intro", start: 10, end: 14, asset_start: 0, volume: .2 },
      music_tracks: [{ id: "ending", asset: "C:\\media\\ending.wav", name: "Ending", start: 14, end: 20, asset_start: 1, volume: .35 }],
    };
    render(<PreviewStage candidate={{ ...candidate, timeline: withMusic }} currentTime={15} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={withMusic} videoRef={createRef<HTMLVideoElement>()} />);
    const intro = screen.getByLabelText("Music preview") as HTMLAudioElement;
    const ending = screen.getByLabelText("Music preview 2") as HTMLAudioElement;
    expect(intro.paused).toBe(true);
    expect(ending.getAttribute("src")).toBe("/api/broll/ending.wav");
    expect(ending.volume).toBeCloseTo(.35);
    expect(ending.currentTime).toBeCloseTo(2);
  });

  it("previews the chosen song point continuously across deleted video and song loops", () => {
    vi.spyOn(HTMLMediaElement.prototype, "duration", "get").mockReturnValue(120);
    const withMusic = { ...timeline, cuts: [{ id: "removed", start: 11, end: 13 }],
      music: { asset: "C:/media/song.wav", name: "Song", start: 10, end: 20, asset_start: 118, volume: .2 } };
    const props = { candidate, onCommitTimeline: vi.fn(), onPlayingChange: vi.fn(), onPreviewTimeline: vi.fn(), onTimeChange: vi.fn(), playing: false, timeline: withMusic, videoRef: createRef<HTMLVideoElement>() };
    const view = render(<PreviewStage {...props} currentTime={10.5} />);
    expect((screen.getByLabelText("Music preview") as HTMLAudioElement).currentTime).toBeCloseTo(118.5);
    view.rerender(<PreviewStage {...props} currentTime={15} />);
    // Three seconds of kept video: 118 + 3 wraps to the song's first second.
    expect((screen.getByLabelText("Music preview") as HTMLAudioElement).currentTime).toBeCloseTo(1);
  });

  it("previews voiceover and sound-effect fades used by export", () => {
    const withAudio = {
      ...timeline,
      voiceover: { asset: "C:\\media\\voice.wav", name: "Voice", start: 10, end: 20, asset_start: 0, volume: 1, fade_in: 2 },
      sound_effects: [{ id: "impact", style: "impact" as const, asset: "C:\\media\\impact.wav", name: "Impact", start: 10, end: 12, asset_start: 0, volume: .8, fade_out: 1 }],
    };
    render(<PreviewStage candidate={{ ...candidate, timeline: withAudio }} currentTime={11} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={withAudio} videoRef={createRef<HTMLVideoElement>()} />);

    expect((screen.getByLabelText("Voiceover preview") as HTMLAudioElement).volume).toBeCloseTo(.5);
    // Exactly one second remains, so the effect is still at full level before
    // its one-second fade-out starts reducing it.
    expect((screen.getByLabelText("Sound effect preview impact") as HTMLAudioElement).volume).toBeCloseTo(.8);
  });

  it("shows every simultaneously active media layer in export stacking order", () => {
    const layered = {
      ...timeline,
      overlays: [
        { id: "room", asset: "C:\\media\\room.png", start: 10, end: 12, placement: "fullscreen" as const },
        { id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 12, placement: "free" as const, x: 10, y: 15, width: 40 },
      ],
    };
    const { container } = render(<PreviewStage candidate={{ ...candidate, timeline: layered }} currentTime={11} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={layered} videoRef={createRef<HTMLVideoElement>()} />);

    expect(screen.getByLabelText("Select B-roll room.png")).toBeInTheDocument();
    expect(screen.getByLabelText("Reposition B-roll tree.png")).toBeInTheDocument();
    expect(container.querySelectorAll(".preview-broll, .preview-broll-free")).toHaveLength(2);
  });

  it("moves and resizes free-position media directly on the canvas", () => {
    const onCommitTimeline = vi.fn();
    const onPreviewTimeline = vi.fn();
    const mediaTimeline = {
      ...timeline,
      overlays: [{ id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 12, placement: "free" as const, asset_start: 0, x: 10, y: 15, width: 40 }],
    };
    const { container } = render(
      <PreviewStage
        candidate={{ ...candidate, timeline: mediaTimeline }}
        currentTime={11}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={onPreviewTimeline}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={mediaTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const frame = container.querySelector(".portrait-preview") as HTMLElement;
    frame.getBoundingClientRect = vi.fn(() => ({ bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}) }));
    const media = screen.getByLabelText("Reposition B-roll tree.png");
    media.getBoundingClientRect = vi.fn(() => ({ bottom: 220, height: 120, left: 20, right: 100, top: 100, width: 80, x: 20, y: 100, toJSON: () => ({}) }));
    media.setPointerCapture = vi.fn(); media.hasPointerCapture = vi.fn(() => true); media.releasePointerCapture = vi.fn();
    fireEvent.pointerDown(media, { button: 0, clientX: 40, clientY: 120, pointerId: 14 });
    fireEvent.pointerMove(media, { clientX: 100, clientY: 200, pointerId: 14 });
    fireEvent.pointerUp(media, { clientX: 100, clientY: 200, pointerId: 14 });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ x: 40, y: 35, width: 40 });

    const handle = screen.getByRole("button", { name: "Resize B-roll bottom right" });
    handle.setPointerCapture = vi.fn(); handle.hasPointerCapture = vi.fn(() => true); handle.releasePointerCapture = vi.fn();
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, clientY: 220, pointerId: 15 });
    fireEvent.pointerMove(handle, { clientX: 140, clientY: 180, pointerId: 15 });
    fireEvent.pointerUp(handle, { clientX: 140, clientY: 180, pointerId: 15 });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ x: 10, y: 15, width: 60, height: 20 });

    const left = screen.getByRole("button", { name: "Resize B-roll left" });
    left.setPointerCapture = vi.fn(); left.hasPointerCapture = vi.fn(() => false);
    fireEvent.pointerDown(left, { button: 0, clientX: 20, clientY: 160, pointerId: 16 });
    fireEvent.pointerUp(left, { clientX: -120, clientY: 160, pointerId: 16 });
    expect(onCommitTimeline.mock.calls.at(-1)?.[0].overlays[0]).toMatchObject({ x: -60, y: 15, width: 110, height: 30 });
    fireEvent.pointerDown(left, { button: 0, clientX: 20, clientY: 160, pointerId: 17 });
    fireEvent.pointerMove(left, { clientX: 35, clientY: 160, pointerId: 17 });
    fireEvent.pointerCancel(left, { pointerId: 17 });
    expect(onCommitTimeline).toHaveBeenCalledTimes(3);
  });

  it("selects visible canvas objects and opens their matching Opus-style inspector", () => {
    const onSelectCanvasAsset = vi.fn();
    const objectTimeline = {
      ...createDefaultTimeline(10, 20, [{ id: "spoken", text: "Hello", start: 10.5, end: 11.5 }]),
      tag: "SHOW 10",
      text_overlays: [{ id: "headline", text: "Headline", start: 10, end: 12, x: 12, y: 20, style: { fontFamily: "Impact", fontSize: 64, fontWeight: 900, italic: false, underline: false, color: "#ffffff", backgroundColor: "#000000", backgroundEnabled: false, borderRadius: 8, width: 75, align: "center" as const } }],
      overlays: [{ id: "tree", asset: "C:\\media\\tree.png", start: 10, end: 12, placement: "fullscreen" as const }],
    };
    const { container } = render(<PreviewStage candidate={{ ...candidate, timeline: objectTimeline }} currentTime={11} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onSelectCanvasAsset={onSelectCanvasAsset} onTimeChange={vi.fn()} playing={false} selectedCanvasAssetId="headline" selectedCanvasAssetKind="text" timeline={objectTimeline} videoRef={createRef<HTMLVideoElement>()} />);

    const captions = screen.getByTitle("Drag up or down to move the captions");
    const text = screen.getByLabelText("Text layer Headline");
    const tag = screen.getByTitle("Drag to move the episode tag");
    expect(text).toHaveClass("is-selected");
    expect(container.querySelector(".crop-frame")).toBeNull();
    for (const element of [captions, text, tag]) { element.setPointerCapture = vi.fn(); element.hasPointerCapture = vi.fn(() => false); }
    fireEvent.pointerDown(captions, { button: 0, pointerId: 21 });
    fireEvent.pointerUp(captions, { pointerId: 21 });
    fireEvent.pointerDown(text, { button: 0, pointerId: 22 });
    fireEvent.pointerUp(text, { pointerId: 22 });
    fireEvent.pointerDown(tag, { button: 0, pointerId: 23 });
    fireEvent.pointerUp(tag, { pointerId: 23 });
    fireEvent.pointerDown(screen.getByLabelText("Select B-roll tree.png"), { button: 0, pointerId: 24 });

    expect(onSelectCanvasAsset.mock.calls).toEqual([
      ["captions", undefined],
      ["text", "headline"],
      ["tag", undefined],
      ["overlay", "tree"],
    ]);

  });

  it("moves subtitles in one chunk without changing neighbouring chunks", () => {
    const onCommitTimeline = vi.fn();
    const captionTimeline = {
      ...createDefaultTimeline(10, 12, [
        { id: "first", text: "First", start: 10.2, end: 10.7 },
        { id: "second", text: "Second", start: 11.2, end: 11.7 },
      ]),
      camera_scenes: [
        { id: "one", start: 10, end: 11, crop: { x: .25, y: .5, zoom: 1 }, caption_position: 28 },
        { id: "two", start: 11, end: 12, crop: { x: .75, y: .5, zoom: 1 }, caption_position: 76 },
      ],
    };
    const props = {
      candidate: { ...candidate, start: 10, end: 12, duration: 2, timeline: captionTimeline },
      onCommitTimeline,
      onPlayingChange: vi.fn(),
      onPreviewTimeline: vi.fn(),
      onTimeChange: vi.fn(),
      playing: false,
      timeline: captionTimeline,
      videoRef: createRef<HTMLVideoElement>(),
    };
    const { container, rerender } = render(<PreviewStage {...props} currentTime={10.5} selectedSceneIds={["one"]} />);
    expect(container.querySelector(".caption-overlay")).toHaveStyle({ top: "28%" });

    rerender(<PreviewStage {...props} currentTime={11.5} selectedSceneIds={["two"]} />);
    const canvas = container.querySelector(".portrait-preview") as HTMLDivElement;
    canvas.getBoundingClientRect = vi.fn(() => ({ bottom: 100, height: 100, left: 0, right: 100, top: 0, width: 100, x: 0, y: 0, toJSON: () => ({}) }));
    const captions = screen.getByTitle("Drag up or down to move the captions");
    captions.setPointerCapture = vi.fn();
    captions.hasPointerCapture = vi.fn(() => true);
    captions.releasePointerCapture = vi.fn();
    fireEvent.pointerDown(captions, { button: 0, clientY: 76, pointerId: 31 });
    fireEvent.pointerMove(captions, { clientY: 42, pointerId: 31 });
    fireEvent.pointerUp(captions, { clientY: 42, pointerId: 31 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      captions: expect.objectContaining({ style: expect.objectContaining({ verticalPosition: 72 }) }),
      camera_scenes: [
        expect.objectContaining({ id: "one", caption_position: 28 }),
        expect.objectContaining({ id: "two", caption_position: 42 }),
      ],
    }), expect.objectContaining({camera_scenes: [expect.objectContaining({caption_position: 28}), expect.objectContaining({caption_position: 76})]}));
  });

  it("shows the brand only inside its resized timeline range", () => {
    const timedTagTimeline = { ...timeline, tag: "SHOW 10", tag_start: 12, tag_end: 14 };
    const view = render(<PreviewStage candidate={{ ...candidate, timeline: timedTagTimeline }} currentTime={11} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={timedTagTimeline} videoRef={createRef<HTMLVideoElement>()} />);
    expect(screen.queryByTitle("Drag to move the episode tag")).not.toBeInTheDocument();

    view.rerender(<PreviewStage candidate={{ ...candidate, timeline: timedTagTimeline }} currentTime={13} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={timedTagTimeline} videoRef={createRef<HTMLVideoElement>()} />);
    expect(screen.getByTitle("Drag to move the episode tag")).toBeInTheDocument();
  });

  it("switches from a selected canvas object back to the camera as one exclusive selection", () => {
    const onSelectCamera = vi.fn();
    render(<PreviewStage candidate={candidate} currentTime={11} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onSelectCamera={onSelectCamera} onTimeChange={vi.fn()} playing={false} selectedCanvasAssetKind="captions" timeline={timeline} videoRef={createRef<HTMLVideoElement>()} />);
    expect(screen.queryByLabelText("Selected camera view controls")).not.toBeInTheDocument();
    const camera = screen.getByLabelText("Drag camera position for scene 1");
    camera.setPointerCapture = vi.fn();
    fireEvent.pointerDown(camera, { button: 0, clientX: 100, clientY: 100, pointerId: 25 });
    expect(onSelectCamera).toHaveBeenCalledTimes(1);
  });

  it("changes the canvas to each common video size from the preview bar", () => {
    const onCommitTimeline = vi.fn();
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.change(screen.getByRole("combobox", { name: "Video size" }), { target: { value: "landscape_16_9" } });
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      output: expect.objectContaining({ format: "landscape_16_9", width: 1920, height: 1080 }),
    }));
  });

  it("can restore the imported clip's original frame without changing its camera layout", () => {
    const onCommitTimeline = vi.fn();
    render(
      <PreviewStage
        candidate={{ ...candidate, sourceWidth: 720, sourceHeight: 1280, sourceFps: 30 }}
        currentTime={10}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.change(screen.getByRole("combobox", { name: "Video size" }), { target: { value: "source" } });
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      layout: timeline.layout,
      crop: timeline.crop,
      output: expect.objectContaining({ format: "source", width: 720, height: 1280, fps: 30 }),
    }));
  });

  it("can switch export resolution between 720p, 1080p, and 4K", () => {
    const onCommitTimeline = vi.fn();
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    const resSelect = screen.getByRole("combobox", { name: "Export resolution" });
    expect(resSelect).toHaveValue("1080p");

    fireEvent.change(resSelect, { target: { value: "720p" } });
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      output: expect.objectContaining({ format: "portrait_9_16", width: 720, height: 1280 }),
    }));

    fireEvent.change(resSelect, { target: { value: "4k" } });
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      output: expect.objectContaining({ format: "portrait_9_16", width: 2160, height: 3840 }),
    }));
  });

  describe("the layout picker with several chunks highlighted", () => {
    const mixed = {
      ...createDefaultTimeline(10, 14, []),
      camera_scenes: [
        { id: "one", start: 10, end: 11, layout: "center" as const, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "two", start: 11, end: 12, layout: "split_50_50" as const, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "three", start: 12, end: 13, layout: "split_50_50" as const, crop: { x: .8, y: .5, zoom: 1 } },
        { id: "four", start: 13, end: 14, layout: "background" as const, crop: { x: .5, y: .5, zoom: 1 } },
      ],
    };
    const show = (selectedSceneIds: string[], currentTime = 10.5) => {
      const onCommitTimeline = vi.fn();
      render(<PreviewStage candidate={{ ...candidate, end: 14, duration: 4, timeline: mixed }} currentTime={currentTime} onCommitTimeline={onCommitTimeline} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} selectedSceneIds={selectedSceneIds} timeline={mixed} videoRef={createRef<HTMLVideoElement>()} />);
      return { onCommitTimeline, picker: screen.getByRole("combobox", { name: "Scene layout" }) as HTMLSelectElement };
    };
    const layouts = (onCommitTimeline: ReturnType<typeof vi.fn>) => onCommitTimeline.mock.calls.at(-1)?.[0].camera_scenes.map((scene: { layout?: string }) => scene.layout);

    it("shows Mixed for chunks that differ, so the playhead chunk's own layout can be given to all of them", () => {
      // Playhead on a Fill chunk; Fill and Split chunks highlighted. The picker
      // used to show "Fill", and picking Fill again did nothing.
      const { onCommitTimeline, picker } = show(["one", "two", "three"]);
      expect(picker.value).toBe("");
      expect(picker.selectedOptions[0].textContent).toBe("Layout: Mixed");
      expect(picker.title).toContain("3 highlighted chunks");

      fireEvent.change(picker, { target: { value: "center" } });
      expect(layouts(onCommitTimeline)).toEqual(["center", "center", "center", "background"]);
    });

    it("shows the highlighted chunks' layout rather than the playhead's when they agree", () => {
      // Playhead on the Fill chunk, which is not highlighted.
      const { onCommitTimeline, picker } = show(["two", "three"]);
      expect(picker.value).toBe("split_50_50");
      expect(screen.queryByRole("option", { name: "Layout: Mixed", hidden: true })).toBeNull();

      fireEvent.change(picker, { target: { value: "center" } });
      expect(layouts(onCommitTimeline)).toEqual(["center", "center", "center", "background"]);
    });

    it("follows the playhead as before when nothing is highlighted", () => {
      expect(show([], 13.5).picker.value).toBe("background");
    });
  });

  it("applies layout and camera framing edits to every selected chunk", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...createDefaultTimeline(10, 13, []),
      camera_scenes: [
        { id: "one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "two", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1.2 } },
        { id: "three", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1.4 } },
      ],
    };
    render(
      <PreviewStage
        candidate={{ ...candidate, end: 13, duration: 3, timeline: sceneTimeline }}
        currentTime={10.5}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        selectedSceneIds={["one", "three"]}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    expect(screen.getByText("2 chunks")).toBeInTheDocument();
    expect(screen.getByText("editing together")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Scene layout" }), { target: { value: "split_50_50" } });
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", layout: "split_50_50" }),
        expect.not.objectContaining({ layout: "split_50_50" }),
        expect.objectContaining({ id: "three", layout: "split_50_50" }),
      ],
    }));

    fireEvent.keyDown(screen.getByLabelText("Drag camera position for scene 1"), { key: "ArrowRight" });
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: expect.objectContaining({ x: expect.closeTo(.21), y: .5, zoom: 1 }) }),
        expect.objectContaining({ id: "two", crop: { x: .5, y: .5, zoom: 1.2 } }),
        expect.objectContaining({ id: "three", crop: expect.objectContaining({ x: expect.closeTo(.21), y: .5, zoom: 1 }) }),
      ],
    }), sceneTimeline);
  });

  it("keeps the Fill, Split, and Fit auto-select buttons visible above the canvas", () => {
    const onSelectedSceneIdsChange = vi.fn();
    const onTimeChange = vi.fn();
    const sceneTimeline = {
      ...createDefaultTimeline(10, 13, []),
      camera_scenes: [
        { id: "fill-one", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 }, layout: "center" as const },
        { id: "split-one", start: 11, end: 12, crop: { x: .5, y: .5, zoom: 1 }, layout: "split_50_50" as const },
        { id: "fill-two", start: 12, end: 13, crop: { x: .8, y: .5, zoom: 1 }, layout: "center" as const },
      ],
    };
    render(
      <PreviewStage
        candidate={{ ...candidate, start: 10, end: 13, duration: 3, timeline: sceneTimeline }}
        currentTime={11.5}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onSelectedSceneIdsChange={onSelectedSceneIdsChange}
        onTimeChange={onTimeChange}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    expect(screen.getByLabelText("Auto-select chunks by view")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Auto-select all Split chunks (1)" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Auto-select all Fit chunks (0)" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Auto-select all Fill chunks (2)" }));
    expect(onSelectedSceneIdsChange).toHaveBeenCalledWith(["fill-one", "fill-two"]);
    expect(onTimeChange).toHaveBeenCalledWith(10.001);
  });

  it("updates tracked camera position on animation frames rather than coarse timeupdate events", () => {
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      frames.push(callback);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const videoRef = createRef<HTMLVideoElement>();
    const tracked = {
      ...timeline,
      crop_keyframes: [
        { id: "a", time: 10, x: .2, y: .5, zoom: 1 },
        { id: "b", time: 20, x: .8, y: .5, zoom: 1 },
      ],
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing
        timeline={tracked}
        videoRef={videoRef}
      />,
    );
    Object.defineProperty(videoRef.current!, "currentTime", { configurable: true, value: 15 });
    act(() => frames.splice(0).forEach((frame) => frame(0)));
    expect(videoRef.current!.style.objectPosition).toBe("50% 50%");
  });

  it("switches scene layout and framing on the frame actually shown by the video", () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      frames.push(callback);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const videoRef = createRef<HTMLVideoElement>();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "fill", start: 10, end: 11, crop: { x: .2, y: .5, zoom: 1 } },
        { id: "split", start: 11, end: 20, layout: "split_50_50" as const, crop: { x: .75, y: .5, zoom: 1 }, secondary_crop: { x: .25, y: .5, zoom: 1 } },
      ],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={10.5}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing
        timeline={sceneTimeline}
        videoRef={videoRef}
      />,
    );

    const warmedSplitVideo = container.querySelector(".split-lower-video");
    expect(warmedSplitVideo).not.toBeNull();
    expect(container.querySelector(".portrait-preview")).toHaveClass("layout-center");
    videoRef.current!.currentTime = 11.1;
    act(() => frames.splice(0).forEach((frame) => frame(0)));

    expect(container.querySelector(".split-lower-video")).toBe(warmedSplitVideo);
    expect(container.querySelector(".portrait-preview")).toHaveClass("layout-split_50_50");
    expect(container.querySelector(".main-preview-video")).toHaveStyle({ objectPosition: "75% 50%" });
    expect(screen.getByText("Split", { selector: ".preview-layout-label span" })).toBeInTheDocument();
  });

  it("keeps crop dragging local and batches the visual update to one display frame", () => {
    let frame: FrameRequestCallback | undefined;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      frame = callback;
      return 1;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const onPreviewTimeline = vi.fn();
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={onPreviewTimeline}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const stage = container.querySelector(".camera-drag-surface") as HTMLDivElement;
    stage.setPointerCapture = vi.fn();
    stage.hasPointerCapture = vi.fn(() => true);
    stage.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));

    fireEvent.pointerDown(stage, { button: 0, clientX: 100, clientY: 200, pointerId: 4 });
    fireEvent.pointerMove(stage, { clientX: 110, clientY: 200, pointerId: 4 });
    fireEvent.pointerMove(stage, { clientX: 130, clientY: 200, pointerId: 4 });
    expect(onPreviewTimeline).not.toHaveBeenCalled();
    act(() => frame?.(0));
    expect(onPreviewTimeline).not.toHaveBeenCalled();
    expect(container.querySelector(".main-preview-video")).toHaveStyle({ objectPosition: "35% 50%" });
  });

  it("previews the true 50/50 layout as two independently clipped halves", () => {
    const split = { ...timeline, layout: "split_50_50" as const, crop: { x: .14, y: .5, zoom: 1 } };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={split}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    expect(container.querySelector(".main-video-frame")).not.toBeNull();
    expect(container.querySelector(".split-lower-frame .split-lower-video")).not.toBeNull();
    expect(container.querySelector(".split-lower-video")?.tagName).toBe("CANVAS");
    expect(screen.getByText("Split", { selector: ".preview-layout-label span" })).toBeInTheDocument();
  });

  it("draws the split half from the master frame without starting a second video decoder", () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      frames.push(callback);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage,
      setTransform: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const split = { ...timeline, layout: "split_50_50" as const, crop: { x: .14, y: .5, zoom: 1 } };
    const videoRef = createRef<HTMLVideoElement>();
    const { container } = render(<PreviewStage candidate={{ ...candidate, sourceFps: 30 }} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing timeline={split} videoRef={videoRef} />);
    const lower = container.querySelector(".split-lower-video") as HTMLCanvasElement;
    Object.defineProperty(lower, "clientWidth", { configurable: true, value: 180 });
    Object.defineProperty(lower, "clientHeight", { configurable: true, value: 160 });
    Object.defineProperty(videoRef.current!, "videoWidth", { configurable: true, value: 1920 });
    Object.defineProperty(videoRef.current!, "videoHeight", { configurable: true, value: 1080 });
    Object.defineProperty(videoRef.current!, "readyState", { configurable: true, value: 4 });

    videoRef.current!.currentTime = 12.5;
    act(() => frames.splice(0).forEach((frame) => frame(0)));

    expect(container.querySelectorAll("video")).toHaveLength(1);
    expect(drawImage).toHaveBeenCalled();
    const args = drawImage.mock.calls.at(-1)!;
    expect(args[0]).toBe(videoRef.current);
    expect(args[1]).toBeCloseTo(606.3, 1);
    expect(args[2]).toBeCloseTo(0, 3);
    expect(args[3]).toBeCloseTo(1215, 1);
    expect(args[4]).toBeCloseTo(1080, 1);
    expect(args.slice(5)).toEqual([0, 0, 180, 160]);
  });

  it("repaints the paused split's lower half once a jump has landed", () => {
    // The lower half is a canvas: when a paused jump was not followed by a
    // draw it kept showing the frame from wherever the playhead was before.
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      frames.push(callback);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage,
      setTransform: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    const split = { ...timeline, layout: "split_50_50" as const, crop: { x: .14, y: .5, zoom: 1 } };
    const videoRef = createRef<HTMLVideoElement>();
    const { container, rerender } = render(<PreviewStage candidate={{ ...candidate, sourceFps: 30 }} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={split} videoRef={videoRef} />);
    const lower = container.querySelector(".split-lower-video") as HTMLCanvasElement;
    const video = videoRef.current!;
    Object.defineProperty(lower, "clientWidth", { configurable: true, value: 180 });
    Object.defineProperty(lower, "clientHeight", { configurable: true, value: 160 });
    Object.defineProperty(video, "videoWidth", { configurable: true, value: 1920 });
    Object.defineProperty(video, "videoHeight", { configurable: true, value: 1080 });
    Object.defineProperty(video, "readyState", { configurable: true, value: 4 });
    Object.defineProperty(video, "paused", { configurable: true, value: true });
    const stage = (currentTime: number) => <PreviewStage candidate={{ ...candidate, sourceFps: 30 }} currentTime={currentTime} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={split} videoRef={videoRef} />;
    const runFrames = () => act(() => frames.splice(0).forEach((frame) => frame(0)));
    runFrames();
    drawImage.mockClear();

    // The playhead moves: the video is still on its way there, so nothing can
    // be drawn yet - but it keeps asking until the frame has arrived.
    Object.defineProperty(video, "seeking", { configurable: true, value: true });
    rerender(stage(11.5));
    runFrames();
    runFrames();
    expect(drawImage).not.toHaveBeenCalled();
    Object.defineProperty(video, "seeking", { configurable: true, value: false });
    runFrames();
    expect(drawImage).toHaveBeenCalledTimes(1);
    expect(drawImage.mock.calls[0][0]).toBe(video);
    expect(drawImage.mock.calls[0].slice(5)).toEqual([0, 0, 180, 160]);
    // Drawn once, then it stops asking for frames.
    expect(frames).toHaveLength(0);

    // Scrubbing: the frame a jump lands on is drawn straight away, even though
    // the next jump is already waiting (that used to refuse the draw).
    seekVideo(video, 11.8);
    fireEvent.seeked(video);
    expect(drawImage).toHaveBeenCalledTimes(2);
  });

  it("draws the split's top half on the same frame as its lower half while playing", () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
    const split = { ...timeline, layout: "split_50_50" as const };
    const { container, rerender } = render(<PreviewStage candidate={candidate} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing timeline={split} videoRef={createRef<HTMLVideoElement>()} />);
    expect(container.querySelector(".main-video-frame .main-playback-canvas")).not.toBeNull();
    rerender(<PreviewStage candidate={candidate} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={split} videoRef={createRef<HTMLVideoElement>()} />);
    expect(container.querySelector(".main-playback-canvas")).toBeNull();
  });

  it("pans each 50/50 half with full-height camera sensitivity", () => {
    const onCommitTimeline = vi.fn();
    const split = {
      ...timeline,
      layout: "split_50_50" as const,
      camera_scenes: [{
        id: "split",
        start: 10,
        end: 20,
        layout: "split_50_50" as const,
        crop: { x: .3, y: .4, zoom: 1 },
        secondary_crop: { x: .7, y: .8, zoom: 1 },
      }],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={12}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={split}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const stage = container.querySelector(".camera-drag-surface") as HTMLDivElement;
    stage.setPointerCapture = vi.fn();
    stage.hasPointerCapture = vi.fn(() => true);
    stage.releasePointerCapture = vi.fn();
    stage.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));

    fireEvent.pointerDown(stage, { button: 0, clientX: 100, clientY: 300, pointerId: 41 });
    fireEvent.pointerMove(stage, { clientX: 100, clientY: 350, pointerId: 41 });
    fireEvent.pointerUp(stage, { clientX: 100, clientY: 350, pointerId: 41 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [expect.objectContaining({
        crop: { x: .3, y: .4, zoom: 1 },
        secondary_crop: { x: .7, y: .55, zoom: 1 },
      })],
    }), split);
  });

  it("shows and independently pans every camera in the Four layout", () => {
    const onCommitTimeline = vi.fn();
    const four = {
      ...timeline,
      layout: "four" as const,
      camera_scenes: [{
        id: "four", start: 10, end: 20, layout: "four" as const,
        crop: { x: .1, y: .2, zoom: 1 },
        secondary_crop: { x: .3, y: .4, zoom: 1.1 },
        extra_crops: [{ x: .6, y: .7, zoom: 1.2 }, { x: .9, y: .8, zoom: 1.3 }],
      }],
    };
    const { container } = render(<PreviewStage candidate={candidate} currentTime={12} onCommitTimeline={onCommitTimeline} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={four} videoRef={createRef<HTMLVideoElement>()} />);

    expect(container.querySelectorAll(".multi-camera-frame")).toHaveLength(3);
    expect(container.querySelector(".camera-frame-quaternary canvas")).toBeInTheDocument();
    expect(container.querySelectorAll("video")).toHaveLength(1);
    expect(screen.getByText("Four", { selector: ".preview-layout-label span" })).toBeInTheDocument();

    const stage = container.querySelector(".camera-drag-surface") as HTMLDivElement;
    stage.setPointerCapture = vi.fn();
    stage.hasPointerCapture = vi.fn(() => true);
    stage.releasePointerCapture = vi.fn();
    stage.getBoundingClientRect = vi.fn(() => ({ bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}) }));
    fireEvent.pointerDown(stage, { button: 0, clientX: 150, clientY: 300, pointerId: 42 });
    fireEvent.pointerMove(stage, { clientX: 160, clientY: 320, pointerId: 42 });
    fireEvent.pointerUp(stage, { clientX: 160, clientY: 320, pointerId: 42 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [expect.objectContaining({
        crop: { x: .1, y: .2, zoom: 1 },
        secondary_crop: { x: .3, y: .4, zoom: 1.1 },
        extra_crops: [{ x: .6, y: .7, zoom: 1.2 }, expect.objectContaining({ x: .8, zoom: 1.3 })],
      })],
    }), four);
    expect(onCommitTimeline.mock.calls[0][0].camera_scenes[0].extra_crops[1].y).toBeCloseTo(.7);
  });

  it("applies the layout picker to only the active camera scene", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.change(screen.getByRole("combobox", { name: "Scene layout" }), { target: { value: "background" } });
    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      layout: "center",
      camera_scenes: [
        expect.not.objectContaining({ layout: expect.anything() }),
        expect.objectContaining({ id: "two", layout: "background" }),
      ],
    }));
  });

  it("opens the full source reframe and applies it to only the selected scene", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Open scene reframe" }));
    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("slider", { name: "Reframe zoom" }), { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply to this scene" }));

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: { x: .75, y: .5, zoom: 1.5 } }),
      ],
    }), sceneTimeline);
  });

  it("shows the current playhead frame after the reframe video finishes loading", () => {
    const { container } = render(<PreviewStage candidate={candidate} currentTime={16} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={timeline} videoRef={createRef<HTMLVideoElement>()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open scene reframe" }));
    const sourceVideo = container.ownerDocument.querySelector(".scene-reframe-source > video") as HTMLVideoElement;

    sourceVideo.currentTime = 3;
    fireEvent.loadedData(sourceVideo);

    expect(sourceVideo.currentTime).toBe(16);
  });

  it("directly drags a Fit scene and shows its real fitted frame", () => {
    const onCommitTimeline = vi.fn();
    const fitTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "fit", start: 15, end: 20, layout: "background" as const, crop: { x: .25, y: .5, zoom: 1 }, fit_crop: { x: .25, y: .5, zoom: 1 } },
      ],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={fitTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    expect(screen.getByRole("combobox", { name: "Scene layout" })).toHaveValue("background");
    const canvas = container.querySelector(".portrait-preview") as HTMLDivElement;
    canvas.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));
    const camera = screen.getByRole("application", { name: "Drag camera position for scene 2" });
    camera.setPointerCapture = vi.fn();
    camera.hasPointerCapture = vi.fn(() => false);
    camera.releasePointerCapture = vi.fn();
    expect(camera).not.toHaveAttribute("style");
    expect(container.querySelector(".main-video-frame")).toHaveStyle({ width: "94%", height: "29.7421875%" });
    const fitControls = container.querySelector(".crop-frame") as HTMLDivElement;
    expect(fitControls).toHaveStyle({ width: "94%" });
    expect(Number.parseFloat(fitControls.style.height)).toBeCloseTo(29.7421875);

    fireEvent.pointerDown(camera, { button: 0, clientX: 100, clientY: 200, pointerId: 44 });
    fireEvent.pointerMove(camera, { clientX: 106, clientY: 270, pointerId: 44 });
    fireEvent.pointerUp(camera, { clientX: 106, clientY: 270, pointerId: 44 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .5, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "fit", crop: { x: .25, y: .5, zoom: 1 }, fit_crop: expect.objectContaining({ x: expect.closeTo(.75), y: expect.closeTo(.75), zoom: 1 }) }),
      ],
    }), fitTimeline);
  });

  it("keeps Fit reshape handles and position dragging available after the frame grows beyond the canvas", () => {
    const onCommitTimeline = vi.fn();
    const fitTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "fit", start: 15, end: 20, layout: "background" as const, crop: { x: .25, y: .5, zoom: 1 }, fit_crop: { x: .25, y: .5, zoom: 2 } },
      ],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={fitTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    const controls = container.querySelector(".crop-frame") as HTMLDivElement;
    expect(controls).toHaveStyle({ left: "0%", width: "100%" });
    expect(Number.parseFloat(controls.style.height)).toBeCloseTo(59.484375);
    expect(screen.getAllByRole("button", { name: /Resize camera from/ })).toHaveLength(4);

    const camera = screen.getByRole("application", { name: "Drag camera position for scene 2" });
    camera.setPointerCapture = vi.fn();
    camera.hasPointerCapture = vi.fn(() => false);
    camera.releasePointerCapture = vi.fn();
    camera.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));
    const canvas = container.querySelector(".portrait-preview") as HTMLDivElement;
    canvas.getBoundingClientRect = camera.getBoundingClientRect;

    fireEvent.pointerDown(camera, { button: 0, clientX: 100, clientY: 200, pointerId: 45 });
    fireEvent.pointerMove(camera, { clientX: 100, clientY: 220, pointerId: 45 });
    fireEvent.pointerUp(camera, { clientX: 100, clientY: 220, pointerId: 45 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one" }),
        expect.objectContaining({ id: "fit", fit_crop: expect.objectContaining({ x: .25, y: expect.closeTo(.62), zoom: 2 }) }),
      ],
    }), fitTimeline);
  });

  it("opens a Fit scene in a layout-aware reframe instead of a Fill crop", () => {
    const fitTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .5, y: .5, zoom: 1 } },
        { id: "fit", start: 15, end: 20, layout: "background" as const, crop: { x: .35, y: .65, zoom: 1 }, fit_crop: { x: .35, y: .65, zoom: 1 } },
      ],
    };
    const { container } = render(<PreviewStage candidate={candidate} currentTime={16} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={fitTimeline} videoRef={createRef<HTMLVideoElement>()} />);

    fireEvent.click(screen.getByRole("button", { name: "Open scene reframe" }));

    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toHaveTextContent("Scene 2 only · Fit");
    expect(screen.getByText("Scene 2 · Fit")).toBeInTheDocument();
    expect(screen.getByText("Size")).toBeInTheDocument();
    const source = container.ownerDocument.querySelector(".scene-reframe-source") as HTMLDivElement;
    const frame = container.ownerDocument.querySelector(".scene-reframe-window") as HTMLDivElement;
    expect(source).toHaveClass("fit-layout");
    expect(source).toHaveStyle({ aspectRatio: "0.5625" });
    expect(frame).toHaveStyle({ width: "94%", height: "29.7421875%" });
  });

  it("opens the current scene reframe when the timeline requests it", () => {
    const shared = {
      candidate,
      currentTime: 11,
      onCommitTimeline: vi.fn(),
      onPlayingChange: vi.fn(),
      onPreviewTimeline: vi.fn(),
      onTimeChange: vi.fn(),
      playing: false,
      timeline,
      videoRef: createRef<HTMLVideoElement>(),
    };
    const { rerender } = render(<PreviewStage {...shared} reframeRequest={0} />);
    expect(screen.queryByRole("dialog", { name: "Reframe this camera scene" })).not.toBeInTheDocument();

    rerender(<PreviewStage {...shared} reframeRequest={1} />);

    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toBeInTheDocument();
  });

  it("resizes the manual reframe from its Opus-style corner and edge handles", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    const { container } = render(<PreviewStage candidate={candidate} currentTime={16} onCommitTimeline={onCommitTimeline} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={sceneTimeline} videoRef={createRef<HTMLVideoElement>()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open scene reframe" }));
    const frame = container.ownerDocument.querySelector(".scene-reframe-window") as HTMLDivElement;
    frame.getBoundingClientRect = vi.fn(() => ({ bottom: 400, height: 200, left: 0, right: 200, top: 200, width: 200, x: 0, y: 200, toJSON: () => ({}) }));
    const handle = screen.getByRole("button", { name: "Resize reframe from bottom right" });
    handle.setPointerCapture = vi.fn();
    handle.hasPointerCapture = vi.fn(() => true);
    handle.releasePointerCapture = vi.fn();
    fireEvent.pointerDown(handle, { button: 0, clientX: 200, clientY: 400, pointerId: 91 });
    fireEvent.pointerMove(handle, { clientX: 150, clientY: 350, pointerId: 91 });
    fireEvent.pointerUp(handle, { clientX: 150, clientY: 350, pointerId: 91 });
    fireEvent.click(screen.getByRole("button", { name: "Apply to this scene" }));

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: { x: .75, y: .5, zoom: 2 } }),
      ],
    }), sceneTimeline);
  });

  it("opens scene reframe from an Opus-style double click or X shortcut", () => {
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={12}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const canvas = screen.getByLabelText("Vertical clip preview").querySelector(".portrait-preview");
    expect(canvas).not.toBeNull();
    fireEvent.doubleClick(canvas!);
    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(window, { key: "x" });
    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toBeInTheDocument();
  });

  it("drags the visible Show Stack camera even when pointer capture reports late", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, layout: "show_stack" as const, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const stage = container.querySelector(".camera-drag-surface") as HTMLDivElement;
    stage.setPointerCapture = vi.fn();
    // Chromium shells can deliver the active pointer before their capture
    // query flips to true. Camera movement must not stall in that window.
    stage.hasPointerCapture = vi.fn(() => false);
    stage.releasePointerCapture = vi.fn();
    stage.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));

    fireEvent.pointerDown(stage, { button: 0, clientX: 100, clientY: 250, pointerId: 8 });
    fireEvent.pointerMove(stage, { clientX: 140, clientY: 250, pointerId: 8 });
    fireEvent.pointerUp(stage, { clientX: 140, clientY: 250, pointerId: 8 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: { x: .55, y: .5, zoom: 1 } }),
      ],
    }), sceneTimeline);
  });

  it("nudges and zooms only the focused camera scene with the keyboard", () => {
    const onCommitTimeline = vi.fn();
    const onSelectCamera = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, layout: "show_stack" as const, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onSelectCamera={onSelectCamera}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const camera = screen.getByRole("application", { name: "Drag camera position for scene 2" });
    expect(camera).toHaveAttribute("tabindex", "0");
    expect(camera).toHaveAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight ArrowUp ArrowDown + -");

    fireEvent.keyDown(camera, { key: "ArrowRight" });
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: { x: .76, y: .5, zoom: 1 } }),
      ],
    }), sceneTimeline);

    fireEvent.keyDown(camera, { key: "+" });
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: { x: .75, y: .5, zoom: 1.05 } }),
      ],
    }), sceneTimeline);
    expect(onSelectCamera).toHaveBeenCalledTimes(2);
  });

  it("keeps scene-specific zoom resizing active after the pointer leaves its handle", () => {
    const onCommitTimeline = vi.fn();
    const sceneTimeline = {
      ...timeline,
      camera_scenes: [
        { id: "one", start: 10, end: 15, crop: { x: .25, y: .5, zoom: 1 } },
        { id: "two", start: 15, end: 20, crop: { x: .75, y: .5, zoom: 1 } },
      ],
    };
    const { container } = render(
      <PreviewStage
        candidate={candidate}
        currentTime={16}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={sceneTimeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    const frame = container.querySelector(".crop-frame") as HTMLDivElement;
    frame.getBoundingClientRect = vi.fn(() => ({
      bottom: 400, height: 400, left: 0, right: 200, top: 0, width: 200, x: 0, y: 0, toJSON: () => ({}),
    }));
    const handle = screen.getByRole("button", { name: "Resize camera from bottom right" });
    handle.setPointerCapture = vi.fn();
    handle.hasPointerCapture = vi.fn(() => false);
    handle.releasePointerCapture = vi.fn();

    fireEvent.pointerDown(handle, { button: 0, clientX: 190, clientY: 390, pointerId: 9 });
    fireEvent.pointerMove(window, { clientX: 145, clientY: 295, pointerId: 9 });
    fireEvent.pointerUp(window, { clientX: 145, clientY: 295, pointerId: 9 });

    expect(onCommitTimeline).toHaveBeenCalledWith(expect.objectContaining({
      camera_scenes: [
        expect.objectContaining({ id: "one", crop: { x: .25, y: .5, zoom: 1 } }),
        expect.objectContaining({ id: "two", crop: expect.objectContaining({ x: .75, y: .5, zoom: 2 }) }),
      ],
    }), sceneTimeline);
  });

  it("opens full-frame face tracking from the unified Face tracker popover", () => {
    const onOpenCamera = vi.fn();
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={vi.fn()}
        onOpenCamera={onOpenCamera}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Face tracker" }));
    fireEvent.click(screen.getByRole("button", { name: /Pick in full frame/i }));
    expect(onOpenCamera).toHaveBeenCalledTimes(1);
  });

  it("dismisses face tracker and reframe dialogs on outside click or Escape", () => {
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={vi.fn()}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={timeline}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Face tracker" }));
    expect(screen.getByRole("dialog", { name: "Face tracker controls" })).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("dialog", { name: "Face tracker controls" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open scene reframe" }));
    expect(screen.getByRole("dialog", { name: "Reframe this camera scene" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Reframe this camera scene" })).not.toBeInTheDocument();
  });

  it("matches the Opus crop, add-media and camera-options toolbar", () => {
    const onOpenCamera = vi.fn();
    const onOpenMedia = vi.fn();
    render(<PreviewStage candidate={candidate} currentTime={11} onCommitTimeline={vi.fn()} onOpenCamera={onOpenCamera} onOpenMedia={onOpenMedia} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={vi.fn()} playing={false} timeline={timeline} videoRef={createRef<HTMLVideoElement>()} />);

    fireEvent.click(screen.getByRole("button", { name: "Add media" }));
    expect(onOpenMedia).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "More camera options" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Track this scene/ }));
    expect(onOpenCamera).toHaveBeenCalledOnce();
  });

  it("pauses motion losslessly or turns off whole-clip tracking without changing each scene's current crop", () => {
    const onCommitTimeline = vi.fn();
    const tracked = {
      ...timeline,
      camera_scenes: [
        {
          id: "tracked",
          start: 10,
          end: 20,
          crop: { x: .72, y: .42, zoom: 1.6 },
          source: "agent" as const,
          keyframes: [
            { id: "one", time: 10, x: .7, y: .42, zoom: 1.6 },
            { id: "two", time: 20, x: .75, y: .42, zoom: 1.6 },
          ],
        },
      ],
      crop_keyframes: [],
    };
    render(
      <PreviewStage
        candidate={candidate}
        currentTime={10}
        onCommitTimeline={onCommitTimeline}
        onPlayingChange={vi.fn()}
        onPreviewTimeline={vi.fn()}
        onTimeChange={vi.fn()}
        playing={false}
        timeline={tracked}
        videoRef={createRef<HTMLVideoElement>()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Face tracker: ON" }));
    // Lossless hold-still switch replaces the separate Motion button
    fireEvent.click(screen.getByRole("switch", { name: /Hold camera still/i }));
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [expect.objectContaining({ id: "tracked", motion_enabled: false })],
    }));

    fireEvent.click(screen.getByRole("button", { name: /Turn off tracking on whole clip/i }));
    expect(onCommitTimeline).toHaveBeenLastCalledWith(expect.objectContaining({
      camera_scenes: [expect.objectContaining({ crop: { x: .72, y: .42, zoom: 1.6 }, keyframes: [], source: "manual" })],
      crop_keyframes: [],
    }));
  });
});


describe("prepared cut playback", () => {
  const playback = {key:"cut-preview",media_url:"/short-preview.mp4",duration:6,status:"ready" as const,progress:1,segments:[{sourceStart:10,sourceEnd:12,mediaStart:0,mediaEnd:2},{sourceStart:16,sourceEnd:20,mediaStart:2,mediaEnd:6}]};
  it("renders the prepared media and publishes original caption times without automatic cut seeks", () => {
    const onTimeChange=vi.fn();const onPlayingChange=vi.fn();
    render(<PreviewStage playback={playback} candidate={candidate} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={onPlayingChange} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={{...timeline,cuts:[{id:"cut",start:12,end:16}]}} videoRef={createRef<HTMLVideoElement>()}/>);
    const video=screen.getByLabelText("Clip preview") as HTMLVideoElement;
    expect(video.getAttribute("src")).toBe("/short-preview.mp4");
    Object.defineProperty(video,"paused",{value:false});
    video.currentTime=2.1;fireEvent.timeUpdate(video);
    expect(video.currentTime).toBe(2.1);expect(onTimeChange).toHaveBeenLastCalledWith(16.1);
    video.currentTime=6;fireEvent.ended(video);expect(onPlayingChange).toHaveBeenLastCalledWith(false);expect(onTimeChange).toHaveBeenLastCalledWith(20);
  });
  it("preserves a paused source position when switching from the episode into prepared media",()=>{
    const props={candidate,currentTime:18,timeline,videoRef:createRef<HTMLVideoElement>(),playing:false,onTimeChange:vi.fn(),onPlayingChange:vi.fn(),onPreviewTimeline:vi.fn(),onCommitTimeline:vi.fn()};
    const {rerender}=render(<PreviewStage {...props}/>);rerender(<PreviewStage {...props} playback={playback}/>);
    const video=screen.getByLabelText("Clip preview") as HTMLVideoElement;video.currentTime=0;fireEvent.timeUpdate(video);expect(props.onTimeChange).not.toHaveBeenCalled();fireEvent.loadedMetadata(video);expect(video.currentTime).toBe(4);
  });
});


describe("non-blocking deletion playback",()=>{
 const base={key:"warm",media_url:"/warm.mp4",duration:6,status:"ready" as const,progress:1,segments:[{sourceStart:10,sourceEnd:12,mediaStart:0,mediaEnd:2},{sourceStart:16,sourceEnd:20,mediaStart:2,mediaEnd:6}]};
 it("skips a new deletion without seeking backwards at an already-baked cut",()=>{
  const edit={...timeline,cuts:[{id:"old",start:12,end:16},{id:"new",start:17,end:18}]};const onTimeChange=vi.fn();
  render(<PreviewStage playback={{...base,dynamicCuts:true}} updating candidate={candidate} currentTime={10} onCommitTimeline={vi.fn()} onPlayingChange={vi.fn()} onPreviewTimeline={vi.fn()} onTimeChange={onTimeChange} playing={false} timeline={edit} videoRef={createRef<HTMLVideoElement>()}/>);
  const video=screen.getByLabelText("Clip preview") as HTMLVideoElement;Object.defineProperty(video,"paused",{value:false});
  video.currentTime=2.1;fireEvent.timeUpdate(video);expect(video.currentTime).toBe(2.1);expect(onTimeChange).toHaveBeenLastCalledWith(16.1);
  video.currentTime=3.05;fireEvent.timeUpdate(video);expect(video.currentTime).toBe(4);expect(onTimeChange).toHaveBeenLastCalledWith(18);
  fireEvent.seeked(video);video.currentTime=4.2;fireEvent.timeUpdate(video);expect(video.currentTime).toBe(4.2);
 });
 it("moves a playhead inside newly deleted footage to kept footage without reloading the video",()=>{
  const ref=createRef<HTMLVideoElement>();const onTimeChange=vi.fn();
  const props={candidate,currentTime:17.2,onCommitTimeline:vi.fn(),onPlayingChange:vi.fn(),onPreviewTimeline:vi.fn(),onTimeChange,playing:false,videoRef:ref};
  const {rerender}=render(<PreviewStage {...props} timeline={{...timeline,cuts:[{id:"old",start:12,end:16}]}} playback={base}/>);
  const video=screen.getByLabelText("Clip preview") as HTMLVideoElement;video.currentTime=3.2;
  rerender(<PreviewStage {...props} timeline={{...timeline,cuts:[{id:"old",start:12,end:16},{id:"new",start:17,end:18}]}} playback={{...base,dynamicCuts:true}}/>);
  expect(screen.getByLabelText("Clip preview")).toBe(video);expect(video.getAttribute("src")).toBe("/warm.mp4");expect(video.currentTime).toBe(4);expect(onTimeChange).toHaveBeenLastCalledWith(18);
 });
});

it('hides and restores caption preview without losing the words',()=>{
  const edit=createDefaultTimeline(10,20,[{id:'kept',text:'Preserved',start:10,end:11}]);
  const props={candidate,timeline:edit,currentTime:10.2,videoRef:createRef<HTMLVideoElement>(),playing:false,onTimeChange:vi.fn(),onPlayingChange:vi.fn(),onPreviewTimeline:vi.fn(),onCommitTimeline:vi.fn()};
  const {container,rerender}=render(<PreviewStage {...props}/>);
  expect(container.querySelector('.caption-overlay')).not.toBeNull();
  rerender(<PreviewStage {...props} timeline={{...edit,captions:{...edit.captions,style:{...edit.captions.style,enabled:false}}}}/>);
  expect(container.querySelector('.caption-overlay')).toBeNull();
  rerender(<PreviewStage {...props}/>);
  expect(container.querySelector('.caption-overlay')).toHaveTextContent('Preserved');
});
