import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlignCenter,
  BookMarked,
  BetweenHorizontalStart,
  Captions,
  Check,
  ChevronDown,
  CornerDownLeft,
  History,
  KeyRound,
  Laugh,
  LoaderCircle,
  MessageSquareMore,
  Minus,
  Move,
  PauseCircle,
  Plus,
  RotateCcw,
  Scan,
  SlidersHorizontal,
  Sparkles,
  TimerReset,
  Trash2,
  Volume2,
} from "lucide-react";
import { api } from "../api";
import type { CandidateDetail, CaptionStyle, EditTimeline, LayoutMode, SpellingEntry } from "../types";
import { cameraSceneAtTime, captionPositionAtTime, cropAtTime, effectiveCameraScenes, formatTime, layoutAtTime, setCaptionPositionForScenes, setCropAtTime, upsertCropKeyframe } from "../lib/timeline";

export type InspectorTab = "format" | "captions" | "audio" | "details";
export type QuickAction = "more_setup" | "start_on_hook" | "keep_laughter" | "end_on_reaction" | "previous_exchange";

interface InspectorPanelProps {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  currentTime: number;
  onTimeline: (timeline: EditTimeline) => void;
  onQuickAction: (action: QuickAction) => void;
  activeTab?: InspectorTab;
  onTabChange?: (tab: InspectorTab) => void;
  showTabs?: boolean;
  selectedSceneIds?: string[];
}

const layoutOptions: Array<{ id: LayoutMode; label: string; icon: typeof AlignCenter }> = [
  { id: "center", label: "Fill", icon: AlignCenter },
  { id: "background", label: "Fit", icon: Scan },
  { id: "split_50_50", label: "Split", icon: BetweenHorizontalStart },
  { id: "three", label: "Three", icon: BetweenHorizontalStart },
  { id: "four", label: "Four", icon: BetweenHorizontalStart },
  { id: "top_bottom", label: "Screenshare", icon: BetweenHorizontalStart },
  { id: "lotr_story", label: "Story split", icon: BetweenHorizontalStart },
  { id: "show_stack", label: "Stacked", icon: BetweenHorizontalStart },
];

const captionPresets: Array<{ name: string; sample: string; className: string; style: Partial<CaptionStyle> }> = [
  { name: "No captions", sample: "Aa", className: "preset-none", style: { enabled: false } },
  { name: "Soft & steady", sample: "Easy to read", className: "preset-simple", style: { enabled: true, fontFamily: "Arial Black", fontSize: 60, fontWeight: 800, color: "#ffffff", highlightColor: "#ffffff", outlineColor: "#111111", outlineWidth: 4, shadowEnabled: true, shadowColor: "#000000", shadowBlur: 2, shadowX: 0, shadowY: 1, maxWordsPerCard: 3, animation: "fade", animationDurationMs: 80, animationIntensity: 1, speakerColors: false, italic: false, underline: false, uppercase: false } },
  { name: "One Word", sample: "WORD", className: "preset-focus", style: { enabled: true, maxWordsPerCard: 1, animation: "fade", animationDurationMs: 320 } },
  { name: "Karaoke", sample: "SAY IT", className: "preset-karaoke", style: { enabled: true, fontFamily: "Arial Black", fontSize: 68, fontWeight: 800, color: "#ffffff", highlightColor: "#ff3ca6", outlineColor: "#111111", animation: "highlight", uppercase: false } },
  { name: "Beasty", sample: "BIG MOMENT", className: "preset-beasty", style: { enabled: true, fontFamily: "Impact", fontSize: 78, fontWeight: 900, color: "#ffffff", highlightColor: "#ffe14a", outlineColor: "#111111", animation: "pop", animationIntensity: 1.14, uppercase: true } },
  { name: "Deep Diver", sample: "DEEP DIVE", className: "preset-diver", style: { enabled: true, fontFamily: "Arial Black", fontSize: 66, fontWeight: 800, color: "#ffffff", highlightColor: "#43d7ff", outlineColor: "#07131b", animation: "fade", uppercase: true } },
  { name: "Youshaei", sample: "KEY IDEA", className: "preset-youshaei", style: { enabled: true, fontFamily: "Trebuchet MS", fontSize: 64, fontWeight: 800, color: "#ffffff", highlightColor: "#7fff59", outlineColor: "#111111", animation: "highlight", uppercase: true } },
  { name: "Pod P", sample: "podcast", className: "preset-podp", style: { enabled: true, fontFamily: "Arial Black", fontSize: 58, fontWeight: 800, color: "#ffffff", highlightColor: "#ffffff", outlineColor: "#4d2388", animation: "pop", animationIntensity: 1.08, uppercase: false } },
  { name: "Mozi", sample: "MOZI", className: "preset-mozi", style: { enabled: true, fontFamily: "Impact", fontSize: 76, fontWeight: 900, color: "#ffffff", highlightColor: "#ff4e31", outlineColor: "#111111", animation: "pop", uppercase: true } },
  { name: "Popline", sample: "POP LINE", className: "preset-popline", style: { enabled: true, fontFamily: "Arial Black", fontSize: 68, fontWeight: 800, color: "#ffffff", highlightColor: "#ff5ac8", outlineColor: "#141414", animation: "pop", uppercase: true } },
  { name: "Simple", sample: "Simple", className: "preset-simple", style: { enabled: true, fontFamily: "Arial", fontSize: 54, fontWeight: 700, color: "#ffffff", highlightColor: "#ffffff", outlineColor: "#111111", outlineWidth: 4, shadowEnabled: false, maxWordsPerCard: 3, speakerColors: false, italic: false, underline: false, animation: "none", uppercase: false } },
  { name: "Focus", sample: "FOCUS", className: "preset-focus", style: { enabled: true, fontFamily: "Verdana", fontSize: 62, fontWeight: 800, color: "#ffffff", highlightColor: "#c3f34d", outlineColor: "#111111", animation: "highlight", uppercase: true } },
];

