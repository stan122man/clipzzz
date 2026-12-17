import {
  AlertTriangle,
  Check,
  Film,
  Image as ImageIcon,
  LoaderCircle,
  RefreshCw,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties, type DragEvent } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { loadAgentModels, readSavedAgentModel, useAgentModels } from "../lib/agentModels";
import type { ClipTemplate, Profile } from "../types";
import { contentTypeBrandName, orderedBrandProfiles } from "./CreateBrandTemplateDialog";
import { modelChoices } from "./CodexChatPanel";
import { ModelPicker } from "./ModelPicker";
import "./AiTemplateBuilderModal.css";

const NEW_SHOW_VALUE = "__new_show__";
const MAX_REFS = 4;

const QUICK_PROMPTS = [
  { label: "Viral Hormozi pop", text: "Bold uppercase Impact captions at 72% height, white base with bright yellow pop highlight, 2-3 words per card, full 9:16 fill." },
  { label: "Podcast 50/50 split", text: "Clean podcast clips using 50/50 split screen and Fill, crisp white captions with cyan karaoke highlight, 4 words per card, lower third." },
  { label: "Cinematic gold story", text: "Refined Georgia serif captions in warm cream with subtle gold fade highlight, 6 words per card, allowing Fill and Wide Fit layouts." },
];

const LAYOUT_LABELS: Record<string, string> = {
  center: "Fill (9:16)",
  background: "Fit (Wide + blur)",
  split_50_50: "50/50 split",
  three: "Three panels",
  four: "Four panels",
  show_stack: "Custom stack",
  top_bottom: "Top / bottom",
  lotr_story: "Story split",
};

const FORMAT_ASPECT: Record<string, { label: string; ratio: string }> = {
  portrait_9_16: { label: "9:16", ratio: "9 / 16" },
  portrait_4_5: { label: "4:5", ratio: "4 / 5" },
  square_1_1: { label: "1:1", ratio: "1 / 1" },
  landscape_16_9: { label: "16:9", ratio: "16 / 9" },
};

export interface AiTemplateReferenceItem {
  id: string;
  filename: string;
  kind: "image" | "video";
  width: number;
  height: number;
  fps: number | null;
  duration: number | null;
  frameCount: number;
  previewUrl: string;
}

export interface AiTemplateResult {
  templateName: string;
  showNameSuggestion: string;
  summary: string;
  observations: string[];
  fontMatchNote: string;
  templateConfig: Record<string, unknown>;
  aiClipping: { maxClipSeconds: number | null; aiInstructions: string };
  modelUsed: string;
  providerUsed: string;
  previewBackdropUrl: string | null;
}

interface AiTemplateBuilderModalProps {
  initialProfileId: string;
  profiles: Profile[];
  onClose: () => void;
  onCreated: (
    template: ClipTemplate,
    profile: Profile,
    aiClipping?: { maxClipSeconds: number | null; aiInstructions: string },
  ) => void;
}

