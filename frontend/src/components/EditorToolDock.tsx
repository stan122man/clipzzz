import { BetweenHorizontalStart, Captions, Check, Clapperboard, Image, Layers, LoaderCircle, Pause, Play, Plus, Scissors, Search, Sparkles, Trash2, Type, Upload, Volume2, X } from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { api, ApiError } from "../api";
import { addCut, clipTimeToSourceTime, effectiveClipDuration, sourceTimeToClipTime } from "../lib/timeline";
import type { CandidateDetail, ClipTemplate, EditTimeline, EditorMediaAsset, MusicCatalogTrack, Profile, TextOverlay, TextOverlayStyle, TimelineMusic, TimelineMusicSegment, TimelineOverlay } from "../types";
import { AudioLevels } from "./AudioLevels";
import { BrollGeometryControls } from "./BrollGeometryControls";
import { EditorImageMaker } from "./EditorImageMaker";
import { brollDuration, isVideoBroll, trimBroll } from "../lib/brollEditing";
import { loadBrollDuration, useBrollDurations } from "../lib/useBrollDurations";
import { CameraTrackerPanel } from "./CameraTrackerPanel";
import { MusicStartPicker } from "./MusicStartPicker";
import { contentTypeBrandName, CreateBrandTemplateDialog, orderedBrandProfiles } from "./CreateBrandTemplateDialog";
import { InspectorPanel, type InspectorTab, type QuickAction } from "./InspectorPanel";

interface EditorToolDockProps {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  currentTime: number;
  onTimeline: (timeline: EditTimeline) => void;
  onQuickAction: (action: QuickAction) => void;
  onSeek?: (time: number) => void;
  activeTool?: EditorTool | null;
  onActiveTool?: (tool: EditorTool | null) => void;
  selectedMusicId?: string;
  musicRequest?: number;
  onSelectedMusicId?: (id: string) => void;
  selectedTextId?: string | null;
  onSelectedTextId?: (id: string | null) => void;
  selectedOverlayId?: string | null;
  onSelectedOverlayId?: (id: string | null) => void;
  selectedSceneIds?: string[];
}

export type EditorTool = InspectorTab | "image-maker" | "tracking" | "enhance" | "media" | "brand" | "broll" | "transitions" | "text";

const TOOLS: Array<{ id: EditorTool; label: string; description: string; icon: typeof Sparkles }> = [
  { id: "enhance", label: "AI enhance", description: "Automatic subject direction", icon: Sparkles },
  { id: "captions", label: "Captions", description: "Style and corrections", icon: Captions },
  { id: "image-maker", label: "AI Image Maker", description: "Images inspired by this clip", icon: Sparkles },
  { id: "media", label: "Media", description: "Upload and added media", icon: Image },
  { id: "brand", label: "Brand template", description: "Saved show style", icon: Layers },
  { id: "broll", label: "B-Roll", description: "Images and video layers", icon: Clapperboard },
  { id: "transitions", label: "Transitions", description: "Scene change controls", icon: BetweenHorizontalStart },
  { id: "text", label: "Text", description: "Add and style text", icon: Type },
  { id: "audio", label: "Audio", description: "Music and source audio", icon: Volume2 },
];

const mediaTabs: Array<{ id: "all" | EditorMediaAsset["kind"]; label: string }> = [
  { id: "all", label: "All" },
  { id: "image", label: "Images" },
  { id: "video", label: "Videos" },
  { id: "audio", label: "Audio" },
];

const transitionStyles: Array<{ id: NonNullable<EditTimeline["transition"]>["style"]; label: string }> = [
  { id: "cross_fade", label: "Cross fade" },
  { id: "cross_zoom", label: "Cross zoom" },
  { id: "zoom_in", label: "Zoom in" },
  { id: "zoom_out", label: "Zoom out" },
  { id: "fade_in", label: "Fade in" },
  { id: "fade_out", label: "Fade out" },
];

const defaultTextStyle: TextOverlayStyle = {
  fontFamily: "Montserrat",
  fontSize: 64,
  fontWeight: 900,
  italic: false,
  underline: false,
  color: "#ffffff",
  backgroundColor: "#000000",
  backgroundEnabled: false,
  borderRadius: 0,
  width: 75,
  align: "center",
};

function makeOverlay(asset: EditorMediaAsset, timeline: EditTimeline, currentTime: number): TimelineOverlay {
  if (asset.kind === "video" && (!asset.durationSeconds || asset.durationSeconds < .200001)) throw new Error("This video is too short, or its length could not be read.");
  const roomAfter = Math.max(0, timeline.clip_end - currentTime);
  const start = roomAfter >= .2 ? currentTime : Math.max(timeline.clip_start, timeline.clip_end - 5);
  return {
    id: `overlay-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    asset: asset.asset,
    start,
    end: Math.min(timeline.clip_end, start + (asset.kind === "image" ? 2 : asset.durationSeconds!)),
    placement: "fullscreen",
    asset_start: 0,
    ...(asset.kind === "video" ? {asset_duration:asset.durationSeconds} : {}),
  };
}

function MediaLibrary({ currentTime, includeAudio = false, onlyAudio = false, onChooseAudio, onAddedOverlay, timeline, onTimeline }: Pick<EditorToolDockProps, "currentTime" | "timeline" | "onTimeline"> & { includeAudio?: boolean; onlyAudio?: boolean; onChooseAudio?: (asset: EditorMediaAsset) => void; onAddedOverlay?: (id: string) => void }) {
  const [assets, setAssets] = useState<EditorMediaAsset[]>([]);
  const [activeTab, setActiveTab] = useState<"all" | EditorMediaAsset["kind"]>("all");
  const [loading, setLoading] = useState(true);
  const [importing, setImporting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const addingRef = useRef(false);
  const [addingVideo,setAddingVideo] = useState(false);
  const latestRef = useRef({timeline,currentTime,onTimeline,onAddedOverlay});
  latestRef.current = {timeline,currentTime,onTimeline,onAddedOverlay};
  const fileInputRef = useRef<HTMLInputElement>(null);
  const chooseAudioRef = useRef(onChooseAudio);
  chooseAudioRef.current = onChooseAudio;
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);

  useEffect(() => {
    let live = true;
    setLoading(true);
    void api.editorMedia().then((items) => { if (live) setAssets(items); }).catch((reason) => { if (live && !(reason instanceof ApiError && reason.status === 404)) setError(reason instanceof Error ? reason.message : "Could not load media"); }).finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, []);

  const visible = useMemo(() => assets.filter((asset) => (onlyAudio ? asset.kind === "audio" : includeAudio || asset.kind !== "audio") && (activeTab === "all" || asset.kind === activeTab)), [activeTab, assets, includeAudio, onlyAudio]);
  const uploadFiles = async (files: FileList | File[]) => {
    const selected = Array.from(files);
    if (!selected.length) return;
    if (onlyAudio && (selected.length !== 1 || !/\.(mp3|wav|m4a|aac)$/i.test(selected[0].name))) {
      setError("Choose one MP3, WAV, M4A or AAC music file."); return;
    }
    setImporting(true); setError("");
    try {
      for (const file of selected) {
        const asset = await api.uploadEditorMedia(file);
        if (!mountedRef.current) return;
        setAssets((current) => [asset, ...current.filter((item) => item.id !== asset.id)]);
        if (onlyAudio && asset.kind === "audio") chooseAudioRef.current?.(asset);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not add media");
    } finally {
      setImporting(false);
    }
  };
  const addToTimeline = async (asset: EditorMediaAsset) => {
    if (asset.kind === "audio") { onChooseAudio?.(asset); return; }
    if (addingRef.current) return;
    addingRef.current = true; setError(""); setAddingVideo(asset.kind === "video");
    try {
      const duration = asset.kind === "video" ? asset.durationSeconds ?? await loadBrollDuration(asset.asset) : undefined;
      if (!mountedRef.current) return;
      const latest = latestRef.current;
      const overlay = makeOverlay({...asset,durationSeconds:duration}, latest.timeline, latest.currentTime);
      latest.onTimeline({ ...latest.timeline, overlays: [...(latest.timeline.overlays ?? []), overlay] });
      latest.onAddedOverlay?.(overlay.id);
    } catch (reason) { if (mountedRef.current) setError(reason instanceof Error ? reason.message : "Could not add video."); }
    finally { addingRef.current = false; if (mountedRef.current) setAddingVideo(false); }
  };

  return <div className="opus-media-library">
    {addingVideo && <small role="status">Reading video length…</small>}
    <div className={`media-upload-zone${dragging ? " is-dragging" : ""}${importing ? " is-disabled" : ""}`} onClick={() => { if (!importing) fileInputRef.current?.click(); }} onDragEnter={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={(event) => { event.preventDefault(); if (event.currentTarget === event.target) setDragging(false); }} onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); setDragging(false); if (!importing) void uploadFiles(event.dataTransfer.files); }} onKeyDown={(event) => { if (!importing && (event.key === "Enter" || event.key === " ")) fileInputRef.current?.click(); }} role="button" tabIndex={0}>
      <input accept={onlyAudio ? ".mp3,.wav,.m4a,.aac" : ".png,.jpg,.jpeg,.webp,.mp4,.mov,.webm,.mp3,.wav,.m4a,.aac"} aria-label={onlyAudio ? "Choose music file" : "Choose media files"} hidden multiple={!onlyAudio} onChange={(event) => { if (event.target.files) void uploadFiles(event.target.files); event.target.value = ""; }} ref={fileInputRef} type="file" />
      {importing ? <LoaderCircle className="spin" size={19} /> : <Upload size={19} />}
      <strong>{importing ? "Uploading…" : onlyAudio ? "Upload music" : "Drag files here or click to upload"}</strong>
      <small>{onlyAudio ? "Drop a song here · MP3, WAV, M4A or AAC" : `Images, video${includeAudio ? " and audio" : ""}`}</small>
      {onlyAudio && <small>Added straight to your timeline · drag to move or trim</small>}
    </div>
    {!onlyAudio && <div aria-label="Media type" className="media-filter-tabs" role="tablist">
      {mediaTabs.filter((tab) => includeAudio || tab.id !== "audio").map((tab) => <button aria-selected={activeTab === tab.id} className={activeTab === tab.id ? "active" : ""} key={tab.id} onClick={() => setActiveTab(tab.id)} role="tab" type="button">{tab.label}</button>)}
    </div>}
    {error && <p className="tool-error">{error}</p>}
    {loading ? <div className="media-empty"><LoaderCircle className="spin" size={18} /><span>Loading media…</span></div> : visible.length ? <div className="media-library-grid">
      {visible.map((asset) => <button aria-label={`Add ${asset.name}`} disabled={asset.kind === "audio" && !onChooseAudio} key={asset.id} onClick={() => addToTimeline(asset)} title={asset.kind === "audio" ? "Use as music" : `Add ${asset.name} at the playhead`} type="button">
        <span className={`media-thumb ${asset.kind}`}>{asset.kind === "image" ? <img alt="" src={asset.url} /> : asset.kind === "video" ? <video muted preload="metadata" src={asset.url} /> : <Volume2 size={23} />}</span>
        <strong>{asset.name}</strong><small>{asset.kind}</small>
      </button>)}
    </div> : <div className="media-empty"><Image size={22} /><strong>No media yet</strong><span>Upload a file to reuse it in this clip.</span></div>}
  </div>;
}

const musicCategories = ["All", "Upbeat", "Ambient", "Comedy", "Cinematic"] as const;

function newMusicTrack(asset: Pick<EditorMediaAsset, "asset" | "name" | "durationSeconds">, timeline: EditTimeline, currentTime: number): EditTimeline {
  const base: TimelineMusic = { asset: asset.asset, name: asset.name, start: timeline.clip_start, end: timeline.clip_end, asset_start: 0, volume: .15, fade_in: .35, fade_out: .8, ducking: .55 };
  if (!timeline.music) return { ...timeline, music: base };
  if ((timeline.music_tracks?.length ?? 0) >= 12) return timeline;
  const start = Math.max(timeline.clip_start, Math.min(currentTime, timeline.clip_end - .2));
  const end = clipTimeToSourceTime(timeline, Math.min(effectiveClipDuration(timeline), sourceTimeToClipTime(timeline, start) + Math.max(.2, asset.durationSeconds ?? 16)));
  const segment: TimelineMusicSegment = { ...base, id: `music-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, start, end };
  return { ...timeline, music_tracks: [...(timeline.music_tracks ?? []), segment] };
}