function safeColor(value: string, fallback: string): string {
  return /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
}

function ScoreBar({ label, value }: { label: string; value?: number }) {
  if (value === undefined) return null;
  return (
    <div className="score-row">
      <span>{label}</span>
      <div><i style={{ width: `${value}%` }} /></div>
      <strong>{value}</strong>
    </div>
  );
}

export function InspectorPanel({ candidate, timeline, currentTime, onTimeline, onQuickAction, activeTab, onTabChange, showTabs = true, selectedSceneIds = [] }: InspectorPanelProps) {
  const [internalTab, setInternalTab] = useState<InspectorTab>("format");
  const [captionMode, setCaptionMode] = useState<"presets" | "font" | "effects">("presets");
  const tab = activeTab ?? internalTab;
  const setTab = (next: InspectorTab) => {
    if (activeTab === undefined) setInternalTab(next);
    onTabChange?.(next);
  };
  const [dictionary, setDictionary] = useState<SpellingEntry[]>([]);
  const [dictionaryBusy, setDictionaryBusy] = useState(false);
  const [dictionaryError, setDictionaryError] = useState<string | null>(null);
  const [incorrectDraft, setIncorrectDraft] = useState("");
  const [replacementDraft, setReplacementDraft] = useState("");
  const [fontFamilies, setFontFamilies] = useState<string[]>(["Arial", "Arial Black", "Impact", "Verdana", "Trebuchet MS"]);
  const clipCaptionWords = useMemo(
    () => timeline.captions.words.filter((word) => word.end >= timeline.clip_start && word.start <= timeline.clip_end),
    [timeline.captions.words, timeline.clip_end, timeline.clip_start],
  );
  const crop = cropAtTime(timeline, currentTime);
  const captionPosition = captionPositionAtTime(timeline, currentTime);
  const captionScenes = effectiveCameraScenes(timeline);
  const activeCaptionScene = cameraSceneAtTime(timeline, currentTime);
  const selectedCaptionSceneCount = activeCaptionScene && selectedSceneIds.includes(activeCaptionScene.id)
    ? captionScenes.filter((scene) => selectedSceneIds.includes(scene.id)).length
    : 0;
  const activeLayout = layoutAtTime(timeline, currentTime);
  const cropControlsEnabled = ["center", "split_50_50", "three", "four", "show_stack"].includes(activeLayout);

  useEffect(() => {
    if (tab !== "captions" || !candidate.profileId) return;
    let active = true;
    setDictionaryBusy(true);
    setDictionaryError(null);
    void api.spellingDictionary(candidate.profileId).then((entries) => {
      if (active) setDictionary(entries);
    }).catch((caught) => {
      if (active) setDictionaryError(caught instanceof Error ? caught.message : "The profile dictionary could not be loaded.");
    }).finally(() => {
      if (active) setDictionaryBusy(false);
    });
    return () => { active = false; };
  }, [candidate.profileId, tab]);

  useEffect(() => {
    if (tab !== "captions") return;
    let active = true;
    void api.fonts().then((catalogue) => { if (active) setFontFamilies(catalogue.fonts); }).catch(() => undefined);
    return () => { active = false; };
  }, [tab]);

  const rememberSpelling = async (incorrect: string, replacement: string): Promise<void> => {
    if (!candidate.profileId || dictionaryBusy) return;
    setDictionaryBusy(true);
    setDictionaryError(null);
    try {
      const entry = await api.rememberSpelling(candidate.profileId, incorrect, replacement);
      setDictionary((current) => [...current.filter((item) => item.id !== entry.id), entry]
        .sort((a, b) => b.useCount - a.useCount || a.incorrect.localeCompare(b.incorrect)));
    } catch (caught) {
      setDictionaryError(caught instanceof Error ? caught.message : "The correction could not be remembered.");
      throw caught;
    } finally {
      setDictionaryBusy(false);
    }
  };

  const submitDictionary = (event: FormEvent) => {
    event.preventDefault();
    const incorrect = incorrectDraft.trim();
    const replacement = replacementDraft.trim();
    if (!incorrect || !replacement) return;
    void rememberSpelling(incorrect, replacement).then(() => {
      setIncorrectDraft("");
      setReplacementDraft("");
    }).catch(() => undefined);
  };

  const forgetSpelling = async (entry: SpellingEntry) => {
    if (!candidate.profileId || dictionaryBusy) return;
    setDictionaryBusy(true);
    setDictionaryError(null);
    try {
      await api.forgetSpelling(candidate.profileId, entry.id);
      setDictionary((current) => current.filter((item) => item.id !== entry.id));
    } catch (caught) {
      setDictionaryError(caught instanceof Error ? caught.message : "The correction could not be removed.");
    } finally {
      setDictionaryBusy(false);
    }
  };

  const patchCrop = (next: Partial<EditTimeline["crop"]>) => {
    if (cropControlsEnabled) onTimeline(setCropAtTime(timeline, currentTime, next));
  };
  const patchStyle = (next: Partial<EditTimeline["captions"]["style"]>) => {
    const { verticalPosition, ...clipWideStyle } = next;
    const styled = Object.keys(clipWideStyle).length
      ? { ...timeline, captions: { ...timeline.captions, style: { ...timeline.captions.style, ...clipWideStyle } } }
      : timeline;
    onTimeline(verticalPosition === undefined
      ? styled
      : setCaptionPositionForScenes(styled, selectedSceneIds, currentTime, verticalPosition));
  };
  const patchCaptionWord = (id: string, next: { text?: string; lineBreakAfter?: boolean }) => onTimeline({
    ...timeline,
    captions: {
      ...timeline.captions,
      words: timeline.captions.words.map((word) => word.id === id ? { ...word, ...next } : word),
    },
  });

  return (
    <aside className="inspector-panel panel-surface">
      {showTabs && <div className="inspector-tabs" role="tablist" aria-label="Clip inspector">
        <button className={tab === "format" ? "active" : ""} onClick={() => setTab("format")} role="tab" type="button"><SlidersHorizontal size={14} /> Edit</button>
        <button className={tab === "captions" ? "active" : ""} onClick={() => setTab("captions")} role="tab" type="button"><Captions size={14} /> Captions</button>
        <button className={tab === "audio" ? "active" : ""} onClick={() => setTab("audio")} role="tab" type="button"><Volume2 size={14} /> Audio</button>
        <button className={tab === "details" ? "active" : ""} onClick={() => setTab("details")} role="tab" type="button"><Sparkles size={14} /> Score</button>
      </div>}

      <div className="inspector-scroll">
        {tab === "format" && (
          <>
            <section className="inspector-section">
              <div className="section-title"><strong>Quick trims</strong><span>Deterministic</span></div>
              <div className="quick-action-grid">
                <button onClick={() => onQuickAction("more_setup")} type="button"><TimerReset size={15} /><span>More setup</span><kbd>−3s</kbd></button>
                <button onClick={() => onQuickAction("start_on_hook")} type="button"><Sparkles size={15} /><span>Start on hook</span></button>
                <button onClick={() => onQuickAction("keep_laughter")} type="button"><Laugh size={15} /><span>Keep laughter</span><kbd>+2.5s</kbd></button>
                <button disabled title="Auto-cut pauses is planned for a later release" type="button"><PauseCircle size={15} /><span>Auto-cut pauses</span><kbd>Later</kbd></button>
                <button onClick={() => onQuickAction("end_on_reaction")} type="button"><MessageSquareMore size={15} /><span>End on reaction</span><kbd>+2s</kbd></button>
                <button onClick={() => onQuickAction("previous_exchange")} type="button"><RotateCcw size={15} /><span>Previous exchange</span><kbd>−6s</kbd></button>
              </div>
            </section>

            <section className="inspector-section">
              <div className="section-title"><strong>Layout</strong><span>9:16</span></div>
              <div className="layout-options">
                {layoutOptions.map(({ id, label, icon: Icon }) => (
                  <button className={timeline.layout === id ? "active" : ""} key={id} onClick={() => onTimeline({ ...timeline, layout: id })} type="button">
                    <span><Icon size={16} /></span>{label}
                  </button>
                ))}
              </div>
            </section>

            <details className="inspector-advanced-group">
              <summary><span><SlidersHorizontal size={14} /> Fine controls</span><small>Crop and keyframes</small></summary>
              <section className="inspector-section">
              <div className="section-title"><strong>Crop & position</strong><span>{Math.round(crop.zoom * 100)}%</span></div>
              {!cropControlsEnabled && <p className="section-help">This layout fits the source automatically, matching the final export.</p>}
              <label className="control-row range-row">
                <span>Zoom</span>
                <Minus size={12} />
                <input disabled={!cropControlsEnabled} max="3" min="1" onChange={(event) => { const v = Number(event.target.value); if (Number.isFinite(v)) patchCrop({ zoom: v }); }} step="0.01" type="range" value={crop.zoom} />
                <Plus size={12} />
              </label>
              <div className="position-controls">
                <label><span>X</span><input disabled={!cropControlsEnabled} max="1" min="0" onChange={(event) => { const v = Number(event.target.value); if (event.target.value !== "" && Number.isFinite(v)) patchCrop({ x: v }); }} step="0.01" type="number" value={crop.x.toFixed(2)} /></label>
                <label><span>Y</span><input disabled={!cropControlsEnabled} max="1" min="0" onChange={(event) => { const v = Number(event.target.value); if (event.target.value !== "" && Number.isFinite(v)) patchCrop({ y: v }); }} step="0.01" type="number" value={crop.y.toFixed(2)} /></label>
                <button className="icon-button" disabled={!cropControlsEnabled} onClick={() => onTimeline(setCropAtTime(timeline, currentTime, { x: 0.5, y: 0.5, zoom: 1 }))} title="Reset crop" type="button"><Move size={14} /></button>
              </div>
              <div className="keyframe-row">
                <button
                  className="secondary-button stretch"
                  onClick={() => onTimeline({ ...timeline, crop_keyframes: upsertCropKeyframe(timeline.crop_keyframes, currentTime, crop) })}
                  disabled={!cropControlsEnabled}
                  type="button"
                ><KeyRound size={14} /> Add crop keyframe <span>{formatTime(currentTime)}</span></button>
              </div>
              {!!timeline.crop_keyframes.length && (
                <div className="keyframe-list">
                  {timeline.crop_keyframes.map((frame) => (
                    <div key={frame.id}>
                      <i /> <span>{formatTime(frame.time)}</span><span>{Math.round(frame.x * 100)} / {Math.round(frame.y * 100)}</span>
                      <button aria-label="Delete crop keyframe" className="icon-button subtle" onClick={() => onTimeline({ ...timeline, crop_keyframes: timeline.crop_keyframes.filter((item) => item.id !== frame.id) })} type="button"><Trash2 size={12} /></button>
                    </div>
                  ))}
                </div>
              )}
              </section>

            </details>
          </>
        )}

        {tab === "audio" && (
          <>
            <section className="inspector-section audio-primary-section">
              <div className="section-title"><strong>Clip audio</strong><span>{Math.round(timeline.volume * 100)}%</span></div>
              <p className="section-help">One clean control for the source level. Final export uses this exact value.</p>
              <label className="control-row range-row large-range-row">
                <Volume2 size={16} /><span>Level</span>
                <input max="1" min="0" onChange={(event) => onTimeline({ ...timeline, volume: Number(event.target.value) })} step="0.01" type="range" value={timeline.volume} />
                <b>{Math.round(timeline.volume * 100)}%</b>
              </label>
            </section>
            <section className="inspector-section">
              <div className="section-title"><strong>Timing</strong></div>
              <label className="toggle-row">
                <span><PauseCircle size={14} /><span><strong>Natural pauses</strong><small>Shown inline in the script and timeline</small></span></span>
                <input checked disabled type="checkbox" />
              </label>
            </section>
          </>
        )}

        {tab === "captions" && (
          <>
            <div className="caption-mode-tabs" role="tablist" aria-label="Caption controls"><button className={captionMode === "presets" ? "active" : ""} onClick={() => setCaptionMode("presets")} role="tab" type="button">Presets</button><button className={captionMode === "font" ? "active" : ""} onClick={() => setCaptionMode("font")} role="tab" type="button">Font</button><button className={captionMode === "effects" ? "active" : ""} onClick={() => setCaptionMode("effects")} role="tab" type="button">Effects</button></div>
            <section className="inspector-section"><label className="toggle-row compact"><span><span><strong>Show captions</strong><small>Whole clip · preview and export</small><small>Keeps your words and styling.</small></span></span><input aria-label="Show captions for this clip" role="switch" checked={timeline.captions.style.enabled !== false} onChange={(event) => patchStyle({ enabled: event.target.checked })} type="checkbox" /></label></section>

            {captionMode === "presets" && <section className="inspector-section caption-presets-section">
              <div className="section-title"><strong>Presets</strong><span>One click</span></div>
              <div className="caption-preset-grid">
                {captionPresets.map((preset) => <button
                  aria-label={preset.name}
                  aria-pressed={preset.name === "No captions" ? !timeline.captions.style.enabled : undefined}
                  key={preset.name}
                  onClick={() => patchStyle(preset.style)}
                  type="button"
                ><span className={`preset-preview ${preset.className}`}>{preset.sample}</span><strong>{preset.name}</strong></button>)}
              </div>
            </section>}

            {captionMode === "font" && <section className="inspector-section caption-style-section">
              <div className="section-title"><strong>Font settings</strong><span>Live preview</span></div>
              <label className="select-row"><span>Typeface</span><select onChange={(event) => patchStyle({ fontFamily: event.target.value })} value={timeline.captions.style.fontFamily}>{[...new Set([timeline.captions.style.fontFamily, ...fontFamilies])].map((font) => <option key={font} value={font}>{font}</option>)}</select><ChevronDown size={13} /></label>
              <label className="select-row"><span>Weight</span><select onChange={(event) => patchStyle({ fontWeight: Number(event.target.value) })} value={timeline.captions.style.fontWeight}><option value="400">Regular</option><option value="600">Semi bold</option><option value="700">Bold</option><option value="800">Extra bold</option><option value="900">Black</option></select><ChevronDown size={13} /></label>
              <label className="control-row range-row"><span>Size</span><input aria-label="Caption font size" max="160" min="16" onChange={(event) => patchStyle({ fontSize: Number(event.target.value) })} type="range" value={timeline.captions.style.fontSize} /><b>{timeline.captions.style.fontSize}px</b></label>
              <div className="caption-decoration-row"><span>Decoration</span><div><button aria-label="Italic captions" className={timeline.captions.style.italic ? "active" : ""} onClick={() => patchStyle({ italic: !timeline.captions.style.italic })} type="button"><i>I</i></button><button aria-label="Underline captions" className={timeline.captions.style.underline ? "active" : ""} onClick={() => patchStyle({ underline: !timeline.captions.style.underline })} type="button"><u>U</u></button></div></div>
              <label className="toggle-row compact"><span><strong>Uppercase</strong></span><input checked={timeline.captions.style.uppercase} onChange={(event) => patchStyle({ uppercase: event.target.checked })} type="checkbox" /></label>
              <label className="control-row range-row"><span>Outline</span><input aria-label="Caption outline width" max="20" min="0" onChange={(event) => patchStyle({ outlineWidth: Number(event.target.value) })} type="range" value={timeline.captions.style.outlineWidth ?? 6} /><b>{timeline.captions.style.outlineWidth ?? 6}px</b></label>
              <div className="color-controls"><label><input onChange={(event) => patchStyle({ color: event.target.value })} type="color" value={safeColor(timeline.captions.style.color, "#ffffff")} /><span>Text</span></label><label><input onChange={(event) => patchStyle({ highlightColor: event.target.value })} type="color" value={safeColor(timeline.captions.style.highlightColor, "#b8ff3d")} /><span>Highlight</span></label><label><input onChange={(event) => patchStyle({ outlineColor: event.target.value })} type="color" value={safeColor(timeline.captions.style.outlineColor, "#101319")} /><span>Outline</span></label></div>
              <label className="toggle-row compact"><span><strong>Font shadows</strong></span><input checked={timeline.captions.style.shadowEnabled} onChange={(event) => patchStyle({ shadowEnabled: event.target.checked })} type="checkbox" /></label>
              {timeline.captions.style.shadowEnabled && <div className="caption-shadow-controls"><label><span>Colour</span><input aria-label="Caption shadow color" onChange={(event) => patchStyle({ shadowColor: event.target.value })} type="color" value={safeColor(timeline.captions.style.shadowColor, "#000000")} /></label><label><span>X</span><input max="20" min="-20" onChange={(event) => patchStyle({ shadowX: Number(event.target.value) })} type="number" value={timeline.captions.style.shadowX} /></label><label><span>Y</span><input max="20" min="-20" onChange={(event) => patchStyle({ shadowY: Number(event.target.value) })} type="number" value={timeline.captions.style.shadowY} /></label><label><span>Blur</span><input max="30" min="0" onChange={(event) => patchStyle({ shadowBlur: Number(event.target.value) })} type="number" value={timeline.captions.style.shadowBlur} /></label></div>}
              <label className="toggle-row compact"><span><strong>Word highlighter</strong><small>Highlight the word being spoken</small></span><input checked={timeline.captions.style.animation !== "none"} onChange={(event) => patchStyle({ animation: event.target.checked ? "highlight" : "none" })} type="checkbox" /></label>
            </section>}

            {captionMode === "effects" && <section className="inspector-section caption-effects-section">
              <div className="section-title"><strong>Position</strong><span>{captionPosition}%</span></div>
              <p className="section-help">{captionScenes.length <= 1 ? "Moves subtitles for this whole clip." : selectedCaptionSceneCount > 1 ? `Moves subtitles in the ${selectedCaptionSceneCount} selected chunks only.` : "Moves subtitles in this chunk only."}</p>
              <div className="position-preset-row four"><button className={captionPosition === 72 ? "active" : ""} onClick={() => patchStyle({ verticalPosition: 72 })} type="button">Auto</button><button className={captionPosition <= 38 ? "active" : ""} onClick={() => patchStyle({ verticalPosition: 30 })} type="button">Top</button><button className={captionPosition > 38 && captionPosition < 68 ? "active" : ""} onClick={() => patchStyle({ verticalPosition: 54 })} type="button">Middle</button><button className={captionPosition >= 68 && captionPosition !== 72 ? "active" : ""} onClick={() => patchStyle({ verticalPosition: 78 })} type="button">Bottom</button></div>
              <label className="control-row range-row"><span>Fine position</span><input aria-label="Fine position" max="86" min="18" onChange={(event) => patchStyle({ verticalPosition: Number(event.target.value) })} type="range" value={captionPosition} /><b>{captionPosition}%</b></label>
              <div className="section-title"><strong>Words shown</strong></div>
              <p className="section-help">One word follows the speech exactly and is easiest on the eyes.</p>
              <div className="caption-lines-row three"><button className={timeline.captions.style.maxWordsPerCard === 1 ? "active" : ""} onClick={() => patchStyle({ maxWordsPerCard: 1 })} type="button">One word</button><button className={timeline.captions.style.maxWordsPerCard > 1 && timeline.captions.style.maxWordsPerCard <= 3 ? "active" : ""} onClick={() => patchStyle({ maxWordsPerCard: 3 })} type="button">One line</button><button className={timeline.captions.style.maxWordsPerCard > 3 ? "active" : ""} onClick={() => patchStyle({ maxWordsPerCard: 9 })} type="button">Three lines</button></div>
              <div className="section-title"><strong>Animation</strong></div>
              <div className="caption-animation-grid">{(["none", "highlight", "pop", "fade", "slide_left"] as const).map((animation) => <button aria-label={`${animation === "slide_left" ? "Slide left" : animation === "none" ? "None" : animation[0].toUpperCase() + animation.slice(1)} caption animation`} className={timeline.captions.style.animation === animation ? "active" : ""} key={animation} onClick={() => patchStyle({ animation, ...(animation === "slide_left" ? { animationDurationMs: 120 } : {}) })} type="button"><span className={`caption-animation-sample ${animation}`}>Aa</span><strong>{animation === "slide_left" ? "Slide left" : animation === "none" ? "None" : animation[0].toUpperCase() + animation.slice(1)}</strong></button>)}</div>
              {timeline.captions.style.animation !== "none" && <><label className="control-row range-row"><span>Smoothness</span><input aria-label="Caption animation duration" max="1000" min="60" onChange={(event) => patchStyle({ animationDurationMs: Number(event.target.value) })} step="10" type="range" value={timeline.captions.style.animationDurationMs} /><b>{timeline.captions.style.animationDurationMs}ms</b></label><p className="section-help">{timeline.captions.style.animation === "slide_left" ? "Each caption card glides in from the right and settles left. Words still appear only when spoken." : "Move right for a slower, softer entrance."}</p>{timeline.captions.style.animation === "pop" && <label className="control-row range-row"><span>Intensity</span><input max="1.5" min="1" onChange={(event) => patchStyle({ animationIntensity: Number(event.target.value) })} step=".01" type="range" value={timeline.captions.style.animationIntensity} /><b>{timeline.captions.style.animationIntensity.toFixed(2)}×</b></label>}</>}
            </section>}

            <details className="inspector-advanced-group">
              <summary><span><BookMarked size={14} /> Language corrections</span><small>Names and individual words</small></summary>
              <section className="inspector-section spelling-section">
              <div className="section-title"><strong>Recurring names & terms</strong><span>{dictionary.length}</span></div>
              <p className="section-help">Remember a correction once; it is applied to future transcripts for this page profile.</p>
              <form className="spelling-form" onSubmit={submitDictionary}>
                <input aria-label="Misheard phrase" maxLength={160} onChange={(event) => setIncorrectDraft(event.target.value)} placeholder="Misheard phrase" value={incorrectDraft} />
                <span>→</span>
                <input aria-label="Correct phrase" maxLength={160} onChange={(event) => setReplacementDraft(event.target.value)} placeholder="Correct phrase" value={replacementDraft} />
                <button aria-label="Remember correction" disabled={dictionaryBusy || !incorrectDraft.trim() || !replacementDraft.trim()} type="submit">{dictionaryBusy ? <LoaderCircle className="spin" size={12} /> : <Plus size={12} />}</button>
              </form>
              {dictionaryError && <p className="dictionary-error" role="alert">{dictionaryError}</p>}
              <div className="spelling-list">
                {dictionary.map((entry) => (
                  <div key={entry.id}>
                    <span><s>{entry.incorrect}</s><b>{entry.replacement}</b></span>
                    <small>{entry.useCount ? `${entry.useCount}×` : "Saved"}</small>
                    <button aria-label={`Forget ${entry.incorrect}`} className="icon-button subtle" disabled={dictionaryBusy} onClick={() => void forgetSpelling(entry)} title="Remove recurring correction" type="button"><Trash2 size={11} /></button>
                  </div>
                ))}
                {!dictionaryBusy && !dictionary.length && <div className="inline-empty"><BookMarked size={16} /><span>No recurring corrections yet.</span></div>}
              </div>
              </section>

              <section className="inspector-section word-editor-section">
              <div className="section-title"><strong>Caption words</strong><span>{clipCaptionWords.length}</span></div>
              <p className="section-help">Correct a word directly. Use the return button to control the line break after it.</p>
              <div className="caption-word-list">
                {clipCaptionWords.map((word) => (
                  <div className={word.text !== word.originalText ? "is-corrected" : ""} key={word.id}>
                    <span>{formatTime(word.start)}</span>
                    <input aria-label={`Caption word at ${formatTime(word.start)}`} onChange={(event) => patchCaptionWord(word.id, { text: event.target.value })} value={word.text} />
                    <button aria-label="Reset caption word" className={`icon-button subtle ${word.text === word.originalText ? "placeholder-action" : ""}`} disabled={word.text === word.originalText} onClick={() => patchCaptionWord(word.id, { text: word.originalText })} title={`Original: ${word.originalText}`} type="button"><RotateCcw size={12} /></button>
                    <button
                      aria-label="Remember caption correction"
                      className={`icon-button subtle remember-word ${word.text === word.originalText ? "placeholder-action" : ""}`}
                      disabled={dictionaryBusy || word.text === word.originalText || !candidate.profileId}
                      onClick={() => void rememberSpelling(word.originalText, word.text).catch(() => undefined)}
                      title="Use this correction in future transcripts"
                      type="button"
                    >{dictionary.some((entry) => entry.incorrect.toLowerCase() === word.originalText.toLowerCase() && entry.replacement === word.text) ? <Check size={12} /> : <BookMarked size={12} />}</button>
                    <button aria-label="Toggle line break" className={`line-break-button ${word.lineBreakAfter ? "active" : ""}`} onClick={() => patchCaptionWord(word.id, { lineBreakAfter: !word.lineBreakAfter })} title="Line break after word" type="button"><CornerDownLeft size={13} /></button>
                  </div>
                ))}
                {!clipCaptionWords.length && <div className="inline-empty"><Captions size={18} /><span>No caption words in this clip.</span></div>}
              </div>
              </section>
            </details>
          </>
        )}

        {tab === "details" && (
          <>
            <section className="inspector-section score-card">
              <div className="overall-score"><span><Sparkles size={17} /> Clip score</span><strong>{candidate.scores.overall}</strong></div>
              <ScoreBar label="Hook" value={candidate.scores.hook} />
              <ScoreBar label="Clarity" value={candidate.scores.clarity} />
              <ScoreBar label="Payoff" value={candidate.scores.payoff} />
              <ScoreBar label="Context" value={candidate.scores.context} />
              <ScoreBar label="Page relevance" value={candidate.scores.relevance} />
            </section>
            {(candidate.selectionReason || candidate.warning) && (
              <section className="inspector-section reasoning-card">
                <div className="section-title"><strong>Why it was selected</strong></div>
                {candidate.selectionReason && <p>{candidate.selectionReason}</p>}
                {candidate.warning && <div className="candidate-warning"><PauseCircle size={14} />{candidate.warning}</div>}
              </section>
            )}
            <section className="inspector-section">
              <div className="section-title"><strong>Edit history</strong><span>{candidate.editHistory?.length ?? 0}</span></div>
              <div className="history-list">
                {candidate.editHistory?.map((entry) => <div key={entry.id}><History size={13} /><span>{entry.label}</span><time>{entry.createdAt ? new Date(entry.createdAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""}</time></div>)}
                {!candidate.editHistory?.length && <div className="inline-empty"><History size={17} /><span>New edits are saved to timeline history.</span></div>}
              </div>
            </section>
          </>
        )}
      </div>
    </aside>
  );
}
