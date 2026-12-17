import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent, type ReactNode } from "react";
import {
  AlertTriangle,
  Archive,
  ArchiveRestore,
  ArrowLeft,
  ArrowRight,
  BookMarked,
  Captions,
  CheckCircle2,
  ChevronRight,
  ChevronDown,
  Clock3,
  Copy,
  Cpu,
  Film,
  FolderOpen,
  HardDriveDownload,
  Layers3,
  LayoutGrid,
  List,
  LoaderCircle,
  Pause,
  Play,
  Plus,
  Search,
  Save,
  Scissors,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Target,
  Trash2,
  Upload,
  X,
  Radio,
  RefreshCcw,
  ExternalLink,
  FileText,
  Info,
} from "lucide-react";
import { api } from "../api";
const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
import "./BrandTemplateStudio.css";
import { modelChoices } from "./CodexChatPanel";
import { ModelPicker } from "./ModelPicker";
import { readSavedAgentModel, useAgentModels } from "../lib/agentModels";
import type {
  BatchJob,
  CandidateSummary,
  ClipTemplate,
  DiscoveryMonitor,
  DiscoveredItem,
  DuplicateSourceCheck,
  ExportJob,
  ProcessingJob,
  LocalFontCatalogue,
  LibraryBackup,
  Profile,
  ProfileInsights,
  ProfilePreset,
  Source,
  SourceDetails,
  SourceTranscriptSegment,
  SourceTranscriptWord,
  SpellingEntry,
  TemplateRolloutResult,
  TemplateRolloutStatus,
  TemplateRevision,
  TemplateBackup,
  TemplateComparison,
  TemplateUsageItem,
  TemplateVerification,
} from "../types";
import { formatTime } from "../lib/timeline";
import { activityItemsForProfile, failedActivityCount, liveActivityCount, mergeActivityItems, pausedActivityCount } from "../lib/activityScope";
import { JobCard } from "./CandidateSidebar";
import { ClipProcessingNote, clipProcessingProps } from "./ClipProcessing";
import { AiTemplateBuilderModal } from "./AiTemplateBuilderModal";
import { contentTypeBrandName, CreateBrandTemplateDialog, orderedBrandProfiles } from "./CreateBrandTemplateDialog";

const TEMPLATE_OUTPUT_PREVIEWS: Record<string, { width: number; height: number; label: string }> = {
  portrait_9_16: { width: 1080, height: 1920, label: "9:16" },
  portrait_4_5: { width: 1080, height: 1350, label: "4:5" },
  square_1_1: { width: 1080, height: 1080, label: "1:1" },
  landscape_16_9: { width: 1920, height: 1080, label: "16:9" },
};

type ExportResolutionTier = "720p" | "1080p" | "4k";

const RESOLUTION_DIMENSIONS: Record<ExportResolutionTier, Record<string, readonly [number, number]>> = {
  "720p": {
    portrait_9_16: [720, 1280],
    portrait_4_5: [720, 900],
    square_1_1: [720, 720],
    landscape_16_9: [1280, 720],
  },
  "1080p": {
    portrait_9_16: [1080, 1920],
    portrait_4_5: [1080, 1350],
    square_1_1: [1080, 1080],
    landscape_16_9: [1920, 1080],
  },
  "4k": {
    portrait_9_16: [2160, 3840],
    portrait_4_5: [2160, 2700],
    square_1_1: [2160, 2160],
    landscape_16_9: [3840, 2160],
  },
};

function resolutionTierFromOutput(output: Record<string, unknown>): ExportResolutionTier {
  const shortSide = Math.min(Number(output.width ?? 1080), Number(output.height ?? 1920));
  if (shortSide > 0 && shortSide <= 720) return "720p";
  if (shortSide >= 2160) return "4k";
  return "1080p";
}

function dimensionsForTemplateOutput(format: string, tier: ExportResolutionTier): readonly [number, number] {
  return RESOLUTION_DIMENSIONS[tier][format] ?? RESOLUTION_DIMENSIONS["1080p"][format] ?? [1080, 1920];
}

const TEMPLATE_LAYOUT_LABELS: Record<string, string> = {
  center: "Centre crop",
  center_crop: "Centre crop",
  background: "Wide + background",
  top_bottom: "Top / bottom",
  lotr_story: "Story split",
  show_stack: "Stacked",
  split_50_50: "50/50 split",
  three: "Three panels",
  four: "Four panels",
};