function MusicCatalogue({ currentTime, timeline, onTimeline, onSelectedMusicId }: Pick<EditorToolDockProps, "currentTime" | "timeline" | "onTimeline" | "onSelectedMusicId">) {
  const [tracks, setTracks] = useState<MusicCatalogTrack[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<(typeof musicCategories)[number]>("All");
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [preparingId, setPreparingId] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const mountedRef = useRef(true);
  const latestRef = useRef({ timeline, currentTime, onTimeline, onSelectedMusicId });
  latestRef.current = { timeline, currentTime, onTimeline, onSelectedMusicId };

  useEffect(() => {
    mountedRef.current = true;
    let active = true;
    setLoading(true);
    api.musicCatalog().then((items) => { if (active) setTracks(items); }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : "Could not load local music");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; mountedRef.current = false; audioRef.current?.pause(); };
  }, []);

  const visible = tracks.filter((track) => (
    (category === "All" || track.category === category)
    && `${track.name} ${track.mood} ${track.category}`.toLowerCase().includes(query.trim().toLowerCase())
  ));
  const togglePreview = (track: MusicCatalogTrack) => {
    const audio = audioRef.current;
    if (!audio) return;
    if (playingId === track.id) {
      audio.pause();
      setPlayingId(null);
      return;
    }
    audio.pause();
    audio.src = track.url;
    audio.currentTime = 0;
    audio.volume = .32;
    audio.loop = true;
    setPlayingId(track.id);
    void audio.play().catch(() => setPlayingId(null));
  };
  const useTrack = async (track: MusicCatalogTrack) => {
    setPreparingId(track.id); setError("");
    try {
      const prepared = await api.prepareMusic(track.id);
      if (!mountedRef.current) return;
      const latest = latestRef.current;
      const next = newMusicTrack(prepared, latest.timeline, latest.currentTime);
      latest.onTimeline(next);
      latest.onSelectedMusicId?.(latest.timeline.music ? next.music_tracks?.at(-1)?.id ?? "primary" : "primary");
    } catch (reason) {
      if (mountedRef.current) setError(reason instanceof Error ? reason.message : "Could not prepare this music track");
    } finally {
      if (mountedRef.current) setPreparingId(null);
    }
  };

  return <section className="music-catalogue">
    <audio ref={audioRef} />
    <div className="music-catalogue-heading"><span>ROYALTY-FREE MUSIC</span><small>Generated locally · safe to export</small></div>
    <label className="music-search"><Search size={14} /><input aria-label="Search royalty-free music" onChange={(event) => setQuery(event.target.value)} placeholder="Search royalty-free music" type="search" value={query} /></label>
    <div aria-label="Music category" className="music-category-tabs" role="tablist">{musicCategories.map((item) => <button aria-selected={category === item} className={category === item ? "active" : ""} key={item} onClick={() => setCategory(item)} role="tab" type="button">{item}</button>)}</div>
    {loading ? <div className="media-empty"><LoaderCircle className="spin" size={18} /><span>Creating the local music library…</span></div>
      : error ? <p className="tool-error">{error}</p>
        : <div className="music-track-list">{visible.map((track) => {
          const selected = timeline.music?.asset === track.asset || timeline.music_tracks?.some((item) => item.asset === track.asset);
          return <article className={selected ? "selected" : ""} key={track.id}>
            <button aria-label={`${playingId === track.id ? "Pause" : "Preview"} ${track.name}`} className="music-preview-button" onClick={() => togglePreview(track)} style={{ "--track-color": track.color } as CSSProperties} type="button">{playingId === track.id ? <Pause fill="currentColor" size={14} /> : <Play fill="currentColor" size={14} />}</button>
            <div><strong>{track.name}</strong><span>{track.mood}</span><small>{track.category} · {track.bpm} BPM · loop</small></div>
            <button aria-label={`Use ${track.name}`} className="music-use-button" disabled={preparingId !== null} onClick={() => void useTrack(track)} type="button">{preparingId === track.id ? <LoaderCircle className="spin" size={13} /> : selected ? <Check size={14} /> : "Use"}</button>
          </article>;
        })}{!visible.length && <div className="media-empty"><Volume2 size={20} /><strong>No matching music</strong><span>Try another search or mood.</span></div>}</div>}
  </section>;
}