function PreviewCaptionSample({
  captions,
}: {
  captions: Record<string, unknown>;
}) {
  const animation = String(captions.animation ?? "highlight");
  const durationMs = Number(captions.animation_duration_ms ?? 120);
  const wordsPerCard = Math.max(1, Math.min(12, Math.round(Number(captions.max_words_per_card ?? 3))));
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    setActiveIndex(0);
    if (animation === "none") return;
    const timer = window.setInterval(() => setActiveIndex((i) => (i + 1) % 3), Math.max(650, Math.min(1250, durationMs + 550)));
    return () => window.clearInterval(timer);
  }, [animation, durationMs]);

  const sample = ["That", "changed", "everything"];
  const visible = wordsPerCard <= 1 ? [sample[activeIndex % sample.length]] : wordsPerCard === 2 ? sample.slice(0, 2) : sample;
  const fontSize = Math.max(13, Math.min(34, Math.round(Number(captions.font_size ?? 66) * 0.31)));
  const outlineWidth = Math.max(0, Math.min(6, Number(captions.outline_width ?? 6) * 0.45));
  const verticalPos = Math.max(10, Math.min(92, Number(captions.vertical_position ?? 72)));
  const primaryColor = String(captions.primary_color ?? "#FFFFFF");
  const highlightColor = String(captions.highlight_color ?? "#FFE14A");
  const outlineColor = String(captions.outline_color ?? "#000000");

  return (
    <div
      className="atb-preview-caption"
      style={{
        top: `${verticalPos}%`,
        color: primaryColor,
        fontFamily: String(captions.font_family ?? "Arial Black"),
        fontSize: `${fontSize}px`,
        textTransform: Boolean(captions.uppercase) ? "uppercase" : "none",
        WebkitTextStroke: outlineWidth > 0 ? `${outlineWidth}px ${outlineColor}` : undefined,
        paintOrder: "stroke fill",
      } as CSSProperties}
    >
      {visible.map((word, idx) => {
        const active = animation !== "none" && (visible.length === 1 || idx === (activeIndex % visible.length));
        return (
          <span
            className={active ? `is-active anim-${animation}` : undefined}
            key={`${word}-${idx}`}
            style={active ? { color: highlightColor } : undefined}
          >
            {word}
          </span>
        );
      })}
    </div>
  );
}