function templateLayoutLabel(mode: unknown): string {
  return TEMPLATE_LAYOUT_LABELS[String(mode)] ?? "Centre crop";
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function TemplateMiniature({ config, className = "", lead = "That", active = "changed" }: { config: Record<string, unknown>; className?: string; lead?: string; active?: string }) {
  const captions = object(config.captions);
  const output = object(config.output);
  const layout = object(config.layout);
  const format = TEMPLATE_OUTPUT_PREVIEWS[String(output.format ?? "portrait_9_16")] ?? TEMPLATE_OUTPUT_PREVIEWS.portrait_9_16;
  const animation = String(captions.animation ?? "highlight");
  const captionPosition = Math.max(18, Math.min(86, Number(captions.vertical_position ?? 76)));
  const fontSize = Math.max(6, Math.min(10, Number(captions.font_size ?? 72) * 0.12));
  return <span aria-hidden="true" className={`template-card-stage template-miniature${className ? ` ${className}` : ""}`} data-animation={animation} data-layout={String(layout.mode ?? "center")} style={{ aspectRatio: `${format.width} / ${format.height}` }}><i /><b /><span className="template-card-caption" style={{ color: String(captions.primary_color ?? "#FFFFFF"), fontFamily: String(captions.font_family ?? "Arial Black"), fontSize: `${fontSize}px`, top: `${captionPosition}%`, textTransform: Boolean(captions.uppercase) ? "uppercase" : "none", WebkitTextStroke: `1px ${String(captions.outline_color ?? "#101319")}` }}>{lead} <em style={{ color: String(captions.highlight_color ?? "#FFE14A") }}>{active}</em></span></span>;
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function distinctPassageCount(candidates: CandidateSummary[]): number {
  return new Set(candidates.map((item) => item.overlapGroupId || item.id)).size;
}

function countNoun(count: number, singular: string, plural = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

function compactNumber(value: number): string {
  return new Intl.NumberFormat("en-GB", { notation: value >= 10_000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(value);
}

function signedSeconds(value?: number): string {
  if (value === undefined) return "—";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}s`;
}

function ProjectArtwork({ source }: { source: Source }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  // A small still instead of a paused <video> of the whole episode per card;
  // the video stays as the fallback when no still can be made.
  const [stillFailed, setStillFailed] = useState(false);
  return (
    <div className="project-artwork">
      {source.thumbnailUrl && !stillFailed ? (
        <img alt="" decoding="async" loading="lazy" onError={() => setStillFailed(true)} src={source.thumbnailUrl} />
      ) : source.mediaUrl ? (
        <video
          aria-hidden="true"
          muted
          onLoadedMetadata={(event) => {
            try { event.currentTarget.currentTime = Math.min(3, Math.max(0, event.currentTarget.duration / 5)); } catch { /* metadata-only preview */ }
          }}
          playsInline
          preload="metadata"
          ref={videoRef}
          src={source.mediaUrl}
        />
      ) : <Film size={28} />}
      <span>{formatTime(source.duration)}</span>
    </div>
  );
}

function CandidateArtwork({ candidate, source }: { candidate: CandidateSummary; source?: Source }) {
  const [stillFailed, setStillFailed] = useState(false);
  return (
    <div className="library-clip-artwork">
      {candidate.thumbnailUrl && !stillFailed ? (
        <img alt="" decoding="async" loading="lazy" onError={() => setStillFailed(true)} src={candidate.thumbnailUrl} />
      ) : source?.mediaUrl ? (
        <video
          aria-hidden="true"
          muted
          onLoadedMetadata={(event) => {
            try { event.currentTarget.currentTime = Math.min(candidate.start + 0.4, event.currentTarget.duration || candidate.start); } catch { /* metadata-only preview */ }
          }}
          playsInline
          preload="metadata"
          src={source.mediaUrl}
        />
      ) : <Film size={30} />}
      <span>{formatTime(candidate.duration)}</span>
    </div>
  );
}

function PageHeading({ eyebrow, title, description, action }: { eyebrow: string; title: string; description: string; action?: ReactNode }) {
  return (
    <div className="product-page-heading">
      <div><span>{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>
      {action && <div className="product-page-actions">{action}</div>}
    </div>
  );
}

interface ImportAssignmentDialogProps {
  path: string;
  duplicateCheck: DuplicateSourceCheck;
  profiles: Profile[];
  templates: ClipTemplate[];
  initialProfileId?: string;
  fixedProfileId?: string;
  discoveryTitle?: string;
  existingInDestination?: boolean;
  existingProfileIds?: string[];
  busy: boolean;
  onCancel: () => void;
  onConfirm: (profileId: string, templateId: string, model: string) => void;
  onOpenExisting?: (sourceId: string, preferredProfileId: string) => void;
  onLinkExisting?: (sourceId: string) => void;
  onReprocess: (sourceId: string, profileId: string, templateId: string, model: string) => void;
}

export function ImportAssignmentDialog({ path, duplicateCheck, profiles, templates, initialProfileId, fixedProfileId, discoveryTitle, existingInDestination = false, existingProfileIds = [], busy, onCancel, onConfirm, onLinkExisting, onReprocess }: ImportAssignmentDialogProps) {
  const [profileId, setProfileId] = useState(() => {
    const preferred = fixedProfileId ?? initialProfileId;
    return preferred && profiles.some((item) => item.id === preferred) ? preferred : profiles[0]?.id ?? "";
  });
  const [templateId, setTemplateId] = useState(() => {
    const preferredProfileId = fixedProfileId ?? initialProfileId;
    const preferredProfile = profiles.find((item) => item.id === preferredProfileId) ?? profiles[0];
    const available = templates.filter((item) => item.profileId === preferredProfile?.id && !item.archived);
    return available.find((item) => item.id === preferredProfile?.defaultTemplateId)?.id ?? available[0]?.id ?? "";
  });
  const [renderReadiness, setRenderReadiness] = useState<"checking" | "verified" | "needed" | "unknown">("checking");
  const agentModels = useAgentModels();
  // Starts on the AI chosen in Settings (someone with only Claude never starts on ChatGPT).
  const [agentModel, setAgentModel] = useState(() => readSavedAgentModel());
  const profile = profiles.find((item) => item.id === profileId);
  const profileTemplates = templates.filter((item) => item.profileId === profileId && !item.archived);
  const selectedTemplateId = profileTemplates.some((item) => item.id === templateId)
    ? templateId
    : profileTemplates.find((item) => item.id === profile?.defaultTemplateId)?.id ?? profileTemplates[0]?.id ?? "";
  const template = profileTemplates.find((item) => item.id === selectedTemplateId);
  const captions = object(template?.config.captions);
  const output = object(template?.config.output);
  const layout = object(template?.config.layout);
  const exportDefaults = object(template?.config.export);
  const animation = String(captions.animation ?? "highlight");
  const formatPreview = TEMPLATE_OUTPUT_PREVIEWS[String(output.format ?? "portrait_9_16")] ?? TEMPLATE_OUTPUT_PREVIEWS.portrait_9_16;
  const layoutMode = String(layout.mode ?? "center");
  const layoutLabel = templateLayoutLabel(layoutMode);
  const fps = Math.round(Number(output.fps ?? 30));
  const quality = Math.round(Number(exportDefaults.quality_crf ?? 19));
  const fileName = path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
  const existingSource = duplicateCheck.source;
  const existingDate = existingSource?.createdAt ? new Date(existingSource.createdAt).toLocaleString() : undefined;
  const existingProfiles = profiles.filter((item) => existingProfileIds.includes(item.id));
  const selectedPageOwnsProject = existingProfileIds.includes(profileId);
  const existingPageNames = existingProfiles.map((item) => item.name).join(", ");

  useEffect(() => {
    let active = true;
    setRenderReadiness("checking");
    if (!profileId || !template) {
      setRenderReadiness("unknown");
      return () => { active = false; };
    }
    void api.templateVerifications(profileId).then((items) => {
      if (active) setRenderReadiness(items.some((item) => item.templateId === template.id) ? "verified" : "needed");
    }).catch(() => { if (active) setRenderReadiness("unknown"); });
    return () => { active = false; };
  }, [profileId, template?.id]);

  const contextualDuplicateCopy = existingInDestination
    ? "Clipzzz matched this file to a project already processed on this page. Link the discovery item without running anything again."
    : "Clipzzz matched this file elsewhere in your library. Process it for this page with the chosen clip template, then link the discovery item.";
  return <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}><div aria-labelledby="import-assignment-title" aria-modal="true" className="import-assignment-dialog" role="dialog">
    <header><span className="dialog-icon">{duplicateCheck.duplicate ? <AlertTriangle size={18} /> : <Upload size={18} />}</span><div><span>{discoveryTitle ? "Discovery handoff" : duplicateCheck.duplicate ? "Already in your studio" : "Import local video"}</span><h2 id="import-assignment-title">{discoveryTitle ? (duplicateCheck.duplicate ? "This video is already in Clipzzz" : "Match this episode to a local video") : duplicateCheck.duplicate ? "This video is already a project" : "Choose where this video belongs"}</h2><p>{discoveryTitle ? (duplicateCheck.duplicate ? contextualDuplicateCopy : "Clipzzz will import this authorised file, process it with the chosen page-owned clip template, and link it to the discovered episode.") : duplicateCheck.duplicate ? "Clipzzz matched the file contents, even if the file was renamed or moved. Generate clips runs a completely fresh pass over the episode — clips from earlier runs are kept alongside the new batch." : "Clipzzz will process the source under one page and freeze the chosen clip template onto every new suggestion."}</p></div></header>
    {discoveryTitle && <section className="import-discovery-match"><Radio size={17} /><div><span>Discovered episode</span><strong>{discoveryTitle}</strong><small>Metadata only until you confirm this local file.</small></div></section>}
    <div className="import-file-summary"><Film size={19} /><div><strong title={fileName}>{fileName}</strong><small title={path}>{path}</small></div></div>
    {duplicateCheck.duplicate && <section className="import-duplicate-summary">{existingSource ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}<div><span>{existingSource ? "Existing project" : "Project lookup unavailable"}</span><strong>{existingSource?.name ?? "Clipzzz will not process this file yet"}</strong><small>{existingSource ? [existingDate ? `Added ${existingDate}` : "Already saved in your local library", existingPageNames ? `Pages: ${existingPageNames}` : undefined].filter(Boolean).join(" · ") : "Cancel and try again so the existing project can be identified safely."}</small></div></section>}
    <label className="import-page-select"><span>Page</span><select aria-label="Import destination page" disabled={busy || Boolean(fixedProfileId)} onChange={(event) => setProfileId(event.target.value)} value={profileId}>{profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>{fixedProfileId ? <small>Fixed by the discovery feed. You can still choose any saved clip template on this page.</small> : duplicateCheck.duplicate && existingProfiles.length ? <small>{selectedPageOwnsProject ? "New clips will be added under this episode on this page." : `This video currently belongs to ${existingPageNames}. Generating here starts a separate project on ${profile?.name ?? "this page"}.`}</small> : null}</label>
    <label className="import-page-select import-template-select"><span>Brand template</span><select aria-label="Project clip template" disabled={busy || !profileTemplates.length} onChange={(event) => setTemplateId(event.target.value)} value={selectedTemplateId}>{profileTemplates.map((item) => <option key={item.id} value={item.id}>{item.name}{item.id === profile?.defaultTemplateId ? " (Default)" : ""}</option>)}</select><small>Frozen onto every new suggestion from this project—even if the category default changes while processing.</small></label>
    <div className="import-page-select import-agent-select"><span>Clipping agent</span><ModelPicker ariaLabel="Clipping agent" className="import-model-picker" disabled={busy} models={modelChoices(agentModels.models, agentModel)} onChange={setAgentModel} placement="down" value={agentModel} /><small>This model reads the full episode, chooses the moments, and edits every clip to the selected brand template.</small></div>
    <section className={`import-style-summary${template ? "" : " is-empty"}`}>
      {template ? <TemplateMiniature active="to clip" className="import-template-stage" config={template.config} lead="Ready" /> : <Captions size={17} />}
      <div className="import-style-copy"><span>Assigned brand template</span><strong>{template?.name ?? "No default style"}</strong><small>{template ? `${String(captions.font_family ?? "Arial Black")} · ${animation === "none" ? "Static captions" : `Word ${animation}`} · ${formatPreview.label}` : "Configure a reusable design in Brand templates before processing."}</small>{template && <ul className="import-style-facts"><li>{layoutLabel}</li><li>{fps} fps</li><li>Quality {quality}</li></ul>}{template && renderReadiness !== "checking" && <small className={`profile-home-verification ${renderReadiness === "verified" ? "is-verified" : renderReadiness === "needed" ? "needs-check" : "is-unknown"}`}>{renderReadiness === "verified" ? <CheckCircle2 aria-hidden="true" size={11} /> : renderReadiness === "needed" ? <Film aria-hidden="true" size={11} /> : <Info aria-hidden="true" size={11} />}{renderReadiness === "verified" ? "Real render checked" : renderReadiness === "needed" ? "Render check needed" : "Render status unavailable"}</small>}</div>
    </section>
    <p className="import-safety-note"><ShieldCheck size={14} /> {duplicateCheck.duplicate ? "No new project has been created and nothing has started processing." : discoveryTitle ? "The original stays read-only. Only the local project ID is attached to this metadata result." : "The original file stays read-only. You can cancel or resume processing from Activity."}</p>
    <div className={`dialog-actions${duplicateCheck.duplicate && !discoveryTitle ? " duplicate-actions" : ""}`}><button className="secondary-button" disabled={busy} onClick={onCancel} type="button">Cancel</button>{duplicateCheck.duplicate ? (existingSource ? (discoveryTitle ? (existingInDestination ? <button className="primary-button" disabled={busy || !onLinkExisting} onClick={() => onLinkExisting?.(existingSource.id)} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : <FolderOpen size={14} />} Link &amp; open project</button> : <button className="primary-button" disabled={busy || !profileId || !template} onClick={() => template && onReprocess(existingSource.id, profileId, template.id, agentModel)} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : <RefreshCcw size={14} />} Process for this page &amp; link</button>) : <button className="primary-button" disabled={busy || !profileId || !template} onClick={() => template && onReprocess(existingSource.id, profileId, template.id, agentModel)} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : <RefreshCcw size={14} />} Generate clips</button>) : null) : <button className="primary-button" disabled={busy || !profileId || !template} onClick={() => template && onConfirm(profileId, template.id, agentModel)} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : <Upload size={14} />} {discoveryTitle ? "Import & link episode" : "Start processing"}</button>}</div>
  </div></div>;
}

interface BrandTemplatePickerDialogProps {
  mode: "caption" | "auto_reframe";
  path: string;
  profiles: Profile[];
  templates: ClipTemplate[];
  initialProfileId?: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (profileId: string, templateId: string) => void;
}

export function BrandTemplatePickerDialog({ mode, path, profiles, templates, initialProfileId, busy, onCancel, onConfirm }: BrandTemplatePickerDialogProps) {
  const [profileId, setProfileId] = useState(() => initialProfileId && profiles.some((item) => item.id === initialProfileId) ? initialProfileId : profiles[0]?.id ?? "");
  const profile = profiles.find((item) => item.id === profileId);
  const available = templates.filter((item) => item.profileId === profileId && !item.archived);
  const [templateId, setTemplateId] = useState("");
  const selectedTemplateId = available.some((item) => item.id === templateId)
    ? templateId
    : available.find((item) => item.id === profile?.defaultTemplateId)?.id ?? available[0]?.id ?? "";
  const template = available.find((item) => item.id === selectedTemplateId);
  const captions = object(template?.config.captions);
  const output = object(template?.config.output);
  const layout = object(template?.config.layout);
  const fileName = path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
  const title = mode === "caption" ? "Caption a finished clip" : "Auto reframe a finished clip";
  const copy = mode === "caption"
    ? "The video edit stays untouched. Clipzzz adds speech captions using the brand template you choose."
    : "Clipzzz adds captions, cuts camera scenes and reframes the finished 16:9 clip into the chosen reel design.";
  return <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}><div aria-labelledby="brand-template-picker-title" aria-modal="true" className="brand-template-picker-dialog" role="dialog">
    <header><span className="dialog-icon">{mode === "caption" ? <Captions size={18} /> : <Target size={18} />}</span><div><span>Choose the reel design</span><h2 id="brand-template-picker-title">{title}</h2><p>{copy}</p></div></header>
    <div className="import-file-summary"><Film size={19} /><div><strong>{fileName}</strong><small>{path}</small></div></div>
    <div className="brand-picker-fields">
      <label className="import-page-select"><span>Clip category</span><select aria-label="Quick import clip category" disabled={busy} onChange={(event) => { setProfileId(event.target.value); setTemplateId(""); }} value={profileId}>{profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><small>Brand templates stay separate for each category.</small></label>
      <label className="import-page-select import-template-select"><span>Brand template</span><select aria-label="Quick import brand template" disabled={busy || !available.length} onChange={(event) => setTemplateId(event.target.value)} value={selectedTemplateId}>{available.map((item) => <option key={item.id} value={item.id}>{item.name}{item.id === profile?.defaultTemplateId ? " (Default)" : ""}</option>)}</select><small>This exact design is frozen onto the new clip.</small></label>
    </div>
    <section className={`import-style-summary${template ? "" : " is-empty"}`}>{template ? <TemplateMiniature active="BRAND" className="import-template-stage" config={template.config} lead="YOUR" /> : <Captions size={17} />}<div className="import-style-copy"><span>Selected reel design</span><strong>{template?.name ?? "No brand template in this category"}</strong><small>{template ? `${String(captions.font_family ?? "Arial Black")} · ${Number(captions.font_size ?? 74)}px · ${TEMPLATE_OUTPUT_PREVIEWS[String(output.format ?? "portrait_9_16")]?.label ?? "9:16"}` : "Open Brand templates and create one before importing."}</small>{template && <ul className="import-style-facts"><li>{templateLayoutLabel(String(layout.mode ?? "center"))}</li><li>{String(captions.animation ?? "highlight")} captions</li></ul>}</div></section>
    <div className="dialog-actions"><button className="secondary-button" disabled={busy} onClick={onCancel} type="button">Cancel</button><button className="primary-button" disabled={busy || !profileId || !template} onClick={() => template && onConfirm(profileId, template.id)} type="button">{busy ? <LoaderCircle className="spin" size={14} /> : mode === "caption" ? <Captions size={14} /> : <Target size={14} />} Use brand template</button></div>
  </div></div>;
}

interface HomePageProps {
  profiles: Profile[];
  sources: Source[];
  candidates: CandidateSummary[];
  jobs?: ProcessingJob[];
  exports?: ExportJob[];
  templates?: ClipTemplate[];
  activeProfileId?: string;
  lastProjectId?: string;
  importBusy: boolean;
  onImport: () => void;
  onOpenProfile: (profileId: string) => void;
  onOpenProject: (sourceId: string, profileId?: string) => void;
  onOpenActivity?: (profileId: string) => void;
  onOpenDiscovery?: (profileId: string) => void;
}

interface DiscoverySummaryState {
  state: "loading" | "ready" | "unavailable";
  monitorCount: number;
  waitingCount: number;
  errorCount: number;
}

const loadingDiscoverySummary = (): DiscoverySummaryState => ({ state: "loading", monitorCount: 0, waitingCount: 0, errorCount: 0 });

export function HomePage({ profiles, sources, candidates, jobs = [], exports = [], templates = [], activeProfileId, lastProjectId, importBusy, onImport, onOpenProfile, onOpenProject, onOpenActivity, onOpenDiscovery }: HomePageProps) {
  const savedPassages = distinctPassageCount(candidates);
  const exported = candidates.filter((item) => item.status === "exported").length;
  const [homeTemplateVerifications, setHomeTemplateVerifications] = useState<Record<string, TemplateVerification>>({});
  const [verificationReadyProfiles, setVerificationReadyProfiles] = useState<Set<string>>(() => new Set());
  const [homeDiscoverySummaries, setHomeDiscoverySummaries] = useState<Record<string, DiscoverySummaryState>>({});
  const [creatorOpen, setCreatorOpen] = useState(false);
  const [pageName, setPageName] = useState("");
  const [baseProfileId, setBaseProfileId] = useState(profiles[0]?.id ?? "");
  const [presetId, setPresetId] = useState<string | undefined>();
  const [profilePresets, setProfilePresets] = useState<ProfilePreset[]>([]);
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);
  const profileIdsKey = profiles.map((item) => item.id).join(",");
  const profilesRef = useRef(profiles);
  profilesRef.current = profiles;
  const recentProjectContexts = useMemo(() => {
    const profileIdsBySource = new Map<string, Set<string>>();
    const candidatesBySourceProfile = new Map<string, CandidateSummary[]>();
    for (const item of candidates) {
      if (item.sourceId && item.profileId) {
        let set = profileIdsBySource.get(item.sourceId);
        if (!set) { set = new Set(); profileIdsBySource.set(item.sourceId, set); }
        set.add(item.profileId);
        const spKey = `${item.sourceId}::${item.profileId}`;
        const bucket = candidatesBySourceProfile.get(spKey);
        if (bucket) bucket.push(item);
        else candidatesBySourceProfile.set(spKey, [item]);
      }
    }
    for (const job of jobs) {
      if (job.sourceId && job.profileId) {
        let set = profileIdsBySource.get(job.sourceId);
        if (!set) { set = new Set(); profileIdsBySource.set(job.sourceId, set); }
        set.add(job.profileId);
      }
    }
    const fallbackProfile = profiles.find((item) => item.id === activeProfileId) ?? profiles[0];
    return sources.flatMap((source, sourceIndex) => {
      const profileIds = profileIdsBySource.get(source.id);
      const associatedProfiles = profileIds ? profiles.filter((item) => profileIds.has(item.id)) : [];
      const contexts = associatedProfiles.length ? associatedProfiles : fallbackProfile ? [fallbackProfile] : [];
      return contexts.map((projectProfile, profileIndex) => ({
        source,
        sourceIndex,
        profileIndex,
        profile: projectProfile,
        candidates: candidatesBySourceProfile.get(`${source.id}::${projectProfile.id}`) ?? [],
      }));
    });
  }, [activeProfileId, candidates, jobs, profiles, sources]);
  const resumeContext = recentProjectContexts.find((item) => item.source.id === lastProjectId && item.profile.id === activeProfileId)
    ?? recentProjectContexts.find((item) => item.source.id === lastProjectId);
  const orderedProjectContexts = [...recentProjectContexts].sort((left, right) => {
    const resumePriority = Number(right === resumeContext) - Number(left === resumeContext);
    return resumePriority || left.sourceIndex - right.sourceIndex || left.profileIndex - right.profileIndex;
  });

  useEffect(() => {
    let active = true;
    void api.profilePresets().then((items) => { if (active) setProfilePresets(items); }).catch(() => { /* Existing-page cloning remains available. */ });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    const currentProfiles = profilesRef.current;
    void Promise.all(currentProfiles.map(async (item) => {
      try {
        return { profileId: item.id, verifications: await api.templateVerifications(item.id) };
      } catch {
        return { profileId: item.id, verifications: undefined };
      }
    })).then((results) => {
      if (!active) return;
      const current: Record<string, TemplateVerification> = {};
      const readyProfiles = new Set<string>();
      results.forEach((result) => {
        if (!result.verifications) return;
        readyProfiles.add(result.profileId);
        result.verifications.forEach((verification) => { current[verification.templateId] = verification; });
      });
      setHomeTemplateVerifications(current);
      setVerificationReadyProfiles(readyProfiles);
    });
    return () => { active = false; };
  }, [profileIdsKey]);

  useEffect(() => {
    let active = true;
    const currentProfiles = profilesRef.current;
    setHomeDiscoverySummaries(Object.fromEntries(currentProfiles.map((item) => [item.id, loadingDiscoverySummary()])));
    void Promise.all(currentProfiles.map(async (item) => {
      try {
        const [monitors, discoveredItems] = await Promise.all([api.monitors(item.id), api.discoveredItems(item.id)]);
        return [item.id, {
          state: "ready",
          monitorCount: monitors.length,
          waitingCount: discoveredItems.filter((discovered) => discovered.status !== "linked").length,
          errorCount: monitors.filter((monitor) => Boolean(monitor.lastError)).length,
        } satisfies DiscoverySummaryState] as const;
      } catch {
        return [item.id, { ...loadingDiscoverySummary(), state: "unavailable" } satisfies DiscoverySummaryState] as const;
      }
    })).then((results) => {
      if (active) setHomeDiscoverySummaries(Object.fromEntries(results));
    });
    return () => { active = false; };
  }, [profileIdsKey]);

  const discoveryTotals = Object.values(homeDiscoverySummaries).reduce((total, summary) => {
    if (summary.state === "ready") {
      total.waiting += summary.waitingCount;
      total.errors += summary.errorCount;
    }
    return total;
  }, { waiting: 0, errors: 0 });
  const homeDiscoveryAttention = discoveryTotals.waiting > 0 || discoveryTotals.errors > 0;
  const mergedHomeActivity = mergeActivityItems(jobs, exports);
  const homeLiveActivity = liveActivityCount(mergedHomeActivity);
  const homePausedActivity = pausedActivityCount(mergedHomeActivity);
  const homeRunningActivity = homeLiveActivity - homePausedActivity;
  const homeFailedActivity = failedActivityCount(mergedHomeActivity);
  const homeWorkflowSummary = [
    homeFailedActivity > 0 ? `${homeFailedActivity} ${homeFailedActivity === 1 ? "task needs" : "tasks need"} attention` : "",
    homeRunningActivity > 0 ? `${homeRunningActivity} background ${homeRunningActivity === 1 ? "task" : "tasks"} in progress` : "",
    homePausedActivity > 0 ? `${homePausedActivity} ${homePausedActivity === 1 ? "task" : "tasks"} paused` : "",
  ].filter(Boolean).join(" · ");
  const preferredProfiles = [...profiles].sort((left, right) => Number(right.id === activeProfileId) - Number(left.id === activeProfileId));
  const nextClipCandidate = [...candidates].sort((left, right) => {
    const activePagePriority = Number(right.profileId === activeProfileId) - Number(left.profileId === activeProfileId);
    if (activePagePriority) return activePagePriority;
    return Number(right.sourceId === lastProjectId) - Number(left.sourceId === lastProjectId);
  })[0];
  const nextClipProfileId = nextClipCandidate?.profileId ?? activeProfileId ?? profiles[0]?.id;
  const nextClipProfile = profiles.find((item) => item.id === nextClipProfileId);
  const nextFailedProfile = preferredProfiles.find((item) => {
    const sourceIds = new Set(candidates.filter((candidate) => candidate.profileId === item.id).map((candidate) => candidate.sourceId));
    return failedActivityCount(activityItemsForProfile(item.id, jobs, exports, sourceIds)) > 0;
  });
  const nextActivityProfile = preferredProfiles.find((item) => {
    const sourceIds = new Set(candidates.filter((candidate) => candidate.profileId === item.id).map((candidate) => candidate.sourceId));
    return liveActivityCount(activityItemsForProfile(item.id, jobs, exports, sourceIds)) > 0;
  });
  const nextActivityItems = nextActivityProfile ? activityItemsForProfile(
    nextActivityProfile.id,
    jobs,
    exports,
    new Set(candidates.filter((candidate) => candidate.profileId === nextActivityProfile.id).map((candidate) => candidate.sourceId)),
  ) : [];
  const nextActivityLive = liveActivityCount(nextActivityItems);
  const nextActivityPausedOnly = nextActivityLive > 0 && pausedActivityCount(nextActivityItems) === nextActivityLive;
  const nextDiscoveryProfile = preferredProfiles.find((item) => (homeDiscoverySummaries[item.id]?.waitingCount ?? 0) > 0);
  const nextDiscoveryErrorProfile = preferredProfiles.find((item) => (homeDiscoverySummaries[item.id]?.errorCount ?? 0) > 0);
  const nextAction = nextClipCandidate && nextClipProfileId
    ? {
        kind: "clips" as const,
        label: "Open saved clips",
        context: nextClipProfile?.name ?? "Clip library",
        detail: `${nextClipCandidate.title} · ${nextClipCandidate.sourceName}`,
        run: () => onOpenProject(nextClipCandidate.sourceId, nextClipProfileId),
      }
    : nextFailedProfile
        ? {
            kind: "failure" as const,
            label: "Check failed work",
            context: nextFailedProfile.name,
            detail: "Open Activity to inspect the error, retry it, or cancel the task.",
            run: () => (onOpenActivity ?? onOpenProfile)(nextFailedProfile.id),
          }
      : nextActivityProfile
        ? {
            kind: "activity" as const,
            label: nextActivityPausedOnly ? "Resume paused work" : "Check progress",
            context: nextActivityProfile.name,
            detail: nextActivityPausedOnly ? "All local work on this page is paused. Open Activity when you are ready to continue." : "Local processing is in progress. Finished work appears in Activity.",
            run: () => (onOpenActivity ?? onOpenProfile)(nextActivityProfile.id),
          }
        : nextDiscoveryProfile
          ? {
              kind: "discovery" as const,
              label: "Match discovered episodes",
              context: nextDiscoveryProfile.name,
              detail: "Choose authorised local videos for the episodes Clipzzz found.",
              run: () => (onOpenDiscovery ?? onOpenProfile)(nextDiscoveryProfile.id),
            }
          : nextDiscoveryErrorProfile
            ? {
                kind: "discovery-error" as const,
                label: "Check discovery feed",
                context: nextDiscoveryErrorProfile.name,
                detail: "Review the feed message so automatic checks can resume.",
                run: () => (onOpenDiscovery ?? onOpenProfile)(nextDiscoveryErrorProfile.id),
              }
            : {
                kind: "import" as const,
                label: sources.length ? "Start the next project" : "Import your first video",
                context: "Queue clear",
                detail: sources.length ? "There is no unfinished clip work right now." : "Choose an authorised local video to build your first clips.",
                run: onImport,
              };

  const selectedPreset = presetId ? profilePresets.find((item) => item.id === presetId) : undefined;
  const createPage = (event: FormEvent) => {
    event.preventDefault();
    if (!pageName.trim() || (!baseProfileId && !presetId) || profileBusy) return;
    setProfileBusy(true); setProfileError(null);
    void api.createProfile(pageName, presetId ? undefined : baseProfileId, presetId).then(() => window.location.reload()).catch((caught) => setProfileError(caught instanceof Error ? caught.message : "The page could not be created.")).finally(() => setProfileBusy(false));
  };
  return (
    <main className="product-page home-page">
      <div className="product-page-content">
        <section className="home-hero">
          <div className="home-hero-copy">
            <span className="home-kicker"><ShieldCheck size={14} /> Private studio · entirely on this PC</span>
            <h1>Make the next clip.<br /><em>Keep the workflow simple.</em></h1>
            <p>Start with a page, choose a project, then open any saved clip to edit or export it.</p>
            <div className="home-next-action">
              <span>Next up · {nextAction.context}</span>
              <div><button className="primary-button" disabled={nextAction.kind === "import" && importBusy} onClick={nextAction.run} type="button">{nextAction.kind === "import" ? (importBusy ? <LoaderCircle className="spin" size={16} /> : <Upload size={16} />) : nextAction.kind === "clips" ? <Sparkles size={16} /> : nextAction.kind === "activity" ? <Clock3 size={16} /> : nextAction.kind === "failure" || nextAction.kind === "discovery-error" ? <AlertTriangle size={16} /> : <Radio size={16} />} {nextAction.label}</button></div>
              <small>{nextAction.detail}</small>
            </div>
          </div>
          <div className="home-overview-card">
            <div><Sparkles size={18} /><span>Studio overview</span></div>
            <strong>{candidates.length}</strong><p>{candidates.length === 1 ? "saved clip" : "saved clips"} across {savedPassages} {savedPassages === 1 ? "passage" : "passages"}</p>
            {homeWorkflowSummary && <div className={`home-overview-activity${homeFailedActivity > 0 ? " has-error" : ""}`}>{homeFailedActivity > 0 ? <AlertTriangle size={14} /> : <Clock3 size={14} />}<span>{homeWorkflowSummary}</span></div>}
            {homeDiscoveryAttention && <div className={`home-overview-discovery${discoveryTotals.errors > 0 ? " has-error" : ""}`}><Radio size={14} /><span>{discoveryTotals.waiting > 0 ? `${discoveryTotals.waiting} discovered ${discoveryTotals.waiting === 1 ? "episode" : "episodes"} waiting` : `${discoveryTotals.errors} discovery ${discoveryTotals.errors === 1 ? "feed needs" : "feeds need"} attention`}{discoveryTotals.waiting > 0 && discoveryTotals.errors > 0 ? ` · ${discoveryTotals.errors} feed ${discoveryTotals.errors === 1 ? "issue" : "issues"}` : ""}</span></div>}
            <ul><li><span>{recentProjectContexts.length}</span> Page projects</li><li><span>{candidates.length}</span> Candidate cuts</li><li><span>{exported}</span> Exported</li></ul>
          </div>
        </section>

        <section className="home-section">
          <div className="home-section-title"><div><span>01</span><div><h2>Choose a page</h2><p>Each page keeps its own clip rules, names and caption style.</p></div></div></div>
          <div className="profile-card-grid">
            {profiles.map((profile) => {
              const profileCandidates = candidates.filter((item) => !item.profileId || item.profileId === profile.id);
              const profileTemplates = templates.filter((item) => item.profileId === profile.id && !item.archived);
              const defaultTemplate = profileTemplates.find((item) => item.id === profile.defaultTemplateId) ?? profileTemplates[0];
              const templateCaptions = (defaultTemplate?.config.captions ?? {}) as Record<string, unknown>;
              const templateOutput = (defaultTemplate?.config.output ?? {}) as Record<string, unknown>;
              const templateFormat = TEMPLATE_OUTPUT_PREVIEWS[String(templateOutput.format ?? "portrait_9_16")]?.label ?? "9:16";
              const templateAnimation = String(templateCaptions.animation ?? "highlight");
              const templateStyle = defaultTemplate ? `${String(templateCaptions.font_family ?? "Arial Black")} · ${templateAnimation === "none" ? "Static" : `Word ${templateAnimation}`} · ${templateFormat}` : "Style not configured";
              const defaultVerification = defaultTemplate ? homeTemplateVerifications[defaultTemplate.id] : undefined;
              const verificationKnown = Boolean(defaultTemplate && verificationReadyProfiles.has(profile.id));
              const discoverySummary = homeDiscoverySummaries[profile.id];
              const discoveryWaiting = discoverySummary?.state === "ready" ? discoverySummary.waitingCount : 0;
              const discoveryErrors = discoverySummary?.state === "ready" ? discoverySummary.errorCount : 0;
              const discoveryUnavailable = discoverySummary?.state === "unavailable";
              const discoveryAttention = discoveryWaiting > 0 || discoveryErrors > 0;
              const profileSourceIds = new Set(profileCandidates.map((item) => item.sourceId));
              const profileActivity = activityItemsForProfile(profile.id, jobs, exports, profileSourceIds);
              const activeJobs = liveActivityCount(profileActivity);
              const pausedJobs = pausedActivityCount(profileActivity);
              const runningJobs = activeJobs - pausedJobs;
              const failedJobs = failedActivityCount(profileActivity);
              const profileWorkflowSummary = [
                failedJobs > 0 ? `${failedJobs} ${failedJobs === 1 ? "task needs" : "tasks need"} attention` : "",
                runningJobs > 0 ? `${runningJobs} ${runningJobs === 1 ? "task" : "tasks"} in progress` : "",
                pausedJobs > 0 ? `${pausedJobs} ${pausedJobs === 1 ? "task" : "tasks"} paused` : "",
              ].filter(Boolean).join(" · ");
              const discoveryStatus = discoveryWaiting > 0
                ? `${discoveryWaiting} ${discoveryWaiting === 1 ? "episode" : "episodes"} waiting${discoveryErrors > 0 ? ` · ${discoveryErrors} feed ${discoveryErrors === 1 ? "issue" : "issues"}` : ""}`
                : discoveryErrors > 0
                  ? `${discoveryErrors} discovery ${discoveryErrors === 1 ? "feed issue" : "feed issues"}`
                  : "Discovery status unavailable";
              return (
                <button className={`profile-home-card${discoveryAttention ? " has-discovery-attention" : ""}${discoveryErrors > 0 ? " has-discovery-error" : ""}`} key={profile.id} onClick={() => onOpenProfile(profile.id)} type="button">
                  {defaultTemplate ? <TemplateMiniature className="home-template-stage" config={defaultTemplate.config} /> : <span className="profile-card-icon"><Layers3 size={22} /></span>}
                  <div><span>Page profile</span><h3>{profile.name}</h3><p>{countNoun(distinctPassageCount(profileCandidates), "passage")} · {countNoun(profileCandidates.length, "saved clip")}</p>{profileWorkflowSummary && <small className={`profile-home-activity${failedJobs > 0 ? " has-error" : ""}`}>{failedJobs > 0 ? <AlertTriangle aria-hidden="true" size={11} /> : <Clock3 aria-hidden="true" size={11} />}{profileWorkflowSummary}</small>}<small className={`profile-home-style${defaultTemplate ? "" : " is-empty"}`} title={defaultTemplate?.name}><Captions aria-hidden="true" size={12} /><strong>{defaultTemplate?.name ?? "No default style"}</strong><i>{templateStyle}</i></small>{verificationKnown && <small className={`profile-home-verification ${defaultVerification ? "is-verified" : "needs-check"}`} title={defaultVerification ? "This exact saved default style passed Clipzzz's real FFmpeg render check." : "This exact saved default style has not passed Clipzzz's current real FFmpeg render check."}>{defaultVerification ? <CheckCircle2 aria-hidden="true" size={11} /> : <Film aria-hidden="true" size={11} />}{defaultVerification ? "Real render checked" : "Render check needed"}</small>}{(discoveryAttention || discoveryUnavailable) && <small className={`profile-home-discovery${discoveryErrors > 0 ? " has-error" : ""}${discoveryUnavailable ? " is-unavailable" : ""}`}>{discoveryErrors > 0 || discoveryUnavailable ? <AlertTriangle aria-hidden="true" size={11} /> : <Radio aria-hidden="true" size={11} />}{discoveryStatus}</small>}</div>
                  <ChevronRight size={19} />
                </button>
              );
            })}
            <button className="profile-home-card is-future" onClick={() => setCreatorOpen(true)} type="button"><span className="profile-card-icon"><Plus size={21} /></span><div><span>New page</span><h3>Add another profile</h3><p>Start from an existing page, then customise its template and vocabulary.</p></div><ChevronRight size={19} /></button>
          </div>
        </section>

        <section className="home-section recent-projects-section">
          <div className="home-section-title"><div><span>02</span><div><h2>Recent projects</h2><p>Pick up where you left off without opening the editor first.</p></div></div></div>
          {sources.length ? (
            <div className="project-card-grid">
              {orderedProjectContexts.slice(0, 6).map(({ source, profile: projectProfile, candidates: projectCandidates }) => {
                const isLastProject = source.id === resumeContext?.source.id && projectProfile.id === resumeContext.profile.id;
                const projectJob = projectCandidates.length ? undefined : jobs.find((item) => item.sourceId === source.id && item.profileId === projectProfile.id && ["running", "queued", "paused", "failed"].includes(item.status));
                const projectProgress = Math.max(0, Math.min(100, Math.round(projectJob?.progress ?? 0)));
                const projectStatus = projectJob?.status === "paused" ? "Paused · resume in Activity" : projectJob?.status === "failed" ? "Needs attention · open Activity" : projectJob ? `${projectProgress}% processing · check Activity` : `${countNoun(distinctPassageCount(projectCandidates), "passage")} · ${countNoun(projectCandidates.length, "saved clip")}`;
                return (
                  <button className={`project-card${isLastProject ? " is-last-project" : ""}`} key={`${source.id}:${projectProfile.id}`} onClick={() => onOpenProject(source.id, projectProfile.id)} type="button">
                    <ProjectArtwork source={source} />
                    <div><span className={isLastProject ? "project-card-resume" : undefined}>{isLastProject && <Clock3 size={11} />} {isLastProject ? `Continue project · ${projectProfile.name}` : `${projectProfile.name} project`}</span><h3>{source.name}</h3><p>{projectStatus}</p></div>
                    <ArrowRight size={17} />
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="page-empty-card"><FolderOpen size={28} /><h3>No projects yet</h3><p>Import a local video and Clipzzz will build the first set of clips.</p><button className="secondary-button" onClick={onImport} type="button">Choose video</button></div>
          )}
        </section>
      </div>
      {creatorOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !profileBusy) setCreatorOpen(false); }}><form aria-labelledby="create-page-title" aria-modal="true" className="page-creator-dialog" onSubmit={createPage} role="dialog"><div><span>New page profile</span><h2 id="create-page-title">Set up another clip page</h2><p>Choose a complete starter style or copy an existing page. The new page receives independent rules, corrections and a reusable template.</p></div>{profilePresets.length > 0 && <fieldset className="page-preset-fieldset"><legend>Complete starter styles</legend><div className="page-preset-grid">{profilePresets.map((preset) => {
        const formatPreview = TEMPLATE_OUTPUT_PREVIEWS[preset.summary.format] ?? TEMPLATE_OUTPUT_PREVIEWS.portrait_9_16;
        const animation = preset.summary.animation === "none" ? "Static" : `Word ${preset.summary.animation}`;
        const miniatureConfig = { output: { format: preset.summary.format }, layout: { mode: preset.summary.layout }, captions: { font_family: preset.summary.font, font_size: preset.summary.fontSize, primary_color: preset.summary.primaryColor, highlight_color: preset.summary.highlightColor, outline_color: preset.summary.outlineColor, uppercase: preset.summary.uppercase, vertical_position: preset.summary.verticalPosition, animation: preset.summary.animation } };
        return <button aria-label={`Use ${preset.name} starter style. ${preset.description}`} aria-pressed={presetId === preset.id} className={presetId === preset.id ? "page-preset-card active" : "page-preset-card"} key={preset.id} onClick={() => { setPresetId(preset.id); setPageName(preset.name); }} type="button">
          <span className="page-preset-visual">
            <TemplateMiniature className="page-preset-stage" config={miniatureConfig} />
            <span className="page-preset-copy"><strong>{preset.name}</strong><span>{preset.description}</span></span>
          </span>
          <span className="page-preset-footer"><small>{preset.templateName}</small><b>{preset.summary.font} · {animation} · {formatPreview.label}</b></span>
        </button>;
      })}</div></fieldset>}<label><span>Page name</span><input aria-label="New page name" autoFocus maxLength={100} onChange={(event) => setPageName(event.target.value)} placeholder="e.g. Weekend interviews" value={pageName} /></label>{selectedPreset ? <div aria-label="Selected starter style" className="page-preset-selection"><span>Starter selected</span><div><CheckCircle2 size={14} /><span><strong>{selectedPreset.name}</strong><small>{selectedPreset.templateName} · New independent page</small></span></div></div> : <label><span>Copy existing page</span><select aria-label="Base page profile" onChange={(event) => { setPresetId(undefined); setBaseProfileId(event.target.value); }} value={baseProfileId}>{profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}{selectedPreset && <button className="text-button page-preset-clear" onClick={() => setPresetId(undefined)} type="button">Copy an existing page instead</button>}{profileError && <p className="setup-error"><AlertTriangle size={14} /> {profileError}</p>}<div className="dialog-actions"><button className="secondary-button" disabled={profileBusy} onClick={() => setCreatorOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={profileBusy || !pageName.trim() || (!baseProfileId && !presetId)} type="submit">{profileBusy ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Create page</button></div></form></div>}
    </main>
  );
}

interface ProfileHubProps {
  profile: Profile;
  templates?: ClipTemplate[];
  sources: Source[];
  candidates: CandidateSummary[];
  exports?: ExportJob[];
  jobs?: ProcessingJob[];
  activeJobs: number;
  failedJobs?: number;
  importBusy: boolean;
  onHome: () => void;
  onImport: () => void;
  onOpenProject: (sourceId?: string) => void;
  onOpenSetup: () => void;
  onOpenActivity: () => void;
  onOpenInsights: () => void;
  onOpenDiscovery: () => void;
}

export function ProfileHub({ profile, templates = [], sources, candidates, jobs = [], activeJobs, failedJobs = 0, importBusy, onHome, onImport, onOpenProject, onOpenSetup, onOpenActivity, onOpenInsights, onOpenDiscovery }: ProfileHubProps) {
  const [defaultTemplateVerification, setDefaultTemplateVerification] = useState<TemplateVerification | undefined>();
  const [templateVerificationKnown, setTemplateVerificationKnown] = useState(false);
  const [discoverySummary, setDiscoverySummary] = useState<DiscoverySummaryState>(loadingDiscoverySummary());
  const editableCandidates = candidates.filter((item) => item.status !== "exported");
  const savedPassages = distinctPassageCount(editableCandidates);
  const pausedJobs = jobs.filter((item) => item.status === "paused").length;
  const runningJobs = jobs.filter((item) => item.status === "queued" || item.status === "running").length;
  const pausedOnly = activeJobs > 0 && pausedJobs > 0 && runningJobs === 0;
  const pageTemplates = templates.filter((item) => item.profileId === profile.id && !item.archived);
  const defaultTemplate = pageTemplates.find((item) => item.id === profile.defaultTemplateId) ?? pageTemplates[0];
  const defaultTemplateCaptions = object(defaultTemplate?.config.captions);
  const defaultTemplateOutput = object(defaultTemplate?.config.output);
  const defaultAnimation = String(defaultTemplateCaptions.animation ?? "highlight");
  const defaultFormat = TEMPLATE_OUTPUT_PREVIEWS[String(defaultTemplateOutput.format ?? "portrait_9_16")]?.label ?? "9:16";
  const defaultTemplateSummary = defaultTemplate ? `${String(defaultTemplateCaptions.font_family ?? "Arial Black")} · ${defaultAnimation === "none" ? "Static captions" : `Word ${defaultAnimation}`} · ${defaultFormat}` : "Choose a reusable style, vocabulary and ranking rules.";

  useEffect(() => {
    let active = true;
    setDefaultTemplateVerification(undefined);
    setTemplateVerificationKnown(false);
    if (!defaultTemplate) return () => { active = false; };
    void api.templateVerifications(profile.id).then((items) => {
      if (!active) return;
      setDefaultTemplateVerification(items.find((item) => item.templateId === defaultTemplate.id));
      setTemplateVerificationKnown(true);
    }).catch(() => { /* Unknown is safer than claiming the saved style needs testing. */ });
    return () => { active = false; };
  }, [defaultTemplate?.id, profile.id]);

  useEffect(() => {
    let active = true;
    setDiscoverySummary(loadingDiscoverySummary());
    void Promise.all([api.monitors(profile.id), api.discoveredItems(profile.id)]).then(([monitors, items]) => {
      if (!active) return;
      setDiscoverySummary({
        state: "ready",
        monitorCount: monitors.length,
        waitingCount: items.filter((item) => item.status !== "linked").length,
        errorCount: monitors.filter((monitor) => Boolean(monitor.lastError)).length,
      });
    }).catch(() => {
      if (active) setDiscoverySummary({ ...loadingDiscoverySummary(), state: "unavailable" });
    });
    return () => { active = false; };
  }, [profile.id]);

  const discoveryReady = discoverySummary.state === "ready";
  const discoveredWaiting = discoveryReady ? discoverySummary.waitingCount : 0;
  const discoveryErrors = discoveryReady ? discoverySummary.errorCount : 0;
  const discoveryNeedsAttention = discoveredWaiting > 0 || discoveryErrors > 0;
  const discoveryLabel = discoverySummary.state === "loading"
    ? "Checking"
    : discoverySummary.state === "unavailable"
      ? "Unavailable"
      : discoveredWaiting > 0
        ? `${discoveredWaiting} waiting`
        : discoveryErrors > 0
          ? `${discoveryErrors} ${discoveryErrors === 1 ? "issue" : "issues"}`
          : discoverySummary.monitorCount > 0
            ? `${discoverySummary.monitorCount} ${discoverySummary.monitorCount === 1 ? "feed" : "feeds"}`
            : "No feeds";
  const discoveryDescription = discoverySummary.state === "loading"
    ? "Checking this page’s authorised metadata feeds."
    : discoverySummary.state === "unavailable"
      ? "Open Discovery to check feed status."
      : discoveredWaiting > 0
        ? `Choose authorised local videos for the episodes Clipzzz found.${discoveryErrors > 0 ? ` ${discoveryErrors} feed ${discoveryErrors === 1 ? "issue also needs" : "issues also need"} attention.` : ""}`
        : discoveryErrors > 0
          ? `An authorised metadata ${discoveryErrors === 1 ? "feed needs" : "feeds need"} attention before the next check.`
          : discoverySummary.monitorCount > 0
            ? "Check authorised metadata sources for new episodes."
            : "Add an official or authorised metadata feed for this page.";

  return (
    <main className="product-page">
      <div className="product-page-content">
        <button className="page-back-link" onClick={onHome} type="button"><ArrowLeft size={15} /> All pages</button>
        <section className="profile-hero">
          <div className="profile-hero-mark"><Layers3 size={30} /></div>
          <div><span>Page workspace</span><h1>{profile.name}</h1><p>Projects, clips and page behavior stay together here. Open the editor only when a clip needs hands-on work.</p></div>
          <button className="primary-button" disabled={importBusy} onClick={onImport} type="button">{importBusy ? <LoaderCircle className="spin" size={16} /> : <Upload size={16} />} New project</button>
        </section>

        <section className="profile-dashboard-grid">
          {editableCandidates.length > 0 ? <button className="workflow-card is-primary" onClick={() => onOpenProject()} type="button"><span><Sparkles size={20} /></span><div><strong>{editableCandidates.length}</strong><h3>Open saved {editableCandidates.length === 1 ? "clip" : "clips"}</h3><p>{countNoun(savedPassages, "passage")} ready to edit or export directly.</p></div><ChevronRight size={18} /></button> : failedJobs > 0 ? <button className="workflow-card is-primary next-activity-error" onClick={onOpenActivity} type="button"><span><AlertTriangle size={20} /></span><div><strong>{failedJobs}</strong><h3>Check failed {failedJobs === 1 ? "task" : "tasks"}</h3><p>Inspect the error in Activity, then retry or cancel the work.</p></div><ChevronRight size={18} /></button> : activeJobs > 0 ? <button className="workflow-card is-primary next-activity" onClick={onOpenActivity} type="button"><span>{pausedOnly ? <Pause size={20} /> : <Clock3 size={20} />}</span><div><strong>{activeJobs}</strong><h3>{pausedOnly ? "Resume paused work" : "Check progress"}</h3><p>{pausedOnly ? "All local work is paused. Open Activity when you are ready to continue." : "Local processing is running. Finished clips will appear in Activity."}</p></div><ChevronRight size={18} /></button> : discoveredWaiting > 0 ? <button className="workflow-card is-primary next-discovery" onClick={onOpenDiscovery} type="button"><span><Radio size={20} /></span><div><strong>{discoveredWaiting}</strong><h3>{discoveredWaiting === 1 ? "Match discovered episode" : "Match discovered episodes"}</h3><p>Choose the authorised local {discoveredWaiting === 1 ? "video" : "videos"} and apply this page’s saved clip style.</p></div><ChevronRight size={18} /></button> : discoveryErrors > 0 ? <button className="workflow-card is-primary next-discovery-error" onClick={onOpenDiscovery} type="button"><span><AlertTriangle size={20} /></span><div><strong>{discoveryErrors}</strong><h3>{discoveryErrors === 1 ? "Fix discovery feed" : "Fix discovery feeds"}</h3><p>Review the feed message so Clipzzz can resume checking for new episodes.</p></div><ChevronRight size={18} /></button> : <button className="workflow-card is-primary queue-clear" disabled={importBusy} onClick={onImport} type="button"><span><CheckCircle2 size={20} /></span><div><strong>Clear</strong><h3>Start the next project</h3><p>Add a video when you are ready.</p></div><ChevronRight size={18} /></button>}
          <button className="workflow-card template-workflow-card" onClick={onOpenSetup} type="button">{defaultTemplate ? <TemplateMiniature className="workflow-template-stage" config={defaultTemplate.config} /> : <span><Settings2 size={20} /></span>}<div><strong title={defaultTemplate?.name}>{defaultTemplate?.name ?? profile.captionTheme ?? "No default style"}</strong><h3>Page setup</h3><p>{defaultTemplateSummary}</p>{templateVerificationKnown && <small className={`profile-home-verification ${defaultTemplateVerification ? "is-verified" : "needs-check"}`}>{defaultTemplateVerification ? <CheckCircle2 aria-hidden="true" size={11} /> : <Film aria-hidden="true" size={11} />}{defaultTemplateVerification ? "Real render checked" : "Render check needed"}</small>}</div><ChevronRight size={18} /></button>
          <button className={`workflow-card${failedJobs > 0 ? " has-activity-error" : ""}`} onClick={onOpenActivity} type="button"><span>{failedJobs > 0 ? <AlertTriangle size={20} /> : pausedOnly ? <Pause size={20} /> : <Clock3 size={20} />}</span><div><strong>{failedJobs || activeJobs}</strong><h3>Activity</h3><p>{failedJobs > 0 ? `${failedJobs} failed ${failedJobs === 1 ? "task needs" : "tasks need"} attention.` : pausedOnly ? "Paused work is waiting for you in Activity." : "Processing, exports and completed files."}</p></div><ChevronRight size={18} /></button>
          <button className="workflow-card" onClick={onOpenInsights} type="button"><span><Target size={20} /></span><div><strong>{candidates.filter((item) => item.status === "approved" || item.status === "rejected" || item.status === "exported").length}</strong><h3>Learning</h3><p>See what your saved clip history has taught this page.</p></div><ChevronRight size={18} /></button>
          <button className={`workflow-card discovery-workflow-card${discoveryNeedsAttention ? " has-attention" : ""}`} onClick={onOpenDiscovery} type="button"><span>{discoveryErrors > 0 ? <AlertTriangle size={20} /> : <Radio size={20} />}</span><div><strong>{discoveryLabel}</strong><h3>Discovery</h3><p>{discoveryDescription}</p></div><ChevronRight size={18} /></button>
        </section>

        <section className="home-section profile-projects">
          <div className="home-section-title"><div><span>Projects</span><div><h2>Videos in this page</h2><p>Each source video is its own clean project.</p></div></div></div>
          {sources.length ? <div className="project-row-list">{sources.map((source) => {
            const clips = candidates.filter((item) => item.sourceId === source.id);
            const sourceJob = clips.length ? undefined : jobs.find((item) => item.sourceId === source.id && ["running", "queued", "paused", "failed"].includes(item.status));
            const isProcessing = Boolean(sourceJob && ["running", "queued"].includes(sourceJob.status));
            const processingProgress = Math.max(0, Math.min(100, Math.round(sourceJob?.progress ?? 0)));
            const jobState = sourceJob?.status === "paused" ? "Paused · resume in Activity" : sourceJob?.status === "failed" ? "Needs attention in Activity" : isProcessing ? `${sourceJob?.label ?? "Local processing"} · ${processingProgress}%` : undefined;
            const statusLabel = sourceJob?.status === "paused" ? "Paused" : sourceJob?.status === "failed" ? "Needs attention" : isProcessing ? `${processingProgress}% processing` : `${countNoun(clips.length, "saved clip")}`;
            return <button key={source.id} onClick={() => onOpenProject(source.id)} type="button"><ProjectArtwork source={source} /><div><span>Project</span><h3>{source.name}</h3><p>{formatTime(source.duration)} · {jobState ?? `${countNoun(distinctPassageCount(clips), "passage")} · ${countNoun(clips.length, "saved clip")}`}</p>{source.originalAvailable === false && <small className="source-moved-badge"><AlertTriangle size={11} /> Source moved · reconnect in Details</small>}</div><div aria-label={statusLabel} className="project-row-status"><strong>{sourceJob?.status === "paused" ? "Paused" : sourceJob?.status === "failed" ? "!" : isProcessing ? `${processingProgress}%` : clips.length}</strong><span>{sourceJob?.status === "paused" ? "resume in Activity" : sourceJob?.status === "failed" ? "needs attention" : isProcessing ? "processing" : clips.length === 1 ? "saved clip" : "saved clips"}</span></div><ChevronRight size={18} /></button>;
          })}</div> : <div className="page-empty-card"><Film size={26} /><h3>No video projects</h3><p>Import a video to begin this page’s first project.</p></div>}
        </section>

        <section className="profile-summary-strip"><div><CheckCircle2 size={18} /><span><strong>{candidates.length}</strong> saved clips</span></div><div><Cpu size={18} /><span>Local CUDA transcription</span></div><div><ShieldCheck size={18} /><span>Sources remain untouched</span></div></section>
      </div>
    </main>
  );
}

interface DiscoveryPageProps { profile: Profile; sources?: Source[]; onBack: () => void; onChooseLocalFile?: (item: DiscoveredItem) => void; onOpenProject?: (sourceId: string) => void; }

export function DiscoveryPage({ profile, sources = [], onBack, onChooseLocalFile, onOpenProject }: DiscoveryPageProps) {
  const [monitors, setMonitors] = useState<DiscoveryMonitor[]>([]);
  const [items, setItems] = useState<DiscoveredItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [locator, setLocator] = useState("");
  const [permissionBasis, setPermissionBasis] = useState<DiscoveryMonitor["permissionBasis"]>("public_feed");
  const [interval, setInterval] = useState(360);
  const [query, setQuery] = useState("");
  const [linkSelections, setLinkSelections] = useState<Record<string, string>>({});

  const discoverySeqRef = useRef(0);
  const discoveryMountedRef = useRef(true);
  useEffect(() => { discoveryMountedRef.current = true; return () => { discoveryMountedRef.current = false; }; }, []);

  const loadDiscovery = () => {
    const seq = ++discoverySeqRef.current;
    setLoading(true); setError(null);
    void Promise.all([api.monitors(profile.id), api.discoveredItems(profile.id)]).then(([nextMonitors, nextItems]) => {
      if (!discoveryMountedRef.current || seq !== discoverySeqRef.current) return;
      setMonitors(nextMonitors); setItems(nextItems);
    }).catch((caught) => {
      if (discoveryMountedRef.current && seq === discoverySeqRef.current) {
        setError(caught instanceof Error ? caught.message : "Discovery could not be loaded.");
      }
    }).finally(() => {
      if (discoveryMountedRef.current && seq === discoverySeqRef.current) setLoading(false);
    });
  };

  useEffect(() => {
    loadDiscovery();
    return () => { discoverySeqRef.current += 1; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile.id]);

  const createFeed = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !locator.trim() || busyId) return;
    setBusyId("create"); setError(null); setNotice(null);
    void api.createMonitor(profile.id, name, locator, permissionBasis, interval).then((monitor) => {
      setMonitors((current) => [monitor, ...current]); setName(""); setLocator("");
      setNotice("Feed saved. Use Check now when you want to fetch metadata.");
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The feed could not be saved.")).finally(() => setBusyId(null));
  };

  const toggleMonitor = (monitor: DiscoveryMonitor) => {
    if (busyId) return;
    setBusyId(monitor.id); setError(null); setNotice(null);
    void api.setMonitorEnabled(monitor.id, !monitor.enabled).then((updated) => setMonitors((current) => current.map((item) => item.id === updated.id ? updated : item))).catch((caught) => setError(caught instanceof Error ? caught.message : "The monitor could not be changed.")).finally(() => setBusyId(null));
  };

  const checkFeed = (monitor: DiscoveryMonitor) => {
    if (busyId || !monitor.enabled) return;
    setBusyId(monitor.id); setError(null); setNotice(null);
    void api.checkMonitor(monitor.id).then((result) => {
      setMonitors((current) => current.map((item) => item.id === result.monitor.id ? result.monitor : item));
      setItems((current) => [...result.items, ...current.filter((item) => item.monitorId !== monitor.id)]);
      setNotice(`Check finished: ${result.newItems} new · ${result.seen} seen. No media was downloaded.`);
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The feed check failed.")).finally(() => setBusyId(null));
  };

  const toggleSchedule = (monitor: DiscoveryMonitor) => {
    if (busyId) return;
    setBusyId(`schedule:${monitor.id}`); setError(null); setNotice(null);
    void api.setMonitorSchedule(monitor.id, !monitor.scheduleEnabled).then((updated) => {
      setMonitors((current) => current.map((item) => item.id === updated.id ? updated : item));
      setNotice(updated.scheduleEnabled ? "Automatic metadata checks enabled. No media will be downloaded." : "Automatic checks paused.");
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "Automatic checks could not be changed.")).finally(() => setBusyId(null));
  };

  const filteredItems = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return normalized ? items.filter((item) => `${item.title} ${item.description} ${item.author ?? ""}`.toLowerCase().includes(normalized)) : items;
  }, [items, query]);

  const linkSource = (item: DiscoveredItem) => {
    const sourceId = linkSelections[item.id];
    if (!sourceId || busyId) return;
    setBusyId(`link:${item.id}`); setError(null); setNotice(null);
    void api.linkDiscoveredSource(item.id, sourceId).then((updated) => {
      setItems((current) => current.map((value) => value.id === updated.id ? updated : value));
      setNotice("Local source linked. No processing was started.");
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The source could not be linked.")).finally(() => setBusyId(null));
  };

  const unlinkSource = (item: DiscoveredItem) => {
    if (busyId) return;
    setBusyId(`link:${item.id}`); setError(null); setNotice(null);
    void api.unlinkDiscoveredSource(item.id).then((updated) => {
      setItems((current) => current.map((value) => value.id === updated.id ? updated : value));
      setNotice("Discovery link removed. The imported source remains untouched.");
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The source link could not be removed.")).finally(() => setBusyId(null));
  };

  return (
    <main className="product-page discovery-page">
      <div className="product-page-content narrow-product-page">
        <button className="page-back-link" onClick={onBack} type="button"><ArrowLeft size={15} /> Back to page</button>
        <PageHeading eyebrow="Discovery" title="Watch authorised metadata feeds" description={`Find new ${profile.name} material without downloading or processing it.`} />
        <div className="discovery-safety"><ShieldCheck size={18} /><div><strong>Metadata only</strong><p>Checks read public HTTPS RSS/Atom metadata. Every result still needs a separately authorised local video file before Clipzzz can process it.</p></div></div>

        <section className="discovery-card add-feed-card"><header><Plus size={19} /><div><h2>Add a feed</h2><p>Nothing is checked until you press Check now.</p></div></header><form onSubmit={createFeed}>
          <label><span>Name</span><input aria-label="Discovery feed name" maxLength={120} onChange={(event) => setName(event.target.value)} placeholder="Official podcast feed" value={name} /></label>
          <label className="feed-url-field"><span>Official HTTPS RSS/Atom URL</span><input aria-label="Discovery feed URL" maxLength={2048} onChange={(event) => setLocator(event.target.value)} placeholder="https://…/feed.xml" type="url" value={locator} /></label>
          <label><span>Permission basis</span><select aria-label="Discovery permission basis" onChange={(event) => setPermissionBasis(event.target.value as DiscoveryMonitor["permissionBasis"])} value={permissionBasis}><option value="public_feed">Public feed</option><option value="official_api">Official API/feed</option><option value="owned_or_licensed">Owned or licensed</option></select></label>
          <label><span>Suggested interval</span><select aria-label="Discovery check interval" onChange={(event) => setInterval(Number(event.target.value))} value={interval}><option value={60}>Hourly</option><option value={360}>Every 6 hours</option><option value={1440}>Daily</option><option value={10080}>Weekly</option></select></label>
          <button className="primary-button" disabled={busyId === "create" || !name.trim() || !locator.trim()} type="submit">{busyId === "create" ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Save feed</button>
        </form></section>

        {error && <p className="setup-error discovery-message"><AlertTriangle size={14} /> {error}</p>}
        {notice && <p className="discovery-notice" role="status"><CheckCircle2 size={14} /> {notice}</p>}

        <section className="discovery-section"><div className="discovery-section-heading"><div><Radio size={18} /><div><h2>Monitors</h2><p>Explicit checks only—no unattended downloads.</p></div></div><span>{monitors.length}</span></div>
          {loading ? <div className="activity-empty"><LoaderCircle className="spin" size={20} /><span>Loading monitors…</span></div> : monitors.length ? <div className="monitor-list">{monitors.map((monitor) => <article key={monitor.id}><div className="monitor-main"><span className={monitor.enabled ? "monitor-state enabled" : "monitor-state"}>{monitor.enabled ? "Enabled" : "Paused"}</span><h3>{monitor.name}</h3><p title={monitor.locator}>{monitor.locator}</p><small>{monitor.permissionBasis.replaceAll("_", " ")} · every {monitor.checkIntervalMinutes < 1440 ? `${monitor.checkIntervalMinutes / 60}h` : `${monitor.checkIntervalMinutes / 1440}d`}{monitor.lastCheckedAt ? ` · checked ${new Date(monitor.lastCheckedAt).toLocaleString("en-GB")}` : " · never checked"}{monitor.scheduleEnabled && monitor.nextCheckAt ? ` · next ${new Date(monitor.nextCheckAt).toLocaleString("en-GB")}` : " · automatic off"}</small>{monitor.lastError && <em><AlertTriangle size={12} /> {monitor.lastError}</em>}</div><div className="monitor-actions"><button className="secondary-button" disabled={Boolean(busyId) || !monitor.enabled} onClick={() => checkFeed(monitor)} type="button">{busyId === monitor.id ? <LoaderCircle className="spin" size={14} /> : <RefreshCcw size={14} />} Check now</button><label title="Run metadata-only checks at the selected interval"><input aria-label={`Schedule ${monitor.name}`} checked={monitor.scheduleEnabled} disabled={Boolean(busyId) || !monitor.enabled} onChange={() => toggleSchedule(monitor)} type="checkbox" /><span>Auto</span></label><label><input aria-label={`${monitor.enabled ? "Disable" : "Enable"} ${monitor.name}`} checked={monitor.enabled} disabled={Boolean(busyId)} onChange={() => toggleMonitor(monitor)} type="checkbox" /><span>{monitor.enabled ? "On" : "Off"}</span></label></div></article>)}</div> : <div className="activity-empty"><Radio size={20} /><span>No feeds configured for this page.</span></div>}
        </section>

        <section className="discovery-section"><div className="discovery-section-heading"><div><Search size={18} /><div><h2>Discovered metadata</h2><p>Potential sources waiting for your local file.</p></div></div><span>{filteredItems.length}</span></div>
          {items.length > 0 && <label className="discovery-search"><Search size={15} /><input aria-label="Search discovered metadata" onChange={(event) => setQuery(event.target.value)} placeholder="Search titles, descriptions or authors" value={query} /></label>}
          {filteredItems.length ? <div className="discovered-item-list">{filteredItems.map((item) => <article key={item.id}><div><span>{item.monitorName}</span><h3>{item.title}</h3><p>{item.description || "No description supplied by the feed."}</p><small>{[item.author, item.publishedAt].filter(Boolean).join(" · ")}</small></div><aside><span className={`discovery-item-status ${item.status}`}>{item.status === "local_file_required" ? "Local file required" : item.status.replaceAll("_", " ")}</span>{item.status === "linked" && item.localSourceId ? <div className="discovery-link-control linked-project-control"><small>{sources.find((source) => source.id === item.localSourceId)?.name ?? "Imported source linked"}</small>{onOpenProject && <button className="primary-button" disabled={Boolean(busyId)} onClick={() => onOpenProject(item.localSourceId!)} type="button"><FolderOpen size={12} /> Open project</button>}<button className="secondary-button" disabled={Boolean(busyId)} onClick={() => unlinkSource(item)} type="button">{busyId === `link:${item.id}` ? <LoaderCircle className="spin" size={12} /> : null} Unlink</button></div> : <div className="discovery-local-handoff">{onChooseLocalFile && <button className="primary-button" disabled={Boolean(busyId)} onClick={() => onChooseLocalFile(item)} type="button"><Upload size={13} /> Choose authorised video</button>}{sources.length ? <div className="discovery-link-control"><small>Already imported?</small><select aria-label={`Local source for ${item.title}`} onChange={(event) => setLinkSelections((current) => ({ ...current, [item.id]: event.target.value }))} value={linkSelections[item.id] ?? ""}><option value="">Choose project…</option>{sources.map((source) => <option key={source.id} value={source.id}>{source.name}</option>)}</select><button className="secondary-button" disabled={Boolean(busyId) || !linkSelections[item.id]} onClick={() => linkSource(item)} type="button">{busyId === `link:${item.id}` ? <LoaderCircle className="spin" size={12} /> : null} Link project</button></div> : !onChooseLocalFile ? <small className="no-local-sources">Import the authorised video first.</small> : null}</div>}{item.sourceUrl && <a href={item.sourceUrl} rel="noreferrer" target="_blank">Source page <ExternalLink size={12} /></a>}</aside></article>)}</div> : <div className="activity-empty"><Search size={20} /><span>{items.length ? "No discovered items match." : "Run Check now to discover metadata."}</span></div>}
        </section>
      </div>
    </main>
  );
}

interface InsightsPageProps { profile: Profile; candidates?: CandidateSummary[]; onBack: () => void; onProfileUpdated?: (profile: Profile) => void; }

export function InsightsPage({ profile, candidates = [], onBack, onProfileUpdated }: InsightsPageProps) {
  const [insights, setInsights] = useState<ProfileInsights | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadVersion, setReloadVersion] = useState(0);
  const exportedCandidates = useMemo(() => candidates.filter((item) => item.status === "exported"), [candidates]);
  const [performanceCandidateId, setPerformanceCandidateId] = useState("");
  const [platform, setPlatform] = useState("TikTok");
  const [performanceValues, setPerformanceValues] = useState({ views: "", likes: "", comments: "", shares: "", saves: "", averageWatchPercent: "" });
  const [performanceBusy, setPerformanceBusy] = useState(false);
  const [performanceNotice, setPerformanceNotice] = useState<string | null>(null);
  const [proposalOpen, setProposalOpen] = useState(false);
  const [proposalBusy, setProposalBusy] = useState(false);
  const [proposalNotice, setProposalNotice] = useState<string | null>(null);
  const [timingProposalOpen, setTimingProposalOpen] = useState(false);
  const [timingProposalBusy, setTimingProposalBusy] = useState(false);
  const [timingProposalNotice, setTimingProposalNotice] = useState<string | null>(null);
  const [captionProposalOpen, setCaptionProposalOpen] = useState(false);
  const [captionProposalBusy, setCaptionProposalBusy] = useState(false);
  const [captionProposalNotice, setCaptionProposalNotice] = useState<string | null>(null);
  const [performanceProposalOpen, setPerformanceProposalOpen] = useState(false);
  const [performanceProposalBusy, setPerformanceProposalBusy] = useState(false);
  const [performanceProposalNotice, setPerformanceProposalNotice] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true); setError(null);
    void api.profileInsights(profile.id).then((result) => { if (active) setInsights(result); }).catch((caught) => {
      if (active) setError(caught instanceof Error ? caught.message : "Learning insights could not be loaded.");
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [profile.id, reloadVersion]);

  useEffect(() => {
    if (!exportedCandidates.length) { setPerformanceCandidateId(""); return; }
    if (!exportedCandidates.some((item) => item.id === performanceCandidateId)) setPerformanceCandidateId(exportedCandidates[0].id);
  }, [exportedCandidates, performanceCandidateId]);

  const submitPerformance = (event: FormEvent) => {
    event.preventDefault();
    if (!performanceCandidateId || performanceBusy) return;
    const optionalNumber = (value: string) => value.trim() ? Number(value) : undefined;
    const metrics = {
      views: optionalNumber(performanceValues.views),
      likes: optionalNumber(performanceValues.likes),
      comments: optionalNumber(performanceValues.comments),
      shares: optionalNumber(performanceValues.shares),
      saves: optionalNumber(performanceValues.saves),
      averageWatchPercent: optionalNumber(performanceValues.averageWatchPercent),
    };
    if (Object.values(metrics).every((value) => value === undefined)) { setPerformanceNotice("Enter at least one result."); return; }
    setPerformanceBusy(true); setPerformanceNotice(null);
    void api.recordPerformance(performanceCandidateId, platform, metrics).then(() => {
      setPerformanceValues({ views: "", likes: "", comments: "", shares: "", saves: "", averageWatchPercent: "" });
      setPerformanceNotice("Result saved locally. Learning has been refreshed.");
      setReloadVersion((current) => current + 1);
    }).catch((caught) => setPerformanceNotice(caught instanceof Error ? caught.message : "The result could not be saved.")).finally(() => setPerformanceBusy(false));
  };

  const applyRankingProposal = () => {
    const proposalId = insights?.rankingWeightProposal.proposalId;
    if (!proposalId || proposalBusy) return;
    setProposalBusy(true); setProposalNotice(null);
    void api.applyLearningProposal(profile.id, proposalId).then((result) => {
      onProfileUpdated?.(result.profile);
      setProposalOpen(false);
      setProposalNotice(result.message || "Ranking balance updated for future clips.");
      setReloadVersion((current) => current + 1);
    }).catch((caught) => {
      setProposalNotice(caught instanceof Error ? caught.message : "The ranking suggestion could not be applied.");
      setProposalOpen(false);
      setReloadVersion((current) => current + 1);
    }).finally(() => setProposalBusy(false));
  };

  const applyTimingProposal = () => {
    const proposalId = insights?.timingPreferenceProposal?.proposalId;
    if (!proposalId || timingProposalBusy) return;
    setTimingProposalBusy(true); setTimingProposalNotice(null);
    void api.applyTimingLearningProposal(profile.id, proposalId).then((result) => {
      onProfileUpdated?.(result.profile);
      setTimingProposalOpen(false);
      setTimingProposalNotice(result.message || "Future clip padding updated from your editing pattern.");
      setReloadVersion((current) => current + 1);
    }).catch((caught) => {
      setTimingProposalNotice(caught instanceof Error ? caught.message : "The timing suggestion could not be applied.");
      setTimingProposalOpen(false);
      setReloadVersion((current) => current + 1);
    }).finally(() => setTimingProposalBusy(false));
  };

  const applyCaptionProposal = () => {
    const proposalId = insights?.captionDictionaryProposal?.proposalId;
    if (!proposalId || captionProposalBusy) return;
    setCaptionProposalBusy(true); setCaptionProposalNotice(null);
    void api.applyCaptionDictionaryProposal(profile.id, proposalId).then((result) => {
      setCaptionProposalOpen(false);
      setCaptionProposalNotice(result.message || "Future transcription spelling saved for this page.");
      setReloadVersion((current) => current + 1);
    }).catch((caught) => {
      setCaptionProposalNotice(caught instanceof Error ? caught.message : "The caption spelling suggestion could not be applied.");
      setCaptionProposalOpen(false);
      setReloadVersion((current) => current + 1);
    }).finally(() => setCaptionProposalBusy(false));
  };

  const applyPerformanceProposal = () => {
    const proposalId = insights?.performanceRankingProposal?.proposalId;
    if (!proposalId || performanceProposalBusy) return;
    setPerformanceProposalBusy(true); setPerformanceProposalNotice(null);
    void api.applyPerformanceRankingProposal(profile.id, proposalId).then((result) => {
      onProfileUpdated?.(result.profile);
      setPerformanceProposalOpen(false);
      setPerformanceProposalNotice(result.message || "Future ranking updated from your published-result pattern.");
      setReloadVersion((current) => current + 1);
    }).catch((caught) => {
      setPerformanceProposalNotice(caught instanceof Error ? caught.message : "The performance ranking suggestion could not be applied.");
      setPerformanceProposalOpen(false);
      setReloadVersion((current) => current + 1);
    }).finally(() => setPerformanceProposalBusy(false));
  };

  return (
    <main className="product-page insights-page">
      <div className="product-page-content narrow-product-page">
        <button className="page-back-link" onClick={onBack} type="button"><ArrowLeft size={15} /> Back to page</button>
        <PageHeading eyebrow="Page learning" title="What your decisions are teaching Clipzzz" description={`Private evidence from approvals and rejections on ${profile.name}.`} />
        {loading && <div className="page-empty-card"><LoaderCircle className="spin" size={24} /><h3>Reading your review history…</h3></div>}
        {error && !loading && <div className="page-empty-card"><AlertTriangle size={24} /><h3>Insights unavailable</h3><p>{error}</p></div>}
        {insights && !loading && <>
          <section className="insight-summary-grid">
            <div><span>Decisions</span><strong>{insights.counts.decided}</strong><small>{insights.counts.pending} still waiting</small></div>
            <div><span>Approval rate</span><strong>{insights.approvalRate === undefined ? "—" : `${Math.round(insights.approvalRate)}%`}</strong><small>{insights.counts.approved} approved</small></div>
            <div><span>Average review</span><strong>{insights.averageReviewSeconds === undefined ? "—" : `${insights.averageReviewSeconds}s`}</strong><small>Hands-on decision time</small></div>
            <div><span>Evidence</span><strong className={`evidence-${insights.evidenceLevel}`}>{insights.evidenceLevel}</strong><small>No automatic changes</small></div>
          </section>

          {insights.counts.decided === 0 ? <div className="learning-empty"><Target size={28} /><div><h2>Learning starts with your decisions</h2><p>Approve strong clips and reject weak ones with a reason. Clipzzz will compare the same transparent scoring signals here once there is evidence.</p></div></div> : <>
            <section className="insight-card">
              <header><Sparkles size={19} /><div><h2>Ranking signals</h2><p>Average deterministic scores for clips you kept versus rejected.</p></div></header>
              <div className="signal-list">{insights.componentSignals.map((signal) => <div key={signal.component}><div><strong>{signal.component}</strong><span>{signal.delta === undefined ? "Need both outcomes" : `${signal.delta >= 0 ? "+" : ""}${signal.delta} approved`}</span></div><div className="signal-bars"><i style={{ width: `${signal.approvedAverage ?? 0}%` }} /><i style={{ width: `${signal.rejectedAverage ?? 0}%` }} /></div><small><b>{signal.approvedAverage ?? "—"}</b> kept <b>{signal.rejectedAverage ?? "—"}</b> rejected</small></div>)}</div>
            </section>

            <div className="insight-two-column">
              <section className="insight-card"><header><CheckCircle2 size={19} /><div><h2>Score calibration</h2><p>Whether higher-ranked clips survive your review.</p></div></header><div className="score-band-list">{insights.scoreBands.map((band) => <div key={band.label}><span>{band.label}</span><strong>{band.decided ? `${Math.round(band.approvalRate ?? 0)}% kept` : "No decisions"}</strong><small>{band.approved} approved · {band.rejected} rejected</small></div>)}</div></section>
              <section className="insight-card"><header><AlertTriangle size={19} /><div><h2>Rejection patterns</h2><p>The recurring reasons behind clips you skip.</p></div></header>{insights.rejectionReasons.length ? <div className="rejection-pattern-list">{insights.rejectionReasons.map((item) => <div key={item.reason}><span>{item.reason}</span><strong>{item.count}</strong></div>)}</div> : <p className="insight-none">No rejection pattern yet.</p>}</section>
            </div>
          </>}

          <section className="insight-card correction-insight-card">
            <header><Captions size={19} /><div><h2>What you change</h2><p>Read-only deltas from your saved interface revisions. Agent changes are excluded.</p></div></header>
            <div className="correction-summary-row"><div><span>Edited clips</span><strong>{insights.correctionSummary.editedClips}</strong><small>of {insights.correctionSummary.timelineCount} opened</small></div><div><span>Human revisions</span><strong>{insights.correctionSummary.humanRevisions}</strong><small>saved timeline changes</small></div><div><span>Caption fixes</span><strong>{insights.correctionSummary.captionCorrections}</strong><small>{insights.correctionSummary.lineBreakChanges} line breaks</small></div><div><span>Manual cuts</span><strong>{insights.correctionSummary.manualCuts}</strong><small>pause/range removals</small></div></div>
            {insights.correctionSummary.timelineCount ? <div className="correction-pattern-grid">
              <div><h3>Timing</h3><dl><div><dt>Clips retrimmed</dt><dd>{insights.correctionSummary.trimAdjustedClips}</dd></div><div><dt>Start shift</dt><dd>{signedSeconds(insights.correctionSummary.averageStartShiftSeconds)}</dd></div><div><dt>End shift</dt><dd>{signedSeconds(insights.correctionSummary.averageEndShiftSeconds)}</dd></div><div><dt>Duration change</dt><dd>{signedSeconds(insights.correctionSummary.averageDurationChangeSeconds)}</dd></div></dl></div>
              <div><h3>Framing & format</h3><dl><div><dt>Crop changed</dt><dd>{insights.correctionSummary.cropAdjustedClips}</dd></div><div><dt>Layout changed</dt><dd>{insights.correctionSummary.layoutChangedClips}</dd></div><div><dt>Caption style</dt><dd>{insights.correctionSummary.captionStyleChangedClips}</dd></div><div><dt>Output format</dt><dd>{insights.correctionSummary.outputFormatChangedClips}</dd></div></dl></div>
              <div><h3>Direction</h3><dl><div><dt>Start earlier / later</dt><dd>{insights.correctionSummary.startEarlier} / {insights.correctionSummary.startLater}</dd></div><div><dt>End earlier / later</dt><dd>{insights.correctionSummary.endEarlier} / {insights.correctionSummary.endLater}</dd></div><div><dt>Average zoom</dt><dd>{insights.correctionSummary.averageZoomChange === undefined ? "—" : `${insights.correctionSummary.averageZoomChange > 0 ? "+" : ""}${insights.correctionSummary.averageZoomChange.toFixed(2)}×`}</dd></div><div><dt>Evidence</dt><dd className={`evidence-${insights.correctionSummary.evidenceLevel}`}>{insights.correctionSummary.evidenceLevel}</dd></div></dl></div>
            </div> : <p className="insight-none">Open and edit clips to begin correction learning.</p>}
            {insights.correctionSummary.recurringCaptionCorrections.length > 0 && <div className="recurring-correction-list"><h3>Recurring caption fixes</h3>{insights.correctionSummary.recurringCaptionCorrections.map((entry) => <div key={`${entry.original}-${entry.corrected}`}><s>{entry.original}</s><ArrowRight size={12} /><strong>{entry.corrected}</strong><span>{entry.count}×</span></div>)}</div>}
            <div className="correction-guidance"><strong>Observed guidance</strong><ul>{insights.correctionSummary.guidance.map((item) => <li key={item}>{item}</li>)}</ul><small><ShieldCheck size={12} /> No template or timeline changes were applied.</small></div>
          </section>

          {insights.captionDictionaryProposal && <section className="insight-card learning-proposal-card caption-dictionary-learning-card">
            <header><BookMarked size={19} /><div><h2>Suggested recurring spelling</h2><p>Promote repeated caption fixes into this page's dictionary for future transcriptions.</p></div></header>
            {insights.captionDictionaryProposal.eligible && insights.captionDictionaryProposal.original && insights.captionDictionaryProposal.corrected ? <>
              <div className="learning-proposal-evidence"><span>{insights.captionDictionaryProposal.observedClipCount} separately edited clips</span><span>Human caption changes only</span><span>Future transcription only</span></div>
              <div className="recurring-correction-list learning-caption-correction"><div><s>{insights.captionDictionaryProposal.original}</s><ArrowRight size={12} /><strong>{insights.captionDictionaryProposal.corrected}</strong><span>{insights.captionDictionaryProposal.observedClipCount} clips</span></div></div>
              <div className="learning-proposal-action"><p>{insights.captionDictionaryProposal.reason} Existing work stays exactly as it is.</p><button className="primary-button" onClick={() => { setCaptionProposalNotice(null); setCaptionProposalOpen(true); }} type="button"><BookMarked size={14} /> Review spelling suggestion</button></div>
            </> : <div className="learning-proposal-locked"><ShieldCheck size={20} /><div><strong>Repeated human fixes only</strong><p>{insights.captionDictionaryProposal.reason}</p><small>{insights.captionDictionaryProposal.humanCorrectionCount} human caption correction{insights.captionDictionaryProposal.humanCorrectionCount === 1 ? "" : "s"} observed. Agent revisions do not count.</small></div></div>}
            {captionProposalNotice && <p className="learning-proposal-notice" role="status">{captionProposalNotice}</p>}
          </section>}

          {insights.timingPreferenceProposal && <section className="insight-card learning-proposal-card timing-learning-card">
            <header><Clock3 size={19} /><div><h2>Suggested clip padding</h2><p>Future start and ending padding learned only from your own saved timeline edits.</p></div></header>
            {insights.timingPreferenceProposal.eligible ? <>
              <div className="learning-proposal-evidence"><span>{insights.timingPreferenceProposal.humanEditedClips} human-edited clips</span><span>At least {Math.round(insights.timingPreferenceProposal.minimumDirectionConsistency * 100)}% same direction</span><span>Maximum {insights.timingPreferenceProposal.maximumPaddingShiftMs / 1000}s move</span></div>
              <div className="learning-weight-grid">{insights.timingPreferenceProposal.changes.map((change) => <div key={change.field}><strong>{change.field === "setup_padding_ms" ? "Setup padding" : "Ending padding"}</strong><span>{(change.currentMs / 1000).toFixed(1)}s</span><ArrowRight size={13} /><b>{(change.suggestedMs / 1000).toFixed(1)}s</b><small className={change.changeMs > 0 ? "up" : "down"}>{change.changeMs > 0 ? "+" : ""}{(change.changeMs / 1000).toFixed(1)}s · {change.sampleCount} clips</small></div>)}</div>
              <div className="learning-proposal-action"><p>{insights.timingPreferenceProposal.reason} Existing clips stay exactly as they are.</p><button className="primary-button" onClick={() => { setTimingProposalNotice(null); setTimingProposalOpen(true); }} type="button"><Clock3 size={14} /> Review timing suggestion</button></div>
            </> : <div className="learning-proposal-locked"><ShieldCheck size={20} /><div><strong>Human-edit evidence only</strong><p>{insights.timingPreferenceProposal.reason}</p><small>{insights.timingPreferenceProposal.humanEditedClips} human-edited clip{insights.timingPreferenceProposal.humanEditedClips === 1 ? "" : "s"} observed. Agent revisions do not count.</small></div></div>}
            {timingProposalNotice && <p className="learning-proposal-notice" role="status">{timingProposalNotice}</p>}
          </section>}

          <section className="insight-card performance-insight-card">
            <header><Cpu size={19} /><div><h2>Published results</h2><p>Manually connect exported clips to real platform performance. Everything stays on this PC.</p></div></header>
            <div className="performance-summary-row">
              <div><span>Tracked clips</span><strong>{insights.performanceSummary.trackedClips}</strong></div>
              <div><span>Latest views</span><strong>{compactNumber(insights.performanceSummary.latestTotalViews)}</strong></div>
              <div><span>Engagement</span><strong>{insights.performanceSummary.averageEngagementRate === undefined ? "—" : `${insights.performanceSummary.averageEngagementRate}%`}</strong></div>
              <div><span>Average watched</span><strong>{insights.performanceSummary.averageWatchPercent === undefined ? "—" : `${insights.performanceSummary.averageWatchPercent}%`}</strong></div>
            </div>
            {exportedCandidates.length ? <form className="performance-entry-form" onSubmit={submitPerformance}>
              <label className="performance-clip-field"><span>Exported clip</span><select aria-label="Performance clip" onChange={(event) => setPerformanceCandidateId(event.target.value)} value={performanceCandidateId}>{exportedCandidates.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
              <label><span>Platform</span><select aria-label="Performance platform" onChange={(event) => setPlatform(event.target.value)} value={platform}><option>TikTok</option><option>YouTube Shorts</option><option>YouTube</option><option>Instagram Reels</option><option>Facebook Reels</option><option>X</option><option>Other</option></select></label>
              {(["views", "likes", "comments", "shares", "saves"] as const).map((field) => <label key={field}><span>{field[0].toUpperCase() + field.slice(1)}</span><input aria-label={`Performance ${field}`} min={0} onChange={(event) => setPerformanceValues((current) => ({ ...current, [field]: event.target.value }))} placeholder="—" step={1} type="number" value={performanceValues[field]} /></label>)}
              <label><span>Average watched %</span><input aria-label="Performance average watched" max={100} min={0} onChange={(event) => setPerformanceValues((current) => ({ ...current, averageWatchPercent: event.target.value }))} placeholder="—" step="0.1" type="number" value={performanceValues.averageWatchPercent} /></label>
              <div className="performance-form-action"><button className="primary-button" disabled={performanceBusy || !performanceCandidateId} type="submit">{performanceBusy ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />} Save result</button>{performanceNotice && <small role="status">{performanceNotice}</small>}</div>
            </form> : <div className="performance-empty"><Film size={20} /><div><strong>Export a clip first</strong><p>Completed final exports will appear here for manual performance tracking.</p></div></div>}
            {insights.performanceEntries.length > 0 && <div className="performance-history"><h3>Recent observations</h3>{insights.performanceEntries.slice(0, 6).map((entry) => <div key={entry.id}><div><strong>{entry.candidateTitle}</strong><span>{entry.platform} · {new Date(entry.observedAt).toLocaleDateString("en-GB")}</span></div><div>{entry.metrics.views !== undefined && <span>{compactNumber(entry.metrics.views)} views</span>}{entry.metrics.likes !== undefined && <span>{compactNumber(entry.metrics.likes)} likes</span>}{entry.metrics.averageWatchPercent !== undefined && <span>{entry.metrics.averageWatchPercent}% watched</span>}</div></div>)}</div>}
          </section>

          {insights.performanceRankingProposal && <section className="insight-card learning-proposal-card performance-learning-card">
            <header><Cpu size={19} /><div><h2>Suggested performance balance</h2><p>Connect average watched and engagement with future clip ranking.</p></div></header>
            {insights.performanceRankingProposal.eligible ? <>
              <div className="learning-proposal-evidence"><span>{insights.performanceRankingProposal.trackedClips} result-linked clips</span><span>Raw views alone never count</span><span>Maximum {insights.performanceRankingProposal.maximumShiftPercentagePoints} point move</span></div>
              <div className="learning-weight-grid">{Object.entries(insights.performanceRankingProposal.currentWeights).map(([component, current]) => {
                const suggested = insights.performanceRankingProposal?.suggestedWeights[component] ?? current;
                const change = suggested - current;
                return <div key={component}><strong>{component}</strong><span>{Math.round(current * 100)}%</span><ArrowRight size={13} /><b>{Math.round(suggested * 100)}%</b><small className={change > 0 ? "up" : change < 0 ? "down" : ""}>{change === 0 ? "No change" : `${change > 0 ? "+" : ""}${(change * 100).toFixed(1)} pts`}</small></div>;
              })}</div>
              <div className="learning-proposal-action"><p>{insights.performanceRankingProposal.reason} Existing work stays exactly as it is.</p><button className="primary-button" onClick={() => { setPerformanceProposalNotice(null); setPerformanceProposalOpen(true); }} type="button"><Sparkles size={14} /> Review performance suggestion</button></div>
            </> : <div className="learning-proposal-locked"><ShieldCheck size={20} /><div><strong>Quality evidence only</strong><p>{insights.performanceRankingProposal.reason}</p><small>{insights.performanceRankingProposal.trackedClips} of {insights.performanceRankingProposal.minimumTrackedClips} clips have average-watched or engagement evidence. Views alone do not train ranking.</small></div></div>}
            {performanceProposalNotice && <p className="learning-proposal-notice" role="status">{performanceProposalNotice}</p>}
          </section>}

          <section className="insight-card learning-proposal-card">
            <header><Settings2 size={19} /><div><h2>Suggested ranking balance</h2><p>A conservative page-level adjustment from your explicit keep/reject decisions.</p></div></header>
            {insights.rankingWeightProposal.eligible ? <>
              <div className="learning-proposal-evidence"><span>{insights.rankingWeightProposal.decided} decisions</span><span>{insights.rankingWeightProposal.approved} kept</span><span>{insights.rankingWeightProposal.rejected} rejected</span><span>Maximum {insights.rankingWeightProposal.maximumShiftPercentagePoints} point move</span></div>
              <div className="learning-weight-grid">{Object.entries(insights.rankingWeightProposal.currentWeights).map(([component, current]) => {
                const suggested = insights.rankingWeightProposal.suggestedWeights[component] ?? current;
                const change = suggested - current;
                return <div key={component}><strong>{component}</strong><span>{Math.round(current * 100)}%</span><ArrowRight size={13} /><b>{Math.round(suggested * 100)}%</b><small className={change > 0 ? "up" : change < 0 ? "down" : ""}>{change === 0 ? "No change" : `${change > 0 ? "+" : ""}${(change * 100).toFixed(1)} pts`}</small></div>;
              })}</div>
              <div className="learning-proposal-action"><p>{insights.rankingWeightProposal.reason} Existing clips stay exactly as they are.</p><button className="primary-button" onClick={() => { setProposalNotice(null); setProposalOpen(true); }} type="button"><Sparkles size={14} /> Review suggestion</button></div>
            </> : <div className="learning-proposal-locked"><ShieldCheck size={20} /><div><strong>Learning safely in the background</strong><p>{insights.rankingWeightProposal.reason}</p><small>{insights.rankingWeightProposal.decided} of {insights.rankingWeightProposal.minimumDecisions} decisions recorded. Nothing changes automatically.</small></div></div>}
            {proposalNotice && <p className="learning-proposal-notice" role="status">{proposalNotice}</p>}
          </section>

          <section className="insight-card learning-guidance"><header><Target size={19} /><div><h2>What to do next</h2><p>Evidence-based prompts, never silent ranker changes.</p></div></header><ol>{insights.recommendations.map((item) => <li key={item}>{item}</li>)}</ol><div><ShieldCheck size={16} /><span>Clipzzz has applied no automatic ranking changes. Your page rules stay stable until you choose otherwise.</span></div></section>
        </>}
        {proposalOpen && insights?.rankingWeightProposal.eligible && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !proposalBusy) setProposalOpen(false); }}><div aria-labelledby="learning-proposal-title" aria-modal="true" className="learning-proposal-dialog" role="dialog"><header><span>Confirm page learning</span><h2 id="learning-proposal-title">Use this balance for future {profile.name} clips?</h2><p>Clipzzz will update only the five ranking weights. Your instructions, duration, template, existing clips, approvals, timelines and exports remain unchanged.</p></header><div className="learning-weight-grid confirmation">{Object.entries(insights.rankingWeightProposal.currentWeights).map(([component, current]) => <div key={component}><strong>{component}</strong><span>{Math.round(current * 100)}%</span><ArrowRight size={13} /><b>{Math.round((insights.rankingWeightProposal.suggestedWeights[component] ?? current) * 100)}%</b></div>)}</div><div className="learning-confirm-note"><ShieldCheck size={16} /><span>This is a human-confirmed page-rule change, not automatic retraining. It affects only candidates generated after confirmation.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={proposalBusy} onClick={() => setProposalOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={proposalBusy} onClick={applyRankingProposal} type="button">{proposalBusy ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />} Apply to future clips</button></div></div></div>}
        {captionProposalOpen && insights?.captionDictionaryProposal?.eligible && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !captionProposalBusy) setCaptionProposalOpen(false); }}><div aria-labelledby="caption-learning-proposal-title" aria-modal="true" className="learning-proposal-dialog" role="dialog"><header><span>Confirm page spelling</span><h2 id="caption-learning-proposal-title">Remember this correction for future {profile.name} transcripts?</h2><p>Clipzzz will add one entry to this page's recurring spelling dictionary. Existing transcripts, captions, clips, timelines, approvals, templates and exports remain unchanged.</p></header><div className="recurring-correction-list learning-caption-correction confirmation"><div><s>{insights.captionDictionaryProposal.original}</s><ArrowRight size={13} /><strong>{insights.captionDictionaryProposal.corrected}</strong><span>{insights.captionDictionaryProposal.observedClipCount} clips</span></div></div><div className="learning-confirm-note"><ShieldCheck size={16} /><span>The evidence comes only from your saved caption-text edits on separate clips. Agent revisions and line-break-only edits cannot create this suggestion.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={captionProposalBusy} onClick={() => setCaptionProposalOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={captionProposalBusy} onClick={applyCaptionProposal} type="button">{captionProposalBusy ? <LoaderCircle className="spin" size={14} /> : <BookMarked size={14} />} Remember for future transcripts</button></div></div></div>}
        {performanceProposalOpen && insights?.performanceRankingProposal?.eligible && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !performanceProposalBusy) setPerformanceProposalOpen(false); }}><div aria-labelledby="performance-learning-proposal-title" aria-modal="true" className="learning-proposal-dialog" role="dialog"><header><span>Confirm performance learning</span><h2 id="performance-learning-proposal-title">Use published-result patterns for future {profile.name} clips?</h2><p>Clipzzz will update only the five ranking weights. Existing candidates, scores, clips, timelines, approvals, templates, published observations and exports remain unchanged.</p></header><div className="learning-weight-grid confirmation">{Object.entries(insights.performanceRankingProposal.currentWeights).map(([component, current]) => <div key={component}><strong>{component}</strong><span>{Math.round(current * 100)}%</span><ArrowRight size={13} /><b>{Math.round((insights.performanceRankingProposal?.suggestedWeights[component] ?? current) * 100)}%</b></div>)}</div><div className="learning-confirm-note"><ShieldCheck size={16} /><span>Only average-watched and engagement evidence from completed final exports was used. Raw view totals by themselves cannot train this suggestion.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={performanceProposalBusy} onClick={() => setPerformanceProposalOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={performanceProposalBusy} onClick={applyPerformanceProposal} type="button">{performanceProposalBusy ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />} Apply to future clips</button></div></div></div>}
        {timingProposalOpen && insights?.timingPreferenceProposal?.eligible && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !timingProposalBusy) setTimingProposalOpen(false); }}><div aria-labelledby="timing-learning-proposal-title" aria-modal="true" className="learning-proposal-dialog" role="dialog"><header><span>Confirm timing learning</span><h2 id="timing-learning-proposal-title">Use your timing pattern for future {profile.name} clips?</h2><p>Clipzzz will update only automatic setup and ending padding. Existing candidates, clips, timelines, approvals, templates and exports remain unchanged.</p></header><div className="learning-weight-grid confirmation">{insights.timingPreferenceProposal.changes.map((change) => <div key={change.field}><strong>{change.field === "setup_padding_ms" ? "Setup padding" : "Ending padding"}</strong><span>{(change.currentMs / 1000).toFixed(1)}s</span><ArrowRight size={13} /><b>{(change.suggestedMs / 1000).toFixed(1)}s</b></div>)}</div><div className="learning-confirm-note"><ShieldCheck size={16} /><span>Only your saved interface-edit deltas were used. Agent revisions and untouched timeline state cannot train this suggestion.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={timingProposalBusy} onClick={() => setTimingProposalOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={timingProposalBusy} onClick={applyTimingProposal} type="button">{timingProposalBusy ? <LoaderCircle className="spin" size={14} /> : <Clock3 size={14} />} Apply to future clips</button></div></div></div>}
      </div>
    </main>
  );
}

function confidencePercent(value?: number): number | undefined {
  if (value === undefined || !Number.isFinite(value)) return undefined;
  return Math.round(value <= 1 ? value * 100 : value);
}

function formatBytes(value: number): string {
  if (!value) return "Unknown";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(units.length - 1, Math.floor(Math.log(value) / Math.log(1024)));
  return `${(value / 1024 ** index).toFixed(index < 2 ? 0 : 1)} ${units[index]}`;
}

function ProjectTranscriptView({ details, busy, error, query, expanded, profileId, knownSpeakerNames, onCreateClip, onOpenSetup, onQuery, onToggle, onSpeakerSaved, onIdentifySpeakers, onProfileMemoryChanged }: { details: SourceDetails | null; busy: boolean; error: string | null; query: string; expanded: string[]; profileId: string; knownSpeakerNames: string[]; onCreateClip: (start: number, end: number) => Promise<void>; onOpenSetup?: () => void; onQuery: (value: string) => void; onToggle: (segmentId: string) => void; onSpeakerSaved: () => Promise<void>; onIdentifySpeakers?: (sourceId: string, expectedSpeakers?: number) => Promise<void>; onProfileMemoryChanged?: () => Promise<void> }) {
  const [visibleLimit, setVisibleLimit] = useState(120);
  const [correctionWord, setCorrectionWord] = useState<SourceTranscriptWord | null>(null);
  const [incorrect, setIncorrect] = useState("");
  const [replacement, setReplacement] = useState("");
  const [correctionBusy, setCorrectionBusy] = useState(false);
  const [correctionError, setCorrectionError] = useState<string | null>(null);
  const [correctionNotice, setCorrectionNotice] = useState<string | null>(null);
  const [speakerManagerOpen, setSpeakerManagerOpen] = useState(false);
  const [speakerDrafts, setSpeakerDrafts] = useState<Record<string, string>>({});
  const [speakerBusyId, setSpeakerBusyId] = useState<string | null>(null);
  const [speakerError, setSpeakerError] = useState<string | null>(null);
  const [speakerNotice, setSpeakerNotice] = useState<string | null>(null);
  const [rememberSpeakerName, setRememberSpeakerName] = useState(true);
  const [identifyOpen, setIdentifyOpen] = useState(false);
  const [expectedSpeakers, setExpectedSpeakers] = useState(0);
  const [identifyBusy, setIdentifyBusy] = useState(false);
  const [identifyError, setIdentifyError] = useState<string | null>(null);
  const [createMode, setCreateMode] = useState(false);
  const [selectionAnchor, setSelectionAnchor] = useState<number | null>(null);
  const [selectionEdge, setSelectionEdge] = useState<number | null>(null);
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  useEffect(() => { setVisibleLimit(120); }, [details?.id, query]);
  useLayoutEffect(() => { setSpeakerManagerOpen(false); setSpeakerDrafts({}); setSpeakerError(null); setSpeakerNotice(null); setIdentifyOpen(false); setIdentifyError(null); setCreateMode(false); setSelectionAnchor(null); setSelectionEdge(null); setCreateError(null); }, [details?.id]);
  const openCorrection = (word: SourceTranscriptWord) => {
    setCorrectionWord(word); setIncorrect(word.text); setReplacement(""); setCorrectionError(null);
  };
  const saveCorrection = (event: FormEvent) => {
    event.preventDefault();
    if (!incorrect.trim() || !replacement.trim() || correctionBusy) return;
    setCorrectionBusy(true); setCorrectionError(null);
    void api.rememberSpelling(profileId, incorrect, replacement).then((entry) => {
      setCorrectionNotice(`“${entry.incorrect}” → “${entry.replacement}” will be used in future ${details?.name ?? "project"} transcriptions on this page.`);
      setCorrectionWord(null);
    }).catch((caught) => setCorrectionError(caught instanceof Error ? caught.message : "The recurring correction could not be saved.")).finally(() => setCorrectionBusy(false));
  };
  const openSpeakerManager = () => {
    const speakers = details?.transcript?.speakers ?? [];
    setSpeakerDrafts(Object.fromEntries(speakers.map((speaker) => [speaker.id, speaker.displayName && speaker.displayName !== speaker.label ? speaker.displayName : ""])));
    setSpeakerError(null); setRememberSpeakerName(true); setSpeakerManagerOpen(true);
  };
  const saveSpeaker = (speakerId: string) => {
    if (!details || speakerBusyId) return;
    setSpeakerBusyId(speakerId); setSpeakerError(null);
    const requestedName = speakerDrafts[speakerId]?.trim() ?? "";
    void api.nameSourceSpeaker(details.id, speakerId, requestedName || undefined, profileId, Boolean(requestedName) && rememberSpeakerName).then(async (speaker) => {
      setSpeakerDrafts((current) => ({ ...current, [speakerId]: speaker.displayName ?? "" }));
      setSpeakerNotice(requestedName ? `${speaker.label} is now shown as ${speaker.displayName}.${speaker.rememberedForProfile ? " The name was also added to this page's future transcription and relevance terms." : ""}` : `${speaker.label} is using its automatic label again.`);
      try { await onSpeakerSaved(); } catch { setSpeakerError("The name was saved, but the transcript could not refresh. Reopen this project to see it."); }
      if (speaker.rememberedForProfile && onProfileMemoryChanged) {
        try { await onProfileMemoryChanged(); } catch { setSpeakerError("The name was remembered, but the page summary could not refresh. Reopen Page Setup to see it."); }
      }
    }).catch((caught) => setSpeakerError(caught instanceof Error ? caught.message : "The speaker name could not be saved.")).finally(() => setSpeakerBusyId(null));
  };
  const queueSpeakerIdentification = (event: FormEvent) => {
    event.preventDefault();
    if (!details || !onIdentifySpeakers || identifyBusy) return;
    setIdentifyBusy(true); setIdentifyError(null);
    void onIdentifySpeakers(details.id, expectedSpeakers || undefined).catch((caught) => {
      setIdentifyError(caught instanceof Error ? caught.message : "Speaker identification could not be queued.");
    }).finally(() => setIdentifyBusy(false));
  };
  if (busy) return <div className="project-readonly-loading"><LoaderCircle className="spin" size={19} /> Loading the saved transcript…</div>;
  if (error) return <div className="page-empty-card"><AlertTriangle size={24} /><h3>Transcript unavailable</h3><p>{error}</p></div>;
  const transcript = details?.transcript;
  if (!transcript) return <div className="page-empty-card"><FileText size={25} /><h3>No transcript yet</h3><p>Processing must finish before the complete saved transcript appears here.</p></div>;
  const normalized = query.trim().toLowerCase();
  const segments = transcript.segments.filter((segment) => !normalized || `${segment.text} ${segment.speaker ?? ""}`.toLowerCase().includes(normalized));
  const visibleSegments = segments.slice(0, visibleLimit);
  const selectedStart = selectionAnchor === null || selectionEdge === null ? null : Math.min(selectionAnchor, selectionEdge);
  const selectedEnd = selectionAnchor === null || selectionEdge === null ? null : Math.max(selectionAnchor, selectionEdge);
  const selectedStartSegment = selectedStart === null ? null : transcript.segments[selectedStart];
  const selectedEndSegment = selectedEnd === null ? null : transcript.segments[selectedEnd];
  const selectSegment = (segment: SourceTranscriptSegment) => {
    const index = transcript.segments.findIndex((item) => item.id === segment.id);
    if (index < 0) return;
    setCreateError(null);
    if (selectionAnchor === null) {
      setSelectionAnchor(index);
      setSelectionEdge(index);
    } else {
      setSelectionEdge(index);
    }
  };
  const createSelectedClip = async () => {
    if (!selectedStartSegment || !selectedEndSegment || createBusy) return;
    setCreateBusy(true); setCreateError(null);
    try {
      await onCreateClip(selectedStartSegment.start, selectedEndSegment.end);
    } catch (caught) {
      setCreateError(caught instanceof Error ? caught.message : "The selected clip could not be created.");
    } finally {
      setCreateBusy(false);
    }
  };
  return <section className="project-transcript-space">
    <header className="project-transcript-summary"><div><FileText size={19} /><div><strong>Saved transcript</strong><span>{transcript.engine}{transcript.model ? ` · ${transcript.model}` : ""} · {transcript.language?.toUpperCase() ?? "Language unknown"}</span></div></div><dl><div><dt>Segments</dt><dd>{transcript.segmentCount}</dd></div><div><dt>Words</dt><dd>{transcript.wordCount.toLocaleString("en-GB")}</dd></div><div><dt>Speakers</dt><dd>{transcript.speakers.length || "—"}</dd></div></dl></header>
    <div className="project-transcript-tools"><label><Search size={15} /><input aria-label="Search full project transcript" onChange={(event) => onQuery(event.target.value)} placeholder="Search words, phrases or speakers" value={query} /></label><span>{segments.length} matching segment{segments.length === 1 ? "" : "s"}</span><button className={createMode ? "primary-button transcript-create-button" : "secondary-button transcript-create-button"} onClick={() => { setCreateMode((current) => !current); setSelectionAnchor(null); setSelectionEdge(null); setCreateError(null); }} type="button"><Scissors size={13} /> {createMode ? "Cancel selection" : "Create clip"}</button>{transcript.speakers.length > 0 ? <button className="secondary-button transcript-speaker-button" onClick={openSpeakerManager} type="button"><Radio size={13} /> Name speakers</button> : onIdentifySpeakers && <button className="secondary-button transcript-speaker-button" onClick={() => { setIdentifyError(null); setIdentifyOpen(true); }} type="button"><Cpu size={13} /> Identify speakers</button>}</div>
    {createMode && <div className="transcript-clip-builder" role="status"><div><span><Scissors size={15} /> New clip from transcript</span>{selectedStartSegment && selectedEndSegment ? <strong>{formatTime(selectedStartSegment.start)} – {formatTime(selectedEndSegment.end)} · {Math.max(0, selectedEndSegment.end - selectedStartSegment.start).toFixed(1)}s</strong> : <strong>Choose the first segment, then the last</strong>}<small>Search first if needed. Clipzzz uses every segment between your two choices.</small></div><div><button className="secondary-button" disabled={selectionAnchor === null || createBusy} onClick={() => { setSelectionAnchor(null); setSelectionEdge(null); }} type="button">Clear</button><button className="primary-button" disabled={!selectedStartSegment || !selectedEndSegment || createBusy} onClick={() => void createSelectedClip()} type="button">{createBusy ? <LoaderCircle className="spin" size={13} /> : <Scissors size={13} />} Create and edit clip</button></div>{createError && <p role="alert"><AlertTriangle size={13} /> {createError}</p>}</div>}
    {speakerManagerOpen && <section className="transcript-speaker-manager"><header><div><Radio size={16} /><span><strong>Name this project's speakers</strong><small>Names replace automatic labels in this saved transcript. Existing page names appear as suggestions.</small></span></div><button aria-label="Close speaker names" className="icon-button subtle" disabled={Boolean(speakerBusyId)} onClick={() => setSpeakerManagerOpen(false)} type="button"><X size={14} /></button></header><div>{transcript.speakers.map((speaker) => <label key={speaker.id}><span><strong>{speaker.label}</strong>{speaker.confidence !== undefined && <small>{Math.round(speaker.confidence * 100)}% identification confidence</small>}</span><input aria-label={`Name ${speaker.label}`} disabled={Boolean(speakerBusyId)} list="page-known-speaker-names" maxLength={100} onChange={(event) => setSpeakerDrafts((current) => ({ ...current, [speaker.id]: event.target.value }))} placeholder="e.g. Theo Von" value={speakerDrafts[speaker.id] ?? ""} /><button className="secondary-button" disabled={Boolean(speakerBusyId) || (speakerDrafts[speaker.id]?.trim() ?? "") === (speaker.displayName && speaker.displayName !== speaker.label ? speaker.displayName : "")} onClick={() => saveSpeaker(speaker.id)} type="button">{speakerBusyId === speaker.id ? <LoaderCircle className="spin" size={12} /> : <Save size={12} />} {(speakerDrafts[speaker.id]?.trim() ?? "") ? "Save name" : "Use automatic"}</button></label>)}</div><datalist id="page-known-speaker-names">{knownSpeakerNames.map((name) => <option key={name} value={name} />)}</datalist><label className="speaker-memory-option"><input checked={rememberSpeakerName} disabled={Boolean(speakerBusyId)} onChange={(event) => setRememberSpeakerName(event.target.checked)} type="checkbox" /><span><strong>Remember newly saved names on this page</strong><small>Future transcription receives the spelling as a local prompt, and future clip ranking can recognise the name. No voiceprint is stored.</small></span></label>{speakerError && <p className="setup-error" role="alert"><AlertTriangle size={13} /> {speakerError}</p>}<footer><span><ShieldCheck size={12} /> Current words, timing, captions, clips, templates and approvals are unchanged.</span>{onOpenSetup && <button className="text-button" onClick={onOpenSetup} type="button"><BookMarked size={12} /> Manage page names</button>}</footer></section>}
    {segments.length ? <><div className="project-transcript-list">{visibleSegments.map((segment: SourceTranscriptSegment) => {
      const isExpanded = expanded.includes(segment.id);
      const confidence = confidencePercent(segment.confidence);
      const sourceIndex = transcript.segments.findIndex((item) => item.id === segment.id);
      const isSelected = selectedStart !== null && selectedEnd !== null && sourceIndex >= selectedStart && sourceIndex <= selectedEnd;
      return <article className={isSelected ? "clip-selection-active" : ""} key={segment.id}><button aria-expanded={createMode ? undefined : isExpanded} aria-pressed={createMode ? isSelected : undefined} className="project-transcript-segment" onClick={() => createMode ? selectSegment(segment) : onToggle(segment.id)} type="button"><time>{formatTime(segment.start)} – {formatTime(segment.end)}</time><div><span>{segment.speaker || "Speaker not identified"}{confidence !== undefined && <i className={confidence < 75 ? "low" : ""}>{confidence}% confidence</i>}</span><p>{segment.text}</p></div><span className="segment-word-count">{createMode ? (isSelected ? "Selected" : "Choose") : `${segment.words.length} words`}</span>{createMode ? <Scissors size={15} /> : <ChevronDown size={15} />}</button>{!createMode && isExpanded && <div aria-label={`Word timing for segment at ${formatTime(segment.start)}`} className="project-word-timing">{segment.words.length ? segment.words.map((word) => { const wordConfidence = confidencePercent(word.confidence); return <button aria-label={`Remember recurring correction for ${word.text}`} className={wordConfidence !== undefined && wordConfidence < 70 ? "uncertain" : ""} key={word.id} onClick={() => openCorrection(word)} title={`${formatTime(word.start)} – ${formatTime(word.end)}${wordConfidence === undefined ? "" : ` · ${wordConfidence}% confidence`} · remember correction`} type="button"><strong>{word.text}</strong><small>{formatTime(word.start)}</small></button>; }) : <p>No word-level timing was produced for this segment.</p>}</div>}</article>;
    })}</div>{visibleSegments.length < segments.length && <button className="secondary-button transcript-load-more" onClick={() => setVisibleLimit((current) => current + 120)} type="button">Show {Math.min(120, segments.length - visibleSegments.length)} more segments <span>{visibleSegments.length} of {segments.length}</span></button>}</> : <div className="page-empty-card transcript-no-match"><Search size={22} /><h3>No transcript matches</h3><p>Try another word, name or speaker.</p></div>}
    {correctionNotice && <p className="transcript-correction-notice" role="status"><CheckCircle2 size={13} /> {correctionNotice}</p>}
    {speakerNotice && <p className="transcript-correction-notice" role="status"><CheckCircle2 size={13} /> {speakerNotice}</p>}
    <footer><span><ShieldCheck size={13} /> Transcript evidence stays unchanged. Saved corrections apply only to future transcriptions.</span>{onOpenSetup && <button className="text-button" onClick={onOpenSetup} type="button"><BookMarked size={12} /> Manage saved corrections</button>}</footer>
    {correctionWord && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !correctionBusy) setCorrectionWord(null); }}><form aria-labelledby="transcript-correction-title" aria-modal="true" className="transcript-correction-dialog" onSubmit={saveCorrection} role="dialog"><header><BookMarked size={18} /><div><span>Recurring correction</span><h2 id="transcript-correction-title">Teach this page a name or phrase</h2><p>This updates the page dictionary for future transcriptions. The current saved transcript, captions and candidates remain unchanged.</p></div></header><label><span>Heard as</span><input aria-label="Recurring phrase heard as" autoFocus maxLength={160} onChange={(event) => setIncorrect(event.target.value)} value={incorrect} /></label><label><span>Replace with</span><input aria-label="Recurring phrase replacement" maxLength={160} onChange={(event) => setReplacement(event.target.value)} placeholder="Correct spelling or name" value={replacement} /></label>{correctionError && <p className="setup-error" role="alert"><AlertTriangle size={13} /> {correctionError}</p>}<div className="transcript-correction-safety"><ShieldCheck size={14} /><span>Future transcription only · no current clip or source changes</span></div><div className="dialog-actions"><button className="secondary-button" disabled={correctionBusy} onClick={() => setCorrectionWord(null)} type="button">Cancel</button><button className="primary-button" disabled={correctionBusy || !incorrect.trim() || !replacement.trim()} type="submit">{correctionBusy ? <LoaderCircle className="spin" size={13} /> : <BookMarked size={13} />} Remember correction</button></div></form></div>}
    {identifyOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !identifyBusy) setIdentifyOpen(false); }}><form aria-labelledby="identify-speakers-title" aria-modal="true" className="identify-speakers-dialog" onSubmit={queueSpeakerIdentification} role="dialog"><header><Cpu size={19} /><div><span>Optional local analysis</span><h2 id="identify-speakers-title">Identify who speaks when</h2><p>Clipzzz will group voices into automatic labels such as SPEAKER_00. When it finishes, return here to give each label a real name.</p></div></header><div className="speaker-identify-facts"><div><HardDriveDownload size={15} /><span><strong>First run: about 47 MB</strong><small>Pinned open local models download once, then work offline.</small></span></div><div><Clock3 size={15} /><span><strong>About {Math.max(1, Math.round((details?.duration ?? 0) * .17 / 60))} minutes for this project</strong><small>Measured on this PC; Activity shows progress and supports cancellation.</small></span></div></div><label><span>How many distinct speakers?</span><select aria-label="Expected speaker count" disabled={identifyBusy} onChange={(event) => setExpectedSpeakers(Number(event.target.value))} value={expectedSpeakers}><option value={0}>Automatic estimate</option>{Array.from({ length: 11 }, (_, index) => index + 2).map((count) => <option key={count} value={count}>{count} speakers</option>)}</select><small>If you know the exact number, choosing it usually improves grouping.</small></label>{identifyError && <p className="setup-error" role="alert"><AlertTriangle size={13} /> {identifyError}</p>}<div className="transcript-correction-safety"><ShieldCheck size={14} /><span>Transcript words, timings, clips, templates, approvals and exports stay unchanged</span></div><div className="dialog-actions"><button className="secondary-button" disabled={identifyBusy} onClick={() => setIdentifyOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={identifyBusy} type="submit">{identifyBusy ? <LoaderCircle className="spin" size={13} /> : <Cpu size={13} />} Queue identification</button></div></form></div>}
  </section>;
}

function ProjectDetailsView({ details, busy, error, onRelinked }: { details: SourceDetails | null; busy: boolean; error: string | null; onRelinked: () => Promise<void> }) {
  const [relinkBusy, setRelinkBusy] = useState(false);
  const [relinkError, setRelinkError] = useState<string | null>(null);
  const [relinkNotice, setRelinkNotice] = useState<string | null>(null);
  const relink = async () => {
    if (!details || relinkBusy) return;
    setRelinkError(null); setRelinkNotice(null);
    try {
      const path = await api.selectSource();
      if (!path) return;
      setRelinkBusy(true);
      const result = await api.relinkSource(details.id, path);
      await onRelinked();
      setRelinkNotice(result.changed ? "Exact original verified and reconnected. Project data and previous work were unchanged." : "This project already points to that exact verified file.");
    } catch (caught) {
      setRelinkError(caught instanceof Error ? caught.message : "The original could not be reconnected.");
    } finally {
      setRelinkBusy(false);
    }
  };
  if (busy) return <div className="project-readonly-loading"><LoaderCircle className="spin" size={19} /> Loading project details…</div>;
  if (error || !details) return <div className="page-empty-card"><AlertTriangle size={24} /><h3>Project details unavailable</h3><p>{error || "Choose a project to inspect."}</p></div>;
  const technical = details.technical;
  return <section className="project-details-space">
    <header><Info size={20} /><div><span>Local source</span><h2>{details.name}</h2><p title={details.path}>{details.path || "Original path unavailable"}</p></div></header>
    <div className="project-technical-grid"><dl><div><dt>Duration</dt><dd>{formatTime(technical.duration)}</dd></div><div><dt>Source frame</dt><dd>{technical.width && technical.height ? `${technical.width}×${technical.height}` : "Unknown"}</dd></div><div><dt>Frame rate</dt><dd>{technical.fps ? `${technical.fps.toFixed(2)} fps` : "Unknown"}</dd></div><div><dt>Container</dt><dd>{technical.extension?.replace(".", "").toUpperCase() || "Unknown"}</dd></div><div><dt>Video</dt><dd>{technical.videoCodec?.toUpperCase() || "Unknown"}</dd></div><div><dt>Audio</dt><dd>{technical.audioCodec?.toUpperCase() || "Unknown"}</dd></div><div><dt>File size</dt><dd>{formatBytes(technical.sizeBytes)}</dd></div><div><dt>State</dt><dd>{technical.status || "Unknown"}</dd></div></dl><article><strong>Local processing files</strong><div><span className={technical.proxyReady ? "ready" : ""}>{technical.proxyReady ? <CheckCircle2 size={13} /> : <Clock3 size={13} />} Playback proxy</span><span className={technical.audioReady ? "ready" : ""}>{technical.audioReady ? <CheckCircle2 size={13} /> : <Clock3 size={13} />} Transcription audio</span><span className={technical.waveformReady ? "ready" : ""}>{technical.waveformReady ? <CheckCircle2 size={13} /> : <Clock3 size={13} />} Waveform</span></div></article></div>
    {technical.originalAvailable === false && <div className="project-source-recovery"><AlertTriangle size={18} /><div><strong>Original file has moved</strong><p>The project, transcript, clips, edits and exports are still saved. Choose the same authorised video in its new location; Clipzzz will reconnect it only after its size and full SHA-256 fingerprint match.</p>{relinkError && <span className="setup-error" role="alert">{relinkError}</span>}{relinkNotice && <span className="setup-success" role="status">{relinkNotice}</span>}</div><button className="primary-button" disabled={relinkBusy} onClick={() => void relink()} type="button">{relinkBusy ? <LoaderCircle className="spin" size={13} /> : <FolderOpen size={13} />} {relinkBusy ? "Verifying exact file…" : "Find moved original"}</button></div>}
    {technical.originalAvailable !== false && relinkNotice && <p className="transcript-correction-notice" role="status"><CheckCircle2 size={13} /> {relinkNotice}</p>}
    <div className="project-integrity-card"><ShieldCheck size={18} /><div><strong>Original protected</strong><p>Clipzzz reads this file but writes proxies, transcripts, timelines and exports into its own local data folders.</p><code title={technical.sha256}>{technical.sha256 || "Source fingerprint unavailable"}</code></div></div>
  </section>;
}

interface ClipLibraryProps {
  profile: Profile;
  sources: Source[];
  candidates: CandidateSummary[];
  sourceId?: string;
  initialTemplateId?: string;
  onBack: () => void;
  onImport: () => void;
  onSourceChange: (sourceId?: string) => void;
  onOpenCandidate: (candidateId: string) => void;
  onCreateClip?: (sourceId: string, profileId: string, start: number, end: number) => Promise<void>;
  onOpenSetup?: () => void;
  onIdentifySpeakers?: (sourceId: string, expectedSpeakers?: number) => Promise<void>;
  onProfileMemoryChanged?: () => Promise<void>;
  onSourceRelinked?: () => Promise<void>;
}

export function ClipLibrary({ profile, sources, candidates, sourceId, initialTemplateId, onBack, onImport, onSourceChange, onOpenCandidate, onCreateClip, onOpenSetup, onIdentifySpeakers, onProfileMemoryChanged, onSourceRelinked }: ClipLibraryProps) {
  const [projectTab, setProjectTab] = useState<"clips" | "transcript" | "details">("clips");
  const [query, setQuery] = useState("");
  const [transcriptQuery, setTranscriptQuery] = useState("");
  const [templateFilter, setTemplateFilter] = useState(initialTemplateId || "all");
  const [libraryView, setLibraryView] = useState<"queue" | "grid">("queue");
  const [showAllClips, setShowAllClips] = useState(false);
  const [runFilter, setRunFilter] = useState<{ sourceId: string; runId: string | null } | null>(null);
  const [expandedOverlapGroups, setExpandedOverlapGroups] = useState<string[]>([]);
  const [expandedEvidenceCandidates, setExpandedEvidenceCandidates] = useState<string[]>([]);
  const [expandedTranscriptSegments, setExpandedTranscriptSegments] = useState<string[]>([]);
  const [sourceDetails, setSourceDetails] = useState<SourceDetails | null>(null);
  const [sourceDetailsBusy, setSourceDetailsBusy] = useState(false);
  const [sourceDetailsError, setSourceDetailsError] = useState<string | null>(null);
  useEffect(() => {
    setTranscriptQuery("");
    setExpandedTranscriptSegments([]);
    setSourceDetails(null);
    setSourceDetailsError(null);
    setShowAllClips(false);
    setRunFilter(null);
  }, [sourceId]);
  const templateOptions = useMemo(() => {
    const options = new Map<string, string>();
    candidates.filter((item) => !sourceId || item.sourceId === sourceId).forEach((item) => {
      const key = item.templateId || (item.templateName ? `name:${item.templateName}` : "unassigned");
      options.set(key, item.templateName || "Legacy / unassigned style");
    });
    return [...options.entries()].map(([id, name]) => ({ id, name })).sort((left, right) => left.name.localeCompare(right.name));
  }, [candidates, sourceId]);
  useEffect(() => {
    if (templateFilter !== "all" && !templateOptions.some((item) => item.id === templateFilter)) setTemplateFilter("all");
  }, [templateFilter, templateOptions]);
  useEffect(() => {
    setTemplateFilter(initialTemplateId || "all");
  }, [initialTemplateId]);
  useEffect(() => {
    if (projectTab === "clips" || !sourceId || sourceDetails?.id === sourceId) return;
    let active = true;
    setSourceDetailsBusy(true);
    setSourceDetailsError(null);
    void api.sourceDetails(sourceId).then((details) => { if (active) setSourceDetails(details); }).catch((caught) => {
      if (active) setSourceDetailsError(caught instanceof Error ? caught.message : "Project details could not be loaded.");
    }).finally(() => { if (active) setSourceDetailsBusy(false); });
    return () => { active = false; };
  }, [projectTab, sourceDetails?.id, sourceId]);
  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return candidates.filter((item) => (!sourceId || item.sourceId === sourceId)
      && (!runFilter || (item.sourceId === runFilter.sourceId && (item.runId ?? null) === runFilter.runId))
      && (templateFilter === "all" || (item.templateId || (item.templateName ? `name:${item.templateName}` : "unassigned")) === templateFilter)
      && (!normalized || `${item.title} ${item.transcriptPreview} ${item.sourceName}`.toLowerCase().includes(normalized)))
      .sort((left, right) => right.scores.overall - left.scores.overall || left.start - right.start);
  }, [candidates, query, runFilter, sourceId, templateFilter]);
  const episodeGroups = useMemo(() => {
    const groups = new Map<string, { source: Source; runId: string | null; count: number; latest: string }>();
    candidates.forEach((item) => {
      const source = sources.find((entry) => entry.id === item.sourceId);
      if (!source) return;
      const runId = item.runId ?? null;
      const key = `${item.sourceId}::${runId ?? "earlier"}`;
      const entry = groups.get(key) ?? { source, runId, count: 0, latest: "" };
      entry.count += 1;
      if ((item.updatedAt ?? "") > entry.latest) entry.latest = item.updatedAt ?? "";
      groups.set(key, entry);
    });
    return [...groups.values()].sort((left, right) => right.latest.localeCompare(left.latest));
  }, [candidates, sources]);
  const overlapGroups = useMemo(() => {
    const groups = new Map<string, CandidateSummary[]>();
    filtered.forEach((item) => {
      const key = item.overlapGroupId || item.id;
      groups.set(key, [...(groups.get(key) ?? []), item]);
    });
    return groups;
  }, [filtered]);
  const visibleCandidates = [...overlapGroups.entries()].flatMap(([groupId, items]) => expandedOverlapGroups.includes(groupId) ? items : items.slice(0, 1));
  const passageCount = overlapGroups.size;
  const selectedSource = sources.find((source) => source.id === sourceId);
  const toggleOverlapGroup = (groupId: string) => setExpandedOverlapGroups((current) => current.includes(groupId) ? current.filter((item) => item !== groupId) : [...current, groupId]);
  const toggleCandidateEvidence = (candidateId: string) => setExpandedEvidenceCandidates((current) => current.includes(candidateId) ? current.filter((item) => item !== candidateId) : [...current, candidateId]);
  return (
    <main className="product-page clip-library-page">
      <div className="product-page-content">
        <button className="page-back-link" onClick={onBack} type="button"><ArrowLeft size={15} /> {profile.name}</button>
        <PageHeading eyebrow={projectTab === "clips" ? "Clip library" : "Project workspace"} title={projectTab === "clips" ? "Choose a clip to work on" : selectedSource?.name ?? "Choose a project"} description={projectTab === "clips" ? "Every AI-made and edited clip stays here until you choose to open or export it." : projectTab === "transcript" ? "Read and search the complete saved transcript without opening the editor." : "Inspect the local source and processing files without changing them."} action={<button className="secondary-button" onClick={onImport} type="button"><Upload size={15} /> Add video</button>} />

        <div className="project-space-bar"><nav aria-label="Project workspace sections"><button aria-pressed={projectTab === "clips"} onClick={() => setProjectTab("clips")} type="button"><Layers3 size={14} /> Clips</button><button aria-pressed={projectTab === "transcript"} onClick={() => setProjectTab("transcript")} type="button"><FileText size={14} /> Transcript</button><button aria-pressed={projectTab === "details"} onClick={() => setProjectTab("details")} type="button"><Info size={14} /> Details</button></nav><label><span>Project</span><select aria-label="Choose project" onChange={(event) => onSourceChange(event.target.value || undefined)} value={sourceId || ""}><option value="">All projects</option>{sources.map((source) => <option key={source.id} value={source.id}>{source.name}{source.originalAvailable === false ? " — source moved" : ""}</option>)}</select></label></div>

        {projectTab === "clips" ? <><div className={`library-toolbar${templateOptions.length > 1 || templateFilter !== "all" ? " has-style-filter" : ""}`}>
          <label className="library-search"><Search size={16} /><input aria-label="Search clip library" onChange={(event) => setQuery(event.target.value)} placeholder="Search clips" value={query} /></label>
          {(templateOptions.length > 1 || templateFilter !== "all") && <select aria-label="Filter clip style" onChange={(event) => setTemplateFilter(event.target.value)} value={templateFilter}><option value="all">All styles</option>{templateOptions.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}
          <div aria-label="Clip library view" className="library-view-toggle" role="group"><button aria-label="Show compact queue" aria-pressed={libraryView === "queue"} onClick={() => setLibraryView("queue")} title="Compact queue" type="button"><List size={14} /></button><button aria-label="Show visual grid" aria-pressed={libraryView === "grid"} onClick={() => setLibraryView("grid")} title="Visual grid" type="button"><LayoutGrid size={14} /></button></div>
          <span>{countNoun(filtered.length, "clip")}</span>
        </div>

        {!sourceId && !query.trim() && !showAllClips && !runFilter && projectTab === "clips" && episodeGroups.length > 1 ? <>
          <div className="library-queue-guide"><span>Clip batches</span><small>Each run over an episode keeps its own standalone folder · open one to see only its clips</small></div>
          <div className="library-episode-grid">
            {episodeGroups.map(({ source, runId, count, latest }) => (
              <button className="library-episode-card" key={`${source.id}::${runId ?? "earlier"}`} onClick={() => setRunFilter({ sourceId: source.id, runId })} type="button">
                <ProjectArtwork source={source} />
                <span className="episode-card-copy"><strong>{source.name}</strong><small>{runId ? "Clip batch" : "Earlier clips"} · {countNoun(count, "clip")}{latest ? ` · ${new Date(latest).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}` : ""}</small></span>
                <ChevronRight size={16} />
              </button>
            ))}
          </div>
          <button className="library-episode-all" onClick={() => setShowAllClips(true)} type="button">Show every clip in one list instead</button>
        </> : filtered.length ? <>{runFilter && <button className="library-episode-all library-batch-back" onClick={() => setRunFilter(null)} type="button"><ArrowLeft size={13} /> All clip batches</button>}<div className="library-queue-guide"><span>{libraryView === "queue" ? "Compact list" : "Visual grid"}</span><small>{passageCount < filtered.length ? `${countNoun(passageCount, "distinct passage")} · ${countNoun(filtered.length, "clip")}` : `${countNoun(filtered.length, "clip")} saved`} · Arrow keys move · Enter opens</small></div><div className={`library-clip-grid ${libraryView}`} onKeyDown={(event) => {
          if (!["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft"].includes(event.key)) return;
          const cards = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>(".library-clip-card"));
          const current = cards.indexOf(event.target as HTMLButtonElement);
          if (current < 0 || cards.length < 2) return;
          event.preventDefault();
          const direction = event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1;
          cards[(current + direction + cards.length) % cards.length]?.focus();
        }}>{visibleCandidates.map((item) => {
          const groupId = item.overlapGroupId || item.id;
          const group = overlapGroups.get(groupId) ?? [item];
          const groupPrimary = group[0]?.id === item.id;
          const groupExpanded = expandedOverlapGroups.includes(groupId);
          const evidenceExpanded = expandedEvidenceCandidates.includes(item.id);
          const evidenceScores = Object.entries(item.scores).filter((entry): entry is [string, number] => typeof entry[1] === "number");
          return <div className={`library-clip-entry${groupPrimary ? "" : " overlap-variant"}`} key={item.id}><button className={`library-clip-card${item.processing ? " clip-processing" : ""}`} onClick={() => onOpenCandidate(item.id)} type="button" {...clipProcessingProps(item)}>
            <CandidateArtwork candidate={item} source={sources.find((source) => source.id === item.sourceId)} />
            <div className="library-clip-copy"><div>{!groupPrimary && <span className="overlap-variant-label">Alternative cut</span>}{Boolean(item.priorUseCount) && <span className="prior-use-label"><AlertTriangle size={10} /> Similar prior clip</span>}<span>{item.sourceName}</span></div><h3>{item.title}</h3><p>{item.transcriptPreview}</p><footer><span className="score-pill"><Sparkles size={12} /> {item.scores.overall}</span><span>{formatTime(item.start)} – {formatTime(item.end)}</span>{item.templateName && <span className="candidate-template-pill" title={`Assigned clip style: ${item.templateName}`}><Captions aria-hidden="true" size={12} /> {item.templateName}</span>}{item.processing ? <ClipProcessingNote candidate={item} /> : <span>Open editor <ArrowRight size={13} /></span>}</footer></div>
          </button><div className="library-entry-tools"><button aria-controls={`candidate-evidence-${item.id}`} aria-expanded={evidenceExpanded} className="candidate-evidence-toggle" onClick={() => toggleCandidateEvidence(item.id)} type="button"><Sparkles size={13} /><span>{evidenceExpanded ? "Hide evidence" : "Why this cut?"}</span><ChevronRight size={13} /></button>{groupPrimary && group.length > 1 && <button aria-expanded={groupExpanded} className="overlap-group-toggle" onClick={() => toggleOverlapGroup(groupId)} type="button"><Layers3 size={13} /><span>{groupExpanded ? "Hide" : "Show"} {group.length - 1} overlapping alternative{group.length === 2 ? "" : "s"}</span><ChevronRight size={13} /></button>}</div>{evidenceExpanded && <section aria-label={`Why ${item.title} was selected`} className="candidate-evidence-panel" id={`candidate-evidence-${item.id}`}><header><div><Sparkles size={14} /><strong>Stored selection evidence</strong></div><span>Read-only</span></header><div className="candidate-evidence-scores">{evidenceScores.map(([name, score]) => <div className={name === "overall" ? "overall" : ""} key={name}><span>{name}</span><strong>{Math.round(score)}</strong></div>)}</div><p>{item.selectionReason || "This cut was ranked from its saved hook, clarity, payoff, context and page-relevance scores."}</p>{(item.warnings?.length ? item.warnings : item.warning ? [item.warning] : []).map((warning) => <small className="candidate-evidence-warning" key={warning}><AlertTriangle size={12} /> {warning}</small>)}{Boolean(item.priorUseMatches?.length) && <div className="candidate-prior-use"><strong><AlertTriangle size={12} /> Similar material used before</strong>{item.priorUseMatches!.map((match) => <div key={match.candidateId}><span>{match.title}</span><small>{match.sourceName} · {match.matchBasis === "already_used" ? "Marked as already used" : match.matchBasis === "exported" ? "Exported" : "Previously selected"} · {match.similarity}% transcript match</small></div>)}<p>Conservative cross-source warning only. You still decide whether it is a duplicate.</p></div>}<footer><ShieldCheck size={12} /> Viewing this evidence does not edit or export the clip.</footer></section>}</div>;
        })}</div></> : <>{runFilter && <button className="library-episode-all library-batch-back" onClick={() => setRunFilter(null)} type="button"><ArrowLeft size={13} /> All clip batches</button>}<div className="page-empty-card"><Search size={27} /><h3>No clips match</h3><p>Change the project, style, or search term.</p></div></>}</> : !sourceId ? <div className="page-empty-card project-selection-empty"><Film size={27} /><h3>Choose one project</h3><p>Transcript and technical details stay scoped to a single imported source.</p></div> : projectTab === "transcript" ? <ProjectTranscriptView busy={sourceDetailsBusy} details={sourceDetails} error={sourceDetailsError} expanded={expandedTranscriptSegments} knownSpeakerNames={strings(profile.config?.known_names)} onCreateClip={(start, end) => onCreateClip ? onCreateClip(sourceId, profile.id, start, end) : Promise.reject(new Error("Clip creation is unavailable."))} onIdentifySpeakers={onIdentifySpeakers} onOpenSetup={onOpenSetup} onProfileMemoryChanged={onProfileMemoryChanged} onQuery={setTranscriptQuery} onSpeakerSaved={async () => { if (sourceId) setSourceDetails(await api.sourceDetails(sourceId)); }} onToggle={(segmentId) => setExpandedTranscriptSegments((current) => current.includes(segmentId) ? current.filter((id) => id !== segmentId) : [...current, segmentId])} profileId={profile.id} query={transcriptQuery} /> : <ProjectDetailsView busy={sourceDetailsBusy} details={sourceDetails} error={sourceDetailsError} onRelinked={async () => { if (sourceId) setSourceDetails(await api.sourceDetails(sourceId)); if (onSourceRelinked) await onSourceRelinked(); }} />}
      </div>
    </main>
  );
}

interface ActivityPageProps {
  batches: BatchJob[];
  jobs: ProcessingJob[];
  exports: ExportJob[];
  profile?: Profile;
  profileSourceIds?: ReadonlySet<string>;
  onBack: () => void;
  onBatchAction: (batch: BatchJob, action: "cancel" | "retry" | "pause" | "resume") => void;
  onJobAction: (job: ProcessingJob, action: "cancel" | "retry" | "pause" | "resume") => void;
  onOpenProject?: (sourceId: string) => void;
}

function BatchCard({ batch, onAction, onOpenProject }: { batch: BatchJob; onAction: (action: "cancel" | "retry" | "pause" | "resume") => void; onOpenProject?: (sourceId: string) => void }) {
  const paused = batch.items.filter((item) => item.status === "paused").length;
  const failed = batch.items.filter((item) => item.status === "failed").length;
  const active = batch.items.filter((item) => item.status === "queued" || item.status === "running").length;
  const canPause = batch.status === "queued" || batch.status === "running";
  const canResume = batch.status === "paused";
  const canCancel = canPause || canResume;
  const canRetry = batch.status === "failed" || batch.status === "cancelled";
  const firstReady = batch.items.find((item) => item.status === "completed");
  return <article className={`batch-activity-card batch-${batch.status}`}>
    <header><div><span><Layers3 size={15} /> {batch.createdBy === "agent" ? "Agent batch" : "Local batch"}{batch.targetStage ? ` · ${batch.targetStage === "proxy" ? "Proxy only" : batch.targetStage === "transcript" ? "Transcript only" : "Full analysis"}` : ""}</span><h3>{batch.name}</h3></div><strong>{Math.round(batch.progress)}%</strong></header>
    <div className="batch-progress"><span style={{ width: `${batch.progress}%` }} /></div>
    <div className="batch-counts"><span><strong>{batch.completedCount}</strong> ready</span><span><strong>{active}</strong> active</span><span><strong>{paused}</strong> paused</span><span><strong>{failed}</strong> failed</span><i className={`status-label batch-status-${batch.status}`}>{batch.status}</i></div>
    {batch.completedCount > 0 && ["queued", "running", "paused"].includes(batch.status) && <div className="batch-partial-note"><CheckCircle2 size={14} /><span><strong>{batch.completedCount === 1 ? "One project is ready now." : `${batch.completedCount} projects are ready now.`}</strong><small>{batch.targetStage === "proxy" ? "Completed playback proxies are available while the rest continues." : batch.targetStage === "transcript" ? "Completed word-timed transcripts are available while the rest continues." : "Completed source results are available for review while the rest continues."}</small></span>{firstReady && onOpenProject && <button onClick={() => onOpenProject(firstReady.sourceId)} type="button">{batch.targetStage === "candidates" ? "Review first result" : "Open first result"}<ArrowRight size={12} /></button>}</div>}
    {batch.error && <p className="job-error">{batch.error}</p>}
    <footer><details><summary>{batch.sourceCount} source{batch.sourceCount === 1 ? "" : "s"} · see each result</summary><div className="batch-source-list">{batch.items.map((item) => <div className={item.status === "completed" ? "is-ready" : ""} key={item.jobId}><span title={item.filename}>{item.filename}</span><small>{item.stage || item.status}</small><strong>{Math.round(item.progress)}%</strong>{item.status === "completed" && onOpenProject ? <button onClick={() => onOpenProject(item.sourceId)} type="button">{item.targetStage === "candidates" || batch.targetStage === "candidates" ? "Review clips" : "Open"}<ArrowRight size={11} /></button> : <i>{item.status}</i>}</div>)}</div></details><div className="batch-actions">{canRetry ? <button className="secondary-button" onClick={() => onAction("retry")} type="button"><RefreshCcw size={13} /> Retry failed</button> : <>{(canPause || canResume) && <button className="secondary-button" onClick={() => onAction(canResume ? "resume" : "pause")} type="button">{canResume ? <Play size={13} /> : <Pause size={13} />} {canResume ? "Resume batch" : "Pause batch"}</button>}{canCancel && <button className="secondary-button batch-cancel-button" onClick={() => onAction("cancel")} type="button"><Square size={12} /> Cancel</button>}</>}</div></footer>
  </article>;
}

export function ActivityPage({ batches, jobs, exports, profile, profileSourceIds, onBack, onBatchAction, onJobAction, onOpenProject }: ActivityPageProps) {
  const queueItems = useMemo(() => {
    if (!profile) return mergeActivityItems(jobs, exports);
    return activityItemsForProfile(profile.id, jobs, exports, profileSourceIds);
  }, [exports, jobs, profile, profileSourceIds]);
  const visibleBatches = profile ? batches.filter((batch) => batch.profileId === profile.id) : batches;
  const active = queueItems.filter((item) => ["queued", "running", "paused"].includes(item.status));
  const completedExportIds = new Set(exports.filter((item) => item.status === "completed").map((item) => item.id));
  const finishedFiles = queueItems.filter((item) => completedExportIds.has(item.id));
  const needsAttention = queueItems.filter((item) => item.status === "failed");
  const recentActivity = queueItems.filter((item) => !completedExportIds.has(item.id) && (item.status === "completed" || item.status === "cancelled"));
  return (
    <main className="product-page">
      <div className="product-page-content narrow-product-page">
        <button className="page-back-link" onClick={onBack} type="button"><ArrowLeft size={15} /> Back to page</button>
        <PageHeading eyebrow="Activity" title="Processing and exports" description="Long-running work has one quiet place of its own." />
        {visibleBatches.length > 0 && <section className="activity-section"><div className="activity-heading"><div><Layers3 size={18} /><h2>Batches</h2></div><span>{visibleBatches.length}</span></div><div className="batch-activity-list">{visibleBatches.map((batch) => <BatchCard batch={batch} key={batch.id} onAction={(action) => onBatchAction(batch, action)} onOpenProject={onOpenProject} />)}</div></section>}
        <section className="activity-section"><div className="activity-heading"><div><LoaderCircle className={active.length ? "spin" : ""} size={18} /><h2>In progress</h2></div><span>{active.length}</span></div>{active.length ? <div className="activity-list">{active.map((job) => <JobCard job={job} key={job.id} onAction={(action) => onJobAction(job, action)} onOpenProject={onOpenProject} />)}</div> : <div className="activity-empty"><CheckCircle2 size={22} /><span>Nothing is running right now.</span></div>}</section>
        <section aria-labelledby="finished-files-heading" className="activity-section finished-files-section"><div className="activity-heading"><div><FolderOpen size={18} /><h2 id="finished-files-heading">Finished files</h2></div><span>{finishedFiles.length}</span></div>{finishedFiles.length ? <><p className="activity-section-note">Playable local renders. Open the video or reveal its folder in Windows.</p><div className="activity-list finished-files-list">{finishedFiles.map((job) => <JobCard job={job} key={job.id} onAction={(action) => onJobAction(job, action)} />)}</div></> : <div className="activity-empty"><HardDriveDownload size={22} /><span>Your completed local videos will appear here.</span></div>}</section>
        {needsAttention.length > 0 && <section aria-labelledby="activity-attention-heading" className="activity-section activity-attention-section"><div className="activity-heading"><div><AlertTriangle size={18} /><h2 id="activity-attention-heading">Needs attention</h2></div><span>{needsAttention.length}</span></div><div className="activity-list">{needsAttention.map((job) => <JobCard job={job} key={job.id} onAction={(action) => onJobAction(job, action)} onOpenProject={onOpenProject} />)}</div></section>}
        {recentActivity.length > 0 && <section aria-labelledby="recent-activity-heading" className="activity-section"><div className="activity-heading"><div><Clock3 size={18} /><h2 id="recent-activity-heading">Recent activity</h2></div><span>{recentActivity.length}</span></div><div className="activity-list">{recentActivity.map((job) => <JobCard job={job} key={job.id} onAction={(action) => onJobAction(job, action)} onOpenProject={onOpenProject} />)}</div></section>}
      </div>
    </main>
  );
}

interface ProfileSetupPageProps { profile: Profile; profiles?: Profile[]; candidates?: CandidateSummary[]; onBack: () => void; onChanged?: () => void; onProfileChange?: (profileId: string) => void; onViewTemplateClips?: (templateId: string) => void; }

function LiveCaptionWords({
  wordsPerCard,
  animation,
  durationMs,
  highlightColor,
  intensity,
  style,
  dragging,
  onDragStart,
}: {
  wordsPerCard: number;
  animation: string;
  durationMs: number;
  highlightColor: string;
  intensity: number;
  style: CSSProperties;
  dragging: boolean;
  onDragStart: (event: React.PointerEvent<HTMLDivElement>) => void;
}) {
  const [activeIndex, setActiveIndex] = useState(0);
  useEffect(() => {
    setActiveIndex(0);
    if (animation === "none" || dragging) return;
    const intervalMs = Math.max(650, Math.min(1300, durationMs + 550));
    const timer = window.setInterval(() => setActiveIndex((current) => (current + 1) % 3), intervalMs);
    return () => window.clearInterval(timer);
  }, [animation, dragging, durationMs]);
  const words = ["That", "changed", "everything"];
  const visible = wordsPerCard <= 1 ? [words[activeIndex % words.length]] : wordsPerCard === 2 ? words.slice(0, 2) : words;
  const animDuration = Math.max(120, Math.min(800, durationMs || 180));
  const mergedStyle = {
    ...style,
    "--bts-anim-ms": `${animDuration}ms`,
    "--bts-anim-scale": String(Math.max(1.06, intensity)),
  } as CSSProperties;
  return (
    <div
      className={`bts-live-caption${dragging ? " dragging" : ""}`}
      onPointerDown={onDragStart}
      style={mergedStyle}
      title="Drag up or down to move captions"
    >
      {visible.map((word, idx) => {
        const isActive = animation !== "none" && (visible.length === 1 || idx === (activeIndex % visible.length));
        return (
          <span
            className={isActive ? "active" : undefined}
            key={idx}
            style={isActive ? { color: highlightColor } : undefined}
          >
            {word}
          </span>
        );
      })}
    </div>
  );
}

export function ProfileSetupPage({ profile, profiles = [profile], candidates = [], onBack, onChanged, onProfileChange, onViewTemplateClips }: ProfileSetupPageProps) {
  const [setupArea, setSetupArea] = useState<"template" | "language">("template");
  const [dictionary, setDictionary] = useState<SpellingEntry[]>([]);
  const [incorrect, setIncorrect] = useState("");
  const [replacement, setReplacement] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [templates, setTemplates] = useState<ClipTemplate[]>([]);
  const [archivedTemplates, setArchivedTemplates] = useState<ClipTemplate[]>([]);
  const [libraryTemplates, setLibraryTemplates] = useState<ClipTemplate[]>([]);
  const [templateDraft, setTemplateDraft] = useState<ClipTemplate | null>(null);
  const [createTemplateOpen, setCreateTemplateOpen] = useState(false);
  const [aiTemplateOpen, setAiTemplateOpen] = useState(false);
  const requestedTemplateId = useRef<string | null>(null);
  const [templateSection, setTemplateSection] = useState<"captions" | "frame" | "logo" | "ai" | "export">("captions");
  const [pendingTemplateSwitch, setPendingTemplateSwitch] = useState<ClipTemplate | null>(null);
  const keepEditingRef = useRef<HTMLButtonElement>(null);
  const [defaultTemplateId, setDefaultTemplateId] = useState(profile.defaultTemplateId);
  const [templateBusy, setTemplateBusy] = useState(false);
  const [archiveCandidate, setArchiveCandidate] = useState<ClipTemplate | null>(null);
  const [archiveMessage, setArchiveMessage] = useState<string | null>(null);
  const [templateActionMessage, setTemplateActionMessage] = useState<string | null>(null);
  const [templateBackups, setTemplateBackups] = useState<TemplateBackup[]>([]);
  const [backupBusy, setBackupBusy] = useState(false);
  const [backupMessage, setBackupMessage] = useState<string | null>(null);
  const [restoreBackupCandidate, setRestoreBackupCandidate] = useState<TemplateBackup | null>(null);
  const [libraryBackups, setLibraryBackups] = useState<LibraryBackup[]>([]);
  const [libraryBackupBusy, setLibraryBackupBusy] = useState(false);
  const [libraryBackupMessage, setLibraryBackupMessage] = useState<string | null>(null);
  const [fontCatalogue, setFontCatalogue] = useState<LocalFontCatalogue | null>(null);
  const [fontUploadBusy, setFontUploadBusy] = useState(false);
  const [fontUploadMessage, setFontUploadMessage] = useState<string | null>(null);
  const [logoUploadBusy, setLogoUploadBusy] = useState(false);
  const [logoUploadMessage, setLogoUploadMessage] = useState<string | null>(null);
  const [defaultExportRoot, setDefaultExportRoot] = useState("");
  const [exportFolderBusy, setExportFolderBusy] = useState(false);
  const [exportFolderNotice, setExportFolderNotice] = useState<string | null>(null);
  const [templateHistoryOpen, setTemplateHistoryOpen] = useState(false);
  const [templateHistoryBusy, setTemplateHistoryBusy] = useState(false);
  const [templateRevisions, setTemplateRevisions] = useState<TemplateRevision[]>([]);
  const [restoreRevision, setRestoreRevision] = useState<TemplateRevision | null>(null);
  const [templateHistoryMessage, setTemplateHistoryMessage] = useState<string | null>(null);
  const [templateComparisonOpen, setTemplateComparisonOpen] = useState(false);
  const [comparisonTemplateId, setComparisonTemplateId] = useState("");
  const [templateComparison, setTemplateComparison] = useState<TemplateComparison | null>(null);
  const [templateComparisonBusy, setTemplateComparisonBusy] = useState(false);
  const [templateUsage, setTemplateUsage] = useState<TemplateUsageItem[]>([]);
  const [templateVerifications, setTemplateVerifications] = useState<Record<string, TemplateVerification>>({});
  const [verificationBusy, setVerificationBusy] = useState(false);
  const [rolloutOpen, setRolloutOpen] = useState(false);
  const [rolloutBusy, setRolloutBusy] = useState(false);
  const [rolloutPreview, setRolloutPreview] = useState<TemplateRolloutResult | null>(null);
  const rolloutStatuses: TemplateRolloutStatus[] = ["new", "reviewing", "approved"];
  const [rolloutMessage, setRolloutMessage] = useState<string | null>(null);
  const [profileConfig, setProfileConfig] = useState<Record<string, unknown>>(() => structuredClone(profile.config ?? {}));
  const [savedProfileConfig, setSavedProfileConfig] = useState<Record<string, unknown>>(() => structuredClone(profile.config ?? {}));
  const [rulesBusy, setRulesBusy] = useState(false);
  const [rulesMessage, setRulesMessage] = useState<string | null>(null);
  const [showSocialChrome, setShowSocialChrome] = useState(false);
  const [fontMenuOpen, setFontMenuOpen] = useState(false);
  const [fontFilterActive, setFontFilterActive] = useState(false);
  const [dragMode, setDragMode] = useState<"caption" | "video" | "logo" | null>(null);
  const dragModeRef = useRef<"caption" | "video" | "logo" | null>(null);
  const [dragHud, setDragHud] = useState<string | null>(null);
  const [previewLayoutOverride, setPreviewLayoutOverride] = useState<string | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const fontBoxRef = useRef<HTMLDivElement>(null);
  const dragOriginRef = useRef<{ x: number; y: number; cropX: number; cropY: number } | null>(null);
  const hudTimerRef = useRef<number | null>(null);
  const stageWheelHandlerRef = useRef<((event: WheelEvent) => void) | null>(null);
  useEffect(() => () => {
    if (hudTimerRef.current) window.clearTimeout(hudTimerRef.current);
  }, []);
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const onWheel = (event: WheelEvent) => {
      stageWheelHandlerRef.current?.(event);
    };
    stage.addEventListener("wheel", onWheel, { passive: false });
    return () => stage.removeEventListener("wheel", onWheel);
  }, [templateDraft?.id, setupArea]);
  const config = profileConfig;
  const profileExport = object(config.export);
  const knownNames = strings(config.known_names).join("\n");
  const vocabulary = strings(config.vocabulary).join("\n");
  const namesDirty = knownNames !== strings(savedProfileConfig.known_names).join("\n");
  const vocabularyDirty = vocabulary !== strings(savedProfileConfig.vocabulary).join("\n");

  useLayoutEffect(() => {
    // Keep the current tab open, but never show or save another show's fields
    // while its replacement templates and corrections are loading.
    const cloned = structuredClone(profile.config ?? {});
    setProfileConfig(cloned);
    setSavedProfileConfig(structuredClone(cloned));
    setDictionary([]);
    setIncorrect("");
    setReplacement("");
    setTemplates([]);
    setArchivedTemplates([]);
    setTemplateDraft(null);
    setTemplateActionMessage(null);
    setPreviewLayoutOverride(null);
    setRulesMessage(null);
    setError(null);
  }, [profile.id]);

  useLayoutEffect(() => {
    if (!pendingTemplateSwitch) return;
    const trigger = document.activeElement;
    keepEditingRef.current?.focus();
    return () => {
      if (trigger instanceof HTMLElement) trigger.focus({ preventScroll: true });
    };
  }, [pendingTemplateSwitch]);

  useEffect(() => {
    if (!fontMenuOpen) return;
    const onDown = (event: MouseEvent) => {
      if (fontBoxRef.current && !fontBoxRef.current.contains(event.target as Node)) {
        setFontMenuOpen(false);
        setFontFilterActive(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [fontMenuOpen]);

  useEffect(() => {
    let active = true;
    void api.libraryBackups().then((items) => { if (active) setLibraryBackups(items); }).catch(() => {
      if (active) setLibraryBackups([]);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    void api.templateBackups().then((items) => { if (active) setTemplateBackups(items); }).catch(() => {
      if (active) setTemplateBackups([]);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    void api.fonts().then((catalogue) => { if (active) setFontCatalogue(catalogue); }).catch(() => {
      if (active) setFontCatalogue(null);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    void api.exportDestinations().then((info) => {
      if (active && info.root) setDefaultExportRoot(info.root);
    }).catch(() => { /* Optional display fallback */ });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setBusy(true);
    void api.spellingDictionary(profile.id).then((entries) => { if (active) setDictionary(entries); }).catch((caught) => { if (active) setError(caught instanceof Error ? caught.message : "Dictionary could not be loaded."); }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [profile.id]);

  useEffect(() => {
    let active = true;
    setTemplateBusy(true);
    void api.templates(profile.id, true).then((allItems) => {
      if (!active) return;
      const items = allItems.filter((item) => item.profileId === profile.id && !item.archived);
      setTemplates(items);
      setArchivedTemplates(allItems.filter((item) => item.archived));
      const primary = items.find((item) => item.id === profile.defaultTemplateId) ?? items[0];
      // A specific design chosen on a different show is not a new default.
      const selected = items.find((item) => item.id === requestedTemplateId.current) ?? primary;
      requestedTemplateId.current = null;
      setTemplateDraft(selected ? { ...selected, config: structuredClone(selected.config) } : null);
      setTemplateSection("captions");
      setPendingTemplateSwitch(null);
      setDefaultTemplateId(primary?.id);
    }).catch((caught) => { if (active) setError(caught instanceof Error ? caught.message : "Clip templates could not be loaded."); }).finally(() => { if (active) setTemplateBusy(false); });
    return () => { active = false; };
  }, [profile.defaultTemplateId, profile.id]);

  useEffect(() => {
    let active = true;
    void api.templateUsage(profile.id).then((report) => { if (active) setTemplateUsage(report.templates); }).catch(() => {
      if (active) setTemplateUsage([]);
    });
    return () => { active = false; };
  }, [profile.id]);

  useEffect(() => {
    let active = true;
    setTemplateVerifications({});
    void api.templateVerifications(profile.id).then((items) => {
      if (active) setTemplateVerifications(Object.fromEntries(items.map((item) => [item.templateId, item])));
    }).catch(() => { if (active) setTemplateVerifications({}); });
    return () => { active = false; };
  }, [profile.id]);

  useEffect(() => {
    let active = true;
    void api.templates().then((items) => {
      if (!active) return;
      setLibraryTemplates(items);
    }).catch(() => { /* The current page's template editor remains available. */ });
    return () => { active = false; };
  }, []);

  const updateTemplateField = (section: string, key: string, value: unknown) => {
    setTemplateActionMessage(null);
    setTemplateDraft((current) => current ? { ...current, config: { ...current.config, [section]: { ...object(current.config[section]), [key]: value } } } : current);
  };

  const updateTemplateOutputFormatOrResolution = (nextFormat: string, nextTier: ExportResolutionTier) => {
    const [width, height] = dimensionsForTemplateOutput(nextFormat, nextTier);
    setTemplateActionMessage(null);
    setTemplateDraft((current) => current ? {
      ...current,
      config: {
        ...current.config,
        output: { ...object(current.config.output), format: nextFormat, width, height },
      },
    } : current);
  };

  const updateTerms = (key: "known_names" | "vocabulary", value: string) => {
    // Preserve the space or line break the user just typed in the controlled textarea.
    setProfileConfig((current) => ({ ...current, [key]: value.split("\n") }));
    setRulesMessage(null);
  };

  const updateAiField = (key: "max_clip_seconds" | "ai_instructions" | "speaker_chunks", value: number | string | boolean | null) => {
    setProfileConfig((current) => ({ ...current, [key]: value }));
    setTemplateActionMessage(null);
    setRulesMessage(null);
  };

  const activeProfileIdRef = useRef(profile.id);
  activeProfileIdRef.current = profile.id;
  const activeTemplateIdRef = useRef(templateDraft?.id ?? null);
  activeTemplateIdRef.current = templateDraft?.id ?? null;

  const persistProfileConfig = async () => {
    const reqProfileId = profile.id;
    const rules = { ...profileConfig };
    const cleanTerms = (value: string) => value.split(/[,\n]/).map((term) => term.trim()).filter(Boolean);
    if (namesDirty) rules.known_names = cleanTerms(knownNames);
    if (vocabularyDirty) rules.vocabulary = cleanTerms(vocabulary);
    const saved = await api.updateProfileConfig(reqProfileId, rules);
    if (activeProfileIdRef.current !== reqProfileId) return;
    const next = structuredClone(saved.config ?? rules);
    setProfileConfig(next);
    setSavedProfileConfig(structuredClone(next));
  };

  const saveProfileRules = () => {
    if (rulesBusy) return;
    const reqProfileId = profile.id;
    setRulesBusy(true); setRulesMessage(null); setError(null);
    void persistProfileConfig().then(() => {
      if (activeProfileIdRef.current !== reqProfileId) return;
      setRulesMessage("Page rules saved. They apply to future processing and new clips only.");
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "Page rules could not be saved."); }).finally(() => setRulesBusy(false));
  };

  const saveTemplate = () => {
    if (!templateDraft || templateBusy || rulesBusy) return;
    const reqProfileId = profile.id;
    const reqTemplateId = templateDraft.id;
    const shouldSaveTemplate = templateDirty || !aiRulesDirty;
    const shouldSaveAiRules = aiRulesDirty;
    setTemplateBusy(true); setError(null); setTemplateActionMessage(null);
    void (async () => {
      try {
        let savedTpl: ClipTemplate | null = null;
        if (shouldSaveTemplate) {
          savedTpl = await api.updateTemplate(templateDraft);
          setLibraryTemplates((current) => current.map((item) => item.id === savedTpl!.id ? savedTpl! : item));
          if (activeProfileIdRef.current === reqProfileId) {
            setTemplates((current) => current.map((item) => item.id === savedTpl!.id ? savedTpl! : item));
            if (activeTemplateIdRef.current === reqTemplateId) {
              setTemplateDraft({ ...savedTpl, config: structuredClone(savedTpl.config) });
            }
            setTemplateVerifications((current) => { const next = { ...current }; delete next[savedTpl!.id]; return next; });
          }
        }
        if (shouldSaveAiRules) await persistProfileConfig();
        if (activeProfileIdRef.current === reqProfileId) {
          if (savedTpl && shouldSaveAiRules) {
            setTemplateActionMessage(`${savedTpl.name} and AI clipping rules saved. Future clips can now use these settings.`);
          } else if (shouldSaveAiRules) {
            setTemplateActionMessage("AI clipping rules saved. They apply to future processing and new clips only.");
          } else if (savedTpl) {
            setTemplateActionMessage(`${savedTpl.name} saved. Future clips can now use these settings.`);
          }
        }
        onChanged?.();
      } catch (caught) {
        if (activeProfileIdRef.current === reqProfileId) {
          setError(caught instanceof Error ? caught.message : "Clip template could not be saved.");
        }
      } finally {
        setTemplateBusy(false);
      }
    })();
  };

  const makeDefaultTemplate = () => {
    if (!templateDraft || templateBusy || templateDirty) return;
    const reqProfileId = profile.id;
    const reqTemplateId = templateDraft.id;
    setTemplateBusy(true); setError(null); setTemplateActionMessage(null);
    void api.setDefaultTemplate(reqProfileId, reqTemplateId).then(() => {
      if (activeProfileIdRef.current === reqProfileId) setDefaultTemplateId(reqTemplateId);
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "Default template could not be changed."); }).finally(() => setTemplateBusy(false));
  };

  const duplicateTemplate = () => {
    if (!templateDraft || templateBusy || templateDirty) return;
    const reqProfileId = profile.id;
    const sourceName = templateDraft.name;
    setTemplateBusy(true); setError(null); setTemplateActionMessage(null);
    void api.duplicateTemplate(templateDraft.id).then((created) => {
      setLibraryTemplates((current) => [...current.filter((item) => item.id !== created.id), created]);
      if (activeProfileIdRef.current === reqProfileId) {
        setTemplates((current) => [...current, created]);
        setTemplateDraft({ ...created, config: structuredClone(created.config) });
        setTemplateActionMessage(`${created.name} is an independent copy of ${sourceName}. The original and default for new clips did not change.`);
      }
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "Clip template could not be duplicated."); }).finally(() => setTemplateBusy(false));
  };

  const archiveTemplate = () => {
    if (!archiveCandidate || templateBusy) return;
    const reqProfileId = profile.id;
    setTemplateBusy(true); setError(null); setArchiveMessage(null);
    void api.archiveTemplate(archiveCandidate.id).then((archived) => {
      if (activeProfileIdRef.current === reqProfileId) {
        setTemplates((current) => {
          const remaining = current.filter((item) => item.id !== archived.id);
          const selected = remaining.find((item) => item.id === defaultTemplateId) ?? remaining[0] ?? null;
          setTemplateDraft(selected ? { ...selected, config: structuredClone(selected.config) } : null);
          return remaining;
        });
        setArchivedTemplates((current) => [...current.filter((item) => item.id !== archived.id), archived]);
        setArchiveCandidate(null);
        setArchiveMessage(`${archived.name} archived. Existing clips and template history were kept.`);
      }
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "The template could not be archived."); }).finally(() => setTemplateBusy(false));
  };

  const unarchiveTemplate = (template: ClipTemplate) => {
    if (templateBusy) return;
    const reqProfileId = profile.id;
    setTemplateBusy(true); setError(null); setArchiveMessage(null);
    void api.unarchiveTemplate(template.id).then((restored) => {
      if (activeProfileIdRef.current === reqProfileId) {
        setArchivedTemplates((current) => current.filter((item) => item.id !== restored.id));
        setTemplates((current) => [...current.filter((item) => item.id !== restored.id), restored]);
        setTemplateDraft({ ...restored, config: structuredClone(restored.config) });
        setArchiveMessage(`${restored.name} restored to this page's active templates.`);
      }
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "The template could not be restored."); }).finally(() => setTemplateBusy(false));
  };

  const backupSavedTemplate = (template: ClipTemplate) => {
    if (backupBusy) return;
    setBackupBusy(true); setBackupMessage(null); setError(null);
    void api.backupTemplate(template.id).then((result) => {
      setTemplateBackups((current) => [result.backup, ...current.filter((item) => item.fileName !== result.backup.fileName)]);
      setBackupMessage(result.message);
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The template backup could not be created.")).finally(() => setBackupBusy(false));
  };

  const restoreTemplateBackup = () => {
    if (!restoreBackupCandidate || backupBusy) return;
    setBackupBusy(true); setBackupMessage(null); setError(null);
    void api.restoreTemplateBackup(restoreBackupCandidate.fileName, profile.id, false).then((result) => {
      const merge = (items: ClipTemplate[]) => [...items.filter((item) => item.id !== result.template.id), result.template];
      setTemplates(merge);
      setLibraryTemplates(merge);
      setTemplateDraft({ ...result.template, config: structuredClone(result.template.config) });
      setRestoreBackupCandidate(null);
      setBackupMessage(result.message);
      onChanged?.();
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The template backup could not be restored.")).finally(() => setBackupBusy(false));
  };

  const openTemplateBackupFolder = () => {
    if (backupBusy) return;
    setBackupBusy(true); setError(null);
    void api.openTemplateBackupFolder().catch((caught) => setError(caught instanceof Error ? caught.message : "The template backup folder could not be opened.")).finally(() => setBackupBusy(false));
  };

  const createLibraryBackup = () => {
    if (libraryBackupBusy) return;
    setLibraryBackupBusy(true); setLibraryBackupMessage(null); setError(null);
    void api.backupLibrary().then((result) => {
      setLibraryBackups((current) => [result.backup, ...current.filter((item) => item.fileName !== result.backup.fileName)]);
      setLibraryBackupMessage(result.message);
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The library snapshot could not be created."))
      .finally(() => setLibraryBackupBusy(false));
  };

  const verifyLibraryBackup = (backup: LibraryBackup) => {
    if (libraryBackupBusy) return;
    setLibraryBackupBusy(true); setLibraryBackupMessage(null); setError(null);
    void api.verifyLibraryBackup(backup.fileName).then((verified) => {
      setLibraryBackups((current) => current.map((item) => item.fileName === verified.fileName ? verified : item));
      setLibraryBackupMessage(`${verified.fileName} passed its SHA-256, table-count and SQLite integrity checks.`);
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The library snapshot could not be verified."))
      .finally(() => setLibraryBackupBusy(false));
  };

  const openLibraryBackupFolder = () => {
    if (libraryBackupBusy) return;
    setLibraryBackupBusy(true); setError(null);
    void api.openLibraryBackupFolder().catch((caught) => setError(caught instanceof Error ? caught.message : "The library backup folder could not be opened."))
      .finally(() => setLibraryBackupBusy(false));
  };

  const openTemplateHistory = () => {
    if (!templateDraft || templateBusy) return;
    const reqTemplateId = templateDraft.id;
    setTemplateHistoryOpen(true); setTemplateHistoryBusy(true); setRestoreRevision(null); setTemplateHistoryMessage(null); setError(null);
    void api.templateRevisions(reqTemplateId).then((revs) => {
      if (activeTemplateIdRef.current === reqTemplateId) setTemplateRevisions(revs);
    }).catch((caught) => {
      if (activeTemplateIdRef.current === reqTemplateId) {
        setError(caught instanceof Error ? caught.message : "Template history could not be loaded.");
        setTemplateHistoryOpen(false);
      }
    }).finally(() => setTemplateHistoryBusy(false));
  };

  const openTemplateComparison = () => {
    if (!templateDraft || templateDirty || templateBusy) return;
    const first = comparisonOptions[0];
    if (!first) return;
    setComparisonTemplateId(first.id);
    setTemplateComparison(null);
    setTemplateComparisonOpen(true);
  };

  const compareSavedTemplates = () => {
    if (!templateDraft || !comparisonTemplateId || templateComparisonBusy) return;
    const reqTemplateId = templateDraft.id;
    setTemplateComparisonBusy(true); setTemplateComparison(null); setError(null);
    void api.compareTemplates(reqTemplateId, comparisonTemplateId)
      .then((cmp) => { if (activeTemplateIdRef.current === reqTemplateId) setTemplateComparison(cmp); })
      .catch((caught) => { if (activeTemplateIdRef.current === reqTemplateId) setError(caught instanceof Error ? caught.message : "The saved templates could not be compared."); })
      .finally(() => setTemplateComparisonBusy(false));
  };

  const verifySavedTemplateRender = () => {
    if (!templateDraft || templateDirty || verificationBusy) return;
    const reqProfileId = profile.id;
    setVerificationBusy(true); setError(null);
    void api.verifyTemplateRender(templateDraft.id).then((verification) => {
      if (activeProfileIdRef.current === reqProfileId) {
        setTemplateVerifications((current) => ({ ...current, [verification.templateId]: verification }));
      }
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "The saved template render could not be verified."); })
      .finally(() => setVerificationBusy(false));
  };

  const restoreTemplateVersion = (revision: TemplateRevision) => {
    if (!templateDraft || templateHistoryBusy) return;
    const reqProfileId = profile.id;
    const reqTemplateId = templateDraft.id;
    setTemplateHistoryBusy(true); setTemplateHistoryMessage(null); setError(null);
    void api.restoreTemplateRevision(reqTemplateId, revision.revision).then(async (result) => {
      setLibraryTemplates((current) => current.map((item) => item.id === result.template.id ? result.template : item));
      if (activeProfileIdRef.current === reqProfileId) {
        setTemplates((current) => current.map((item) => item.id === result.template.id ? result.template : item));
        if (activeTemplateIdRef.current === reqTemplateId) {
          setTemplateDraft({ ...result.template, config: structuredClone(result.template.config) });
          setTemplateHistoryMessage(result.message);
          setRestoreRevision(null);
          const revs = await api.templateRevisions(result.template.id);
          if (activeTemplateIdRef.current === reqTemplateId) setTemplateRevisions(revs);
        }
        setTemplateVerifications((current) => { const next = { ...current }; delete next[result.template.id]; return next; });
      }
      onChanged?.();
    }).catch((caught) => { if (activeProfileIdRef.current === reqProfileId) setError(caught instanceof Error ? caught.message : "Template version could not be restored."); }).finally(() => setTemplateHistoryBusy(false));
  };

  const openTemplateRollout = () => {
    if (!templateDraft || templateBusy) return;
    const reqTemplateId = templateDraft.id;
    setRolloutOpen(true); setRolloutBusy(true); setRolloutPreview(null); setRolloutMessage(null); setError(null);
    void api.previewTemplateRollout(reqTemplateId, ["new", "reviewing", "approved"])
      .then((preview) => { if (activeTemplateIdRef.current === reqTemplateId) setRolloutPreview(preview); })
      .catch((caught) => { if (activeTemplateIdRef.current === reqTemplateId) setError(caught instanceof Error ? caught.message : "Existing clips could not be counted."); })
      .finally(() => setRolloutBusy(false));
  };

  const applyTemplateToExisting = () => {
    if (!templateDraft || rolloutBusy || !rolloutStatuses.length) return;
    setRolloutBusy(true); setError(null);
    void api.applyTemplateRollout(templateDraft.id, rolloutStatuses).then((result) => {
      setRolloutMessage(result.message ?? `Applied ${templateDraft.name} to ${result.updated ?? 0} clips.`);
      setRolloutOpen(false);
      onChanged?.();
      void api.templateUsage(profile.id).then((report) => setTemplateUsage(report.templates)).catch(() => { /* Usage is supplementary. */ });
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "The template could not be applied to existing clips.")).finally(() => setRolloutBusy(false));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!incorrect.trim() || !replacement.trim() || busy) return;
    setBusy(true); setError(null);
    void api.rememberSpelling(profile.id, incorrect, replacement).then((entry) => {
      setDictionary((current) => [...current.filter((item) => item.id !== entry.id), entry]);
      setIncorrect(""); setReplacement("");
    }).catch((caught) => setError(caught instanceof Error ? caught.message : "Correction could not be saved.")).finally(() => setBusy(false));
  };
  const remove = (entry: SpellingEntry) => {
    if (busy) return; setBusy(true); setError(null);
    void api.forgetSpelling(profile.id, entry.id).then(() => setDictionary((current) => current.filter((item) => item.id !== entry.id))).catch((caught) => setError(caught instanceof Error ? caught.message : "Correction could not be removed.")).finally(() => setBusy(false));
  };

  const templateCaptions = object(templateDraft?.config.captions);
  const templateOutput = object(templateDraft?.config.output);
  const templateLayout = object(templateDraft?.config.layout);
  const templateExport = object(templateDraft?.config.export);
  const templateLogo = object(templateDraft?.config.logo);
  const logoAsset = String(templateLogo.asset ?? "").trim();
  const logoFilename = String(templateLogo.filename ?? "").trim();
  const logoUrl = logoAsset ? String(templateLogo.url || (logoFilename ? `${API_ROOT}/brand-logos/${encodeURIComponent(logoFilename)}` : "")) : "";
  const logoX = Math.max(0, Math.min(100, Number(templateLogo.x ?? 50)));
  const logoY = Math.max(0, Math.min(100, Number(templateLogo.y ?? 14)));
  const logoWidth = Math.max(5, Math.min(80, Number(templateLogo.width ?? 22)));
  const logoOpacity = Math.max(0.1, Math.min(1, Number(templateLogo.opacity ?? 0.95)));
  const logoEnabled = Boolean(logoAsset) && (templateLogo.enabled !== false);
  const savedTemplate = templates.find((item) => item.id === templateDraft?.id);
  const savedTemplateJson = useMemo(() => (savedTemplate ? JSON.stringify(savedTemplate) : ""), [savedTemplate]);
  const templateDirty = Boolean(templateDraft && savedTemplate && JSON.stringify(templateDraft) !== savedTemplateJson);
  const savedMaxClipSeconds = typeof savedProfileConfig.max_clip_seconds === "number" ? savedProfileConfig.max_clip_seconds : null;
  const maxClipSeconds = typeof profileConfig.max_clip_seconds === "number" ? profileConfig.max_clip_seconds : null;
  const [maxClipDraft, setMaxClipDraft] = useState<string | null>(null);
  useEffect(() => { setMaxClipDraft(null); }, [profile.id, maxClipSeconds]);
  const savedAiInstructions = String(savedProfileConfig.ai_instructions ?? "");
  const aiInstructions = String(profileConfig.ai_instructions ?? "");
  const speakerChunks = profileConfig.speaker_chunks === true;
  const aiRulesDirty = maxClipSeconds !== savedMaxClipSeconds || aiInstructions !== savedAiInstructions
    || speakerChunks !== (savedProfileConfig.speaker_chunks === true);
  const anyStudioDirty = templateDirty || aiRulesDirty;
  const showDirty = aiRulesDirty || namesDirty || vocabularyDirty
    || (config.language || "en") !== (savedProfileConfig.language || "en")
    || Boolean(config.translate_to_english) !== Boolean(savedProfileConfig.translate_to_english)
    || (config.spelling || "") !== (savedProfileConfig.spelling || "")
    || Boolean(incorrect.trim() || replacement.trim());
  const switchingBusy = templateBusy || rulesBusy || busy || fontUploadBusy || logoUploadBusy || backupBusy;
  const discardStudioChanges = () => {
    if (savedTemplate) openTemplateDraft(savedTemplate);
    if (aiRulesDirty) {
      setProfileConfig((current) => ({
        ...current,
        max_clip_seconds: savedMaxClipSeconds,
        ai_instructions: savedAiInstructions,
        speaker_chunks: savedProfileConfig.speaker_chunks,
      }));
    }
  };
  const comparisonOptions = [...new Map([...templates, ...libraryTemplates, ...archivedTemplates].map((item) => [item.id, item])).values()]
    .filter((item) => item.id !== templateDraft?.id);
  const openTemplateDraft = (item: ClipTemplate) => {
    setTemplateActionMessage(null);
    setTemplateDraft({ ...item, config: structuredClone(item.config) });
    setTemplateSection("captions");
    setPendingTemplateSwitch(null);
    setPreviewLayoutOverride(null);
  };
  const switchTemplate = (item: ClipTemplate) => {
    if (item.profileId === profile.id) {
      openTemplateDraft(item);
    } else {
      setPendingTemplateSwitch(null);
      requestedTemplateId.current = item.id;
      onProfileChange?.(item.profileId);
    }
  };
  const chooseTemplate = (item: ClipTemplate) => {
    if (switchingBusy || item.id === templateDraft?.id) return;
    // Names and recurring corrections belong to the show, not the design.
    if (templateDirty || (item.profileId !== profile.id && showDirty)) setPendingTemplateSwitch(item);
    else switchTemplate(item);
  };
  const selectedRolloutCount = rolloutStatuses.reduce((total, status) => total + Number(rolloutPreview?.statusCounts[status] ?? 0), 0);
  const templateUsageById = new Map(templateUsage.map((item) => [item.templateId, item]));
  const selectedTemplateUsage = templateDraft ? templateUsageById.get(templateDraft.id) : undefined;
  const selectedTemplateVerification = templateDraft ? templateVerifications[templateDraft.id] : undefined;
  const profileNames = new Map(profiles.map((item) => [item.id, item.name]));
  const switchingShow = pendingTemplateSwitch && pendingTemplateSwitch.profileId !== profile.id;
  const brandTemplateCards = orderedBrandProfiles(profiles).flatMap((brand) => {
    const current = brand.id === profile.id;
    const options = (current ? templates : libraryTemplates).filter((item) => item.profileId === brand.id && !item.archived);
    const primary = options.find((item) => item.id === (current ? defaultTemplateId : brand.defaultTemplateId)) ?? options[0];
    return primary ? [{ profile: brand, template: primary, options: [primary, ...options.filter((item) => item.id !== primary.id)] }] : [];
  });
  const pickerGroups = onProfileChange ? brandTemplateCards : brandTemplateCards.filter((group) => group.profile.id === profile.id);
  const templateFont = String(templateCaptions.font_family ?? "Arial Black");
  const templateFontInstalled = fontCatalogue?.fonts.some((font) => font.localeCompare(templateFont, undefined, { sensitivity: "accent" }) === 0) ?? false;
  const templateFontListId = `template-fonts-${profile.id}`;
  const previewFormatKey = String(templateOutput.format ?? "portrait_9_16");
  const previewFormat = TEMPLATE_OUTPUT_PREVIEWS[previewFormatKey] ?? TEMPLATE_OUTPUT_PREVIEWS.portrait_9_16;
  const primaryLayout = String(templateLayout.mode ?? "center");
  const previewLayout = previewLayoutOverride || primaryLayout;
  const previewAnimation = String(templateCaptions.animation ?? "highlight");
  const previewUppercase = Boolean(templateCaptions.uppercase ?? false);
  const previewCaptionPosition = Math.max(8, Math.min(92, Number(templateCaptions.vertical_position ?? 76)));
  const previewFontSize = Math.max(14, Math.min(34, Number(templateCaptions.font_size ?? 74) * 0.28));
  const previewOutlineWidth = Math.max(0, Math.min(6, Number(templateCaptions.outline_width ?? 6) * 0.28));
  const previewWordsPerCard = Math.max(1, Number(templateCaptions.max_words_per_card ?? 6));
  const previewIntensity = Math.max(1, Math.min(1.5, Number(templateCaptions.animation_intensity ?? 1.1)));
  const previewCropX = Math.max(0, Math.min(1, Number(templateLayout.x ?? 0.5)));
  const previewCropY = Math.max(0, Math.min(1, Number(templateLayout.y ?? 0.5)));
  const previewZoom = Math.max(1, Math.min(5, Number(templateLayout.zoom ?? 1)));
  const previewCaptionStyle = {
    color: String(templateCaptions.primary_color ?? "#FFFFFF"),
    fontFamily: String(templateCaptions.font_family ?? "Arial Black"),
    fontSize: `${previewFontSize}px`,
    top: `${previewCaptionPosition}%`,
    textTransform: previewUppercase ? "uppercase" : "none",
    WebkitTextStroke: previewOutlineWidth > 0 ? `${previewOutlineWidth}px ${String(templateCaptions.outline_color ?? "#101319")}` : undefined,
    paintOrder: "stroke fill",
  } as CSSProperties;
  const previewSubjectStyle = {
    transform: `translate(${(0.5 - previewCropX) * 34}%, ${(0.5 - previewCropY) * 24}%) scale(${Math.min(1.42, previewZoom)})`,
  } as CSSProperties;

  const thumbByProfileId = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of candidates) {
      if (item.profileId && item.thumbnailUrl && !map.has(item.profileId)) {
        map.set(item.profileId, item.thumbnailUrl);
      }
    }
    return map;
  }, [candidates]);
  const activeThumb = thumbByProfileId.get(profile.id);

  const uploadCustomFont = async (file?: File) => {
    if (!file || fontUploadBusy) return;
    const reqTemplateId = activeTemplateIdRef.current;
    setFontUploadBusy(true); setFontUploadMessage(null); setError(null);
    try {
      const uploaded = await api.uploadFont(file);
      const catalogue = await api.fonts();
      setFontCatalogue(catalogue);
      if (typeof FontFace !== "undefined") {
        const face = new FontFace(uploaded.family, `url(${uploaded.url})`);
        await face.load();
        document.fonts.add(face);
      }
      if (reqTemplateId && activeTemplateIdRef.current === reqTemplateId) {
        updateTemplateField("captions", "font_family", uploaded.family);
        setFontUploadMessage(`${uploaded.family} uploaded and selected for this brand template.`);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The custom font could not be uploaded.");
    } finally {
      setFontUploadBusy(false);
    }
  };

  const uploadBrandLogoFile = async (file?: File) => {
    if (!file || logoUploadBusy) return;
    const reqTemplateId = activeTemplateIdRef.current;
    setLogoUploadBusy(true); setLogoUploadMessage(null); setError(null);
    try {
      const uploaded = await api.uploadBrandLogo(file);
      if (!reqTemplateId || activeTemplateIdRef.current !== reqTemplateId) return;
      setTemplateActionMessage(null);
      setTemplateDraft((current) => {
        if (!current || current.id !== reqTemplateId) return current;
        const existing = object(current.config.logo);
        return {
          ...current,
          config: {
            ...current.config,
            logo: {
              asset: uploaded.asset,
              filename: uploaded.filename,
              url: uploaded.url,
              x: typeof existing.x === "number" ? existing.x : 50,
              y: typeof existing.y === "number" ? existing.y : 14,
              width: typeof existing.width === "number" ? existing.width : 22,
              opacity: typeof existing.opacity === "number" ? existing.opacity : 0.95,
              enabled: true,
            },
          },
        };
      });
      setLogoUploadMessage("Logo added! Drag it anywhere on the preview, then click Save template.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The logo image could not be uploaded.");
    } finally {
      setLogoUploadBusy(false);
    }
  };

  const removeBrandLogo = () => {
    setLogoUploadMessage(null);
    setTemplateActionMessage(null);
    setTemplateDraft((current) => {
      if (!current) return current;
      const nextConfig = { ...current.config };
      delete nextConfig.logo;
      return { ...current, config: nextConfig };
    });
  };

  const isSplitLayout = (mode: string) => mode === "split_50_50" || mode === "top_bottom" || mode === "lotr_story" || mode === "show_stack";

  const exportFormatCards = [
    { id: "portrait_9_16", title: "9:16", sub: "TikTok · Reels", w: 18, h: 30 },
    { id: "portrait_4_5", title: "4:5", sub: "Feed post", w: 22, h: 27 },
    { id: "square_1_1", title: "1:1", sub: "Square", w: 24, h: 24 },
    { id: "landscape_16_9", title: "16:9", sub: "YouTube", w: 32, h: 18 },
  ];

  const studioLayoutLabel = (mode: string) => {
    if (mode === "center") return "Fill";
    if (mode === "background") return "Fit";
    if (mode === "split_50_50") return "Split (50/50)";
    if (mode === "three") return "Three panels";
    if (mode === "four") return "Four panels";
    return "Custom";
  };

  const standardLayoutCards = [
    { id: "center", label: "Fill", sketch: "single" },
    { id: "background", label: "Fit", sketch: "bg" },
    { id: "split_50_50", label: "Split (50/50)", sketch: "split" },
    { id: "three", label: "Three panels", sketch: "three" },
    { id: "four", label: "Four panels", sketch: "four" },
  ];

  return (
    <main className="product-page profile-setup-page brand-studio-page">
      <div className="brand-studio-shell">
        <header className="bts-header">
          <div className="bts-header-left">
            <button className="bts-back-btn" onClick={onBack} type="button"><ArrowLeft size={14} /> Back to page</button>
            <h1 className="bts-header-title">
              Your reel brands
              {(templateDirty || showDirty) && <span className="bts-dirty-dot">Unsaved</span>}
            </h1>
          </div>

          <nav aria-label="Page setup sections" className="bts-area-tabs">
            <button aria-label="Visual style" aria-pressed={setupArea === "template"} onClick={() => setSetupArea("template")} type="button"><Captions size={15} /> Visual style</button>
            <button aria-label="Names & language" aria-pressed={setupArea === "language"} onClick={() => setSetupArea("language")} type="button"><BookMarked size={15} /> Names &amp; language</button>
          </nav>

          <div className="bts-header-right">
            {setupArea === "template" && templateDraft && <>
              {anyStudioDirty && <button className="secondary-button" disabled={templateBusy} onClick={discardStudioChanges} type="button"><RefreshCcw size={13} /> Discard changes</button>}
              <button className="primary-button" disabled={templateBusy || rulesBusy || !templateDraft.name.trim()} onClick={saveTemplate} type="button">{templateBusy ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />} Save template</button>
            </>}
          </div>
        </header>

        {setupArea === "template" && <>
        {/* ---- Horizontal Visual Reel Brand Shelf ---- */}
        <section className="bts-shelf-section">
          <div className="bts-shelf-bar">
            <div className="bts-shelf-bar-left">
              <strong>Your shows</strong>
              <span className="bts-count-pill">{brandTemplateCards.length} brands</span>
            </div>
            <button className="bts-new-template-btn" disabled={!templateDraft} onClick={() => setCreateTemplateOpen(true)} type="button">
              <Plus size={14} /> New template
            </button>
          </div>
          <div className="bts-shelf-scroll">
            {brandTemplateCards.map(({ profile: brandProfile, template: item }) => {
              const itemCaptions = object(item.config.captions);
              const itemOutput = object(item.config.output);
              const itemLayout = object(item.config.layout);
              const itemLogo = object(item.config.logo);
              const itemLogoUrl = itemLogo.asset && itemLogo.enabled !== false
                ? String(itemLogo.url || (itemLogo.filename ? `${API_ROOT}/brand-logos/${encodeURIComponent(String(itemLogo.filename))}` : ""))
                : "";
              const formatKey = String(itemOutput.format ?? "portrait_9_16");
              const format = TEMPLATE_OUTPUT_PREVIEWS[formatKey] ?? TEMPLATE_OUTPUT_PREVIEWS.portrait_9_16;
              const layout = String(itemLayout.mode ?? "center");
              const isActive = brandProfile.id === profile.id && item.id === templateDraft?.id;
              const usage = templateUsageById.get(item.id);
              const verification = templateVerifications[item.id];
              const thumb = thumbByProfileId.get(brandProfile.id);
              const cardWords = Math.max(1, Number(itemCaptions.max_words_per_card ?? 6));
              const cardPos = Math.max(20, Math.min(82, Number(itemCaptions.vertical_position ?? 72)));
              const cardFontSize = Math.max(11, Math.min(18, Number(itemCaptions.font_size ?? 74) * 0.19));
              const cardOutline = Math.max(0, Math.min(3.5, Number(itemCaptions.outline_width ?? 6) * 0.16));
              const primaryCol = String(itemCaptions.primary_color ?? "#FFFFFF");
              const highlightCol = String(itemCaptions.highlight_color ?? "#FFE14A");
              const outlineCol = String(itemCaptions.outline_color ?? "#101319");
              const mediaClass = layout === "show_stack"
                ? " is-stack"
                : layout === "three"
                  ? " is-three"
                  : layout === "four"
                    ? " is-four"
                    : layout === "background"
                      ? " is-bg"
                      : isSplitLayout(layout)
                        ? " is-split"
                        : "";
              return (
                <button
                  aria-label={contentTypeBrandName(brandProfile.name)}
                  aria-pressed={isActive}
                  className={`bts-poster-card${isActive ? " active" : ""}`}
                  key={brandProfile.id}
                  disabled={switchingBusy}
                  onClick={() => chooseTemplate(item)}
                  title={`Edit the ${contentTypeBrandName(brandProfile.name)} brand`}
                  type="button"
                >
                  <span className={`bts-poster-media${mediaClass}`}>
                    {layout === "show_stack" ? (
                      <>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "50% 25%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "50% 50%", transform: "scale(1.18)" }} />}</span>
                      </>
                    ) : layout === "three" ? (
                      <>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "18% 50%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "50% 50%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "82% 50%" }} />}</span>
                      </>
                    ) : layout === "four" ? (
                      <>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "18% 30%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "82% 30%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "18% 70%" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "82% 70%" }} />}</span>
                      </>
                    ) : isSplitLayout(layout) ? (
                      <>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "18% 45%", transform: "scale(1.16)" }} />}</span>
                        <span className="bts-poster-half">{thumb && <img alt="" src={thumb} style={{ objectPosition: "82% 45%", transform: "scale(1.16)" }} />}</span>
                      </>
                    ) : layout === "background" && thumb ? (
                      <><img alt="" className="bts-bg-blur" src={thumb} /><img alt="" className="bts-bg-sharp" src={thumb} /></>
                    ) : thumb ? (
                      <img alt="" src={thumb} />
                    ) : null}
                    <span className="bts-poster-scrim" />
                    <span className="bts-poster-top-badge">
                      <span className="bts-poster-tag">{format.label}</span>
                      {isActive && <span className="bts-poster-editing">Editing</span>}
                    </span>
                    {itemLogoUrl && (
                      <img
                        alt=""
                        className="bts-poster-logo"
                        src={itemLogoUrl}
                        style={{
                          left: `${Math.max(4, Math.min(96, Number(itemLogo.x ?? 50)))}%`,
                          top: `${Math.max(4, Math.min(96, Number(itemLogo.y ?? 14)))}%`,
                          width: `${Math.max(8, Math.min(80, Number(itemLogo.width ?? 22)))}%`,
                          opacity: Math.max(0.1, Math.min(1, Number(itemLogo.opacity ?? 0.95))),
                        }}
                      />
                    )}
                    <span
                      className="bts-poster-caption"
                      style={{
                        top: `${cardPos}%`,
                        color: primaryCol,
                        fontFamily: String(itemCaptions.font_family ?? "Arial Black"),
                        fontSize: `${cardFontSize}px`,
                        textTransform: Boolean(itemCaptions.uppercase) ? "uppercase" : "none",
                        WebkitTextStroke: cardOutline > 0 ? `${cardOutline}px ${outlineCol}` : undefined,
                        paintOrder: "stroke fill",
                      }}
                    >
                      {cardWords <= 1 ? (
                        <em style={{ color: highlightCol }}>Changed</em>
                      ) : (
                        <>That <em style={{ color: highlightCol }}>changed</em></>
                      )}
                    </span>
                  </span>
                  <span className="bts-poster-foot">
                    <strong>{contentTypeBrandName(brandProfile.name)}</strong>
                    <small>{item.name}</small>
                    {(usage || verification) && (
                      <span className="bts-poster-meta">
                        {usage && <span>{usage.effectiveClipCount} clip{usage.effectiveClipCount === 1 ? "" : "s"}</span>}
                        {verification && <span className="verified"><CheckCircle2 size={10} /> Real render verified</span>}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
            <button aria-label="Create brand template with AI" className="bts-poster-card bts-poster-new bts-poster-ai" onClick={() => setAiTemplateOpen(true)} type="button">
              <span className="bts-poster-new-icon"><Sparkles size={22} /></span>
              <strong>Create with AI</strong>
              <small>From examples</small>
            </button>
            <button aria-label="Create new brand template" className="bts-poster-card bts-poster-new" disabled={!templateDraft} onClick={() => setCreateTemplateOpen(true)} type="button">
              <span className="bts-poster-new-icon"><Plus size={22} /></span>
              <strong>Create new</strong>
              <small>New show style</small>
            </button>
          </div>
        </section>

        {/* ---- Calm 2-Column Focused Studio ---- */}
        {templateDraft ? (() => {
          const flashHud = (text: string) => {
            setDragHud(text);
            if (hudTimerRef.current) window.clearTimeout(hudTimerRef.current);
            hudTimerRef.current = window.setTimeout(() => setDragHud(null), 900);
          };

          const stageSupportsCrop = !["background", "top_bottom", "lotr_story"].includes(previewLayout);
          const captureOnStage = (pointerId: number) => {
            try { stageRef.current?.setPointerCapture?.(pointerId); } catch { /* synthetic/detached pointer */ }
          };

          const handleCaptionDragStart = (event: React.PointerEvent<HTMLDivElement>) => {
            if (event.button !== 0) return;
            event.stopPropagation();
            captureOnStage(event.pointerId);
            dragModeRef.current = "caption";
            setDragMode("caption");
            setDragHud(`Height ${Math.round(previewCaptionPosition)}%`);
          };

          const handleLogoDragStart = (event: React.PointerEvent<HTMLDivElement>) => {
            if (event.button !== 0) return;
            event.stopPropagation();
            captureOnStage(event.pointerId);
            dragModeRef.current = "logo";
            setDragMode("logo");
            setDragHud(`Logo ${Math.round(logoX)}%, ${Math.round(logoY)}%`);
          };

          const handleStagePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
            if (event.button !== 0 || !stageSupportsCrop) return;
            if (dragModeRef.current === "caption" || dragModeRef.current === "logo") return;
            captureOnStage(event.pointerId);
            dragModeRef.current = "video";
            setDragMode("video");
            dragOriginRef.current = { x: event.clientX, y: event.clientY, cropX: previewCropX, cropY: previewCropY };
            setDragHud(`Pan ${Math.round(previewCropX * 100)}%, ${Math.round(previewCropY * 100)}%`);
          };

          const handleStagePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
            const activeDrag = dragModeRef.current;
            if (!activeDrag || !stageRef.current) return;
            const rect = stageRef.current.getBoundingClientRect();
            if (rect.width <= 0 || rect.height <= 0) return;
            if (activeDrag === "caption") {
              const pct = Math.round(Math.max(8, Math.min(92, ((event.clientY - rect.top) / Math.max(1, rect.height)) * 100)));
              updateTemplateField("captions", "vertical_position", pct);
              setDragHud(`Height ${pct}%`);
            } else if (activeDrag === "logo") {
              const pctX = Math.round(Math.max(4, Math.min(96, ((event.clientX - rect.left) / Math.max(1, rect.width)) * 100)));
              const pctY = Math.round(Math.max(4, Math.min(96, ((event.clientY - rect.top) / Math.max(1, rect.height)) * 100)));
              setTemplateDraft((current) => current ? {
                ...current,
                config: { ...current.config, logo: { ...object(current.config.logo), x: pctX, y: pctY } },
              } : current);
              setTemplateActionMessage(null);
              setDragHud(`Logo ${pctX}%, ${pctY}%`);
            } else if (activeDrag === "video" && dragOriginRef.current) {
              const dx = (event.clientX - dragOriginRef.current.x) / Math.max(1, rect.width);
              const dy = (event.clientY - dragOriginRef.current.y) / Math.max(1, rect.height);
              const nextX = Math.round(Math.max(0, Math.min(1, dragOriginRef.current.cropX - dx)) * 20) / 20;
              const nextY = Math.round(Math.max(0, Math.min(1, dragOriginRef.current.cropY - dy)) * 20) / 20;
              setTemplateDraft((current) => current ? {
                ...current,
                config: { ...current.config, layout: { ...object(current.config.layout), x: nextX, y: nextY } },
              } : current);
              setDragHud(`Pan ${Math.round(nextX * 100)}%, ${Math.round(nextY * 100)}%`);
            }
          };

          const handleStagePointerUp = (event?: React.PointerEvent<HTMLDivElement>) => {
            if (!dragModeRef.current) return;
            if (event && stageRef.current?.hasPointerCapture?.(event.pointerId)) {
              try { stageRef.current.releasePointerCapture(event.pointerId); } catch { /* ignore */ }
            }
            dragModeRef.current = null;
            setDragMode(null);
            dragOriginRef.current = null;
            if (hudTimerRef.current) window.clearTimeout(hudTimerRef.current);
            hudTimerRef.current = window.setTimeout(() => setDragHud(null), 600);
          };

          stageWheelHandlerRef.current = (event: WheelEvent) => {
            if (!stageSupportsCrop) return;
            event.preventDefault();
            const step = event.deltaY < 0 ? 0.1 : -0.1;
            const nextZoom = Math.round(Math.max(1, Math.min(3, previewZoom + step)) * 10) / 10;
            updateTemplateField("layout", "zoom", nextZoom);
            flashHud(`Zoom ${nextZoom.toFixed(1)}×`);
          };

          const customFontFamilies = fontCatalogue?.customFonts?.map((f) => f.family) ?? [];
          const allSystemFonts = fontCatalogue?.fonts ?? [];
          const filterQuery = fontFilterActive ? templateFont.trim().toLowerCase() : "";
          const filteredCustomFonts = customFontFamilies.filter((f) => !filterQuery || f.toLowerCase().includes(filterQuery));
          const filteredSystemFonts = allSystemFonts
            .filter((f) => !customFontFamilies.some((c) => c.toLowerCase() === f.toLowerCase()))
            .filter((f) => !filterQuery || f.toLowerCase().includes(filterQuery));

          const rawAllowed = Array.isArray(templateLayout.allowed_modes) ? (templateLayout.allowed_modes as string[]) : null;
          const customLayoutModes = new Set(["show_stack", "top_bottom", "lotr_story"]);
          const effectiveAllowed = rawAllowed && rawAllowed.length > 0
            ? Array.from(new Set([primaryLayout, ...rawAllowed]))
            : [primaryLayout];
          const detectedCustomMode = customLayoutModes.has(primaryLayout)
            ? primaryLayout
            : effectiveAllowed.find((m) => customLayoutModes.has(m)) ?? null;
          const visibleLayoutCards = detectedCustomMode
            ? [...standardLayoutCards, { id: detectedCustomMode, label: "Custom", sketch: "custom" }]
            : standardLayoutCards;

          const toggleLayoutCard = (modeId: string) => {
            setTemplateActionMessage(null);
            const currentlySelected = effectiveAllowed.includes(modeId);
            if (!currentlySelected) {
              const nextAllowed = [...effectiveAllowed, modeId];
              setPreviewLayoutOverride(modeId);
              updateTemplateField("layout", "allowed_modes", nextAllowed);
              return;
            }
            if (effectiveAllowed.length <= 1) {
              setPreviewLayoutOverride(modeId);
              return; // keep at least one layout selected
            }
            const nextAllowed = effectiveAllowed.filter((item) => item !== modeId);
            const nextPrimary = primaryLayout === modeId ? nextAllowed[0] : primaryLayout;
            setPreviewLayoutOverride(nextPrimary);
            setTemplateDraft((current) => {
              if (!current) return current;
              const curLayout = object(current.config.layout);
              return {
                ...current,
                config: {
                  ...current.config,
                  layout: { ...curLayout, mode: nextPrimary, allowed_modes: nextAllowed },
                },
              };
            });
          };

          const setPrimaryLayout = (modeId: string) => {
            setTemplateActionMessage(null);
            setPreviewLayoutOverride(modeId);
            setTemplateDraft((current) => {
              if (!current) return current;
              const curLayout = object(current.config.layout);
              const nextLayout: Record<string, unknown> = { ...curLayout, mode: modeId };
              if (Array.isArray(curLayout.allowed_modes)) {
                const nextAllowed = Array.from(new Set([modeId, ...(curLayout.allowed_modes as string[])]));
                nextLayout.allowed_modes = nextAllowed;
              }
              return { ...current, config: { ...current.config, layout: nextLayout } };
            });
          };

          return (
          <div className="bts-studio-grid">
            {/* Left: Interactive Drag-and-Edit Live Phone Preview */}
            <aside className="bts-preview-col">
              <div className="bts-phone-shell" data-format={previewFormatKey}>
                <div className="bts-phone-screen">
                  <div
                    aria-label="Live template preview"
                    className={`bts-live-stage${dragMode === "video" ? " dragging-video" : ""}`}
                    data-animation={previewAnimation}
                    data-format={previewFormatKey}
                    data-layout={previewLayout}
                    onPointerDown={handleStagePointerDown}
                    onPointerMove={handleStagePointerMove}
                    onPointerUp={handleStagePointerUp}
                    onPointerCancel={handleStagePointerUp}
                    onLostPointerCapture={handleStagePointerUp}
                    ref={stageRef}
                    role="img"
                    style={{ aspectRatio: `${previewFormat.width} / ${previewFormat.height}` }}
                  >
                    {previewLayout === "show_stack" ? (
                      <div className="bts-live-grid mode-stack">
                        <div className="bts-live-pane">
                          {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: "50% 25%" }} /> : <div className="bts-live-fallback-split" />}
                          <span className="bts-live-pane-label">Top context</span>
                        </div>
                        <div className="bts-live-pane">
                          {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: `${Math.round(previewCropX * 100)}% ${Math.round(previewCropY * 100)}%`, transform: `scale(${Math.max(1.12, Math.min(1.5, previewZoom))})` }} /> : <div className="bts-live-fallback-split" />}
                          <span className="bts-live-pane-label">Main speaker</span>
                        </div>
                      </div>
                    ) : previewLayout === "three" ? (
                      <div className="bts-live-grid mode-three">
                        {["18% 45%", "50% 45%", "82% 45%"].map((pos, i) => (
                          <div className="bts-live-pane" key={i}>
                            {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: pos, transform: "scale(1.14)" }} /> : <div className="bts-live-fallback-split" />}
                            <span className="bts-live-pane-label">Panel {i + 1}</span>
                          </div>
                        ))}
                      </div>
                    ) : previewLayout === "four" ? (
                      <div className="bts-live-grid mode-four">
                        {["18% 30%", "82% 30%", "18% 72%", "82% 72%"].map((pos, i) => (
                          <div className="bts-live-pane" key={i}>
                            {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: pos, transform: "scale(1.14)" }} /> : <div className="bts-live-fallback-split" />}
                            <span className="bts-live-pane-label">{i + 1}</span>
                          </div>
                        ))}
                      </div>
                    ) : isSplitLayout(previewLayout) ? (
                      <div className="bts-live-grid mode-split">
                        <div className="bts-live-pane">
                          {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: "18% 45%", transform: "scale(1.18)" }} /> : <div className="bts-live-fallback-split" />}
                          <span className="bts-live-pane-label">{previewLayout === "lotr_story" ? "Extras" : "Speaker 1"}</span>
                        </div>
                        <div className="bts-live-pane">
                          {activeThumb ? <img alt="" src={activeThumb} style={{ objectPosition: "82% 45%", transform: "scale(1.18)" }} /> : <div className="bts-live-fallback-split" />}
                          <span className="bts-live-pane-label">{previewLayout === "lotr_story" ? "Movie" : "Speaker 2"}</span>
                        </div>
                      </div>
                    ) : previewLayout === "background" && activeThumb ? (
                      <>
                        <img alt="" className="bts-live-media-blur" src={activeThumb} />
                        <img alt="" className="bts-live-media-wide" src={activeThumb} />
                      </>
                    ) : activeThumb ? (
                      <img alt="" className="bts-live-media" src={activeThumb} style={previewSubjectStyle} />
                    ) : null}

                    <div className="bts-live-scrim" />

                    {dragMode === "caption" && <div aria-hidden="true" className="bts-drag-guide" style={{ top: `${previewCaptionPosition}%` }} />}
                    {dragMode === "logo" && (
                      <>
                        <div aria-hidden="true" className="bts-drag-guide" style={{ top: `${logoY}%` }} />
                        <div aria-hidden="true" className="bts-drag-guide-v" style={{ left: `${logoX}%` }} />
                      </>
                    )}
                    {dragHud && <div aria-hidden="true" className="bts-drag-hud">{dragHud}</div>}

                    {logoEnabled && logoUrl && (
                      <div
                        aria-label="Drag brand logo position"
                        className={`bts-live-logo${dragMode === "logo" ? " dragging" : ""}`}
                        onPointerDown={handleLogoDragStart}
                        style={{ left: `${logoX}%`, top: `${logoY}%`, width: `${logoWidth}%`, opacity: logoOpacity }}
                        title="Drag anywhere to move logo"
                      >
                        <img alt="Brand logo" draggable={false} src={logoUrl} />
                      </div>
                    )}

                    {showSocialChrome && (
                      <div aria-hidden="true" className="bts-social-chrome">
                        <div className="bts-social-top"><span>Following · For You</span></div>
                        <div className="bts-social-right-zone"><span /><span /><span /><span /></div>
                        <div className="bts-social-bottom-zone">
                          <div className="bts-social-bottom"><i /><b /><small /></div>
                          <span className="bts-social-disc" />
                        </div>
                      </div>
                    )}

                    <LiveCaptionWords
                      animation={previewAnimation}
                      dragging={dragMode === "caption"}
                      durationMs={Number(templateCaptions.animation_duration_ms ?? 180)}
                      highlightColor={String(templateCaptions.highlight_color ?? "#FFE14A")}
                      intensity={previewIntensity}
                      onDragStart={handleCaptionDragStart}
                      style={previewCaptionStyle}
                      wordsPerCard={previewWordsPerCard}
                    />
                  </div>
                </div>
              </div>

              <div className="bts-preview-toolbar">
                <button
                  className={`bts-ghost-pill${showSocialChrome ? " active" : ""}`}
                  onClick={() => setShowSocialChrome((current) => !current)}
                  title="Preview TikTok / Reels UI safe zones"
                  type="button"
                >
                  <Sparkles size={12} /> Safe zones
                </button>
                {!selectedTemplateVerification && (
                  <button
                    className="bts-ghost-pill"
                    disabled={templateBusy || verificationBusy || templateDirty}
                    onClick={verifySavedTemplateRender}
                    title={templateDirty ? "Save or discard this draft before testing the real render" : "Render this saved template against managed synthetic media through FFmpeg"}
                    type="button"
                  >
                    {verificationBusy ? <LoaderCircle className="spin" size={12} /> : <Film size={12} />} Test real render
                  </button>
                )}
              </div>
              <div className="bts-preview-caption-meta">
                <span>{previewFormat.label} · {Number(templateOutput.fps ?? 30)} fps</span>
                {" · "}
                <span>{previewAnimation === "none" ? "Static" : `Word ${previewAnimation}`}</span>
              </div>
              <span className="bts-drag-hint">Drag logo or captions · Drag video to pan · Scroll to zoom</span>
            </aside>

            {/* Right: Calm Minimal Inspector */}
            <section className="bts-editor-col">
              <div className="bts-editor-panel">
                <div className="bts-editor-head">
                  <label className="bts-name-input-wrap">
                    <span>Template name</span>
                    <input aria-label="Template name" maxLength={100} onChange={(event) => { setTemplateActionMessage(null); setTemplateDraft({ ...templateDraft, name: event.target.value }); }} value={templateDraft.name} />
                  </label>
                  <div className="bts-head-actions">
                    {templateDraft.id !== defaultTemplateId ? (
                      <button className="secondary-button" disabled={templateBusy || templateDirty} onClick={makeDefaultTemplate} title={templateDirty ? "Save or discard this draft before using its saved version for new clips" : "Use this saved template for future clips"} type="button">Use for new clips</button>
                    ) : (
                      <span className="bts-default-pill"><CheckCircle2 size={13} /> Default for new clips</span>
                    )}
                    <button className="secondary-button" disabled={templateBusy || templateDirty} onClick={openTemplateRollout} title={templateDirty ? "Save this template before applying it" : "Create reversible timeline revisions for existing clips"} type="button"><Layers3 size={13} /> Apply to existing clips</button>
                    <details className="template-more-actions"><summary aria-label="More template actions"><Settings2 size={14} /> More</summary><div>
                      {templates.length > 1 && <label><span>Older saved designs</span><select aria-label="Older saved templates" disabled={templateBusy || templateDirty} onChange={(event) => { const selected = templates.find((item) => item.id === event.target.value); if (selected) openTemplateDraft(selected); }} value={templateDraft.id}>{templates.map((item) => <option key={item.id} value={item.id}>{item.name}{item.id === defaultTemplateId ? " · Current brand" : ""}</option>)}</select></label>}
                      <button className="secondary-button" disabled={templateBusy || templateDirty} onClick={duplicateTemplate} title={templateDirty ? "Save or discard this draft before making an independent copy" : "Create an independent template for experimenting safely"} type="button"><Copy size={14} /> Duplicate</button>
                      <button className="secondary-button" disabled={templateBusy || templateDirty || !comparisonOptions.length} onClick={openTemplateComparison} title={templateDirty ? "Save or discard the draft before comparing it" : comparisonOptions.length ? "Compare complete saved template settings" : "Create or copy another template to compare"} type="button"><ArrowRight size={14} /> Compare</button>
                      <button className="secondary-button" disabled={templateBusy || templateDirty} onClick={openTemplateHistory} title={templateDirty ? "Save or discard the draft before opening history" : "Inspect and restore saved template versions"} type="button"><Clock3 size={14} /> History</button>
                      <button className="secondary-button" disabled={templateBusy || backupBusy || templateDirty} onClick={() => backupSavedTemplate(templateDraft)} title={templateDirty ? "Save or discard the draft before backing it up" : "Back up this template and its complete version history"} type="button">{backupBusy ? <LoaderCircle className="spin" size={14} /> : <HardDriveDownload size={14} />} Back up</button>
                      {templateDraft.id !== defaultTemplateId && templates.length > 1 && <button className="secondary-button template-archive-button" disabled={templateBusy || templateDirty} onClick={() => setArchiveCandidate(templateDraft)} title={templateDirty ? "Save or discard this draft before archiving" : "Hide this template without deleting history or clip references"} type="button"><Archive size={14} /> Archive</button>}
                    </div></details>
                  </div>
                </div>

                {templateDirty && <p className="template-rollout-hint" style={{ margin: 0 }}>Save or discard this draft before duplicating it, changing the default, or using saved-only actions.</p>}

                <nav aria-label="Template settings sections" className="bts-underline-tabs">
                  <button aria-label="Captions settings" aria-pressed={templateSection === "captions"} onClick={() => setTemplateSection("captions")} type="button">
                    Captions <small>{templateFont}</small>
                  </button>
                  <button aria-label="Frame settings" aria-pressed={templateSection === "frame"} onClick={() => setTemplateSection("frame")} type="button">
                    Frame <small>{previewFormat.label} · {effectiveAllowed.length > 1 ? `${effectiveAllowed.length} layouts` : studioLayoutLabel(primaryLayout)}</small>
                  </button>
                  <button aria-label="Logo settings" aria-pressed={templateSection === "logo"} onClick={() => setTemplateSection("logo")} type="button">
                    Logo <small>{logoAsset ? (logoEnabled ? `${Math.round(logoWidth)}%` : "Hidden") : "None"}</small>
                  </button>
                  <button aria-label="AI clipping settings" aria-pressed={templateSection === "ai"} className="bts-tab-ai" onClick={() => setTemplateSection("ai")} type="button">
                    <Sparkles size={13} /> AI clipping <small>{maxClipSeconds ? `Max ${maxClipSeconds}s` : aiInstructions.trim() ? "Custom" : "Auto"}</small>
                  </button>
                  <button aria-label="Export settings" aria-pressed={templateSection === "export"} onClick={() => setTemplateSection("export")} type="button">
                    Export <small>{Number(templateOutput.fps ?? 30)} fps</small>
                  </button>
                </nav>

                <div className="bts-sections" data-active-section={templateSection}>
                  {/* ---- CAPTIONS (Clean 5 essentials + collapsed Advanced) ---- */}
                  <div className="bts-row" data-setting-section="captions">
                    <div className="bts-row-label">
                      <span>Font {allSystemFonts.length ? <small>({allSystemFonts.length} available)</small> : null}</span>
                      {fontCatalogue && <span className={`bts-font-status ${templateFontInstalled ? "available" : "unavailable"}`}>{templateFontInstalled ? "Installed locally" : "Not found in Windows fonts — FFmpeg may substitute it"}</span>}
                    </div>
                    <div className="bts-font-line">
                      <div className="bts-font-combobox" ref={fontBoxRef}>
                        <input
                          aria-label="Template font"
                          className="bts-input"
                          list={templateFontListId}
                          maxLength={100}
                          onChange={(event) => {
                            updateTemplateField("captions", "font_family", event.target.value);
                            setFontFilterActive(true);
                            setFontMenuOpen(true);
                          }}
                          onFocus={() => {
                            setFontFilterActive(false);
                            setFontMenuOpen(true);
                          }}
                          value={templateFont}
                        />
                        <button
                          aria-label="Browse all fonts"
                          className="bts-font-chevron"
                          onClick={() => {
                            setFontFilterActive(false);
                            setFontMenuOpen((open) => !open);
                          }}
                          type="button"
                        >
                          <ChevronDown size={15} />
                        </button>
                        <datalist id={templateFontListId}>{allSystemFonts.map((font) => <option key={font} value={font} />)}</datalist>
                        {fontMenuOpen && (filteredCustomFonts.length > 0 || filteredSystemFonts.length > 0) && (
                          <div className="bts-font-menu" role="listbox" aria-label="Available fonts">
                            {filteredCustomFonts.length > 0 && <>
                              <span className="bts-font-menu-label">Custom uploaded fonts</span>
                              {filteredCustomFonts.map((font) => (
                                <button
                                  className={`bts-font-option${templateFont.toLowerCase() === font.toLowerCase() ? " active" : ""}`}
                                  key={`custom-${font}`}
                                  onClick={() => {
                                    updateTemplateField("captions", "font_family", font);
                                    setFontMenuOpen(false);
                                    setFontFilterActive(false);
                                  }}
                                  style={{ fontFamily: font }}
                                  type="button"
                                >
                                  <span>{font}</span><small>Custom</small>
                                </button>
                              ))}
                            </>}
                            {filteredSystemFonts.length > 0 && <>
                              <span className="bts-font-menu-label">Installed fonts ({filteredSystemFonts.length})</span>
                              {filteredSystemFonts.slice(0, 120).map((font) => (
                                <button
                                  className={`bts-font-option${templateFont.toLowerCase() === font.toLowerCase() ? " active" : ""}`}
                                  key={font}
                                  onClick={() => {
                                    updateTemplateField("captions", "font_family", font);
                                    setFontMenuOpen(false);
                                    setFontFilterActive(false);
                                  }}
                                  style={{ fontFamily: font }}
                                  type="button"
                                >
                                  <span>{font}</span>
                                </button>
                              ))}
                            </>}
                          </div>
                        )}
                      </div>
                      <label className="secondary-button bts-upload-btn">
                        <Upload size={13} /> {fontUploadBusy ? "Uploading…" : "Upload font"}
                        <input accept=".ttf,.otf,font/ttf,font/otf" aria-label="Upload custom font" disabled={fontUploadBusy} onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; void uploadCustomFont(file); }} type="file" />
                      </label>
                    </div>
                    {Boolean(fontCatalogue?.customFonts?.length) && (
                      <div className="bts-custom-fonts">
                        {fontCatalogue!.customFonts!.map((font) => (
                          <button key={font.id} onClick={() => updateTemplateField("captions", "font_family", font.family)} type="button">{font.family}</button>
                        ))}
                      </div>
                    )}
                    {fontUploadMessage && <small className="bts-font-status available" role="status">{fontUploadMessage}</small>}
                  </div>

                  <div className="bts-row" data-setting-section="captions">
                    <div className="bts-row-label"><span>Colours</span></div>
                    <div className="bts-colors-row">
                      <label className="bts-color-pill">
                        <input aria-label="Template text colour" onChange={(event) => updateTemplateField("captions", "primary_color", event.target.value)} type="color" value={String(templateCaptions.primary_color ?? "#FFFFFF")} />
                        <div><span>Text</span><code>{String(templateCaptions.primary_color ?? "#FFFFFF")}</code></div>
                      </label>
                      <label className="bts-color-pill">
                        <input aria-label="Template highlight colour" onChange={(event) => updateTemplateField("captions", "highlight_color", event.target.value)} type="color" value={String(templateCaptions.highlight_color ?? "#FFE14A")} />
                        <div><span>Highlight</span><code>{String(templateCaptions.highlight_color ?? "#FFE14A")}</code></div>
                      </label>
                      <label className="bts-color-pill">
                        <input aria-label="Template outline colour" onChange={(event) => updateTemplateField("captions", "outline_color", event.target.value)} type="color" value={String(templateCaptions.outline_color ?? "#101319")} />
                        <div><span>Outline</span><code>{String(templateCaptions.outline_color ?? "#101319")}</code></div>
                      </label>
                    </div>
                  </div>

                  <div className="bts-row" data-setting-section="captions">
                    <div className="bts-row-label"><span>Animation</span></div>
                    <select aria-label="Subtitle animation" className="bts-sr-only" onChange={(event) => updateTemplateField("captions", "animation", event.target.value)} value={String(templateCaptions.animation ?? "highlight")}>
                      <option value="none">Static</option>
                      <option value="highlight">Word highlight</option>
                      <option value="pop">Word pop</option>
                      <option value="fade">Word fade</option>
                      <option value="slide_left">Slide left</option>
                    </select>
                    <div className="bts-segment-bar">
                      {[
                        { id: "none", label: "Static" },
                        { id: "highlight", label: "Highlight" },
                        { id: "pop", label: "Pop" },
                        { id: "fade", label: "Fade" },
                        { id: "slide_left", label: "Slide" },
                      ].map((opt) => (
                        <button
                          className={previewAnimation === opt.id ? "active" : ""}
                          key={opt.id}
                          onClick={() => updateTemplateField("captions", "animation", opt.id)}
                          type="button"
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="bts-two-col" data-setting-section="captions">
                    <div className="bts-slider-item">
                      <div className="bts-slider-head">
                        <span>Font size</span>
                        <input aria-label="Template font size" className="bts-num-box" max={160} min={16} onChange={(event) => updateTemplateField("captions", "font_size", Number(event.target.value))} type="number" value={Number(templateCaptions.font_size ?? 74)} />
                      </div>
                      <input className="bts-range" max={140} min={24} onChange={(event) => updateTemplateField("captions", "font_size", Number(event.target.value))} type="range" value={Number(templateCaptions.font_size ?? 74)} />
                    </div>
                    <div className="bts-slider-item">
                      <div className="bts-slider-head">
                        <span>Height (%)</span>
                        <input aria-label="Caption vertical position" className="bts-num-box" max={100} min={0} onChange={(event) => updateTemplateField("captions", "vertical_position", Number(event.target.value))} type="number" value={Number(templateCaptions.vertical_position ?? 76)} />
                      </div>
                      <input className="bts-range" max={92} min={10} onChange={(event) => updateTemplateField("captions", "vertical_position", Number(event.target.value))} type="range" value={Number(templateCaptions.vertical_position ?? 76)} />
                    </div>
                  </div>

                  <div className="bts-two-col" data-setting-section="captions">
                    <div className="bts-slider-item">
                      <div className="bts-slider-head">
                        <span>Words per card</span>
                        <input aria-label="Words per caption card" className="bts-num-box" max={12} min={1} onChange={(event) => updateTemplateField("captions", "max_words_per_card", Number(event.target.value))} type="number" value={Number(templateCaptions.max_words_per_card ?? 6)} />
                      </div>
                      <input className="bts-range" max={10} min={1} onChange={(event) => updateTemplateField("captions", "max_words_per_card", Number(event.target.value))} type="range" value={Number(templateCaptions.max_words_per_card ?? 6)} />
                    </div>
                    <label className="bts-toggle-card">
                      <span>Uppercase captions</span>
                      <input aria-label="Uppercase captions" checked={Boolean(templateCaptions.uppercase ?? false)} onChange={(event) => updateTemplateField("captions", "uppercase", event.target.checked)} type="checkbox" />
                    </label>
                  </div>

                  <details className="bts-advanced" data-setting-section="captions">
                    <summary>Fine-tune outline &amp; timing <ChevronDown size={14} /></summary>
                    <div className="bts-advanced-body">
                      <div className="bts-two-col">
                        <div className="bts-slider-item">
                          <div className="bts-slider-head">
                            <span>Outline width</span>
                            <input aria-label="Caption outline width" className="bts-num-box" max={20} min={0} onChange={(event) => { if (event.target.value === "") return; const v = Number(event.target.value); if (Number.isFinite(v)) updateTemplateField("captions", "outline_width", v); }} type="number" value={Number(templateCaptions.outline_width ?? 6)} />
                          </div>
                          <input className="bts-range" max={20} min={0} onChange={(event) => updateTemplateField("captions", "outline_width", Number(event.target.value))} type="range" value={Number(templateCaptions.outline_width ?? 6)} />
                        </div>
                        <div className="bts-slider-item">
                          <div className="bts-slider-head">
                            <span>Animation speed (ms)</span>
                            <input aria-label="Subtitle animation duration" className="bts-num-box" max={1000} min={0} onChange={(event) => { if (event.target.value === "") return; const v = Number(event.target.value); if (Number.isFinite(v)) updateTemplateField("captions", "animation_duration_ms", v); }} type="number" value={Number(templateCaptions.animation_duration_ms ?? 120)} />
                          </div>
                          <input className="bts-range" max={800} min={40} onChange={(event) => updateTemplateField("captions", "animation_duration_ms", Number(event.target.value))} step={10} type="range" value={Number(templateCaptions.animation_duration_ms ?? 120)} />
                        </div>
                      </div>
                      <div className="bts-slider-item" style={{ maxWidth: 280 }}>
                        <div className="bts-slider-head">
                          <span>Animation intensity</span>
                          <input aria-label="Subtitle animation intensity" className="bts-num-box" max={1.5} min={1} onChange={(event) => { if (event.target.value === "") return; const v = Number(event.target.value); if (Number.isFinite(v)) updateTemplateField("captions", "animation_intensity", v); }} step={0.01} type="number" value={Number(templateCaptions.animation_intensity ?? 1.1)} />
                        </div>
                        <input className="bts-range" max={1.5} min={1} onChange={(event) => updateTemplateField("captions", "animation_intensity", Number(event.target.value))} step={0.02} type="range" value={Number(templateCaptions.animation_intensity ?? 1.1)} />
                      </div>
                    </div>
                  </details>

                  {/* ---- FRAME ---- */}
                  <div className="bts-row" data-setting-section="frame">
                    <div className="bts-row-label"><span>Screen format</span></div>
                    <select aria-label="Screen format" className="bts-sr-only" onChange={(event) => updateTemplateOutputFormatOrResolution(event.target.value, resolutionTierFromOutput(templateOutput))} value={String(templateOutput.format ?? "portrait_9_16")}>
                      <option value="portrait_9_16">Vertical 9:16 · 1080×1920</option>
                      <option value="portrait_4_5">Portrait 4:5 · 1080×1350</option>
                      <option value="square_1_1">Square 1:1 · 1080×1080</option>
                      <option value="landscape_16_9">Landscape 16:9 · 1920×1080</option>
                    </select>
                    <div className="bts-ratio-row">
                      {exportFormatCards.map((card) => (
                        <button
                          className={`bts-ratio-tile${previewFormatKey === card.id ? " active" : ""}`}
                          key={card.id}
                          onClick={() => updateTemplateOutputFormatOrResolution(card.id, resolutionTierFromOutput(templateOutput))}
                          type="button"
                        >
                          <span className="bts-ratio-box" style={{ width: card.w, height: card.h }} />
                          <strong>{card.title}</strong>
                          <small>{card.sub}</small>
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="bts-row" data-setting-section="frame">
                    <div className="bts-row-label">
                      <span>Video layouts</span>
                      <small>Select all layouts allowed for AI editing</small>
                    </div>
                    <select aria-label="Template video layout" className="bts-sr-only" onChange={(event) => setPrimaryLayout(event.target.value)} value={primaryLayout}>
                      <option value="center">Fill</option>
                      <option value="background">Fit</option>
                      <option value="split_50_50">Split (50/50)</option>
                      <option value="three">Three panels</option>
                      <option value="four">Four panels</option>
                      <option value="show_stack">Custom (Show stack)</option>
                      <option value="top_bottom">Custom (Top / bottom)</option>
                      <option value="lotr_story">Custom (Story)</option>
                    </select>
                    <div className="bts-layout-row">
                      {visibleLayoutCards.map((card) => {
                        const selected = effectiveAllowed.includes(card.id);
                        return (
                          <button
                            aria-pressed={selected}
                            className={`bts-layout-tile${selected ? " active" : ""}`}
                            key={card.id}
                            onClick={() => toggleLayoutCard(card.id)}
                            type="button"
                          >
                            {selected && <span aria-hidden="true" className="bts-layout-check"><CheckCircle2 size={12} /></span>}
                            <span className={`bts-layout-sketch ${card.sketch}`}>
                              <i />
                              {(card.sketch === "split" || card.sketch === "custom") && <i />}
                              {card.sketch === "three" && <><i /><i /></>}
                              {card.sketch === "four" && <><i /><i /><i /></>}
                            </span>
                            <span>{card.label}</span>
                          </button>
                        );
                      })}
                    </div>
                    <div className="bts-selected-layouts">
                      <span className="bts-selected-layouts-label">Allowed ({effectiveAllowed.length}):</span>
                      <div className="bts-selected-layouts-pills">
                        {effectiveAllowed.map((modeId) => {
                          const isDefault = modeId === primaryLayout;
                          return (
                            <button
                              className={`bts-selected-pill${isDefault ? " is-default" : ""}`}
                              key={modeId}
                              onClick={() => setPrimaryLayout(modeId)}
                              title={isDefault ? "Default layout for new clips" : "Click to set as default layout and preview"}
                              type="button"
                            >
                              <span>{studioLayoutLabel(modeId)}</span>
                              {isDefault && <small>Default</small>}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                    <span className="bts-field-help">AI only uses your selected layouts — it will never split or stack a frame unless selected above.{effectiveAllowed.length > 1 ? " Click a pill to switch the default." : ""}</span>
                  </div>

                  <details className="bts-advanced" data-setting-section="frame">
                    <summary>Fine-tune crop &amp; zoom <ChevronDown size={14} /></summary>
                    <div className="bts-advanced-body">
                      <div className="bts-two-col">
                        <div className="bts-slider-item">
                          <div className="bts-slider-head">
                            <span>Horizontal crop</span>
                            <input aria-label="Template horizontal crop" className="bts-num-box" max={1} min={0} onChange={(event) => { if (event.target.value === "") return; const v = Number(event.target.value); if (Number.isFinite(v)) updateTemplateField("layout", "x", v); }} step={0.05} type="number" value={Number(templateLayout.x ?? 0.5)} />
                          </div>
                          <input className="bts-range" max={1} min={0} onChange={(event) => updateTemplateField("layout", "x", Number(event.target.value))} step={0.05} type="range" value={Number(templateLayout.x ?? 0.5)} />
                        </div>
                        <div className="bts-slider-item">
                          <div className="bts-slider-head">
                            <span>Vertical crop</span>
                            <input aria-label="Template vertical crop" className="bts-num-box" max={1} min={0} onChange={(event) => { if (event.target.value === "") return; const v = Number(event.target.value); if (Number.isFinite(v)) updateTemplateField("layout", "y", v); }} step={0.05} type="number" value={Number(templateLayout.y ?? 0.5)} />
                          </div>
                          <input className="bts-range" max={1} min={0} onChange={(event) => updateTemplateField("layout", "y", Number(event.target.value))} step={0.05} type="range" value={Number(templateLayout.y ?? 0.5)} />
                        </div>
                      </div>
                      <div className="bts-slider-item" style={{ maxWidth: 280 }}>
                        <div className="bts-slider-head">
                          <span>Default zoom</span>
                          <input aria-label="Template default zoom" className="bts-num-box" max={5} min={1} onChange={(event) => updateTemplateField("layout", "zoom", Number(event.target.value))} step={0.1} type="number" value={Number(templateLayout.zoom ?? 1)} />
                        </div>
                        <input className="bts-range" max={3} min={1} onChange={(event) => updateTemplateField("layout", "zoom", Number(event.target.value))} step={0.05} type="range" value={Number(templateLayout.zoom ?? 1)} />
                      </div>
                    </div>
                  </details>

                  {/* ---- LOGO ---- */}
                  <div className="bts-row" data-setting-section="logo">
                    {!logoAsset ? (
                      <label className="bts-logo-dropzone">
                        <span className="bts-logo-dropzone-icon"><Upload size={20} /></span>
                        <strong>{logoUploadBusy ? "Uploading logo…" : "Upload a brand logo"}</strong>
                        <small>PNG (transparent works best), JPG, or WebP. Added automatically to every clip made with this template — drag it anywhere on the preview.</small>
                        <input
                          accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
                          aria-label="Upload brand logo"
                          disabled={logoUploadBusy}
                          onChange={(event) => {
                            const file = event.target.files?.[0];
                            event.target.value = "";
                            void uploadBrandLogoFile(file);
                          }}
                          type="file"
                        />
                      </label>
                    ) : (
                      <>
                        <div className="bts-logo-card">
                          <div className="bts-logo-card-left">
                            <span className="bts-logo-thumb">{logoUrl && <img alt="Uploaded brand logo" src={logoUrl} />}</span>
                            <div className="bts-logo-card-info">
                              <strong>Brand logo active</strong>
                              <small>{logoFilename || "Uploaded image"} · Drag on preview to reposition</small>
                            </div>
                          </div>
                          <div className="bts-logo-card-actions">
                            <label className="secondary-button bts-upload-btn">
                              <Upload size={13} /> {logoUploadBusy ? "Uploading…" : "Replace"}
                              <input
                                accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
                                aria-label="Replace brand logo"
                                disabled={logoUploadBusy}
                                onChange={(event) => {
                                  const file = event.target.files?.[0];
                                  event.target.value = "";
                                  void uploadBrandLogoFile(file);
                                }}
                                type="file"
                              />
                            </label>
                            <button aria-label="Remove brand logo" className="secondary-button" onClick={removeBrandLogo} type="button">
                              <Trash2 size={13} /> Remove
                            </button>
                          </div>
                        </div>

                        <label className="bts-toggle-card">
                          <span>Show logo on every clip</span>
                          <input
                            aria-label="Show logo on clips"
                            checked={logoEnabled}
                            onChange={(event) => updateTemplateField("logo", "enabled", event.target.checked)}
                            type="checkbox"
                          />
                        </label>

                        <div className="bts-two-col">
                          <div className="bts-slider-item">
                            <div className="bts-slider-head">
                              <span>Size (% width)</span>
                              <input
                                aria-label="Logo width percent"
                                className="bts-num-box"
                                max={80}
                                min={5}
                                onChange={(event) => updateTemplateField("logo", "width", Math.max(5, Math.min(80, Number(event.target.value) || 22)))}
                                type="number"
                                value={Math.round(logoWidth)}
                              />
                            </div>
                            <input
                              className="bts-range"
                              max={65}
                              min={6}
                              onChange={(event) => updateTemplateField("logo", "width", Number(event.target.value))}
                              type="range"
                              value={Math.round(logoWidth)}
                            />
                          </div>
                          <div className="bts-slider-item">
                            <div className="bts-slider-head">
                              <span>Opacity (%)</span>
                              <input
                                aria-label="Logo opacity percent"
                                className="bts-num-box"
                                max={100}
                                min={10}
                                onChange={(event) => updateTemplateField("logo", "opacity", Math.max(0.1, Math.min(1, (Number(event.target.value) || 95) / 100)))}
                                type="number"
                                value={Math.round(logoOpacity * 100)}
                              />
                            </div>
                            <input
                              className="bts-range"
                              max={100}
                              min={10}
                              onChange={(event) => updateTemplateField("logo", "opacity", Number(event.target.value) / 100)}
                              type="range"
                              value={Math.round(logoOpacity * 100)}
                            />
                          </div>
                        </div>

                        <div className="bts-row">
                          <div className="bts-row-label">
                            <span>Quick snap position</span>
                            <small>X {Math.round(logoX)}% · Y {Math.round(logoY)}%</small>
                          </div>
                          <div className="bts-chip-row">
                            {[
                              { label: "Top left", x: 18, y: 14 },
                              { label: "Top centre", x: 50, y: 14 },
                              { label: "Top right", x: 82, y: 14 },
                              { label: "Bottom left", x: 18, y: 72 },
                              { label: "Bottom right", x: 82, y: 72 },
                            ].map((preset) => (
                              <button
                                className={`bts-chip${Math.abs(logoX - preset.x) <= 2 && Math.abs(logoY - preset.y) <= 2 ? " active" : ""}`}
                                key={preset.label}
                                onClick={() => {
                                  setTemplateActionMessage(null);
                                  setTemplateDraft((current) => current ? {
                                    ...current,
                                    config: { ...current.config, logo: { ...object(current.config.logo), x: preset.x, y: preset.y } },
                                  } : current);
                                }}
                                type="button"
                              >
                                {preset.label}
                              </button>
                            ))}
                          </div>
                          <span className="bts-field-help">Drag the logo directly on the phone preview to fine-tune its exact spot. Use <strong>Apply to existing clips</strong> after saving if you want it added to older clips too.</span>
                        </div>
                      </>
                    )}
                    {logoUploadMessage && <small className="bts-font-status available" role="status">{logoUploadMessage}</small>}
                  </div>

                  {/* ---- AI CLIPPING ---- */}
                  <div className="bts-ai-master-card" data-setting-section="ai">
                    <span className="bts-ai-master-icon"><Sparkles size={16} /></span>
                    <div className="bts-ai-master-copy">
                      <div className="bts-ai-master-head">
                        <strong>Built-in Auto Clip brain</strong>
                        <span className="bts-ai-master-badge">Always active</span>
                      </div>
                      <p>Automatically pulls as many viral, funny, exciting, or standout standalone clips as it can from each episode, with a strong opening hook and clean payoff. Clip length adapts naturally to each moment.</p>
                    </div>
                  </div>

                  <div className="bts-row" data-setting-section="ai">
                    <div className="bts-row-label">
                      <span>Maximum clip length</span>
                      <small>{maxClipSeconds ? `${maxClipSeconds} seconds max` : "Auto (no cap)"}</small>
                    </div>
                    <div className="bts-ai-max-row">
                      <div className="bts-chip-row">
                        {[
                          { label: "Auto (no cap)", value: null },
                          { label: "60s (Shorts)", value: 60 },
                          { label: "90s", value: 90 },
                          { label: "2 min", value: 120 },
                          { label: "3 min", value: 180 },
                        ].map((preset) => (
                          <button
                            className={`bts-chip${maxClipSeconds === preset.value ? " active" : ""}`}
                            key={preset.label}
                            onClick={() => updateAiField("max_clip_seconds", preset.value)}
                            type="button"
                          >
                            {preset.label}
                          </button>
                        ))}
                      </div>
                      <label className="bts-ai-custom-sec">
                        <span>Custom</span>
                        <input
                          aria-label="Maximum clip seconds"
                          max={900}
                          min={10}
                          onBlur={() => {
                            if (maxClipDraft === null) return;
                            const raw = maxClipDraft.trim();
                            setMaxClipDraft(null);
                            if (!raw) {
                              updateAiField("max_clip_seconds", null);
                              return;
                            }
                            const parsed = Number(raw);
                            if (Number.isFinite(parsed)) {
                              updateAiField("max_clip_seconds", Math.max(10, Math.min(900, Math.round(parsed))));
                            }
                          }}
                          onChange={(event) => {
                            const raw = event.target.value;
                            setMaxClipDraft(raw);
                            const trimmed = raw.trim();
                            if (!trimmed) {
                              updateAiField("max_clip_seconds", null);
                              return;
                            }
                            const parsed = Number(trimmed);
                            if (Number.isFinite(parsed) && parsed >= 10 && parsed <= 900) {
                              updateAiField("max_clip_seconds", Math.round(parsed));
                            }
                          }}
                          placeholder="Auto"
                          type="number"
                          value={maxClipDraft ?? (maxClipSeconds ?? "")}
                        />
                        <span>sec</span>
                      </label>
                    </div>
                    <span className="bts-field-help">No minimum length — punchy short moments stay naturally short; AI just won&apos;t go past this cap.</span>
                  </div>

                  <div className="bts-row" data-setting-section="ai">
                    <label className="bts-toggle-card">
                      <span>Split shots when speakers change</span>
                      <input checked={speakerChunks} onChange={(event) => updateAiField("speaker_chunks", event.target.checked)} type="checkbox" />
                    </label>
                    <span className="bts-field-help">For interviews and podcasts. Auto Clip and Auto Reframe can add editable camera scenes when a different person starts talking, even in one continuous shot.</span>
                  </div>

                  <div className="bts-row" data-setting-section="ai">
                    <div className="bts-row-label">
                      <span>Custom AI instructions</span>
                      <small>Optional — leave blank for automatic</small>
                    </div>
                    <textarea
                      aria-label="Custom AI clipping instructions"
                      className="bts-textarea"
                      maxLength={4000}
                      onChange={(event) => updateAiField("ai_instructions", event.target.value)}
                      placeholder={'Optional — leave blank to let Auto Clip decide. E.g. "Don\'t clip sponsor reads or slow intros", "Keep most clips around 30 seconds", or "Focus on funny banter and big reactions."'}
                      rows={4}
                      value={aiInstructions}
                    />
                    <span className="bts-field-help">Applies to future Auto Clip runs and AI chat on this show. Existing clips and timelines will not be changed.</span>
                  </div>

                  {/* ---- EXPORT ---- */}
                  {(() => {
                    const activeTier = resolutionTierFromOutput(templateOutput);
                    const [activeW, activeH] = dimensionsForTemplateOutput(previewFormatKey, activeTier);
                    const tierOptions: Array<{ tier: ExportResolutionTier; label: string; hint: string }> = [
                      { tier: "720p", label: "720p · Fast", hint: dimensionsForTemplateOutput(previewFormatKey, "720p").join("×") },
                      { tier: "1080p", label: "1080p · Standard", hint: dimensionsForTemplateOutput(previewFormatKey, "1080p").join("×") },
                      { tier: "4k", label: "4K · Ultra", hint: dimensionsForTemplateOutput(previewFormatKey, "4k").join("×") },
                    ];
                    return (
                      <div className="bts-row" data-setting-section="export">
                        <div className="bts-row-label">
                          <span>Export resolution</span>
                          <small>{activeW}×{activeH}</small>
                        </div>
                        <div aria-label="Export resolution" className="bts-chip-row" role="group">
                          {tierOptions.map((opt) => (
                            <button
                              aria-pressed={activeTier === opt.tier}
                              className={`bts-chip${activeTier === opt.tier ? " active" : ""}`}
                              key={opt.tier}
                              onClick={() => updateTemplateOutputFormatOrResolution(previewFormatKey, opt.tier)}
                              title={`Export at ${opt.hint}`}
                              type="button"
                            >
                              {opt.label} ({opt.hint})
                            </button>
                          ))}
                        </div>
                        <small style={{ color: "var(--muted)", fontSize: 11, lineHeight: 1.4 }}>
                          Scales your video to this size (standard FFmpeg scaling, not AI upscaling). 1080p is ideal for TikTok, Reels &amp; Shorts; 720p exports faster on CPU; 4K is best when your source video is 4K.
                        </small>
                      </div>
                    );
                  })()}

                  <div className="bts-two-col" data-setting-section="export">
                    <div className="bts-row">
                      <div className="bts-row-label"><span>Frame rate</span></div>
                      <input aria-label="Template frame rate" className="bts-input" max={60} min={24} onChange={(event) => updateTemplateField("output", "fps", Number(event.target.value))} type="number" value={Number(templateOutput.fps ?? 30)} />
                      <div className="bts-chip-row">
                        {[24, 25, 30, 60].map((fps) => (
                          <button className={`bts-chip${Number(templateOutput.fps ?? 30) === fps ? " active" : ""}`} key={fps} onClick={() => updateTemplateField("output", "fps", fps)} type="button">{fps} fps</button>
                        ))}
                      </div>
                      <small style={{ color: "var(--muted)", fontSize: 11, lineHeight: 1.4 }}>Use 30 fps for TikTok/Reels (25 fps matches UK/EU TV broadcasts without frame stutter; 60 fps for gaming/sports).</small>
                    </div>
                    <div className="bts-row">
                      <div className="bts-row-label"><span>Export quality (CRF)</span></div>
                      <input aria-label="Template export quality" className="bts-input" max={35} min={12} onChange={(event) => updateTemplateField("export", "quality_crf", Number(event.target.value))} type="number" value={Number(templateExport.quality_crf ?? 19)} />
                      <div className="bts-chip-row">
                        {[{ label: "Max · 16", crf: 16 }, { label: "Crisp · 19", crf: 19 }, { label: "Compact · 23", crf: 23 }].map((q) => (
                          <button className={`bts-chip${Number(templateExport.quality_crf ?? 19) === q.crf ? " active" : ""}`} key={q.crf} onClick={() => updateTemplateField("export", "quality_crf", q.crf)} type="button">{q.label}</button>
                        ))}
                      </div>
                    </div>
                  </div>

                  {(() => {
                    const rawCustomOutputDir = typeof templateExport.output_dir === "string" ? templateExport.output_dir : "";
                    const customOutputDir = rawCustomOutputDir.trim();
                    const activeExportRoot = customOutputDir || defaultExportRoot;
                    const folderPattern = String(templateExport.folder_template ?? profileExport.folder_template ?? "{profile}/{source}");
                    const filenamePattern = String(templateExport.filename_template ?? profileExport.filename_template ?? "{candidate}.mp4");
                    const slugPreview = profile.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "show";
                    const resolvedSub = folderPattern
                      .replaceAll("{profile}", slugPreview)
                      .replaceAll("{source}", "episode-1")
                      .replaceAll("{candidate}", "best-moment")
                      .replaceAll("{candidate_id}", "clip-01")
                      .split("/")
                      .filter(Boolean)
                      .join("\\");
                    const resolvedFile = filenamePattern
                      .replaceAll("{profile}", slugPreview)
                      .replaceAll("{source}", "episode-1")
                      .replaceAll("{candidate}", "best-moment")
                      .replaceAll("{candidate_id}", "clip-01");
                    const previewFullPath = [activeExportRoot.replace(/[\\/]+$/, ""), resolvedSub, resolvedFile].filter(Boolean).join("\\");

                    const setCustomExportDir = (nextValue: string, commit = false) => {
                      setExportFolderNotice(null);
                      const cleaned = nextValue.trim();
                      if (!nextValue || (commit && (!cleaned || (defaultExportRoot && cleaned.toLowerCase() === defaultExportRoot.toLowerCase())))) {
                        setTemplateDraft((current) => {
                          if (!current) return current;
                          const nextExport = { ...object(current.config.export) };
                          delete nextExport.output_dir;
                          return { ...current, config: { ...current.config, export: nextExport } };
                        });
                        setTemplateActionMessage(null);
                      } else {
                        updateTemplateField("export", "output_dir", commit ? cleaned : nextValue);
                      }
                    };

                    const browseExportFolder = async () => {
                      if (exportFolderBusy) return;
                      setExportFolderBusy(true); setExportFolderNotice(null); setError(null);
                      try {
                        const chosen = await api.selectFolder(activeExportRoot || undefined);
                        if (chosen) setCustomExportDir(chosen, true);
                      } catch (caught) {
                        setError(caught instanceof Error ? caught.message : "Could not open the folder picker.");
                      } finally {
                        setExportFolderBusy(false);
                      }
                    };

                    const openExportFolderOnPc = async () => {
                      if (exportFolderBusy) return;
                      setExportFolderBusy(true); setExportFolderNotice(null); setError(null);
                      try {
                        const result = await api.openExportDirectory(customOutputDir || undefined);
                        if (result.path) setExportFolderNotice(`Opened ${result.path}`);
                      } catch (caught) {
                        setError(caught instanceof Error ? caught.message : "Could not open the export folder.");
                      } finally {
                        setExportFolderBusy(false);
                      }
                    };

                    return (
                      <>
                        <div className="bts-row" data-setting-section="export">
                          <div className="bts-row-label">
                            <span>Export folder on this PC</span>
                            {customOutputDir ? (
                              <button className="bts-export-reset-btn" onClick={() => setCustomExportDir("", true)} type="button">Reset to default</button>
                            ) : (
                              <small>Default Clipzzz folder</small>
                            )}
                          </div>
                          <div className="bts-export-dir-row">
                            <input
                              aria-label="Export folder on this PC"
                              className="bts-input"
                              maxLength={500}
                              onBlur={(event) => setCustomExportDir(event.target.value, true)}
                              onChange={(event) => setCustomExportDir(event.target.value, false)}
                              placeholder={defaultExportRoot || "Choose where exported clips are saved"}
                              spellCheck={false}
                              value={rawCustomOutputDir}
                            />
                            <button className="secondary-button" disabled={exportFolderBusy} onClick={() => void browseExportFolder()} type="button">
                              <FolderOpen size={13} /> Browse…
                            </button>
                            <button className="secondary-button" disabled={exportFolderBusy} onClick={() => void openExportFolderOnPc()} title="Open this export folder in File Explorer" type="button">
                              <ExternalLink size={13} /> Open folder
                            </button>
                          </div>
                          {previewFullPath && (
                            <div className="bts-export-preview" title={previewFullPath}>
                              <span>Saves to:</span>
                              <code>{previewFullPath}</code>
                            </div>
                          )}
                          {exportFolderNotice && <small className="bts-font-status available" role="status">{exportFolderNotice}</small>}
                        </div>

                        <details className="bts-advanced" data-setting-section="export">
                          <summary>Subfolder &amp; file naming <ChevronDown size={14} /></summary>
                          <div className="bts-advanced-body">
                            <div className="bts-two-col">
                              <label className="bts-row">
                                <span className="bts-row-label"><span>Subfolder pattern</span></span>
                                <input aria-label="Template export folder pattern" className="bts-input" maxLength={240} onChange={(event) => updateTemplateField("export", "folder_template", event.target.value)} spellCheck={false} value={folderPattern} />
                              </label>
                              <label className="bts-row">
                                <span className="bts-row-label"><span>File naming</span></span>
                                <input aria-label="Template export filename pattern" className="bts-input" maxLength={160} onChange={(event) => updateTemplateField("export", "filename_template", event.target.value)} spellCheck={false} value={filenamePattern} />
                              </label>
                            </div>
                            <small style={{ color: "var(--muted)", fontSize: 11.5 }}>Saved inside Clipzzz's output folder (or your chosen folder above). Placeholders: <code>{"{profile}"}</code>, <code>{"{source}"}</code>, <code>{"{candidate}"}</code>, <code>{"{candidate_id}"}</code></small>
                          </div>
                        </details>
                      </>
                    );
                  })()}
                </div>
              </div>

              {rolloutMessage && <p className="setup-success"><CheckCircle2 size={14} /> {rolloutMessage}</p>}
              {templateActionMessage && <p className="setup-success" role="status"><CheckCircle2 size={14} /> {templateActionMessage}</p>}
              {archiveMessage && <p className="setup-success"><CheckCircle2 size={14} /> {archiveMessage}</p>}
              {backupMessage && <p className="setup-success"><CheckCircle2 size={14} /> {backupMessage}</p>}
              {libraryBackupMessage && <p className="setup-success"><CheckCircle2 size={14} /> {libraryBackupMessage}</p>}

              <div className="bts-utilities">
                {(selectedTemplateUsage || (selectedTemplateVerification && !templateDirty)) && <div aria-label="Template checks and usage" className="template-inspection-stack">
                  {selectedTemplateUsage && <details className="template-inspection-card"><summary><span className="template-inspection-icon"><List size={14} /></span><span><strong>Used by {selectedTemplateUsage.effectiveClipCount} clip{selectedTemplateUsage.effectiveClipCount === 1 ? "" : "s"}</strong><small>{selectedTemplateUsage.savedTimelineCount} opened · {selectedTemplateUsage.assignedOnlyCount} assigned, not opened</small></span><ChevronRight size={14} /></summary><div className="template-usage-summary" aria-label="Current template usage"><div className="template-usage-heading"><span><strong>{selectedTemplateUsage.effectiveClipCount}</strong><span>clips currently use this template</span></span>{selectedTemplateUsage.effectiveClipCount > 0 && onViewTemplateClips && <button className="secondary-button" disabled={templateDirty} onClick={() => onViewTemplateClips(selectedTemplateUsage.templateId)} title={templateDirty ? "Save or discard this draft before leaving Page Setup" : `Show clips currently using ${selectedTemplateUsage.name}`} type="button"><List size={12} /> View clips</button>}</div><dl><div><dt>Saved timelines</dt><dd>{selectedTemplateUsage.savedTimelineCount}</dd></div><div><dt>Assigned, not opened</dt><dd>{selectedTemplateUsage.assignedOnlyCount}</dd></div><div><dt>Exported</dt><dd>{selectedTemplateUsage.statusCounts.exported}</dd></div></dl><small><ShieldCheck size={12} /> Read-only stored references; this does not claim which style an older export used.</small></div></details>}
                  {selectedTemplateVerification && !templateDirty && <details className="template-inspection-card verified"><summary><span className="template-inspection-icon"><CheckCircle2 size={14} /></span><span><strong>Real render passed</strong><small>{selectedTemplateVerification.presentation.width}×{selectedTemplateVerification.presentation.height} · {selectedTemplateVerification.font.requested} · {selectedTemplateVerification.presentation.animation === "none" ? "Static" : `Word ${selectedTemplateVerification.presentation.animation}`}</small></span><ChevronRight size={14} /></summary><div className="template-render-verification" aria-label="Real template render verification"><video aria-label={`Playable synthetic render for ${selectedTemplateVerification.templateName}`} controls loop muted playsInline poster={api.templateVerificationFrameUrl(selectedTemplateVerification.templateId, selectedTemplateVerification.fingerprint)} preload="metadata" src={api.templateVerificationVideoUrl(selectedTemplateVerification.templateId, selectedTemplateVerification.fingerprint)} /><div><header><span><CheckCircle2 size={14} /></span><div><small>Real FFmpeg render passed</small><strong>{selectedTemplateVerification.presentation.width}×{selectedTemplateVerification.presentation.height} · {selectedTemplateVerification.presentation.videoCodec.toUpperCase()} / {selectedTemplateVerification.presentation.audioCodec.toUpperCase()}</strong></div></header><dl><div><dt>Font</dt><dd>{selectedTemplateVerification.font.requested}</dd></div><div><dt>Motion</dt><dd>{selectedTemplateVerification.presentation.animation}</dd></div><div><dt>Layout</dt><dd>{selectedTemplateVerification.presentation.layout}</dd></div><div><dt>Quality</dt><dd>{selectedTemplateVerification.presentation.quality}</dd></div></dl><div className="template-render-checks">{selectedTemplateVerification.checks.map((check) => <span key={check.key}><CheckCircle2 size={11} /> {check.label}</span>)}</div><footer><ShieldCheck size={11} /> Play to inspect real caption motion · synthetic managed media only · no personal media or project record used or changed{selectedTemplateVerification.cached ? " · cached evidence reused" : ""}</footer></div></div><div className="template-verification-action"><button className="secondary-button" disabled={templateBusy || verificationBusy} onClick={verifySavedTemplateRender} title="Render this saved template against managed synthetic media through FFmpeg" type="button">{verificationBusy ? <LoaderCircle className="spin" size={14} /> : <Film size={14} />} Re-test real render</button><span>Uses a short managed synthetic clip, never your imported media.</span></div></details>}
                </div>}

                {archivedTemplates.length > 0 && <details className="template-archive-library"><summary><Archive size={14} /> Archived templates <span>{archivedTemplates.length}</span></summary><div>{archivedTemplates.map((item) => { const usage = templateUsageById.get(item.id); return <article key={item.id}><div><strong>{item.name}</strong><small>{usage ? `${usage.effectiveClipCount} clip${usage.effectiveClipCount === 1 ? "" : "s"} still reference this · ` : ""}History retained</small></div><div className="template-archive-actions">{usage && usage.effectiveClipCount > 0 && onViewTemplateClips && <button className="secondary-button" disabled={templateDirty} onClick={() => onViewTemplateClips(item.id)} title={templateDirty ? "Save or discard the current draft before leaving Page Setup" : `Show clips currently using ${item.name}`} type="button"><List size={13} /> View clips</button>}<button className="secondary-button" disabled={backupBusy} onClick={() => backupSavedTemplate(item)} type="button"><HardDriveDownload size={13} /> Back up</button><button className="secondary-button" disabled={templateBusy} onClick={() => unarchiveTemplate(item)} type="button"><ArchiveRestore size={13} /> Restore</button></div></article>; })}</div></details>}
                <details className="template-backup-library"><summary><HardDriveDownload size={14} /> Local template backups <span>{templateBackups.length}</span></summary><div className="template-backup-library-heading"><div><strong>Managed local safety copies</strong><small>Each package keeps the complete immutable template history and no media.</small></div><button aria-label="Open template backup folder" className="secondary-button" disabled={backupBusy} onClick={openTemplateBackupFolder} type="button"><FolderOpen size={13} /> Open folder</button></div>{templateBackups.length ? <div className="template-backup-list">{templateBackups.map((item) => <article className={item.valid ? "" : "invalid"} key={item.fileName}><div><strong>{item.templateName}</strong><small>{item.valid ? `${item.sourceProfileName} · ${item.revisionCount} version${item.revisionCount === 1 ? "" : "s"} · ${item.summary.font ?? "Unknown font"} · ${item.summary.format ?? "Unknown format"}` : item.error}</small>{item.exportedAt && <i>{new Date(item.exportedAt).toLocaleString("en-GB")}</i>}</div><button className="secondary-button" disabled={backupBusy || !item.valid} onClick={() => setRestoreBackupCandidate(item)} type="button"><ArchiveRestore size={13} /> Restore to this page</button></article>)}</div> : <div className="template-backup-empty">No local template backups yet. Choose <strong>Back up</strong> on a saved template.</div>}</details>
                <details className="template-backup-library library-backup-library"><summary><HardDriveDownload size={14} /> Whole library snapshots <span>{libraryBackups.length}</span></summary><div className="template-backup-library-heading"><div><strong>Every page and project record</strong><small>Clipzzz creates one verified safety copy per day when it opens · no source videos, cache media, exports or secrets.</small></div><div className="library-backup-heading-actions"><button aria-label="Open library backup folder" className="secondary-button" disabled={libraryBackupBusy} onClick={openLibraryBackupFolder} type="button"><FolderOpen size={13} /> Open folder</button><button className="primary-button" disabled={libraryBackupBusy} onClick={createLibraryBackup} type="button">{libraryBackupBusy ? <LoaderCircle className="spin" size={13} /> : <HardDriveDownload size={13} />} Back up library</button></div></div>{libraryBackups.length ? <div className="template-backup-list">{libraryBackups.map((item) => <article className={item.valid ? "" : "invalid"} key={item.fileName}><div><strong>{item.valid ? "Verified Clipzzz library" : "Invalid library snapshot"}</strong><small>{item.valid ? `${formatBytes(item.sizeBytes)} · ${item.tableCounts.page_profiles ?? 0} pages · ${item.tableCounts.sources ?? 0} sources · ${item.tableCounts.clip_candidates ?? 0} clips` : item.error}</small>{item.createdAt && <i>{item.origin === "automatic" ? "Automatic safety copy" : "Manual backup"} · {new Date(item.createdAt).toLocaleString("en-GB")} · {item.fileName}</i>}</div><div className="library-backup-actions"><span className={item.valid ? "valid" : "invalid"}>{item.valid ? "Integrity passed" : "Do not restore"}</span><button className="secondary-button" disabled={libraryBackupBusy || !item.valid} onClick={() => verifyLibraryBackup(item)} type="button"><ShieldCheck size={13} /> Verify again</button></div></article>)}</div> : <div className="template-backup-empty">No whole-library snapshot yet. Clipzzz will create one automatically the next time the app starts, or you can make one now.</div>}<footer><ShieldCheck size={12} /> Restoring requires Clipzzz to be closed and is deliberately unavailable inside the running app.</footer></details>
              </div>
            </section>
          </div>
          );
        })() : (
          <div className="inline-empty">{templateBusy ? <LoaderCircle className="spin" size={18} /> : <AlertTriangle size={18} />}<span>No clip template is configured for this page.</span></div>
        )}
        {archiveCandidate && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !templateBusy) setArchiveCandidate(null); }}><div aria-labelledby="template-archive-title" aria-modal="true" className="template-archive-dialog" role="dialog"><header><span>Archive saved template</span><h2 id="template-archive-title">Archive {archiveCandidate.name}?</h2><p>It will leave active template selectors but remain recoverable here. Existing clip timelines, version history and exports are not changed.</p></header><div className="template-archive-safety"><ShieldCheck size={17} /><span>This is not deletion. You can restore the template at any time.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={templateBusy} onClick={() => setArchiveCandidate(null)} type="button">Cancel</button><button className="primary-button" disabled={templateBusy} onClick={archiveTemplate} type="button">{templateBusy ? <LoaderCircle className="spin" size={14} /> : <Archive size={14} />} Archive template</button></div></div></div>}
        {rolloutOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !rolloutBusy) setRolloutOpen(false); }}><div aria-labelledby="template-rollout-title" aria-modal="true" className="template-rollout-dialog" role="dialog"><header><span>Apply saved template</span><h2 id="template-rollout-title">Update existing clips with {templateDraft?.name}</h2><p>Creates a reversible timeline revision for every saved clip on this page. No render is created.</p></header>{rolloutBusy && !rolloutPreview ? <div className="template-rollout-loading"><LoaderCircle className="spin" size={19} /> Counting clips…</div> : <><div className="template-rollout-note"><strong>{selectedRolloutCount} saved clip{selectedRolloutCount === 1 ? "" : "s"}</strong> will use this template.</div><div className="template-rollout-impact"><div><strong>Template changes</strong><span>Caption style and animation</span><span>Screen format and video layout</span><span>Export quality, folder and filename defaults</span></div><div><strong>Your edits stay</strong><span>Trim and caption corrections</span><span>Line breaks, crop keyframes and cuts</span><span>Volume and pause choices</span></div></div>{rolloutPreview?.alreadyApplied ? <p className="template-rollout-note">{rolloutPreview.alreadyApplied} selected clip{rolloutPreview.alreadyApplied === 1 ? " already uses" : "s already use"} this saved template; unchanged timelines will not gain a duplicate revision.</p> : null}<div className="dialog-actions"><button className="secondary-button" disabled={rolloutBusy} onClick={() => setRolloutOpen(false)} type="button">Cancel</button><button className="primary-button" disabled={rolloutBusy || selectedRolloutCount === 0} onClick={applyTemplateToExisting} type="button">{rolloutBusy ? <LoaderCircle className="spin" size={14} /> : <Layers3 size={14} />} Apply to {selectedRolloutCount} clip{selectedRolloutCount === 1 ? "" : "s"}</button></div></>}</div></div>}
        {templateComparisonOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !templateComparisonBusy) setTemplateComparisonOpen(false); }}><div aria-labelledby="template-comparison-title" aria-modal="true" className="template-comparison-dialog" role="dialog"><header><span>Saved template comparison</span><h2 id="template-comparison-title">Compare {templateDraft?.name}</h2><p>Inspect reusable presentation and export settings before choosing a default or applying anything to clips.</p></header><div className="template-comparison-picker"><label><span>Compare with</span><select aria-label="Template to compare" disabled={templateComparisonBusy} onChange={(event) => { setComparisonTemplateId(event.target.value); setTemplateComparison(null); }} value={comparisonTemplateId}>{comparisonOptions.map((item) => <option key={item.id} value={item.id}>{profileNames.get(item.profileId) ?? "Another page"} · {item.name}{item.archived ? " (Archived)" : ""}</option>)}</select></label><button className="primary-button" disabled={templateComparisonBusy || !comparisonTemplateId} onClick={compareSavedTemplates} type="button">{templateComparisonBusy ? <LoaderCircle className="spin" size={13} /> : <ArrowRight size={13} />} Compare saved templates</button></div>{templateComparison && <><div className="template-comparison-headings"><div><small>{templateComparison.left.profileName}</small><strong>{templateComparison.left.name}</strong>{templateComparison.left.isDefault && <span>Default</span>}</div><ArrowRight size={18} /><div><small>{templateComparison.right.profileName}</small><strong>{templateComparison.right.name}</strong>{templateComparison.right.isDefault && <span>Default</span>}</div></div>{templateComparison.same ? <div className="template-comparison-same"><CheckCircle2 size={18} /><span>These templates have identical reusable settings.</span></div> : <div className="template-comparison-list">{(["captions", "layout", "output", "export"] as const).map((section) => { const rows = templateComparison.changes.filter((change) => change.section === section); return rows.length ? <section key={section}><h3>{section === "captions" ? "Captions & motion" : section === "layout" ? "Frame & layout" : section === "output" ? "Screen format" : "Export defaults"}</h3>{rows.map((change) => <div key={change.key}><strong>{change.label}</strong><span>{change.left}</span><ArrowRight size={12} /><span>{change.right}</span></div>)}</section> : null; })}</div>}<footer><ShieldCheck size={13} /> Read-only · no template, default, clip, approval or export was changed</footer></>}{error && <p className="setup-error" role="alert"><AlertTriangle size={13} /> {error}</p>}<div className="dialog-actions"><button className="secondary-button" disabled={templateComparisonBusy} onClick={() => setTemplateComparisonOpen(false)} type="button">Close</button></div></div></div>}
        {createTemplateOpen && templateDraft && <CreateBrandTemplateDialog config={templateDraft.config} initialProfileId={profile.id} onClose={() => setCreateTemplateOpen(false)} onCreated={async (created, targetProfile) => { setCreateTemplateOpen(false); setLibraryTemplates((items) => [...items.filter((item) => item.id !== created.id), created]); if (targetProfile.id === profile.id) { setTemplates((items) => [...items.filter((item) => item.id !== created.id), created]); setDefaultTemplateId(created.id); setTemplateDraft({ ...created, config: structuredClone(created.config) }); await onChanged?.(); } else { requestedTemplateId.current = created.id; await onChanged?.(); onProfileChange?.(targetProfile.id); } }} profiles={profiles} sourceLabel="the design currently open" />}
        {aiTemplateOpen && <AiTemplateBuilderModal initialProfileId={profile.id} onClose={() => setAiTemplateOpen(false)} onCreated={async (created, targetProfile, aiClipping) => {
          setAiTemplateOpen(false);
          setLibraryTemplates((items) => [...items.filter((item) => item.id !== created.id), created]);
          if (targetProfile.id === profile.id) {
            setTemplates((items) => [...items.filter((item) => item.id !== created.id), created]);
            setDefaultTemplateId(created.id);
            setTemplateDraft({ ...created, config: structuredClone(created.config) });
            if (aiClipping && (aiClipping.maxClipSeconds !== null || aiClipping.aiInstructions.trim())) {
              const patch = {
                ...(aiClipping.maxClipSeconds !== null ? { max_clip_seconds: aiClipping.maxClipSeconds } : {}),
                ...(aiClipping.aiInstructions.trim() ? { ai_instructions: aiClipping.aiInstructions.trim() } : {}),
              };
              setProfileConfig((curr) => ({ ...curr, ...patch }));
              setSavedProfileConfig((curr) => ({ ...curr, ...patch }));
            }
            setTemplateActionMessage(`Created "${created.name}" with AI. Tweak anything below or test a real render.`);
            await onChanged?.();
          } else {
            requestedTemplateId.current = created.id;
            await onChanged?.();
            onProfileChange?.(targetProfile.id);
          }
        }} profiles={profiles} />}
        {templateHistoryOpen && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !templateHistoryBusy) setTemplateHistoryOpen(false); }}><div aria-labelledby="template-history-title" aria-modal="true" className="template-history-dialog" role="dialog"><header><span>Template history</span><h2 id="template-history-title">Saved versions of {templateDraft?.name}</h2><p>Every real save is retained. Restoring creates a new forward version and never rewrites existing clip timelines.</p></header>{templateHistoryBusy && !templateRevisions.length ? <div className="template-history-loading"><LoaderCircle className="spin" size={18} /> Loading saved versions…</div> : <div className="template-revision-list">{templateRevisions.map((revision) => <article className={revision.isCurrent ? "current" : ""} key={revision.id}><div className="template-revision-main"><div><strong>Version {revision.revision}</strong>{revision.isCurrent && <span>Current</span>}</div><h3>{revision.name}</h3><small>{revision.actor === "human_ui" ? "Saved by you" : revision.actor === "agent" ? "Agent revision" : "System snapshot"} · {new Date(revision.createdAt.replace(" ", "T") + (revision.createdAt.includes("Z") ? "" : "Z")).toLocaleString("en-GB")}</small><p>{revision.reason}</p><div>{revision.changes.map((change) => <i key={change}>{change}</i>)}</div></div><button className="secondary-button" disabled={revision.isCurrent || templateHistoryBusy} onClick={() => setRestoreRevision(revision)} type="button">Restore</button></article>)}</div>}{restoreRevision && <div className="template-restore-confirm"><RefreshCcw size={17} /><div><strong>Restore version {restoreRevision.revision}?</strong><p>This will save its name and settings as a new version. Existing clips, approvals and exports stay unchanged.</p></div><button className="secondary-button" disabled={templateHistoryBusy} onClick={() => setRestoreRevision(null)} type="button">Cancel</button><button className="primary-button" disabled={templateHistoryBusy} onClick={() => restoreTemplateVersion(restoreRevision)} type="button">{templateHistoryBusy ? <LoaderCircle className="spin" size={13} /> : <RefreshCcw size={13} />} Restore version</button></div>}{templateHistoryMessage && <p className="template-history-message" role="status"><CheckCircle2 size={13} /> {templateHistoryMessage}</p>}<div className="dialog-actions"><button className="secondary-button" disabled={templateHistoryBusy} onClick={() => setTemplateHistoryOpen(false)} type="button">Close</button></div></div></div>}
        {restoreBackupCandidate && <div className="dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !backupBusy) setRestoreBackupCandidate(null); }}><div aria-labelledby="template-backup-restore-title" aria-modal="true" className="template-backup-restore-dialog" role="dialog"><header><span>Restore local template backup</span><h2 id="template-backup-restore-title">Restore {restoreBackupCandidate.templateName} to {profile.name}?</h2><p>Clipzzz will validate the package and restore its complete saved history as an independent active template.</p></header><div className="template-backup-restore-safety"><ShieldCheck size={17} /><span>Existing clips, approvals, exports and this page's default template will not change. Exact matches do not create duplicates.</span></div><div className="dialog-actions"><button className="secondary-button" disabled={backupBusy} onClick={() => setRestoreBackupCandidate(null)} type="button">Cancel</button><button className="primary-button" disabled={backupBusy} onClick={restoreTemplateBackup} type="button">{backupBusy ? <LoaderCircle className="spin" size={14} /> : <ArchiveRestore size={14} />} Restore backup</button></div></div></div>}
        </>}
        {pendingTemplateSwitch && (
          <div
            className="dialog-backdrop"
            onKeyDown={(event) => {
              if (event.key === "Escape") setPendingTemplateSwitch(null);
              if (event.key === "Tab") {
                event.preventDefault();
                const [keep, discard] = event.currentTarget.querySelectorAll("button");
                (event.target === keep ? discard : keep).focus();
              }
            }}
            onMouseDown={(event) => { if (event.target === event.currentTarget) setPendingTemplateSwitch(null); }}
          >
            <div aria-labelledby="switch-brand-title" aria-modal="true" className="create-brand-template-dialog" role="dialog">
              <header>
                <span><AlertTriangle size={18} /></span>
                <div>
                  <small>Unsaved changes</small>
                  <h2 id="switch-brand-title">{switchingShow
                    ? `Switch to ${contentTypeBrandName(profileNames.get(pendingTemplateSwitch.profileId) ?? pendingTemplateSwitch.name)}?`
                    : `Open ${pendingTemplateSwitch.name}?`}</h2>
                  <p>{switchingShow
                    ? "Unsaved changes to this show and its design will be discarded."
                    : "Unsaved changes to this design will be discarded. Names and language will stay as they are."}</p>
                </div>
              </header>
              <div className="dialog-actions">
                <button ref={keepEditingRef} className="secondary-button" onClick={() => setPendingTemplateSwitch(null)} type="button">Keep editing</button>
                <button className="primary-button" onClick={() => switchTemplate(pendingTemplateSwitch)} type="button">Discard and switch</button>
              </div>
            </div>
          </div>
        )}
        {setupArea === "language" && <div className="bts-subpage">
          <section className="setup-card setup-wide-card language-context-card">
            <header className="bts-language-header">
              <BookMarked size={19} />
              <div>
                <h2>Names and vocabulary</h2>
                <p>Names, language and corrections are shared across templates for <strong>{contentTypeBrandName(profile.name)}</strong>.</p>
              </div>
              <label className="bts-template-picker">
                <span><Layers3 aria-hidden="true" size={15} />Template</span>
                {/* Lock the options, not the focused select, while a new show loads. */}
                <select
                  aria-busy={switchingBusy}
                  aria-label="Template"
                  className="bts-input"
                  disabled={!pickerGroups.length}
                  onChange={(event) => {
                    const next = pickerGroups.flatMap(({ options }) => options).find((item) => item.id === event.target.value);
                    if (next) chooseTemplate(next);
                  }}
                  title={templateDraft ? `${profile.name} · ${templateDraft.name}` : undefined}
                  value={templateDraft?.id ?? ""}
                >
                  {!templateDraft && <option disabled value="">{templateBusy ? "Loading templates…" : "No template"}</option>}
                  {pickerGroups.map(({ profile: brand, template: primary, options }) => (
                    <optgroup disabled={switchingBusy} key={brand.id} label={contentTypeBrandName(brand.name)}>
                      {options.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.id === templateDraft?.id ? templateDraft.name.trim() || item.name : item.name}
                          {options.length > 1 && item.id === primary.id ? " · Default" : ""}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </label>
            </header>
            <div className="page-rules-form language-context-form">
              <label><span>Known names <small>one per line</small></span><textarea aria-label="Page known names" onChange={(event) => updateTerms("known_names", event.target.value)} rows={6} value={knownNames} /></label>
              <label><span>Vocabulary <small>one per line</small></span><textarea aria-label="Page vocabulary" onChange={(event) => updateTerms("vocabulary", event.target.value)} rows={6} value={vocabulary} /></label>
            </div>
            {(() => {
              const showLanguage = String(config.language || "en").toLowerCase();
              const translateToEnglish = Boolean(config.translate_to_english) && showLanguage !== "en";
              const showEnglishSpelling = showLanguage === "en" || translateToEnglish;
              const languageChoices = [
                { code: "en", label: "English" },
                { code: "auto", label: "Auto-detect language" },
                { code: "es", label: "Spanish (Español)" },
                { code: "fr", label: "French (Français)" },
                { code: "de", label: "German (Deutsch)" },
                { code: "pt", label: "Portuguese (Português)" },
                { code: "it", label: "Italian (Italiano)" },
                { code: "nl", label: "Dutch (Nederlands)" },
                { code: "pl", label: "Polish (Polski)" },
                { code: "ru", label: "Russian (Русский)" },
                { code: "uk", label: "Ukrainian (Українська)" },
                { code: "tr", label: "Turkish (Türkçe)" },
                { code: "ar", label: "Arabic (العربية)" },
                { code: "hi", label: "Hindi (हिन्दी)" },
                { code: "ur", label: "Urdu (اردو)" },
                { code: "ja", label: "Japanese (日本語)" },
                { code: "ko", label: "Korean (한국어)" },
                { code: "zh", label: "Chinese (中文)" },
                { code: "id", label: "Indonesian" },
                { code: "vi", label: "Vietnamese" },
                { code: "sv", label: "Swedish" },
                { code: "no", label: "Norwegian" },
                { code: "da", label: "Danish" },
                { code: "fi", label: "Finnish" },
                { code: "el", label: "Greek" },
                { code: "cs", label: "Czech" },
                { code: "ro", label: "Romanian" },
                { code: "th", label: "Thai" },
                { code: "he", label: "Hebrew" },
              ];
              return (
                <>
                  <div className="bts-lang-row">
                    <label className="bts-row">
                      <span className="bts-row-label">
                        <span>Show language</span>
                        <small>{showLanguage === "en" ? "Uses fast English Whisper" : translateToEnglish ? "Uses multilingual Whisper (translate)" : "Uses local large-v3-turbo (99 languages)"}</small>
                      </span>
                      <select
                        aria-label="Show language"
                        className="bts-input"
                        onChange={(event) => {
                          const nextLang = event.target.value;
                          setProfileConfig((current) => ({
                            ...current,
                            language: nextLang,
                            ...(nextLang === "en" ? { translate_to_english: false } : {}),
                          }));
                          setRulesMessage(null);
                        }}
                        value={showLanguage}
                      >
                        {languageChoices.map((lang) => (
                          <option key={lang.code} value={lang.code}>{lang.label}</option>
                        ))}
                      </select>
                    </label>

                    {showLanguage !== "en" && (
                      <label className="bts-toggle-card bts-translate-toggle">
                        <span>
                          <strong>Translate captions to English</strong>
                          <small>Free &amp; offline via local Whisper — outputs English subtitles</small>
                        </span>
                        <input
                          aria-label="Translate captions to English"
                          checked={translateToEnglish}
                          onChange={(event) => {
                            setProfileConfig((current) => ({ ...current, translate_to_english: event.target.checked }));
                            setRulesMessage(null);
                          }}
                          type="checkbox"
                        />
                      </label>
                    )}
                  </div>

                  {showEnglishSpelling && (
                    <fieldset className="bts-spelling-group">
                      <legend>English spelling</legend>
                      <div className="bts-spelling-options">
                        <label className={`bts-spelling-option${config.spelling !== "british" ? " active" : ""}`}>
                          <input
                            aria-label="American spelling"
                            checked={config.spelling !== "british"}
                            name={`spelling-${profile.id}`}
                            onChange={() => { setProfileConfig((current) => ({ ...current, spelling: "" })); setRulesMessage(null); }}
                            type="radio"
                          />
                          <span>
                            <strong>American (US)</strong>
                            <small>color, realize, favorite</small>
                          </span>
                        </label>
                        <label className={`bts-spelling-option${config.spelling === "british" ? " active" : ""}`}>
                          <input
                            aria-label="British spelling"
                            checked={config.spelling === "british"}
                            name={`spelling-${profile.id}`}
                            onChange={() => { setProfileConfig((current) => ({ ...current, spelling: "british" })); setRulesMessage(null); }}
                            type="radio"
                          />
                          <span>
                            <strong>British (UK)</strong>
                            <small>colour, realise, favourite</small>
                          </span>
                        </label>
                      </div>
                    </fieldset>
                  )}
                </>
              );
            })()}
            <div className="page-rules-actions"><button className="primary-button" disabled={rulesBusy} onClick={saveProfileRules} type="button">{rulesBusy ? <LoaderCircle className="spin" size={14} /> : <Save size={14} />} Save names &amp; language</button><span>Used for future transcription; existing transcripts stay unchanged.</span></div>
            {rulesMessage && <p className="setup-success"><CheckCircle2 size={14} /> {rulesMessage}</p>}
          </section>
          <section className="setup-card setup-wide-card dictionary-setup-card"><header><BookMarked size={19} /><div><h2>Recurring corrections</h2><p>Teach the profile a name once and reuse it in future transcripts.</p></div></header><form onSubmit={submit}><input aria-label="Misheard name or term" onChange={(event) => setIncorrect(event.target.value)} placeholder="What it hears" value={incorrect} /><ArrowRight size={14} /><input aria-label="Correct name or term" onChange={(event) => setReplacement(event.target.value)} placeholder="What it should say" value={replacement} /><button className="primary-button" disabled={busy || !incorrect.trim() || !replacement.trim()} type="submit">{busy ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Remember</button></form>{error && <p className="setup-error"><AlertTriangle size={14} /> {error}</p>}<div className="dictionary-setup-list">{dictionary.map((entry) => <div key={entry.id}><span><s>{entry.incorrect}</s><ArrowRight size={12} /><strong>{entry.replacement}</strong></span><small>{entry.useCount ? `Used ${entry.useCount}×` : "Saved"}</small><button aria-label={`Remove ${entry.incorrect}`} className="icon-button subtle" disabled={busy} onClick={() => remove(entry)} type="button"><Trash2 size={13} /></button></div>)}</div></section>
          <div className="setup-note"><ShieldCheck size={18} /><div><strong>Local and reusable</strong><p>These settings guide local transcription, deterministic ranking and export styling. No cloud model is involved in clip selection.</p></div></div>
        </div>}
      </div>
    </main>
  );
}