function BrollPanel({ currentTime, timeline, onTimeline, selectedOverlayId, onSelectedOverlayId }: Pick<EditorToolDockProps, "currentTime" | "timeline" | "onTimeline" | "selectedOverlayId" | "onSelectedOverlayId"> ) {
  const durations = useBrollDurations(timeline.overlays);
  const changeOverlay = (id: string, patch: Partial<TimelineOverlay>) => onTimeline({ ...timeline, overlays: (timeline.overlays ?? []).map((overlay) => {
    if (overlay.id !== id) return overlay;
    if (patch.start !== undefined) return trimBroll(overlay,"start",patch.start,timeline.clip_start,timeline.clip_end,durations);
    if (patch.end !== undefined) return trimBroll(overlay,"end",patch.end,timeline.clip_start,timeline.clip_end,durations);
    return {...overlay,...patch};
  }) });
  const activeOverlayId = selectedOverlayId ?? timeline.overlays?.at(-1)?.id;
  return <div className="tool-utility-panel broll-panel">
    <section><span>IN THIS CLIP</span><strong>{timeline.overlays?.length ?? 0} media layers</strong><small>Click a library item to place it at the playhead, then choose full screen or free position.</small></section>
    <div className="tool-overlay-list">{timeline.overlays?.map((overlay) => {
      const selected = overlay.id === activeOverlayId;
      return <div className={selected ? "selected" : ""} key={overlay.id} onClick={() => onSelectedOverlayId?.(overlay.id)}>
        <span>{overlay.asset.split(/[\\/]/).at(-1)}</span><small className="overlay-row-duration">{(sourceTimeToClipTime(timeline, overlay.end) - sourceTimeToClipTime(timeline, overlay.start)).toFixed(1)}s · {overlay.placement === "free" ? "free" : "full"}</small>
        {selected && <>
          <label><small>Layout</small><select aria-label={`Layout ${overlay.asset}`} onChange={(event) => changeOverlay(overlay.id, { placement: event.target.value as TimelineOverlay["placement"], x: overlay.x ?? 12.5, y: overlay.y ?? 15, width: overlay.width ?? 75 })} value={overlay.placement}><option value="fullscreen">Full screen</option><option value="free">Free position</option>{/\.(mp4|mov|webm)$/i.test(overlay.asset) && <option value="story_bottom">Movie lower panel</option>}</select></label>
          {overlay.placement === "free" && <BrollGeometryControls overlay={overlay} canvasRatio={Math.max(1, timeline.output.width) / Math.max(1, timeline.output.height)} onChange={patch => changeOverlay(overlay.id, patch)} />}
          {isVideoBroll(overlay) && <small>{brollDuration(overlay,durations) ? `Original video: ${brollDuration(overlay,durations)!.toFixed(1)}s · edges stop at the video limits` : "Reading video length… Re-add this video if its length cannot be read."}</small>}
          <label><small>Start on clip</small><input disabled={isVideoBroll(overlay) && !brollDuration(overlay,durations)} aria-label={`Start ${overlay.asset}`} max={Math.max(0, sourceTimeToClipTime(timeline, overlay.end) - .2)} min="0" onChange={(event) => changeOverlay(overlay.id, { start: clipTimeToSourceTime(timeline, Number(event.target.value)) })} step=".1" type="number" value={sourceTimeToClipTime(timeline, overlay.start).toFixed(1)} /></label>
          <label><small>End on clip</small><input disabled={isVideoBroll(overlay) && !brollDuration(overlay,durations)} aria-label={`End ${overlay.asset}`} max={sourceTimeToClipTime(timeline, Math.min(timeline.clip_end, brollDuration(overlay,durations) ? overlay.start + Math.max(0,brollDuration(overlay,durations)! - (overlay.asset_start ?? 0)) : timeline.clip_end))} min={sourceTimeToClipTime(timeline, overlay.start) + .2} onChange={(event) => changeOverlay(overlay.id, { end: clipTimeToSourceTime(timeline, Number(event.target.value)) })} step=".1" type="number" value={sourceTimeToClipTime(timeline, overlay.end).toFixed(1)} /></label>
          <button aria-label={`Remove ${overlay.asset}`} onClick={() => { const remaining = timeline.overlays?.filter((item) => item.id !== overlay.id) ?? []; onSelectedOverlayId?.(remaining.at(-1)?.id ?? null); onTimeline({ ...timeline, overlays: remaining }); }} type="button"><Trash2 size={13} /></button>
        </>}
      </div>;
    })}{!timeline.overlays?.length && <p>No B-roll has been added to this clip.</p>}</div>
    <MediaLibrary currentTime={currentTime} onAddedOverlay={(id) => onSelectedOverlayId?.(id)} onTimeline={onTimeline} timeline={timeline} />
  </div>;
}

const voiceOptions = [
  { value: "Microsoft George", label: "George · UK male" },
  { value: "Microsoft Hazel", label: "Hazel · UK female" },
  { value: "Microsoft Susan", label: "Susan · UK female" },
  { value: "Microsoft Zira Desktop", label: "Zira · US female" },
] as const;