export function AiTemplateBuilderModal({
  initialProfileId,
  profiles,
  onClose,
  onCreated,
}: AiTemplateBuilderModalProps) {
  const agentModels = useAgentModels();
  const [model, setModel] = useState<string>(() => readSavedAgentModel());
  const [references, setReferences] = useState<AiTemplateReferenceItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [notes, setNotes] = useState("");
  const [generating, setGenerating] = useState(false);
  const [refining, setRefining] = useState(false);
  const [refinementText, setRefinementText] = useState("");
  const [result, setResult] = useState<AiTemplateResult | null>(null);
  const [templateName, setTemplateName] = useState("");
  const [targetProfileId, setTargetProfileId] = useState(initialProfileId || profiles[0]?.id || "");
  const [newShowName, setNewShowName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const busy = uploading || generating || refining || saving;
  const creatingShow = targetProfileId === NEW_SHOW_VALUE;
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== "Escape" || busy) return;
      event.preventDefault();
      onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, onClose]);

  const handleFiles = async (files: FileList | File[]) => {
    const incoming = Array.from(files);
    if (!incoming.length) return;
    const remaining = MAX_REFS - references.length;
    if (remaining <= 0) {
      setError(`You can attach up to ${MAX_REFS} example files at once.`);
      return;
    }
    setError(null);
    setUploading(true);
    const uploaded: AiTemplateReferenceItem[] = [];
    try {
      for (const file of incoming.slice(0, remaining)) {
        const item = await api.uploadAiTemplateReference(file);
        uploaded.push(item);
      }
    } catch (caught) {
      if (mountedRef.current) setError(caught instanceof Error ? caught.message : "Could not upload that reference file.");
    } finally {
      if (mountedRef.current) {
        if (uploaded.length) setReferences((current) => [...current, ...uploaded]);
        setUploading(false);
        if (fileInputRef.current) fileInputRef.current.value = "";
      }
    }
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    if (busy) return;
    if (event.dataTransfer.files?.length) {
      void handleFiles(event.dataTransfer.files);
    }
  };

  const runGenerate = async (isRefine = false) => {
    if (busy) return;
    if (!isRefine && !references.length && !notes.trim()) {
      setError("Drop at least one example screenshot/reel or describe the style you want.");
      return;
    }
    if (isRefine && !refinementText.trim()) return;
    setError(null);
    if (isRefine) setRefining(true);
    else setGenerating(true);
    try {
      const generated = await api.generateAiTemplate({
        referenceIds: references.map((item) => item.id),
        notes: notes.trim(),
        model,
        profileId: creatingShow ? initialProfileId : targetProfileId,
        previousDraft: isRefine && result ? {
          template_name: templateName || result.templateName,
          template_config: result.templateConfig,
          ai_clipping: {
            max_clip_seconds: result.aiClipping.maxClipSeconds,
            ai_instructions: result.aiClipping.aiInstructions,
          },
        } : null,
        refinement: isRefine ? refinementText.trim() : undefined,
      });
      setResult(generated);
      setTemplateName(generated.templateName);
      if (!newShowName && generated.showNameSuggestion) {
        setNewShowName(generated.showNameSuggestion);
      }
      if (isRefine) setRefinementText("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "AI could not build the template. Try again or pick another model.");
    } finally {
      setGenerating(false);
      setRefining(false);
    }
  };

  const saveTemplate = async () => {
    if (!result || busy) return;
    const cleanName = templateName.trim() || result.templateName || "AI Brand Style";
    const cleanShow = newShowName.trim().replace(/\s+clips$/i, "").trim();
    if (creatingShow && !cleanShow) {
      setError("Enter a name for the new show.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      let createdTemplate: ClipTemplate;
      let targetProfile: Profile;

      if (creatingShow) {
        const baseId = initialProfileId || profiles[0]?.id;
        if (!baseId) throw new Error("Create a first show before adding another.");
        const createdProfile = await api.createProfile(`${cleanShow} Clips`, baseId);
        const inherited = await api.templates(createdProfile.id);
        const baseTemplate = inherited.find((item) => item.id === createdProfile.defaultTemplateId) ?? inherited[0];
        if (!baseTemplate) throw new Error("Could not initialize the new show's template.");
        createdTemplate = await api.updateTemplate({
          ...baseTemplate,
          name: cleanName,
          config: structuredClone(result.templateConfig),
        });
        targetProfile = { ...createdProfile, defaultTemplateId: createdTemplate.id };
      } else {
        const existing = profiles.find((item) => item.id === targetProfileId);
        if (!existing) throw new Error("Choose a show for this brand template.");
        createdTemplate = await api.createTemplate(
          existing.id,
          cleanName,
          structuredClone(result.templateConfig),
          true,
        );
        targetProfile = { ...existing, defaultTemplateId: createdTemplate.id };
      }

      if (result.aiClipping.maxClipSeconds !== null || result.aiClipping.aiInstructions.trim()) {
        try {
          const baseConfig = (targetProfile.config ?? {}) as Record<string, unknown>;
          await api.updateProfileConfig(targetProfile.id, {
            ...baseConfig,
            ...(result.aiClipping.maxClipSeconds !== null ? { max_clip_seconds: result.aiClipping.maxClipSeconds } : {}),
            ...(result.aiClipping.aiInstructions.trim() ? { ai_instructions: result.aiClipping.aiInstructions.trim() } : {}),
          });
        } catch {
          // Non-fatal: template itself saved cleanly.
        }
      }

      onCreated(createdTemplate, targetProfile, result.aiClipping);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not save the generated brand template.");
    } finally {
      setSaving(false);
    }
  };

  const cfg = (result?.templateConfig ?? {}) as Record<string, Record<string, unknown>>;
  const out = cfg.output ?? {};
  const cap = cfg.captions ?? {};
  const lay = cfg.layout ?? {};
  const formatKey = String(out.format ?? "portrait_9_16");
  const formatInfo = FORMAT_ASPECT[formatKey] ?? FORMAT_ASPECT.portrait_9_16;
  const layoutMode = String(lay.mode ?? "center");
  const allowedModes = Array.isArray(lay.allowed_modes) ? lay.allowed_modes.map(String) : [layoutMode];
  const backdropUrl = result?.previewBackdropUrl || references[0]?.previewUrl || null;

  return createPortal(
    <div
      className="dialog-backdrop atb-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        aria-labelledby="atb-title"
        aria-modal="true"
        className={`atb-dialog${result ? " has-result" : ""}`}
        role="dialog"
      >
        <header className="atb-header">
          <div className="atb-header-lead">
            <span className="atb-badge-icon"><Sparkles size={18} /></span>
            <div>
              <small>AI Brand Designer</small>
              <h2 id="atb-title">Create brand template with AI</h2>
              <p>Upload 1–4 example reels or screenshots — or describe the look — and your AI builds a ready-to-edit brand template.</p>
            </div>
          </div>
          <button aria-label="Close AI template builder" className="icon-button subtle" disabled={busy} onClick={onClose} type="button">
            <X size={16} />
          </button>
        </header>

        {!result ? (
          <div className="atb-setup-body">
            <div
              className={`atb-dropzone${dragOver ? " is-over" : ""}${references.length ? " has-files" : ""}`}
              onDragLeave={() => setDragOver(false)}
              onDragOver={(event) => { event.preventDefault(); setDragOver(true); }}
              onDrop={onDrop}
            >
              <input
                accept=".png,.jpg,.jpeg,.webp,.mp4,.mov,.mkv,.webm,.m4v"
                aria-label="Upload example screenshots or reels"
                disabled={busy || references.length >= MAX_REFS}
                multiple
                onChange={(event) => { if (event.target.files) void handleFiles(event.target.files); }}
                ref={fileInputRef}
                type="file"
              />
              {references.length === 0 ? (
                <button
                  className="atb-drop-cta"
                  disabled={busy}
                  onClick={() => fileInputRef.current?.click()}
                  type="button"
                >
                  {uploading ? <LoaderCircle className="spin" size={22} /> : <Upload size={22} />}
                  <strong>{uploading ? "Reading example frames…" : "Drop example reels or screenshots here"}</strong>
                  <span>PNG, JPG, WebP screenshots or MP4/MOV reels · up to {MAX_REFS} examples</span>
                </button>
              ) : (
                <div className="atb-ref-grid">
                  {references.map((item) => (
                    <div className="atb-ref-card" key={item.id}>
                      <img alt={item.filename} src={item.previewUrl} />
                      <div className="atb-ref-meta">
                        <strong title={item.filename}>{item.filename}</strong>
                        <small>
                          {item.kind === "video" ? <Film size={11} /> : <ImageIcon size={11} />}
                          {item.width}×{item.height}
                          {item.kind === "video" ? ` · ${item.frameCount} frames` : ""}
                        </small>
                      </div>
                      <button
                        aria-label={`Remove ${item.filename}`}
                        className="atb-ref-remove"
                        disabled={busy}
                        onClick={() => setReferences((curr) => curr.filter((r) => r.id !== item.id))}
                        type="button"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  ))}
                  {references.length < MAX_REFS && (
                    <button
                      className="atb-ref-add"
                      disabled={busy}
                      onClick={() => fileInputRef.current?.click()}
                      type="button"
                    >
                      {uploading ? <LoaderCircle className="spin" size={16} /> : <Upload size={16} />}
                      <span>Add another</span>
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="atb-notes-field">
              <div className="atb-notes-head">
                <label htmlFor="atb-notes-input">Style notes <span>{references.length ? "(optional — match examples or ask for changes)" : "(describe the style you want)"}</span></label>
              </div>
              <textarea
                disabled={busy}
                id="atb-notes-input"
                maxLength={2000}
                onChange={(event) => setNotes(event.target.value)}
                placeholder={references.length
                  ? 'Optional — e.g. "Match these exact captions, but use hot pink highlight and allow 50/50 split screen."'
                  : 'Describe your reel look — e.g. "Bold uppercase white captions with neon green karaoke highlight, 3 words per card, full 9:16 fill."'}
                rows={3}
                value={notes}
              />
              {!references.length && (
                <div className="atb-quick-chips">
                  {QUICK_PROMPTS.map((preset) => (
                    <button
                      className="atb-quick-chip"
                      disabled={busy}
                      key={preset.label}
                      onClick={() => setNotes(preset.text)}
                      type="button"
                    >
                      <Wand2 size={11} /> {preset.label}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="atb-controls-row">
              <label className="atb-select-field">
                <span>Save to show</span>
                <select
                  aria-label="Target show for AI template"
                  disabled={busy}
                  onChange={(event) => setTargetProfileId(event.target.value)}
                  value={targetProfileId}
                >
                  {orderedBrandProfiles(profiles).map((item) => (
                    <option key={item.id} value={item.id}>{contentTypeBrandName(item.name)}</option>
                  ))}
                  <option value={NEW_SHOW_VALUE}>＋ Create new show</option>
                </select>
              </label>

              {creatingShow && (
                <label className="atb-select-field">
                  <span>New show name</span>
                  <input
                    aria-label="New show name"
                    disabled={busy}
                    maxLength={80}
                    onChange={(event) => setNewShowName(event.target.value)}
                    placeholder="e.g. Comedy Podcast"
                    type="text"
                    value={newShowName}
                  />
                </label>
              )}

              <div className="atb-model-field">
                <span>AI model</span>
                <ModelPicker
                  ariaLabel="AI template builder model"
                  disabled={busy}
                  models={modelChoices(agentModels.models, model)}
                  onChange={setModel}
                  onOpen={() => void loadAgentModels()}
                  placement="up"
                  value={model}
                />
              </div>
            </div>

            {generating && (
              <div className="atb-progress" role="status">
                <LoaderCircle className="spin" size={16} />
                <span>AI is inspecting {references.length ? `${references.length} example${references.length === 1 ? "" : "s"}` : "your brief"} — matching font, colours, layout &amp; pacing…</span>
              </div>
            )}

            {error && <p className="atb-error" role="alert"><AlertTriangle size={14} /> {error}</p>}

            <footer className="atb-footer">
              <button className="secondary-button" disabled={busy} onClick={onClose} type="button">Cancel</button>
              <button
                className="primary-button"
                disabled={busy || (!references.length && !notes.trim())}
                onClick={() => void runGenerate(false)}
                type="button"
              >
                {generating ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}
                {generating ? "Building template…" : references.length ? "Analyse examples & build template" : "Build template with AI"}
              </button>
            </footer>
          </div>
        ) : (
          <div className="atb-result-body">
            <div className="atb-result-grid">
              <div className="atb-preview-col">
                <div className="atb-phone-frame" style={{ aspectRatio: formatInfo.ratio }}>
                  {layoutMode === "split_50_50" ? (
                    <div className="atb-preview-split">
                      <div className="atb-preview-half">{backdropUrl ? <img alt="" src={backdropUrl} style={{ objectPosition: "22% 45%" }} /> : <div className="atb-preview-grad" />}</div>
                      <div className="atb-preview-half">{backdropUrl ? <img alt="" src={backdropUrl} style={{ objectPosition: "78% 45%" }} /> : <div className="atb-preview-grad" />}</div>
                    </div>
                  ) : layoutMode === "background" && backdropUrl ? (
                    <>
                      <img alt="" className="atb-preview-blur" src={backdropUrl} />
                      <img alt="" className="atb-preview-fit" src={backdropUrl} />
                    </>
                  ) : backdropUrl ? (
                    <img alt="" className="atb-preview-fill" src={backdropUrl} />
                  ) : (
                    <div className="atb-preview-grad" />
                  )}
                  <div className="atb-preview-scrim" />
                  <span className="atb-preview-badge">{formatInfo.label} · {Number(out.fps ?? 30)} fps</span>
                  <PreviewCaptionSample captions={cap} />
                </div>
                <span className="atb-preview-note">Live interactive preview · tweak any detail after saving</span>
              </div>

              <div className="atb-details-col">
                <div className="atb-name-row">
                  <label>
                    <span>Template name</span>
                    <input
                      aria-label="Generated template name"
                      disabled={busy}
                      maxLength={100}
                      onChange={(event) => setTemplateName(event.target.value)}
                      type="text"
                      value={templateName}
                    />
                  </label>
                  <label>
                    <span>Save to show</span>
                    <select
                      aria-label="Save generated template to show"
                      disabled={busy}
                      onChange={(event) => setTargetProfileId(event.target.value)}
                      value={targetProfileId}
                    >
                      {orderedBrandProfiles(profiles).map((item) => (
                        <option key={item.id} value={item.id}>{contentTypeBrandName(item.name)}</option>
                      ))}
                      <option value={NEW_SHOW_VALUE}>＋ Create new show</option>
                    </select>
                  </label>
                </div>

                {creatingShow && (
                  <label className="atb-new-show-field">
                    <span>New show name</span>
                    <input
                      aria-label="New show name"
                      disabled={busy}
                      maxLength={80}
                      onChange={(event) => setNewShowName(event.target.value)}
                      placeholder="e.g. Podcast Clips"
                      type="text"
                      value={newShowName}
                    />
                  </label>
                )}

                <div className="atb-summary-card">
                  <strong><Sparkles size={13} /> What the AI built</strong>
                  <p>{result.summary}</p>
                  {result.observations.length > 0 && (
                    <ul>
                      {result.observations.map((obs, idx) => <li key={idx}>{obs}</li>)}
                    </ul>
                  )}
                  {result.fontMatchNote && (
                    <p className="atb-font-note">{result.fontMatchNote}</p>
                  )}
                </div>

                <div className="atb-spec-pills">
                  <span><b>Font</b> {String(cap.font_family ?? "Arial Black")} · {Math.round(Number(cap.font_size ?? 66))}px</span>
                  <span>
                    <b>Colours</b>
                    <i className="atb-dot" style={{ background: String(cap.primary_color ?? "#FFFFFF") }} title={`Text ${String(cap.primary_color)}`} />
                    <i className="atb-dot" style={{ background: String(cap.highlight_color ?? "#FFE14A") }} title={`Highlight ${String(cap.highlight_color)}`} />
                    <i className="atb-dot" style={{ background: String(cap.outline_color ?? "#000000") }} title={`Outline ${String(cap.outline_color)}`} />
                  </span>
                  <span><b>Motion</b> {String(cap.animation ?? "highlight")} · {Number(cap.max_words_per_card ?? 3)} words</span>
                  <span><b>Height</b> {Math.round(Number(cap.vertical_position ?? 72))}%</span>
                  <span><b>Layouts</b> {allowedModes.map((m) => LAYOUT_LABELS[m] ?? m).join(", ")}</span>
                  {result.aiClipping.maxClipSeconds && <span><b>Max length</b> {result.aiClipping.maxClipSeconds}s</span>}
                </div>

                <div className="atb-refine-box">
                  <input
                    aria-label="Ask AI to refine this template"
                    disabled={busy}
                    onChange={(event) => setRefinementText(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && refinementText.trim()) {
                        event.preventDefault();
                        void runGenerate(true);
                      }
                    }}
                    placeholder="Ask for a tweak… e.g. 'bigger text, pink highlight, move captions higher'"
                    type="text"
                    value={refinementText}
                  />
                  <button
                    className="secondary-button"
                    disabled={busy || !refinementText.trim()}
                    onClick={() => void runGenerate(true)}
                    type="button"
                  >
                    {refining ? <LoaderCircle className="spin" size={13} /> : <RefreshCw size={13} />}
                    {refining ? "Updating…" : "Refine"}
                  </button>
                </div>

                {error && <p className="atb-error" role="alert"><AlertTriangle size={14} /> {error}</p>}
              </div>
            </div>

            <footer className="atb-footer">
              <button className="secondary-button" disabled={busy} onClick={() => setResult(null)} type="button">
                Back to examples
              </button>
              <div className="atb-footer-right">
                <button className="secondary-button" disabled={busy} onClick={onClose} type="button">Cancel</button>
                <button className="primary-button" disabled={busy} onClick={() => void saveTemplate()} type="button">
                  {saving ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}
                  {saving ? "Saving…" : creatingShow ? "Create show & open in Brand Studio" : "Save & open in Brand Studio"}
                </button>
              </div>
            </footer>
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