function VoiceoverPanel({ timeline, onTimeline }: Pick<EditorToolDockProps, "timeline" | "onTimeline">) {
  const [script, setScript] = useState("");
  const [voice, setVoice] = useState<(typeof voiceOptions)[number]["value"]>("Microsoft George");
  const [stability, setStability] = useState(.55);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const latestRef = useRef({ timeline, onTimeline });
  latestRef.current = { timeline, onTimeline };
  const generate = async () => {
    if (!script.trim()) return;
    setGenerating(true); setError("");
    try {
      const asset = await api.generateVoiceover(script.trim(), voice, stability);
      if (!mountedRef.current) return;
      const latest = latestRef.current;
      const end = Math.min(latest.timeline.clip_end, latest.timeline.clip_start + Math.max(.2, asset.durationSeconds ?? 5));
      latest.onTimeline({ ...latest.timeline, voiceover: { asset: asset.asset, name: asset.name, start: latest.timeline.clip_start, end, asset_start: 0, volume: 1 } });
    } catch (reason) {
      if (mountedRef.current) setError(reason instanceof Error ? reason.message : "Could not generate the voiceover");
    } finally {
      if (mountedRef.current) setGenerating(false);
    }
  };
  return <div className="tool-utility-panel voiceover-panel">
    <label><span>VOICEOVER HOOK SCRIPT</span><textarea onChange={(event) => setScript(event.target.value)} placeholder="Type your script here" rows={6} value={script} /></label>
    <label><span>SPEAKER VOICE</span><select onChange={(event) => setVoice(event.target.value as typeof voice)} value={voice}>{voiceOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
    <label><span>TONE STABILITY</span><input onChange={(event) => setStability(Number(event.target.value))} max="1" min="0" step=".01" type="range" value={stability} /><small>More variable — More stable</small></label>
    <label><span>ORIGINAL VIDEO AUDIO VOLUME</span><input max="1.5" min="0" onChange={(event) => onTimeline({ ...timeline, volume: Number(event.target.value) })} step=".01" type="range" value={timeline.volume} /><small>-100% · Normal · +50%</small></label>
    {timeline.voiceover && <section><span>GENERATED HOOK</span><strong>{timeline.voiceover.name}</strong><small>{(timeline.voiceover.end - timeline.voiceover.start).toFixed(1)} seconds from the clip start</small><button aria-label="Remove voiceover hook" onClick={() => { const next = { ...timeline }; delete next.voiceover; onTimeline(next); }} type="button"><Trash2 size={13} /> Remove</button></section>}
    {error && <p className="tool-error">{error}</p>}
    <button className="primary-button" disabled={!script.trim() || generating} onClick={() => void generate()} type="button">{generating ? <><LoaderCircle className="spin" size={14} /> Generating locally…</> : "Generate voiceover hook"}</button>
    <p>Generated locally with your installed Windows voice. The track is previewed and included in export.</p>
  </div>;
}

function timelineWithTemplate(timeline: EditTimeline, template: ClipTemplate): EditTimeline {
  const captions = template.config.captions && typeof template.config.captions === "object" ? template.config.captions as Record<string, unknown> : {};
  const output = template.config.output && typeof template.config.output === "object" ? template.config.output as Record<string, unknown> : {};
  const layout = template.config.layout && typeof template.config.layout === "object" ? template.config.layout as Record<string, unknown> : {};
  const exportConfig = template.config.export && typeof template.config.export === "object" ? template.config.export as Record<string, unknown> : {};
  const format = typeof output.format === "string" ? output.format as EditTimeline["output"]["format"] : timeline.output.format;
  const sizes: Partial<Record<EditTimeline["output"]["format"], readonly [number, number]>> = { portrait_9_16: [1080, 1920], portrait_4_5: [1080, 1350], square_1_1: [1080, 1080], landscape_16_9: [1920, 1080] };
  const [fallbackW, fallbackH] = sizes[format] ?? [timeline.output.width, timeline.output.height];
  const width = Number(output.width ?? fallbackW);
  const height = Number(output.height ?? fallbackH);
  return {
    ...timeline,
    template_id: template.id,
    layout: (typeof layout.mode === "string" ? layout.mode : timeline.layout) as EditTimeline["layout"],
    crop: { x: Number(layout.x ?? timeline.crop.x), y: Number(layout.y ?? timeline.crop.y), zoom: Number(layout.zoom ?? timeline.crop.zoom) },
    output: { ...timeline.output, format, width, height, fps: Number(output.fps ?? timeline.output.fps) },
    export: { ...timeline.export, quality: Number(exportConfig.quality_crf ?? timeline.export.quality), folderTemplate: String(exportConfig.folder_template ?? timeline.export.folderTemplate), filenameTemplate: String(exportConfig.filename_template ?? timeline.export.filenameTemplate) },
    captions: { ...timeline.captions, style: { ...timeline.captions.style, fontFamily: String(captions.font_family ?? timeline.captions.style.fontFamily), fontSize: Number(captions.font_size ?? timeline.captions.style.fontSize), color: String(captions.primary_color ?? timeline.captions.style.color), highlightColor: String(captions.highlight_color ?? timeline.captions.style.highlightColor), outlineColor: String(captions.outline_color ?? timeline.captions.style.outlineColor), outlineWidth: Number(captions.outline_width ?? timeline.captions.style.outlineWidth), verticalPosition: Number(captions.vertical_position ?? timeline.captions.style.verticalPosition), uppercase: Boolean(captions.uppercase ?? timeline.captions.style.uppercase), maxWordsPerCard: Number(captions.max_words_per_card ?? timeline.captions.style.maxWordsPerCard), animation: String(captions.animation ?? timeline.captions.style.animation) as EditTimeline["captions"]["style"]["animation"], animationDurationMs: Number(captions.animation_duration_ms ?? timeline.captions.style.animationDurationMs), animationIntensity: Number(captions.animation_intensity ?? timeline.captions.style.animationIntensity) } },
  };
}

function templateConfigFromTimeline(timeline: EditTimeline): Record<string, unknown> {
  const style = timeline.captions.style;
  const validFormats = new Set(["portrait_9_16", "portrait_4_5", "square_1_1", "landscape_16_9"]);
  let format = timeline.output.format;
  if (!validFormats.has(format)) {
    const ratio = timeline.output.width > 0 && timeline.output.height > 0 ? timeline.output.width / timeline.output.height : 16 / 9;
    const formats = [
      ["portrait_9_16", 9 / 16], ["portrait_4_5", 4 / 5], ["square_1_1", 1], ["landscape_16_9", 16 / 9],
    ] as const;
    format = formats.reduce((closest, item) => Math.abs(Math.log(ratio / item[1])) < Math.abs(Math.log(ratio / closest[1])) ? item : closest)[0];
  }
  return {
    output: { format, width: timeline.output.width, height: timeline.output.height, fps: timeline.output.fps },
    captions: { font_family: style.fontFamily, font_size: style.fontSize, primary_color: style.color, highlight_color: style.highlightColor, outline_color: style.outlineColor, outline_width: style.outlineWidth, vertical_position: style.verticalPosition, uppercase: style.uppercase, max_words_per_card: style.maxWordsPerCard, animation: style.animation, animation_duration_ms: style.animationDurationMs, animation_intensity: style.animationIntensity },
    layout: { mode: timeline.layout, x: timeline.crop.x, y: timeline.crop.y, zoom: timeline.crop.zoom },
    export: { quality_crf: timeline.export.quality, folder_template: timeline.export.folderTemplate, filename_template: timeline.export.filenameTemplate },
  };
}

function BrandPanel({ candidate, timeline, onTimeline }: Pick<EditorToolDockProps, "candidate" | "timeline" | "onTimeline">) {
  const [templates, setTemplates] = useState<ClipTemplate[]>([]);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  useEffect(() => {
    let live = true;
    void Promise.all([api.bootstrap(), api.templates()]).then(([bootstrap, items]) => {
      if (!live) return;
      const active = items.filter((item) => !item.archived);
      setProfiles(bootstrap.profiles);
      setTemplates(active);
      const defaults = new Set(bootstrap.profiles.map((profile) => profile.defaultTemplateId).filter(Boolean));
      const preferred = defaults.has(timeline.template_id ?? candidate.templateId) ? timeline.template_id ?? candidate.templateId : bootstrap.profiles.find((profile) => profile.id === candidate.profileId)?.defaultTemplateId;
      setSelectedTemplateId(preferred ?? "");
    }).catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "Could not load brand templates"); });
    return () => { live = false; };
  }, [candidate.profileId]);
  const brandOptions = orderedBrandProfiles(profiles).map((profile) => ({ profile, template: templates.find((item) => item.id === profile.defaultTemplateId) })).filter((item): item is { profile: Profile; template: ClipTemplate } => Boolean(item.template));
  const current = templates.find((item) => item.id === selectedTemplateId);
  const [savedFlash, setSavedFlash] = useState(false);
  const savedFlashTimer = useRef<number | null>(null);
  useEffect(() => () => { if (savedFlashTimer.current !== null) window.clearTimeout(savedFlashTimer.current); }, []);
  const saveCurrent = async () => {
    if (!current) return;
    setBusy(true); setError(""); setMessage(""); setSavedFlash(false);
    try {
      const saved = await api.updateTemplate({ ...current, config: templateConfigFromTimeline(timeline) });
      setTemplates((items) => items.map((item) => item.id === saved.id ? saved : item));
      setMessage(`Saved this clip's design to ${contentTypeBrandName(profiles.find((item) => item.defaultTemplateId === saved.id)?.name ?? "the template")}.`);
      setSavedFlash(true);
      if (savedFlashTimer.current !== null) window.clearTimeout(savedFlashTimer.current);
      savedFlashTimer.current = window.setTimeout(() => setSavedFlash(false), 2800);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not save the template"); }
    finally { setBusy(false); }
  };
  // Selecting a card only chooses the save/apply target. Applying the
  // template's saved style onto the open clip is a separate, explicit action —
  // it used to happen on click, which silently wiped the clip's current design
  // right before "Save to template" re-saved the old style over itself.
  const selectTemplate = (template: ClipTemplate) => { setSelectedTemplateId(template.id); setMessage(""); setError(""); };
  const applyTemplate = () => {
    if (!current) return;
    onTimeline(timelineWithTemplate(timeline, current));
    setMessage(`Applied ${contentTypeBrandName(profiles.find((item) => item.defaultTemplateId === current.id)?.name ?? "the template")} style to this clip.`);
  };
  const createdTemplate = (created: ClipTemplate, createdProfile: Profile) => {
    setTemplates((items) => [...items.filter((item) => item.id !== created.id), created]);
    setProfiles((items) => [...items.filter((item) => item.id !== createdProfile.id), { ...createdProfile, defaultTemplateId: created.id }]);
    setSelectedTemplateId(created.id);
    onTimeline(timelineWithTemplate(timeline, created));
    setMessage(`Created ${contentTypeBrandName(createdProfile.name)} and saved this clip's design.`);
    setCreateOpen(false);
  };
  return <div className="tool-utility-panel brand-template-panel">
    <section className="brand-save-row"><span><strong>Brand template</strong><small>Save the open clip's current font, captions, frame and export style.</small></span><div className="brand-save-actions"><button className="brand-apply-button" disabled={!current || busy} onClick={applyTemplate} title="Replace this clip's design with the selected template's saved style" type="button">Apply to clip</button><button className={savedFlash ? "is-saved" : undefined} disabled={!current || busy} onClick={() => void saveCurrent()} type="button">{busy ? "Saving…" : savedFlash ? "✓ Saved" : `Save to ${contentTypeBrandName(profiles.find((item) => item.defaultTemplateId === current?.id)?.name ?? "template")}`}</button></div></section>
    {error && <p className="tool-error">{error}</p>}
    {message && <p className="setup-success" role="status">{message}</p>}
    <div className="brand-template-grid">{brandOptions.map(({ profile, template }) => <button aria-label={contentTypeBrandName(profile.name)} aria-pressed={template.id === selectedTemplateId} className={template.id === selectedTemplateId ? "active" : ""} key={profile.id} onClick={() => selectTemplate(template)} type="button"><i><Layers size={22} /></i><span><small>{template.name}</small><b>{String((template.config.output as Record<string, unknown> | undefined)?.format ?? "portrait_9_16") === "portrait_9_16" ? "9:16" : "Custom"}</b><strong>{contentTypeBrandName(profile.name)}</strong></span></button>)}<button aria-label="Create new template" className="brand-template-create-card" onClick={() => setCreateOpen(true)} type="button"><i><Plus size={23} /></i><span><small>Use this clip's current design</small><strong>Create new template</strong></span></button></div>
    {!profiles.length && !error && <div className="media-empty"><LoaderCircle className="spin" size={18} /><span>Loading templates…</span></div>}
    <label><span>EPISODE TAG</span><input onChange={(event) => onTimeline({ ...timeline, tag: event.target.value })} placeholder="Episode 12" value={timeline.tag ?? ""} /></label>
    {createOpen && <CreateBrandTemplateDialog config={templateConfigFromTimeline(timeline)} initialProfileId={candidate.profileId ?? profiles[0]?.id ?? ""} onClose={() => setCreateOpen(false)} onCreated={createdTemplate} profiles={profiles} sourceLabel="the open clip" />}
  </div>;
}

function EnhancePanel({ candidate, timeline, onTimeline, onNavigate }: Pick<EditorToolDockProps, "candidate" | "timeline" | "onTimeline"> & { onNavigate: (tool: EditorTool) => void }) {
  const removePauses = () => {
    let cuts = timeline.cuts;
    for (let index = 1; index < candidate.words.length; index += 1) {
      const start = candidate.words[index - 1].end;
      const end = candidate.words[index].start;
      if (end - start >= .5 && start >= timeline.clip_start && end <= timeline.clip_end) cuts = addCut(cuts, start + .04, end - .04);
    }
    onTimeline({ ...timeline, cuts });
  };
  const removeFillers = () => {
    const fillers = new Set(["um", "uh", "erm", "er", "ah", "hmm", "basically", "literally"]);
    let cuts = timeline.cuts;
    for (const word of candidate.words) {
      if (fillers.has(word.text.toLocaleLowerCase().replace(/[^a-z']/g, "")) && word.start >= timeline.clip_start && word.end <= timeline.clip_end) cuts = addCut(cuts, word.start, word.end);
    }
    onTimeline({ ...timeline, cuts });
  };
  const profanity = new Set(["fuck", "fucking", "fucked", "fucker", "shit", "bullshit", "bitch", "cunt", "dick", "cock", "pussy", "asshole", "motherfucker"]);
  const toggleCensor = (enabled: boolean) => {
    if (!enabled) { onTimeline({ ...timeline, censor_ranges: [] }); return; }
    const ranges = candidate.words
      .filter((word) => profanity.has(word.text.toLocaleLowerCase().replace(/[^a-z']/g, "")))
      .filter((word) => word.end >= timeline.clip_start && word.start <= timeline.clip_end)
      .map((word, index) => ({ id: `censor-${word.id || index}`, start: Math.max(timeline.clip_start, word.start - .03), end: Math.min(timeline.clip_end, word.end + .03), source: "system" as const }));
    onTimeline({ ...timeline, censor_ranges: ranges });
  };
  const removeBadTakes = () => {
    const normalized = candidate.words.map((word) => word.text.toLocaleLowerCase().replace(/[^a-z0-9']/g, ""));
    let cuts = timeline.cuts;
    let removed = 0;
    for (let index = 0; index < normalized.length - 1 && removed < 30; index += 1) {
      if (!normalized[index]) continue;
      if (candidate.words[index].start < timeline.clip_start || candidate.words[index].end > timeline.clip_end) continue;
      if (normalized[index] === normalized[index + 1] && candidate.words[index + 1].end <= timeline.clip_end && candidate.words[index + 1].start - candidate.words[index].end < .8) {
        cuts = addCut(cuts, candidate.words[index].start, candidate.words[index].end);
        removed += 1;
        continue;
      }
      for (let span = 4; span >= 2; span -= 1) {
        if (index + span * 2 > normalized.length) continue;
        const first = normalized.slice(index, index + span).join(" ");
        const second = normalized.slice(index + span, index + span * 2).join(" ");
        if (first === second && candidate.words[index + span * 2 - 1].end <= timeline.clip_end && candidate.words[index + span].start - candidate.words[index + span - 1].end < 1.2) {
          cuts = addCut(cuts, candidate.words[index].start, candidate.words[index + span - 1].end);
          removed += 1;
          index += span - 1;
          break;
        }
      }
    }
    onTimeline({ ...timeline, cuts });
  };
  const toggleAutoEmoji = (enabled: boolean) => {
    const existing = (timeline.text_overlays ?? []).filter((item) => !item.id.startsWith("emoji-auto-"));
    if (!enabled) { onTimeline({ ...timeline, text_overlays: existing }); return; }
    const emojiFor: Record<string, string> = { laugh: "😂", laughing: "😂", hilarious: "😂", dead: "💀", killed: "💀", love: "❤️", amazing: "🔥", best: "🔥", cat: "🐱", cats: "🐱", shocking: "😱", unbelievable: "😱" };
    const generated = candidate.words
      .map((word) => ({ word, emoji: emojiFor[word.text.toLocaleLowerCase().replace(/[^a-z]/g, "")] }))
      .filter((item): item is { word: typeof candidate.words[number]; emoji: string } => Boolean(item.emoji) && item.word.start >= timeline.clip_start && item.word.end <= timeline.clip_end)
      .slice(0, 12)
      .map(({ word, emoji }, index): TextOverlay => ({
        id: `emoji-auto-${word.id || index}`, text: emoji, start: word.start, end: Math.min(timeline.clip_end, Math.max(word.end + .8, word.start + .2)),
        x: index % 2 ? 12 : 72, y: index % 3 === 0 ? 20 : 30,
        style: { ...defaultTextStyle, fontFamily: "Segoe UI Emoji", fontSize: 96, fontWeight: 400, width: 18 },
      }));
    onTimeline({ ...timeline, text_overlays: [...existing, ...generated] });
  };
  return <div className="tool-utility-panel enhance-panel">
    <button onClick={removeFillers} type="button"><span><strong>Remove filler words</strong><small>Cut um, uh and common fillers</small></span></button>
    <button onClick={removePauses} type="button"><span><strong>Remove pauses</strong><small>Cut pauses of 0.5 seconds or longer</small></span></button>
    <button onClick={removeBadTakes} title="Remove immediate repeated words and restarted phrases" type="button"><span><strong>Remove bad takes</strong><small>Cut repeated words and restarted phrases</small></span></button>
    <label className="enhance-toggle"><span><strong>Auto censor</strong><small>Mute profanity and mask it in captions</small></span><input aria-label="Auto censor" checked={Boolean(timeline.censor_ranges?.length)} onChange={(event) => toggleCensor(event.target.checked)} role="switch" type="checkbox" /></label>
    <label className="enhance-toggle"><span><strong>Speech enhancement</strong><small>Clean steady background noise in export</small></span><input aria-label="Speech enhancement" checked={Boolean(timeline.speech_enhance)} onChange={(event) => onTimeline({ ...timeline, speech_enhance: event.target.checked })} role="switch" type="checkbox" /></label>
    <button onClick={() => onNavigate("broll")} type="button"><span><strong>AI Video B-Roll</strong><small>Add your generated or stock video</small></span></button>
    <button onClick={() => onNavigate("audio")} type="button"><span><strong>Video dubbing</strong><small>Open Audio, then choose Voiceover</small></span></button>
    <button onClick={() => onNavigate("broll")} type="button"><span><strong>AI Image B-Roll</strong><small>Add generated images at the playhead</small></span></button>
    <button onClick={() => onNavigate("broll")} type="button"><span><strong>Stock Video B-Roll</strong><small>Open the reusable media library</small></span></button>
    <button onClick={() => onNavigate("audio")} type="button"><span><strong>Auto generate voiceover hook</strong><small>Open Audio, then choose Voiceover</small></span></button>
    <label className="enhance-toggle"><span><strong>AI keywords highlighter</strong><small>Highlight the currently spoken word</small></span><input aria-label="AI keywords highlighter" checked={timeline.captions.style.animation === "highlight"} onChange={(event) => onTimeline({ ...timeline, captions: { ...timeline.captions, style: { ...timeline.captions.style, animation: event.target.checked ? "highlight" : "none" } } })} role="switch" type="checkbox" /></label>
    <label className="enhance-toggle"><span><strong>Auto speaker colors</strong><small>Give each identified speaker a consistent caption color</small></span><input aria-label="Auto speaker colors" checked={timeline.captions.style.speakerColors} onChange={(event) => onTimeline({ ...timeline, captions: { ...timeline.captions, style: { ...timeline.captions.style, speakerColors: event.target.checked } } })} role="switch" type="checkbox" /></label>
    <label className="enhance-toggle"><span><strong>AI emoji</strong><small>Add timed emoji layers to strong transcript keywords</small></span><input aria-label="AI emoji" checked={Boolean(timeline.text_overlays?.some((item) => item.id.startsWith("emoji-auto-")))} onChange={(event) => toggleAutoEmoji(event.target.checked)} role="switch" type="checkbox" /></label>
    <label className="enhance-toggle"><span><strong>Auto transitions</strong><small>Apply transitions at camera changes</small></span><input aria-label="AI auto transitions" checked={Boolean(timeline.transition?.enabled)} onChange={(event) => onTimeline({ ...timeline, transition: { enabled: event.target.checked, style: event.target.checked ? timeline.transition?.style === "none" || !timeline.transition ? "cross_fade" : timeline.transition.style : timeline.transition?.style ?? "none", duration: timeline.transition?.duration ?? .3 } })} role="switch" type="checkbox" /></label>
  </div>;
}

function UtilityPanel({ tool, candidate, currentTime, timeline, onTimeline, onSeek, selectedMusicId, onSelectedMusicId, selectedTextId, onSelectedTextId, selectedOverlayId, onSelectedOverlayId }: Pick<EditorToolDockProps, "candidate" | "currentTime" | "timeline" | "onTimeline" | "onSeek" | "selectedMusicId" | "onSelectedMusicId" | "selectedTextId" | "onSelectedTextId" | "selectedOverlayId" | "onSelectedOverlayId"> & { tool: EditorTool }) {
  const [internalSelectedTextId, setInternalSelectedTextId] = useState<string | null>(null);
  const activeSelectedTextId = selectedTextId === undefined ? internalSelectedTextId : selectedTextId;
  const chooseText = (id: string | null) => {
    if (onSelectedTextId) onSelectedTextId(id);
    else setInternalSelectedTextId(id);
  };
  const [internalSelectedMusicId, setInternalSelectedMusicId] = useState<string>("primary");
  const activeSelectedMusicId = selectedMusicId ?? internalSelectedMusicId;
  const chooseMusic = (id: string) => {
    if (onSelectedMusicId) onSelectedMusicId(id);
    else setInternalSelectedMusicId(id);
  };
  const [audioMode, setAudioMode] = useState<"music" | "sfx" | "voiceover">("music");
  const [generatingSfx, setGeneratingSfx] = useState<"pop" | "whoosh" | "impact" | null>(null);
  const [sfxError, setSfxError] = useState("");
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const latestUtilityRef = useRef({ candidateId: candidate.id, timeline, currentTime, onTimeline });
  latestUtilityRef.current = { candidateId: candidate.id, timeline, currentTime, onTimeline };
  const textOverlays = timeline.text_overlays ?? [];
  const selectedText = textOverlays.find((item) => item.id === activeSelectedTextId) ?? textOverlays.at(-1);
  const textStyle = selectedText?.style ?? defaultTextStyle;
  const musicSegments = [
    ...(timeline.music ? [{ id: "primary", track: timeline.music }] : []),
    ...(timeline.music_tracks ?? []).map((track) => ({ id: track.id, track })),
  ];
  const selectedMusic = musicSegments.find((item) => item.id === activeSelectedMusicId) ?? musicSegments.at(-1);
  const changeMusic = (patch: Partial<TimelineMusic>) => {
    if (!selectedMusic) return;
    if (selectedMusic.id === "primary") onTimeline({ ...timeline, music: { ...timeline.music!, ...patch } });
    else onTimeline({ ...timeline, music_tracks: (timeline.music_tracks ?? []).map((item) => item.id === selectedMusic.id ? { ...item, ...patch } : item) });
  };
  const removeMusic = () => {
    if (!selectedMusic) return;
    if (selectedMusic.id === "primary") {
      const [promoted, ...remaining] = timeline.music_tracks ?? [];
      const next = { ...timeline, music_tracks: remaining };
      if (promoted) {
        const { id: _id, ...track } = promoted;
        next.music = track;
      } else delete next.music;
      chooseMusic(promoted ? "primary" : remaining.at(-1)?.id ?? "primary");
      onTimeline(next);
    } else {
      const remaining = (timeline.music_tracks ?? []).filter((item) => item.id !== selectedMusic.id);
      chooseMusic(remaining.at(-1)?.id ?? "primary");
      onTimeline({ ...timeline, music_tracks: remaining });
    }
  };
  const splitMusic = () => {
    if (!selectedMusic || (timeline.music_tracks?.length ?? 0) >= 12 || currentTime <= selectedMusic.track.start + .2 || currentTime >= selectedMusic.track.end - .2) return;
    const elapsed = sourceTimeToClipTime(timeline, currentTime) - sourceTimeToClipTime(timeline, selectedMusic.track.start);
    const first = { ...selectedMusic.track, end: currentTime, fade_out: 0 };
    const second: TimelineMusicSegment = {
      ...selectedMusic.track,
      id: `music-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      start: currentTime,
      asset_start: Math.max(0, selectedMusic.track.asset_start + elapsed),
      fade_in: 0,
    };
    if (selectedMusic.id === "primary") {
      onTimeline({ ...timeline, music: first, music_tracks: [...(timeline.music_tracks ?? []), second] });
    } else {
      onTimeline({ ...timeline, music_tracks: [...(timeline.music_tracks ?? []).map((item) => item.id === selectedMusic.id ? { ...item, ...first, id: item.id } : item), second] });
    }
    chooseMusic(second.id);
  };
  const changeText = (id: string, patch: Partial<TextOverlay>) => onTimeline({ ...timeline, text_overlays: textOverlays.map((item) => item.id === id ? { ...item, ...patch } : item) });
  const changeTextStyle = (patch: Partial<TextOverlayStyle>) => {
    if (selectedText) changeText(selectedText.id, { style: { ...selectedText.style, ...patch } });
  };
  const addText = () => {
    const id = `text-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const start = Math.min(currentTime, Math.max(timeline.clip_start, timeline.clip_end - .2));
    const next: TextOverlay = { id, text: "Add Headings", start, end: Math.min(timeline.clip_end, start + 5), x: 12.5, y: 15, style: { ...defaultTextStyle } };
    chooseText(id);
    onTimeline({ ...timeline, text_overlays: [...textOverlays, next] });
  };
  const addSoundEffect = async (style: "pop" | "whoosh" | "impact", automatic = false) => {
    const startedCandidateId = candidate.id;
    setGeneratingSfx(style); setSfxError("");
    try {
      const asset = await api.generateSoundEffect(style);
      if (!mountedRef.current || latestUtilityRef.current.candidateId !== startedCandidateId) return;
      const latest = latestUtilityRef.current;
      const duration = Math.max(.05, asset.durationSeconds ?? .4);
      const placements = automatic
        ? (latest.timeline.camera_scenes ?? []).slice(1, 13).map((scene) => scene.start)
        : [latest.currentTime];
      const starts = placements.length ? placements : [latest.currentTime];
      const effects = starts.map((placement, index) => {
        const start = Math.max(latest.timeline.clip_start, Math.min(placement, latest.timeline.clip_end - .05));
        return { id: `sfx-${Date.now()}-${index}`, asset: asset.asset, name: asset.name, start, end: Math.min(latest.timeline.clip_end, start + duration), asset_start: 0, volume: .55, style };
      });
      latest.onTimeline({ ...latest.timeline, sound_effects: [...(latest.timeline.sound_effects ?? []), ...effects] });
    } catch (reason) {
      if (mountedRef.current && latestUtilityRef.current.candidateId === startedCandidateId) {
        setSfxError(reason instanceof Error ? reason.message : "Could not create the sound effect");
      }
    }
    finally { if (mountedRef.current) setGeneratingSfx(null); }
  };
  if (tool === "media") return <div className="tool-utility-panel media-panel"><MediaLibrary key={candidate.id} currentTime={currentTime} onAddedOverlay={(id) => onSelectedOverlayId?.(id)} onTimeline={onTimeline} timeline={timeline} /><section><span>CURRENT SOURCE</span><strong>{candidate.sourceName}</strong><small>{candidate.sourceWidth ?? "—"} × {candidate.sourceHeight ?? "—"} · {candidate.sourceFps ? `${candidate.sourceFps.toFixed(2)} fps` : "Frame rate unavailable"}</small></section></div>;
  if (tool === "brand") return <BrandPanel candidate={candidate} onTimeline={onTimeline} timeline={timeline} />;
  if (tool === "broll") return <BrollPanel key={candidate.id} currentTime={currentTime} onSelectedOverlayId={onSelectedOverlayId} onTimeline={onTimeline} selectedOverlayId={selectedOverlayId} timeline={timeline} />;
  if (tool === "transitions") {
    const transition = timeline.transition ?? { enabled: false, style: "none" as const, duration: .3 };
    return <div className="tool-utility-panel transition-panel">
      <label className="transition-auto"><span><strong>Auto transitions</strong><small>Apply the chosen transition at every camera change.</small></span><input aria-label="Auto transitions" checked={transition.enabled} onChange={(event) => onTimeline({ ...timeline, transition: { ...transition, enabled: event.target.checked, style: event.target.checked && transition.style === "none" ? "cross_fade" : transition.style } })} role="switch" type="checkbox" /></label>
      <div><span>CUSTOM TRANSITIONS</span><div className="transition-preset-grid">{transitionStyles.map((preset) => <button aria-pressed={transition.enabled && transition.style === preset.id} className={transition.enabled && transition.style === preset.id ? "active" : ""} key={preset.id} onClick={() => onTimeline({ ...timeline, transition: { ...transition, enabled: true, style: preset.id } })} type="button"><i className={`transition-swatch ${preset.id}`} /><strong>{preset.label}</strong></button>)}</div></div>
      <label><span>DURATION</span><input aria-label="Transition duration" max="0.8" min="0.1" onChange={(event) => onTimeline({ ...timeline, transition: { ...transition, duration: Number(event.target.value) } })} step=".05" type="range" value={transition.duration} /><small>{transition.duration.toFixed(2)} seconds</small></label>
      <section><span>SCENE CHANGES</span><strong>{Math.max(0, (timeline.camera_scenes?.length ?? 1) - 1)} transitions</strong><small>Transitions stay attached to camera-scene boundaries.</small></section>
    </div>;
  }
  if (tool === "text") return <div className="tool-utility-panel text-tool-panel">
    <button aria-label="Add Text" className="add-text-button" onClick={addText} title="Add another independently timed text layer at the playhead" type="button"><Type size={17} /> Add Text <small>{textOverlays.length} layers</small></button>
    {!!textOverlays.length && <div aria-label="Text layers" className="text-layer-list">{textOverlays.map((item, index) => <button aria-pressed={item.id === selectedText?.id} className={item.id === selectedText?.id ? "active" : ""} key={item.id} onClick={() => chooseText(item.id)} type="button"><Type size={13} /><span>{item.text || `Text ${index + 1}`}</span><small>{(item.end - item.start).toFixed(1)}s</small></button>)}</div>}
    {!selectedText && <div className="media-empty"><Type size={22} /><strong>No text layers</strong><span>Add text at the playhead, then style and time it independently.</span></div>}
    {selectedText && <>
    <label><span>INPUT</span><textarea aria-label="Text content" onChange={(event) => changeText(selectedText.id, { text: event.target.value })} placeholder="Add Headings" rows={3} value={selectedText.text} /></label>
    <section className="text-font-settings"><span>FONT SETTINGS</span>
      <label><small>Typeface</small><select aria-label="Text typeface" onChange={(event) => changeTextStyle({ fontFamily: event.target.value })} value={textStyle.fontFamily}><option>Montserrat</option><option>Arial Black</option><option>Impact</option><option>Arial</option></select></label>
      <div className="text-size-row"><label><small>Color</small><input aria-label="Text color" onChange={(event) => changeTextStyle({ color: event.target.value })} type="color" value={textStyle.color} /></label><label><small>Size</small><input aria-label="Text size" max="180" min="12" onChange={(event) => changeTextStyle({ fontSize: Number(event.target.value) })} type="number" value={textStyle.fontSize} /></label></div>
      <label><small>Weight</small><select aria-label="Text weight" onChange={(event) => changeTextStyle({ fontWeight: Number(event.target.value) })} value={textStyle.fontWeight}><option value="400">Regular</option><option value="700">Bold</option><option value="900">Black</option></select></label>
      <div className="text-decoration-row"><span>Decoration</span><button aria-label="Italic text" aria-pressed={textStyle.italic} className={textStyle.italic ? "active" : ""} onClick={() => changeTextStyle({ italic: !textStyle.italic })} type="button"><em>I</em></button><button aria-label="Underline text" aria-pressed={textStyle.underline} className={textStyle.underline ? "active" : ""} onClick={() => changeTextStyle({ underline: !textStyle.underline })} type="button"><u>U</u></button></div>
      <div className="text-alignment-row"><span>Text Alignment</span>{(["left", "center", "right"] as const).map((align) => <button aria-label={`Align ${align}`} aria-pressed={textStyle.align === align} className={textStyle.align === align ? "active" : ""} key={align} onClick={() => changeTextStyle({ align })} type="button">{align === "left" ? "≡" : align === "center" ? "≡" : "≡"}</button>)}</div>
      <label className="text-outline-toggle"><span>Black outline</span><input aria-label="Black text outline" type="checkbox" checked={(textStyle.outlineWidth ?? 0) > 0} onChange={event => changeTextStyle({ outlineWidth: event.target.checked ? 4 : 0 })} /></label>
      {(textStyle.outlineWidth ?? 0) > 0 && <label>Outline thickness <input aria-label="Text outline thickness" type="range" min="1" max="20" step="1" value={textStyle.outlineWidth} onChange={event => changeTextStyle({ outlineWidth: Number(event.target.value) })}/><small>{textStyle.outlineWidth}px</small></label>}
      <label className="text-background-toggle"><span>Word's background color</span><input aria-label="Text background" checked={textStyle.backgroundEnabled} onChange={(event) => changeTextStyle({ backgroundEnabled: event.target.checked })} type="checkbox" /><input aria-label="Text background color" disabled={!textStyle.backgroundEnabled} onChange={(event) => changeTextStyle({ backgroundColor: event.target.value })} type="color" value={textStyle.backgroundColor} /></label>
      <label><small>Width · {textStyle.width}%</small><input aria-label="Text width" max="100" min="10" onChange={(event) => changeTextStyle({ width: Number(event.target.value) })} type="range" value={textStyle.width} /></label>
    </section>
    <section><span>POSITION</span><label>Horizontal <input aria-label="Text horizontal position" max="95" min="0" onChange={(event) => changeText(selectedText.id, { x: Number(event.target.value) })} step="1" type="range" value={selectedText.x} /></label><label>Vertical <input aria-label="Text vertical position" max="95" min="0" onChange={(event) => changeText(selectedText.id, { y: Number(event.target.value) })} step="1" type="range" value={selectedText.y} /></label></section>
    <section className="text-timing-settings"><span>TIMING ON CLIP</span><div><label><small>Start</small><input aria-label="Text start" max={Math.max(0, sourceTimeToClipTime(timeline, selectedText.end) - .2)} min="0" onChange={(event) => changeText(selectedText.id, { start: clipTimeToSourceTime(timeline, Number(event.target.value)) })} step=".1" type="number" value={sourceTimeToClipTime(timeline, selectedText.start).toFixed(1)} /></label><label><small>End</small><input aria-label="Text end" max={effectiveClipDuration(timeline)} min={sourceTimeToClipTime(timeline, selectedText.start) + .2} onChange={(event) => changeText(selectedText.id, { end: clipTimeToSourceTime(timeline, Number(event.target.value)) })} step=".1" type="number" value={sourceTimeToClipTime(timeline, selectedText.end).toFixed(1)} /></label></div><button className="remove-text-layer" onClick={() => { const next = textOverlays.filter((item) => item.id !== selectedText.id); chooseText(next.at(-1)?.id ?? null); onTimeline({ ...timeline, text_overlays: next }); }} type="button"><Trash2 size={13} /> Remove text</button></section>
    </>}
  </div>;
  if (tool === "audio") return <div className="tool-utility-panel audio-tool-panel">
    <div className="audio-mode-tabs"><button className={audioMode === "music" ? "active" : ""} onClick={() => setAudioMode("music")} type="button">Music</button><button className={audioMode === "sfx" ? "active" : ""} onClick={() => setAudioMode("sfx")} type="button">Auto SFX</button><button className={audioMode === "voiceover" ? "active" : ""} onClick={() => setAudioMode("voiceover")} type="button">Voiceover</button></div>
    {audioMode === "voiceover" ? <VoiceoverPanel onTimeline={onTimeline} timeline={timeline} /> : <>
    <section><span>Clip audio</span><strong>{Math.round(timeline.volume * 100)}%</strong><label><small>Original video audio</small><input aria-label="Clip audio" max="1" min="0" onChange={(event) => onTimeline({ ...timeline, volume: Number(event.target.value) })} step=".01" type="range" value={timeline.volume} /></label></section>
    <AudioLevels candidate={candidate} currentTime={currentTime} onSeek={onSeek} onTimeline={onTimeline} timeline={timeline} />
    {audioMode === "sfx" ? <>
      <section className="sfx-generator"><span>SOUND EFFECT</span><small>Add at the playhead, or place one at each camera change.</small><div>{(["pop", "whoosh", "impact"] as const).map((style) => <button disabled={Boolean(generatingSfx)} key={style} onClick={() => void addSoundEffect(style)} type="button">{generatingSfx === style ? <LoaderCircle className="spin" size={13} /> : <Volume2 size={13} />}{style[0].toUpperCase() + style.slice(1)}</button>)}</div><button className="auto-sfx-button" disabled={Boolean(generatingSfx)} onClick={() => void addSoundEffect("whoosh", true)} type="button">Auto place on camera changes</button></section>
      {sfxError && <p className="tool-error">{sfxError}</p>}
      <div className="sfx-list">{(timeline.sound_effects ?? []).map((effect) => <section key={effect.id}><span>{effect.style.toUpperCase()} · {sourceTimeToClipTime(timeline, effect.start).toFixed(1)}s on clip</span><label><small>Level · {Math.round(effect.volume * 100)}%</small><input aria-label={`Sound effect level ${effect.id}`} max="1" min="0" onChange={(event) => onTimeline({ ...timeline, sound_effects: timeline.sound_effects?.map((item) => item.id === effect.id ? { ...item, volume: Number(event.target.value) } : item) })} step=".01" type="range" value={effect.volume} /></label><button aria-label={`Remove sound effect ${effect.id}`} onClick={() => onTimeline({ ...timeline, sound_effects: timeline.sound_effects?.filter((item) => item.id !== effect.id) })} type="button"><Trash2 size={13} /> Remove</button></section>)}</div>
      {!timeline.sound_effects?.length && <div className="media-empty"><Volume2 size={22} /><strong>No sound effects</strong><span>Add a pop, whoosh or impact without leaving the editor.</span></div>}
    </> : <>
    <MediaLibrary currentTime={currentTime} includeAudio onlyAudio onChooseAudio={(asset) => { const next = newMusicTrack(asset, timeline, currentTime); onTimeline(next); chooseMusic(timeline.music ? next.music_tracks?.at(-1)?.id ?? "primary" : "primary"); }} onTimeline={onTimeline} timeline={timeline} />
    {!!musicSegments.length && <div aria-label="Music segments" className="music-segment-list">{musicSegments.map((item, index) => <button aria-label={`Select music segment ${index + 1} ${item.track.name}`} aria-pressed={item.id === selectedMusic?.id} className={item.id === selectedMusic?.id ? "active" : ""} key={item.id} onClick={() => chooseMusic(item.id)} type="button"><Volume2 size={12} /><span>{item.track.name}</span><small>{(sourceTimeToClipTime(timeline, item.track.end) - sourceTimeToClipTime(timeline, item.track.start)).toFixed(1)}s</small></button>)}</div>}
    {selectedMusic && <section className="selected-music">
      <span>SELECTED MUSIC · {musicSegments.findIndex((item) => item.id === selectedMusic.id) + 1} OF {musicSegments.length}</span>
      <strong>{selectedMusic.track.name}</strong>
      <small>{sourceTimeToClipTime(timeline, selectedMusic.track.start).toFixed(1)}s – {sourceTimeToClipTime(timeline, selectedMusic.track.end).toFixed(1)}s</small>
      <MusicStartPicker key={`${candidate.id}:${selectedMusic.id}:${selectedMusic.track.asset}`} track={selectedMusic.track} onChange={(asset_start) => changeMusic({ asset_start })} />
      <label><small>Music level · {Math.round(selectedMusic.track.volume * 100)}%</small><input aria-label="Music level" max="1" min="0" onChange={(event) => changeMusic({ volume: Number(event.target.value) })} step=".01" type="range" value={selectedMusic.track.volume} /></label>
      <button aria-label="Apply music level to all segments" onClick={() => onTimeline({ ...timeline, music: timeline.music ? { ...timeline.music, volume: selectedMusic.track.volume } : undefined, music_tracks: (timeline.music_tracks ?? []).map((item) => ({ ...item, volume: selectedMusic.track.volume })) })} type="button">Apply level to all</button>
      <label className="music-ducking-toggle"><span><strong>Auto ducking</strong><small>Lower this segment smoothly while someone is speaking.</small></span><input aria-label="Auto ducking" checked={(selectedMusic.track.ducking ?? 0) > 0} onChange={(event) => changeMusic({ ducking: event.target.checked ? .55 : 0 })} role="switch" type="checkbox" /></label>
      {(selectedMusic.track.ducking ?? 0) > 0 && <label><small>Duck amount · {Math.round((selectedMusic.track.ducking ?? 0) * 100)}%</small><input aria-label="Music duck amount" max="1" min=".1" onChange={(event) => changeMusic({ ducking: Number(event.target.value) })} step=".05" type="range" value={selectedMusic.track.ducking ?? .55} /></label>}
      <div className="selected-music-fades"><label><small>Fade in · {(selectedMusic.track.fade_in ?? 0).toFixed(2)}s</small><input aria-label="Music fade in" max="5" min="0" onChange={(event) => changeMusic({ fade_in: Number(event.target.value) })} step=".05" type="range" value={selectedMusic.track.fade_in ?? 0} /></label><label><small>Fade out · {(selectedMusic.track.fade_out ?? 0).toFixed(2)}s</small><input aria-label="Music fade out" max="5" min="0" onChange={(event) => changeMusic({ fade_out: Number(event.target.value) })} step=".05" type="range" value={selectedMusic.track.fade_out ?? 0} /></label></div>
      <div className="selected-music-actions"><button aria-label="Split music at playhead" disabled={(timeline.music_tracks?.length ?? 0) >= 12 || currentTime <= selectedMusic.track.start + .2 || currentTime >= selectedMusic.track.end - .2} onClick={splitMusic} type="button"><Scissors size={13} /> Split at playhead</button><button aria-label="Remove music" onClick={removeMusic} type="button"><Trash2 size={13} /> Remove</button></div>
    </section>}
    <MusicCatalogue currentTime={currentTime} onSelectedMusicId={chooseMusic} onTimeline={onTimeline} timeline={timeline} />
    </>}
    </>}
  </div>;
  return null;
}

function EditorToolDockComponent(props: EditorToolDockProps) {
  const [internalTool, setInternalTool] = useState<EditorTool | null>(null);
  const activeTool = props.activeTool === undefined ? internalTool : props.activeTool;
  const setActiveTool = (tool: EditorTool | null | ((current: EditorTool | null) => EditorTool | null)) => {
    const next = typeof tool === "function" ? tool(activeTool) : tool;
    if (props.onActiveTool) props.onActiveTool(next);
    else setInternalTool(next);
  };
  useEffect(() => {
    if (!activeTool) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== "Escape") return;
      const otherModalOpen = Array.from(document.querySelectorAll("[aria-modal='true']"))
        .some((el) => !el.classList.contains("camera-tracker-dialog"));
      if (otherModalOpen) return;
      event.preventDefault();
      setActiveTool(null);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [activeTool, props.onActiveTool]);
  const activeDefinition = TOOLS.find((tool) => tool.id === activeTool);
  return (
    <aside className={`editor-tool-dock${activeTool === "tracking" ? " modal-open" : ""}`} aria-label="Editor tools">
      {activeTool === "tracking" && createPortal(
        <div className="camera-tracker-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setActiveTool(null); }}>
          <div aria-label="Camera scenes and tracking" aria-modal="true" className="camera-tracker-dialog" role="dialog">
            <header><div><strong>Face tracker</strong><span>Pick a face in full frame or auto-detect — applies in one click.</span></div><button aria-label="Close editor tools" className="icon-button subtle" onClick={() => setActiveTool(null)} type="button"><X size={15} /></button></header>
            <CameraTrackerPanel key={props.candidate.id} selectedSceneIds={props.selectedSceneIds} candidate={props.candidate} currentTime={props.currentTime} onSeek={props.onSeek} onTimeline={props.onTimeline} timeline={props.timeline} />
          </div>
        </div>,
        document.body,
      )}
      {activeTool && activeTool !== "tracking" && activeDefinition && (
        <div className={`editor-tool-drawer${activeTool === "image-maker" ? " image-maker-drawer" : ""}`}>
          <header><div><strong>{activeDefinition.label}</strong><span>{activeDefinition.description}</span></div>{activeTool === "text" && <button className="move-text-canvas" onClick={() => setActiveTool(null)} type="button">Move on canvas</button>}<button aria-label="Close editor tools" className="icon-button subtle" onClick={() => setActiveTool(null)} type="button"><X size={15} /></button></header>
          {activeTool === "image-maker"
            ? <EditorImageMaker key={props.candidate.id} candidate={props.candidate} timeline={props.timeline} currentTime={props.currentTime} onTimeline={props.onTimeline} />
            : activeTool === "enhance"
            ? <EnhancePanel candidate={props.candidate} onNavigate={(tool) => setActiveTool(tool)} onTimeline={props.onTimeline} timeline={props.timeline} />
            : ["format", "captions", "details"].includes(activeTool)
              ? <InspectorPanel {...props} activeTab={activeTool as InspectorTab} onTabChange={setActiveTool} showTabs={false} />
              : <UtilityPanel key={`${props.candidate.id}-${activeTool}-${props.musicRequest ?? 0}`} candidate={props.candidate} currentTime={props.currentTime} onSelectedMusicId={props.onSelectedMusicId} onSelectedOverlayId={props.onSelectedOverlayId} onSelectedTextId={props.onSelectedTextId} onSeek={props.onSeek} onTimeline={props.onTimeline} selectedMusicId={props.selectedMusicId} selectedOverlayId={props.selectedOverlayId} selectedTextId={props.selectedTextId} timeline={props.timeline} tool={activeTool} />}
        </div>
      )}
      <nav className="editor-tool-rail" aria-label="Clip tools">
        {TOOLS.map(({ id, label, icon: Icon }) => (
          <button aria-label={label} aria-pressed={activeTool === id} className={activeTool === id ? "active" : ""} key={id} onClick={() => setActiveTool((current) => current === id ? null : id)} type="button"><Icon size={18} /><span>{label}</span></button>
        ))}
      </nav>
    </aside>
  );
}

// Redrawn only when one of its props changes: with no tool open it is given a
// constant playhead time, so it sits still while the clip plays or is scrubbed.
export const EditorToolDock = memo(EditorToolDockComponent);
