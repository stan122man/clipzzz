import type { ImageMakerTurn } from "./components/EditorImageMaker";
import type { PreparedPlayback } from "./lib/playbackMedia";
import type {
  AgentResponse,
  ApprovedExportPreview,
  ApprovedExportResult,
  AppNotification,
  AgentRuntimeStatus,
  BatchJob,
  VoiceTranscript,
  BootstrapData,
  CandidateDetail,
  CandidateExportReadiness,
  CandidateScores,
  CandidateStatus,
  CandidateSummary,
  CandidateVersionComparison,
  CameraFocus,
  CameraMovement,
  CameraTrackingResult,
  ClipTemplate,
  CropKeyframe,
  DiscoveryMonitor,
  DuplicateSourceCheck,
  DiscoveredItem,
  EditTimeline,
  EditorMediaAsset,
  MusicCatalogTrack,
  TimelineOverlay,
  ExportJob,
  JobStatus,
  ProcessingJob,
  MonitorCheckResult,
  LocalFontCatalogue,
  PerformanceEntry,
  PerformanceMetrics,
  ProfileInsights,
  Profile,
  ProfilePreset,
  Source,
  TimelineRevisionSummary,
  SourceDetails,
  SourceRelinkResult,
  SourceSpeaker,
  SpeakerNameResult,
  SourceTranscriptSegment,
  SourceTranscriptWord,
  SpellingEntry,
  SystemReadiness,
  SubjectTrackingResult,
  TranscriptSegment,
  TranscriptWord,
  TemplateRestoreResult,
  TemplateComparison,
  TemplateUsageReport,
  TemplateVerification,
  TemplateRevision,
  TextOverlayStyle,
} from "./types";
import { completeCaptionScript, createDefaultTimeline, DEFAULT_CAPTION_STYLE, wordsToCaptions } from "./lib/timeline";

type JsonRecord = Record<string, unknown>;

const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";

function record(value: unknown): JsonRecord {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as JsonRecord) : {};
}

function pick(obj: JsonRecord, keys: string[]): unknown {
  for (const key of keys) if (obj[key] !== undefined && obj[key] !== null) return obj[key];
  return undefined;
}

function normalizePerformanceEntry(value: unknown): PerformanceEntry {
  const item = record(value);
  const metrics = record(item.metrics);
  const optionalMetric = (snake: string, camel = snake): number | undefined => {
    const value = pick(metrics, [snake, camel]);
    return value === null || value === undefined ? undefined : number(value);
  };
  return {
    id: text(item.id),
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Exported clip"),
    exportId: text(pick(item, ["export_id", "exportId"])) || undefined,
    platform: text(item.platform, "Other"),
    observedAt: text(pick(item, ["observed_at", "observedAt"])),
    metrics: {
      views: optionalMetric("views"),
      likes: optionalMetric("likes"),
      comments: optionalMetric("comments"),
      shares: optionalMetric("shares"),
      saves: optionalMetric("saves"),
      averageWatchPercent: optionalMetric("average_watch_percent", "averageWatchPercent"),
    },
  };
}

function normalizeMonitor(value: unknown): DiscoveryMonitor {
  const item = record(value);
  const kind = text(item.kind);
  const permission = text(pick(item, ["permission_basis", "permissionBasis"]));
  return {
    id: text(item.id),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    name: text(item.name),
    kind: (kind === "authorised_metadata" ? kind : "rss_atom"),
    locator: text(item.locator),
    permissionBasis: (["official_api", "public_feed", "owned_or_licensed"].includes(permission) ? permission : "public_feed") as DiscoveryMonitor["permissionBasis"],
    enabled: bool(item.enabled),
    scheduleEnabled: bool(pick(item, ["schedule_enabled", "scheduleEnabled"])),
    checkIntervalMinutes: number(pick(item, ["check_interval_minutes", "checkIntervalMinutes"]), 360),
    nextCheckAt: text(pick(item, ["next_check_at", "nextCheckAt"])) || undefined,
    lastCheckedAt: text(pick(item, ["last_checked_at", "lastCheckedAt"])) || undefined,
    lastSuccessAt: text(pick(item, ["last_success_at", "lastSuccessAt"])) || undefined,
    lastError: text(pick(item, ["last_error", "lastError"])) || undefined,
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
  };
}

function normalizeDiscoveredItem(value: unknown): DiscoveredItem {
  const item = record(value);
  const status = text(item.status);
  return {
    id: text(item.id),
    monitorId: text(pick(item, ["monitor_id", "monitorId"])),
    monitorName: text(pick(item, ["monitor_name", "monitorName"])),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    externalId: text(pick(item, ["external_id", "externalId"])),
    title: text(item.title),
    description: text(item.description),
    author: text(item.author) || undefined,
    publishedAt: text(pick(item, ["published_at", "publishedAt"])) || undefined,
    sourceUrl: text(pick(item, ["source_url", "sourceUrl"])) || undefined,
    status: (["metadata_only", "local_file_required", "linked"].includes(status) ? status : "local_file_required") as DiscoveredItem["status"],
    localSourceId: text(pick(item, ["local_source_id", "localSourceId"])) || undefined,
    discoveredAt: text(pick(item, ["discovered_at", "discoveredAt"])) || undefined,
    lastSeenAt: text(pick(item, ["last_seen_at", "lastSeenAt"])) || undefined,
  };
}

function normalizeNotification(value: unknown): AppNotification {
  const item = record(value);
  const kind = text(item.kind);
  const severity = text(item.severity);
  const action = text(pick(item, ["action_view", "actionView"]));
  return {
    id: text(item.id),
    kind: (["job", "export", "batch", "monitor", "system"].includes(kind) ? kind : "system") as AppNotification["kind"],
    severity: (["info", "success", "error"].includes(severity) ? severity : "info") as AppNotification["severity"],
    title: text(item.title),
    message: text(item.message),
    entityId: text(pick(item, ["entity_id", "entityId"])) || undefined,
    profileId: text(pick(item, ["profile_id", "profileId"])) || undefined,
    actionView: (["activity", "discovery", "review"].includes(action) ? action : undefined) as AppNotification["actionView"],
    read: bool(item.read),
    readAt: text(pick(item, ["read_at", "readAt"])) || undefined,
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
  };
}

function text(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  return fallback;
}

function number(value: unknown, fallback = 0): number {
  const parsed = typeof value === "number" ? value : typeof value === "string" ? Number(value) : Number.NaN;
  return Number.isFinite(parsed) ? parsed : fallback;
}

function bool(value: unknown, fallback = false): boolean {
  if (typeof value === "boolean") return value;
  if (value === "true" || value === 1) return true;
  if (value === "false" || value === 0) return false;
  return fallback;
}

function list(value: unknown): unknown[] {
  if (Array.isArray(value)) return value;
  const object = record(value);
  const nested = pick(object, ["items", "results", "data"]);
  return Array.isArray(nested) ? nested : [];
}

function url(value: unknown, fallback = ""): string {
  const result = text(value, fallback);
  if (!result) return fallback;
  if (/^(https?:|blob:|data:)/.test(result) || result.startsWith("/")) return result;
  return `/${result.replace(/^\.\//, "")}`;
}

function normalizeScore(value: unknown): number {
  const score = number(value, 0);
  return Math.round(Math.min(100, Math.max(0, score > 0 && score < 1 ? score * 100 : score)));
}

function normalizeStatus(value: unknown): CandidateStatus {
  const status = text(value, "new").toLowerCase();
  return ["new", "reviewing", "approved", "rejected", "exported"].includes(status)
    ? (status as CandidateStatus)
    : "new";
}

function normalizeJobStatus(value: unknown): JobStatus {
  const status = text(value, "queued").toLowerCase();
  if (status === "pending") return "queued";
  if (status === "done" || status === "succeeded" || status === "success") return "completed";
  return ["queued", "running", "paused", "completed", "failed", "cancelled"].includes(status)
    ? (status as JobStatus)
    : "queued";
}

function normalizeScores(value: unknown, parent: JsonRecord): CandidateScores {
  const scores = record(value);
  return {
    overall: normalizeScore(pick(scores, ["overall", "score"]) ?? pick(parent, ["overall_score", "score", "rank_score"])),
    hook: normalizeScore(pick(scores, ["hook", "hook_score"]) ?? parent.hook_score),
    clarity: normalizeScore(pick(scores, ["clarity", "clarity_score"]) ?? parent.clarity_score),
    payoff: normalizeScore(pick(scores, ["payoff", "payoff_score"]) ?? parent.payoff_score),
    context: normalizeScore(pick(scores, ["context", "context_score"]) ?? parent.context_score),
    relevance: normalizeScore(pick(scores, ["relevance", "page_relevance", "page_relevance_score"]) ?? parent.page_relevance_score),
  };
}

export function normalizeProfile(value: unknown): Profile {
  const item = record(value);
  return {
    id: text(pick(item, ["id", "profile_id", "slug"]), "default"),
    name: text(pick(item, ["name", "title", "display_name"]), "Default profile"),
    captionTheme: text(pick(item, ["caption_theme", "captionTheme"])) || undefined,
    defaultTemplateId: text(pick(item, ["default_template_id", "defaultTemplateId"])) || undefined,
    config: Object.keys(record(item.config)).length ? record(item.config) : undefined,
  };
}

function normalizeProfilePreset(value: unknown): ProfilePreset {
  const item = record(value);
  const summary = record(item.summary);
  return {
    id: text(item.id),
    name: text(item.name),
    description: text(item.description),
    accent: text(item.accent, "#B8FF3D"),
    templateName: text(pick(item, ["template_name", "templateName"]), "Default template"),
    summary: {
      font: text(summary.font, "Arial Black"),
      animation: text(summary.animation, "highlight"),
      format: text(summary.format, "portrait_9_16"),
      layout: text(summary.layout, "center"),
      quality: number(summary.quality, 19),
      fontSize: number(pick(summary, ["font_size", "fontSize"]), 72),
      primaryColor: text(pick(summary, ["primary_color", "primaryColor"]), "#FFFFFF"),
      highlightColor: text(pick(summary, ["highlight_color", "highlightColor"]), "#FFE14A"),
      outlineColor: text(pick(summary, ["outline_color", "outlineColor"]), "#101319"),
      uppercase: bool(summary.uppercase),
      verticalPosition: number(pick(summary, ["vertical_position", "verticalPosition"]), 76),
    },
  };
}

export function normalizeSource(value: unknown): Source {
  const item = record(value);
  const metadata = record(item.metadata);
  const id = text(pick(item, ["id", "source_id", "hash"]));
  return {
    id,
    name: text(pick(item, ["name", "title", "filename", "source_name"]), "Untitled source"),
    path: text(pick(item, ["path", "original_path"])) || undefined,
    duration: number(pick(item, ["duration", "duration_seconds"]) ?? metadata.duration),
    width: number(pick(item, ["width", "source_width"]) ?? metadata.width) || undefined,
    height: number(pick(item, ["height", "source_height"]) ?? metadata.height) || undefined,
    fps: number(pick(item, ["fps", "frame_rate", "frameRate"]) ?? metadata.fps) || undefined,
    thumbnailUrl: url(pick(item, ["thumbnail_url", "thumbnailUrl"])) || undefined,
    mediaUrl: url(pick(item, ["proxy_url", "media_url", "mediaUrl"]) ?? metadata.proxy_url) || (id ? `${API_ROOT}/sources/${encodeURIComponent(id)}/media?proxy=true` : undefined),
    waveformUrl: url(pick(item, ["waveform_url", "waveformUrl"])) || (id ? `${API_ROOT}/sources/${encodeURIComponent(id)}/waveform` : undefined),
    originalAvailable: pick(item, ["original_available", "originalAvailable"]) === undefined ? undefined : bool(pick(item, ["original_available", "originalAvailable"])),
    createdAt: text(pick(item, ["created_at", "createdAt", "imported_at"])) || undefined,
  };
}

function normalizeSourceTranscriptWord(value: unknown, index: number): SourceTranscriptWord {
  const item = record(value);
  const base = normalizeWord(item, index);
  return {
    ...base,
    ordinal: number(item.ordinal, index),
    segmentId: text(pick(item, ["segment_id", "segmentId"])) || undefined,
    normalizedText: text(pick(item, ["normalized_text", "normalizedText"])) || undefined,
  };
}

export function normalizeSourceDetails(value: unknown): SourceDetails {
  const item = record(value);
  const source = normalizeSource(item);
  const technical = record(item.technical);
  const rawTranscript = record(item.transcript);
  const segments: SourceTranscriptSegment[] = list(rawTranscript.segments).map((value, index) => {
    const segment = record(value);
    return {
      id: text(segment.id, `segment-${index}`),
      ordinal: number(segment.ordinal, index),
      start: number(pick(segment, ["start", "start_time"])),
      end: number(pick(segment, ["end", "end_time"])),
      text: text(segment.text),
      speaker: text(pick(segment, ["speaker", "speaker_label"])) || undefined,
      confidence: segment.confidence === undefined || segment.confidence === null ? undefined : number(segment.confidence),
      words: list(segment.words).map(normalizeSourceTranscriptWord),
    };
  });
  const transcript = Object.keys(rawTranscript).length ? {
    id: text(rawTranscript.id),
    engine: text(rawTranscript.engine, "Local transcription"),
    model: text(rawTranscript.model) || undefined,
    language: text(rawTranscript.language) || undefined,
    text: text(rawTranscript.text),
    confidence: rawTranscript.confidence === undefined || rawTranscript.confidence === null ? undefined : number(rawTranscript.confidence),
    segmentCount: number(pick(rawTranscript, ["segment_count", "segmentCount"]), segments.length),
    wordCount: number(pick(rawTranscript, ["word_count", "wordCount"]), segments.reduce((total, segment) => total + segment.words.length, 0)),
    segments,
    ungroupedWords: list(pick(rawTranscript, ["ungrouped_words", "ungroupedWords"])).map(normalizeSourceTranscriptWord),
    speakers: list(rawTranscript.speakers).map((value) => {
      const speaker = record(value);
      return {
        id: text(speaker.id),
        label: text(speaker.label),
        displayName: text(pick(speaker, ["display_name", "displayName"])) || undefined,
        confidence: speaker.confidence === undefined || speaker.confidence === null ? undefined : number(speaker.confidence),
      };
    }),
    createdAt: text(pick(rawTranscript, ["created_at", "createdAt"])) || undefined,
  } : undefined;
  return {
    ...source,
    technical: {
      extension: text(technical.extension) || undefined,
      sizeBytes: number(pick(technical, ["size_bytes", "sizeBytes"])),
      sha256: text(technical.sha256) || undefined,
      duration: number(technical.duration, source.duration),
      width: number(technical.width, source.width ?? 0),
      height: number(technical.height, source.height ?? 0),
      fps: number(technical.fps, source.fps ?? 0),
      videoCodec: text(pick(technical, ["video_codec", "videoCodec"])) || undefined,
      audioCodec: text(pick(technical, ["audio_codec", "audioCodec"])) || undefined,
      status: text(technical.status) || undefined,
      proxyReady: bool(pick(technical, ["proxy_ready", "proxyReady"])),
      audioReady: bool(pick(technical, ["audio_ready", "audioReady"])),
      waveformReady: bool(pick(technical, ["waveform_ready", "waveformReady"])),
      originalAvailable: pick(technical, ["original_available", "originalAvailable"]) === undefined ? true : bool(pick(technical, ["original_available", "originalAvailable"])),
      sourceRelinkCount: number(pick(technical, ["source_relink_count", "sourceRelinkCount"])),
    },
    transcript,
  };
}

export function normalizeTemplate(value: unknown): ClipTemplate {
  const item = record(value);
  const archivedAt = text(pick(item, ["archived_at", "archivedAt"])) || undefined;
  return {
    id: text(item.id),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    slug: text(item.slug),
    name: text(item.name, "Untitled template"),
    config: record(item.config),
    archived: item.archived !== undefined ? bool(item.archived) : Boolean(archivedAt),
    archivedAt,
  };
}

function normalizeTemplateBackup(value: unknown): import("./types").TemplateBackup {
  const item = record(value);
  const summary = record(item.summary);
  return {
    fileName: text(pick(item, ["file_name", "fileName"])),
    templateName: text(pick(item, ["template_name", "templateName"])),
    sourceProfileName: text(pick(item, ["source_profile_name", "sourceProfileName"])),
    exportedAt: text(pick(item, ["exported_at", "exportedAt"])),
    revisionCount: number(pick(item, ["revision_count", "revisionCount"])),
    sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
    valid: bool(item.valid),
    archivedSource: bool(pick(item, ["archived_source", "archivedSource"])),
    summary: {
      font: text(summary.font) || undefined,
      animation: text(summary.animation) || undefined,
      format: text(summary.format) || undefined,
      layout: text(summary.layout) || undefined,
      quality: summary.quality === undefined ? undefined : number(summary.quality),
    },
    error: text(item.error) || undefined,
  };
}

function normalizeLibraryBackup(value: unknown): import("./types").LibraryBackup {
  const item = record(value);
  const rawCounts = record(pick(item, ["table_counts", "tableCounts"]));
  return {
    fileName: text(pick(item, ["file_name", "fileName"])),
    createdAt: text(pick(item, ["created_at", "createdAt"])),
    verifiedAt: text(pick(item, ["verified_at", "verifiedAt"])) || undefined,
    sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
    sha256: text(item.sha256) || undefined,
    schemaVersion: pick(item, ["schema_version", "schemaVersion"]) === undefined ? undefined : number(pick(item, ["schema_version", "schemaVersion"])),
    appVersion: text(pick(item, ["app_version", "appVersion"])) || undefined,
    origin: text(item.origin) === "automatic" ? "automatic" : "manual",
    tableCounts: Object.fromEntries(Object.entries(rawCounts).map(([key, value]) => [key, number(value)])),
    valid: bool(item.valid),
    containsMedia: bool(pick(item, ["contains_media", "containsMedia"])),
    restoreRequiresAppClosed: bool(pick(item, ["restore_requires_app_closed", "restoreRequiresAppClosed"]), true),
    error: text(item.error) || undefined,
  };
}

function normalizeTemplateRevision(value: unknown): TemplateRevision {
  const item = record(value);
  const actor = text(item.actor);
  return {
    id: text(item.id),
    templateId: text(pick(item, ["template_id", "templateId"])),
    revision: number(item.revision),
    name: text(item.name, "Untitled template"),
    config: record(item.config),
    actor: (["human_ui", "agent", "system"].includes(actor) ? actor : "system") as TemplateRevision["actor"],
    reason: text(item.reason),
    createdAt: text(pick(item, ["created_at", "createdAt"])),
    isCurrent: bool(pick(item, ["is_current", "isCurrent"])),
    changes: list(item.changes).map((entry) => text(entry)).filter(Boolean),
  };
}

function normalizeTemplateRollout(value: unknown): import("./types").TemplateRolloutResult {
  const item = record(value);
  const counts = record(pick(item, ["status_counts", "statusCounts"]));
  const statuses = list(item.statuses).map((status) => text(status)).filter((status): status is import("./types").TemplateRolloutStatus => ["new", "reviewing", "approved"].includes(status));
  return {
    template: normalizeTemplate(item.template),
    statuses,
    candidateCount: number(pick(item, ["candidate_count", "candidateCount"])),
    statusCounts: {
      new: number(counts.new),
      reviewing: number(counts.reviewing),
      approved: number(counts.approved),
    },
    alreadyApplied: number(pick(item, ["already_applied", "alreadyApplied"])),
    approvedReturnToReview: number(pick(item, ["approved_return_to_review", "approvedReturnToReview"])),
    changes: list(item.changes).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    updated: item.updated === undefined ? undefined : number(item.updated),
    unchanged: item.unchanged === undefined ? undefined : number(item.unchanged),
    returnedToReview: pick(item, ["returned_to_review", "returnedToReview"]) === undefined ? undefined : number(pick(item, ["returned_to_review", "returnedToReview"])),
    message: text(item.message) || undefined,
  };
}

function normalizeAgentTemplateRollout(value: unknown): import("./types").AgentTemplateRollout | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    ...normalizeTemplateRollout(item),
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    scope: text(item.scope) === "current_clip" ? "current_clip" : "page",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])) || undefined,
  };
}

function normalizeAgentTemplateDefaultChange(value: unknown): import("./types").AgentTemplateDefaultChange | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const previous = pick(item, ["previous_template", "previousTemplate"]);
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    template: normalizeTemplate(item.template),
    previousTemplate: previous ? normalizeTemplate(previous) : undefined,
    changed: bool(item.changed),
    futureClipsOnly: bool(pick(item, ["future_clips_only", "futureClipsOnly"])),
    existingClipsChanged: number(pick(item, ["existing_clips_changed", "existingClipsChanged"])),
  };
}

function normalizeAgentTemplateUpdate(value: unknown): import("./types").AgentTemplateUpdate | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    previousTemplate: normalizeTemplate(pick(item, ["previous_template", "previousTemplate"])),
    template: normalizeTemplate(item.template),
    changes: list(item.changes).map((value) => {
      const change = record(value);
      return { key: text(change.key), label: text(change.label), before: text(change.before), after: text(change.after) };
    }).filter((change) => change.key && change.label),
    changeCount: number(pick(item, ["change_count", "changeCount"])),
    changed: bool(item.changed),
    isDefault: bool(pick(item, ["is_default", "isDefault"])),
    affectsFutureClips: bool(pick(item, ["affects_future_clips", "affectsFutureClips"])),
    existingClipsChanged: number(pick(item, ["existing_clips_changed", "existingClipsChanged"])),
    createdRevision: pick(item, ["created_revision", "createdRevision"]) === undefined ? undefined : number(pick(item, ["created_revision", "createdRevision"])),
  };
}

function normalizeAgentTemplateCapture(value: unknown): import("./types").AgentTemplateCapture | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const matched = pick(item, ["matched_template", "matchedTemplate"]);
  const template = item.template;
  return {
    phase: text(item.phase) === "created" ? "created" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    name: text(item.name),
    config: record(item.config),
    settings: list(item.settings).map((value) => {
      const setting = record(value);
      return { key: text(setting.key), label: text(setting.label), value: text(setting.value) };
    }).filter((setting) => setting.key && setting.label),
    sourceRevision: number(pick(item, ["source_revision", "sourceRevision"])),
    willCreate: bool(pick(item, ["will_create", "willCreate"])),
    existingClipChanged: bool(pick(item, ["existing_clip_changed", "existingClipChanged"])),
    pageDefaultChanged: bool(pick(item, ["page_default_changed", "pageDefaultChanged"])),
    matchedTemplate: matched ? normalizeTemplate(matched) : undefined,
    template: template ? normalizeTemplate(template) : undefined,
    createdRevision: pick(item, ["created_revision", "createdRevision"]) === undefined ? undefined : number(pick(item, ["created_revision", "createdRevision"])),
  };
}

function normalizeAgentClipAdjustment(value: unknown): import("./types").AgentClipAdjustment | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const before = record(item.before);
  const after = record(item.after);
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    statusBefore: normalizeStatus(pick(item, ["status_before", "statusBefore"])),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
    before: { start: number(before.start), end: number(before.end), duration: number(before.duration) },
    after: { start: number(after.start), end: number(after.end), duration: number(after.duration) },
    setupAddedSeconds: number(pick(item, ["setup_added_seconds", "setupAddedSeconds"])),
    reactionAddedSeconds: number(pick(item, ["reaction_added_seconds", "reactionAddedSeconds"])),
    sourceBoundaryLimited: bool(pick(item, ["source_boundary_limited", "sourceBoundaryLimited"])),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    revision: item.revision === undefined ? undefined : number(item.revision),
  };
}

function normalizeAgentCropSuggestion(value: unknown): import("./types").AgentCropSuggestion | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const mediaKind = text(pick(item, ["media_kind", "mediaKind"]));
  const confidence = text(item.confidence);
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])) || undefined,
    mediaKind: (["proxy", "original"].includes(mediaKind) ? mediaKind : undefined) as "proxy" | "original" | undefined,
    confidence: (["low", "medium", "high"].includes(confidence) ? confidence : undefined) as "low" | "medium" | "high" | undefined,
    sampleCount: number(pick(item, ["sample_count", "sampleCount"])),
    faceSamples: number(pick(item, ["face_samples", "faceSamples"])),
    faceCoverage: number(pick(item, ["face_coverage", "faceCoverage"])),
    multipleFaceSamples: number(pick(item, ["multiple_face_samples", "multipleFaceSamples"])),
    sceneChanges: number(pick(item, ["scene_changes", "sceneChanges"])),
    sceneMarkers: list(pick(item, ["scene_markers", "sceneMarkers"])).map((value) => {
      const marker = record(value);
      return {
        time: number(marker.time),
        visualDistance: number(pick(marker, ["visual_distance", "visualDistance"])),
      };
    }),
    keyframes: list(item.keyframes).map((value, index) => {
      const frame = record(value);
      return {
        id: text(frame.id, `crop-auto-${index + 1}`),
        time: number(frame.time),
        x: number(frame.x, .5),
        y: number(frame.y, .5),
        zoom: number(frame.zoom, 1),
      };
    }),
    keyframeCount: number(pick(item, ["keyframe_count", "keyframeCount"])),
    existingKeyframeCount: number(pick(item, ["existing_keyframe_count", "existingKeyframeCount"])),
    replacesExistingKeyframes: bool(pick(item, ["replaces_existing_keyframes", "replacesExistingKeyframes"])),
    usable: bool(item.usable),
    changed: bool(item.changed),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    revision: item.revision === undefined ? undefined : number(item.revision),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
  };
}

function normalizeCropKeyframes(value: unknown): CropKeyframe[] {
  return list(value).map((entry, index) => {
    const frame = record(entry);
    return {
      id: text(frame.id, `camera-${index + 1}`),
      time: number(frame.time),
      x: number(frame.x, .5),
      y: number(frame.y, .5),
      zoom: number(frame.zoom, 1),
    };
  });
}

function trackingConfidence(value: unknown): "low" | "medium" | "high" {
  const confidence = text(value);
  return confidence === "high" || confidence === "medium" ? confidence : "low";
}

function normalizeCameraTracking(value: unknown): CameraTrackingResult {
  const item = record(value);
  const mediaKind = text(pick(item, ["media_kind", "mediaKind"]));
  const focus = text(item.focus);
  const movementSpeed = text(pick(item, ["movement_speed", "movementSpeed"]));
  return {
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])),
    mediaKind: (mediaKind === "proxy" || mediaKind === "original" ? mediaKind : undefined),
    focus: (focus === "face" || focus === "body" ? focus : "auto"),
    movementSpeed: (movementSpeed === "locked" || movementSpeed === "responsive" ? movementSpeed : "smooth"),
    confidence: trackingConfidence(item.confidence),
    sampleCount: number(pick(item, ["sample_count", "sampleCount"])),
    subjectSamples: number(pick(item, ["subject_samples", "subjectSamples"])),
    faceSamples: number(pick(item, ["face_samples", "faceSamples"])),
    bodySamples: number(pick(item, ["body_samples", "bodySamples"])),
    sceneChanges: number(pick(item, ["scene_changes", "sceneChanges"])),
    recommendedLayout: text(pick(item, ["recommended_layout", "recommendedLayout"])) === "background" ? "background" : "center",
    layoutReason: text(pick(item, ["layout_reason", "layoutReason"])),
    scenes: list(item.scenes).map((entry, index) => {
      const scene = record(entry);
      const sceneFocus = text(scene.focus);
      return {
        id: text(scene.id, `scene-${index + 1}`),
        index: number(scene.index, index),
        start: number(scene.start),
        end: number(scene.end),
        previewTime: number(pick(scene, ["preview_time", "previewTime"])),
        focus: (sceneFocus === "face" || sceneFocus === "body" ? sceneFocus : "centre"),
        confidence: trackingConfidence(scene.confidence),
        coverage: number(scene.coverage),
        subjectCount: number(pick(scene, ["subject_count", "subjectCount"])),
        keyframeCount: number(pick(scene, ["keyframe_count", "keyframeCount"])),
        groupRatio: number(pick(scene, ["group_ratio", "groupRatio"])),
        speaker: text(scene.speaker) || undefined,
        speakerCount: number(pick(scene, ["speaker_count", "speakerCount"])),
        recommendedLayout: text(pick(scene, ["recommended_layout", "recommendedLayout"])) === "background" ? "background" : "center",
        layoutReason: text(pick(scene, ["layout_reason", "layoutReason"])),
        crop: {
          x: number(record(scene.crop).x, .5),
          y: number(record(scene.crop).y, .5),
          zoom: number(record(scene.crop).zoom, 1),
        },
      };
    }),
    keyframes: normalizeCropKeyframes(item.keyframes),
    keyframeCount: number(pick(item, ["keyframe_count", "keyframeCount"])),
    existingKeyframeCount: number(pick(item, ["existing_keyframe_count", "existingKeyframeCount"])),
    replacesExistingKeyframes: bool(pick(item, ["replaces_existing_keyframes", "replacesExistingKeyframes"])),
    usable: bool(item.usable),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    message: text(item.message),
  };
}

function normalizeTrackingTarget(value: unknown): import("./types").TrackingTarget | undefined {
  const target = record(value);
  const frames = list(target.keyframes).map(entry => { const frame = record(entry); return { time: number(frame.time), x: number(frame.x, .5), y: number(frame.y, .5) }; });
  return frames.length && number(target.source_width) > 0 && number(target.source_height) > 0
    ? { source_width: number(target.source_width), source_height: number(target.source_height), keyframes: frames } : undefined;
}

function normalizeSubjectTracking(value: unknown): SubjectTrackingResult {
  const item = record(value);
  const movementSpeed = text(pick(item, ["movement_speed", "movementSpeed"]));
  return {
    trackingTarget: normalizeTrackingTarget(item.tracking_target),
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])),
    tracker: text(item.tracker),
    sceneStart: number(pick(item, ["scene_start", "sceneStart"])),
    sceneEnd: number(pick(item, ["scene_end", "sceneEnd"])),
    movementSpeed: (movementSpeed === "locked" || movementSpeed === "responsive" ? movementSpeed : "smooth"),
    sampleCount: number(pick(item, ["sample_count", "sampleCount"])),
    trackedSamples: number(pick(item, ["tracked_samples", "trackedSamples"])),
    coverage: number(item.coverage),
    confidence: trackingConfidence(item.confidence),
    keyframes: normalizeCropKeyframes(item.keyframes),
    keyframeCount: number(pick(item, ["keyframe_count", "keyframeCount"])),
    usable: bool(item.usable),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    message: text(item.message),
  };
}

function normalizeAgentDeadAirSuggestion(value: unknown): import("./types").AgentDeadAirSuggestion | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])) || undefined,
    existingCutCount: number(pick(item, ["existing_cut_count", "existingCutCount"])),
    newCutCount: number(pick(item, ["new_cut_count", "newCutCount"])),
    examinedGapCount: number(pick(item, ["examined_gap_count", "examinedGapCount"])),
    audibleGapCount: number(pick(item, ["audible_gap_count", "audibleGapCount"])),
    removedSeconds: number(pick(item, ["removed_seconds", "removedSeconds"])),
    durationBefore: number(pick(item, ["duration_before", "durationBefore"])),
    durationAfter: number(pick(item, ["duration_after", "durationAfter"])),
    newCuts: list(pick(item, ["new_cuts", "newCuts"])).map((value, index) => {
      const cut = record(value);
      const start = number(cut.start);
      const source = text(cut.source);
      return {
        id: text(cut.id, `cut-auto-${index + 1}`),
        start,
        end: number(cut.end, start),
        source: (["manual", "agent", "system", "imported"].includes(source) ? source : undefined) as import("./types").ClipCut["source"],
      };
    }),
    usable: bool(item.usable),
    changed: bool(item.changed),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    revision: item.revision === undefined ? undefined : number(item.revision),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
  };
}

function normalizeAgentReactionTailSuggestion(value: unknown): import("./types").AgentReactionTailSuggestion | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const nextSpeech = pick(item, ["next_speech_seconds", "nextSpeechSeconds"]);
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])) || undefined,
    beforeEnd: number(pick(item, ["before_end", "beforeEnd"])),
    proposedEnd: number(pick(item, ["proposed_end", "proposedEnd"])),
    extensionSeconds: number(pick(item, ["extension_seconds", "extensionSeconds"])),
    audibleSeconds: number(pick(item, ["audible_seconds", "audibleSeconds"])),
    inspectedSeconds: number(pick(item, ["inspected_seconds", "inspectedSeconds"])),
    nextSpeechSeconds: nextSpeech === undefined || nextSpeech === null ? undefined : number(nextSpeech),
    speechBoundaryLimited: bool(pick(item, ["speech_boundary_limited", "speechBoundaryLimited"])),
    sourceBoundaryLimited: bool(pick(item, ["source_boundary_limited", "sourceBoundaryLimited"])),
    usable: bool(item.usable),
    changed: bool(item.changed),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    revision: item.revision === undefined ? undefined : number(item.revision),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
  };
}

function normalizeAgentSetupSuggestion(value: unknown): import("./types").AgentSetupSuggestion | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const optionalNumber = (names: string[]) => {
    const value = pick(item, names);
    return value === undefined || value === null ? undefined : number(value);
  };
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])) || undefined,
    currentStart: number(pick(item, ["current_start", "currentStart"])),
    proposedStart: number(pick(item, ["proposed_start", "proposedStart"])),
    extensionSeconds: number(pick(item, ["extension_seconds", "extensionSeconds"])),
    gapSeconds: number(pick(item, ["gap_seconds", "gapSeconds"])),
    segmentStart: optionalNumber(["segment_start", "segmentStart"]),
    segmentEnd: optionalNumber(["segment_end", "segmentEnd"]),
    speaker: text(item.speaker) || undefined,
    excerpt: text(item.excerpt) || undefined,
    addedWordCount: number(pick(item, ["added_word_count", "addedWordCount"])),
    usable: bool(item.usable),
    changed: bool(item.changed),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    revision: item.revision === undefined ? undefined : number(item.revision),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
  };
}

function normalizeAgentHookSuggestion(value: unknown): import("./types").AgentHookSuggestion | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const segmentStart = pick(item, ["segment_start", "segmentStart"]);
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    analyzerVersion: text(pick(item, ["analyzer_version", "analyzerVersion"])) || undefined,
    currentStart: number(pick(item, ["current_start", "currentStart"])),
    proposedStart: number(pick(item, ["proposed_start", "proposedStart"])),
    trimmedSeconds: number(pick(item, ["trimmed_seconds", "trimmedSeconds"])),
    removedWordCount: number(pick(item, ["removed_word_count", "removedWordCount"])),
    currentHookScore: number(pick(item, ["current_hook_score", "currentHookScore"])),
    proposedHookScore: number(pick(item, ["proposed_hook_score", "proposedHookScore"])),
    scoreImprovement: number(pick(item, ["score_improvement", "scoreImprovement"])),
    currentReasons: list(pick(item, ["current_reasons", "currentReasons"])).map((entry) => text(entry)).filter(Boolean),
    proposedReasons: list(pick(item, ["proposed_reasons", "proposedReasons"])).map((entry) => text(entry)).filter(Boolean),
    segmentStart: segmentStart === undefined || segmentStart === null ? undefined : number(segmentStart),
    speaker: text(item.speaker) || undefined,
    excerpt: text(item.excerpt) || undefined,
    usable: bool(item.usable), changed: bool(item.changed),
    returnsToReview: bool(pick(item, ["returns_to_review", "returnsToReview"])),
    warnings: list(item.warnings).map((entry) => text(entry)).filter(Boolean),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    revision: item.revision === undefined ? undefined : number(item.revision),
    statusAfter: pick(item, ["status_after", "statusAfter"]) === undefined ? undefined : normalizeStatus(pick(item, ["status_after", "statusAfter"])),
  };
}

function normalizeAgentCandidateReprocessing(value: unknown): import("./types").AgentCandidateReprocessing | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    phase: text(item.phase) === "applied" ? "applied" : "preview",
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    defaultTemplateName: text(pick(item, ["default_template_name", "defaultTemplateName"]), "Page default"),
    sources: list(item.sources).map((value) => {
      const source = record(value);
      return {
        sourceId: text(pick(source, ["source_id", "sourceId"])),
        filename: text(source.filename),
        proposedCount: number(pick(source, ["proposed_count", "proposedCount"])),
        newCount: number(pick(source, ["new_count", "newCount"])),
        existingCount: number(pick(source, ["existing_count", "existingCount"])),
      };
    }).filter((source) => source.sourceId && source.filename),
    proposedCount: number(pick(item, ["proposed_count", "proposedCount"])),
    newCount: number(pick(item, ["new_count", "newCount"])),
    existingCount: number(pick(item, ["existing_count", "existingCount"])),
    transcriptReused: bool(pick(item, ["transcript_reused", "transcriptReused"])),
    localOnly: bool(pick(item, ["local_only", "localOnly"])),
    preserves: list(item.preserves).map((entry) => text(entry)).filter(Boolean),
  };
}

function normalizeVersionComparison(value: unknown): CandidateVersionComparison | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const normalizeVersion = (value: unknown) => {
    const version = record(value);
    if (!Object.keys(version).length) return undefined;
    const author = text(version.author);
    return {
      revision: number(version.revision),
      author: (["human_ui", "agent", "system"].includes(author) ? author : "system") as "human_ui" | "agent" | "system",
      reason: text(version.reason),
      createdAt: text(pick(version, ["created_at", "createdAt"])),
    };
  };
  return {
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    revisionCount: number(pick(item, ["revision_count", "revisionCount"])),
    fromVersion: normalizeVersion(pick(item, ["from_version", "fromVersion"])),
    toVersion: normalizeVersion(pick(item, ["to_version", "toVersion"])),
    changes: list(item.changes).map((value) => {
      const change = record(value);
      return {
        kind: text(change.kind), label: text(change.label), before: text(change.before), after: text(change.after),
        details: list(change.details).map((detail) => text(detail)).filter(Boolean),
      };
    }),
    changeCount: number(pick(item, ["change_count", "changeCount"])),
    readOnly: bool(pick(item, ["read_only", "readOnly"]), true),
    message: text(item.message),
  };
}

function normalizeReviewHistory(value: unknown): import("./types").CandidateReviewHistory | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const normalizeDecision = (value: unknown): import("./types").CandidateReviewDecision | undefined => {
    const decision = record(value);
    const kind = text(decision.decision);
    if (!decision.id || !["reviewing", "approved", "rejected"].includes(kind)) return undefined;
    return {
      id: text(decision.id),
      actor: text(decision.actor) === "agent" ? "agent" : "human_ui",
      decision: kind as "reviewing" | "approved" | "rejected",
      reason: text(decision.reason) || undefined,
      timeSpentMs: pick(decision, ["time_spent_ms", "timeSpentMs"]) === null || pick(decision, ["time_spent_ms", "timeSpentMs"]) === undefined ? undefined : number(pick(decision, ["time_spent_ms", "timeSpentMs"])),
      createdAt: text(pick(decision, ["created_at", "createdAt"])),
    };
  };
  const decisions = list(item.decisions).map(normalizeDecision).filter((value): value is import("./types").CandidateReviewDecision => Boolean(value));
  const latest = normalizeDecision(pick(item, ["latest_decision", "latestDecision"]));
  return {
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])),
    sourceName: text(pick(item, ["source_name", "sourceName"])),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    currentStatus: normalizeStatus(pick(item, ["current_status", "currentStatus"])),
    latestDecision: latest,
    decisions,
    decisionCount: number(pick(item, ["decision_count", "decisionCount"]), decisions.length),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    humanApprovalRequired: bool(pick(item, ["human_approval_required", "humanApprovalRequired"])),
    message: text(item.message),
  };
}

function normalizeAgentExportStatus(value: unknown): import("./types").AgentExportStatus | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    exports: list(item.exports).map(normalizeExport),
    count: number(item.count),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    folderOpened: bool(pick(item, ["folder_opened", "folderOpened"])),
    openedExportId: text(pick(item, ["opened_export_id", "openedExportId"])) || undefined,
  };
}

function normalizeExportReadiness(value: unknown): CandidateExportReadiness | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Current clip"),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    candidateStatus: normalizeStatus(pick(item, ["candidate_status", "candidateStatus"])),
    draftReady: bool(pick(item, ["draft_ready", "draftReady"])),
    finalReady: bool(pick(item, ["final_ready", "finalReady"])),
    blockedCount: number(pick(item, ["blocked_count", "blockedCount"])),
    attentionCount: number(pick(item, ["attention_count", "attentionCount"])),
    checks: list(item.checks).map((value) => {
      const check = record(value);
      const rawStatus = text(check.status);
      return {
        key: text(check.key),
        label: text(check.label),
        status: (["ready", "attention", "blocked"].includes(rawStatus) ? rawStatus : "attention") as "ready" | "attention" | "blocked",
        detail: text(check.detail),
      };
    }),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    message: text(item.message),
  };
}

function normalizeSystemReadiness(value: unknown): SystemReadiness | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  const rawOverall = text(item.overall);
  return {
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    overall: (["ready", "attention", "blocked"].includes(rawOverall) ? rawOverall : "blocked") as "ready" | "attention" | "blocked",
    blockedCount: number(pick(item, ["blocked_count", "blockedCount"])),
    attentionCount: number(pick(item, ["attention_count", "attentionCount"])),
    optionalCount: number(pick(item, ["optional_count", "optionalCount"])),
    checks: list(item.checks).map((value) => {
      const check = record(value);
      const rawStatus = text(check.status);
      return {
        key: text(check.key),
        label: text(check.label),
        status: (["ready", "attention", "blocked", "optional"].includes(rawStatus) ? rawStatus : "attention") as "ready" | "attention" | "blocked" | "optional",
        detail: text(check.detail),
      };
    }),
    checkedAt: text(pick(item, ["checked_at", "checkedAt"])),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    message: text(item.message),
  };
}

function normalizeTemplateUsageReport(value: unknown): TemplateUsageReport | undefined {
  const payload = record(value);
  if (!Object.keys(payload).length) return undefined;
  const totals = record(payload.totals);
  const statuses: CandidateStatus[] = ["new", "reviewing", "approved", "rejected", "exported"];
  return {
    profile: { id: text(record(payload.profile).id), name: text(record(payload.profile).name) },
    templates: list(payload.templates).map((entry) => {
      const item = record(entry); const counts = record(pick(item, ["status_counts", "statusCounts"]));
      return {
        templateId: text(pick(item, ["template_id", "templateId"])), name: text(item.name), archived: bool(item.archived),
        isDefault: bool(pick(item, ["is_default", "isDefault"])), effectiveClipCount: number(pick(item, ["effective_clip_count", "effectiveClipCount"])),
        assignedOnlyCount: number(pick(item, ["assigned_only_count", "assignedOnlyCount"])), savedTimelineCount: number(pick(item, ["saved_timeline_count", "savedTimelineCount"])),
        statusCounts: Object.fromEntries(statuses.map((status) => [status, number(counts[status])])) as Record<CandidateStatus, number>,
      };
    }),
    totals: {
      candidateCount: number(pick(totals, ["candidate_count", "candidateCount"])), assignedOnlyCount: number(pick(totals, ["assigned_only_count", "assignedOnlyCount"])),
      savedTimelineCount: number(pick(totals, ["saved_timeline_count", "savedTimelineCount"])), unassignedCount: number(pick(totals, ["unassigned_count", "unassignedCount"])),
      unknownReferenceCount: number(pick(totals, ["unknown_reference_count", "unknownReferenceCount"])),
    },
    readOnly: bool(pick(payload, ["read_only", "readOnly"])),
  };
}

function normalizeTemplateComparison(value: unknown): TemplateComparison | undefined {
  const payload = record(value);
  if (!Object.keys(payload).length) return undefined;
  const normalizeSide = (entry: unknown) => {
    const side = record(entry);
    return {
      id: text(side.id), name: text(side.name), profileId: text(pick(side, ["profile_id", "profileId"])),
      profileName: text(pick(side, ["profile_name", "profileName"])),
      isDefault: bool(pick(side, ["is_default", "isDefault"])), archived: bool(side.archived),
    };
  };
  return {
    left: normalizeSide(payload.left), right: normalizeSide(payload.right), same: bool(payload.same),
    differenceCount: number(pick(payload, ["difference_count", "differenceCount"])),
    changes: list(payload.changes).map((entry) => {
      const change = record(entry); const section = text(change.section);
      return {
        key: text(change.key),
        section: (["output", "captions", "layout", "export"].includes(section) ? section : "captions") as TemplateComparison["changes"][number]["section"],
        label: text(change.label), left: text(change.left), right: text(change.right),
      };
    }),
    readOnly: bool(pick(payload, ["read_only", "readOnly"])), message: text(payload.message),
  };
}

function normalizeTemplateVerification(value: unknown): TemplateVerification {
  const item = record(value); const font = record(item.font); const presentation = record(item.presentation);
  return {
    templateId: text(pick(item, ["template_id", "templateId"])), templateName: text(pick(item, ["template_name", "templateName"])),
    profileId: text(pick(item, ["profile_id", "profileId"])), archived: bool(item.archived), fingerprint: text(item.fingerprint),
    contractVersion: number(pick(item, ["contract_version", "contractVersion"])), verified: bool(item.verified), cached: bool(item.cached),
    verifiedAt: text(pick(item, ["verified_at", "verifiedAt"])),
    font: { requested: text(font.requested), installedInWindows: bool(pick(font, ["installed_in_windows", "installedInWindows"])), rendererSelected: text(pick(font, ["renderer_selected", "rendererSelected"])) || undefined },
    presentation: {
      animation: text(presentation.animation), format: text(presentation.format), width: number(presentation.width), height: number(presentation.height),
      fps: number(presentation.fps), layout: text(presentation.layout), quality: number(presentation.quality),
      videoCodec: text(pick(presentation, ["video_codec", "videoCodec"])), audioCodec: text(pick(presentation, ["audio_codec", "audioCodec"])),
    },
    checks: list(item.checks).map((entry) => { const check = record(entry); return { key: text(check.key), label: text(check.label), passed: bool(check.passed), detail: text(check.detail) }; }),
    personalMediaUsed: bool(pick(item, ["personal_media_used", "personalMediaUsed"])), projectDataChanged: bool(pick(item, ["project_data_changed", "projectDataChanged"])),
    message: text(item.message),
  };
}

function normalizeAgentTemplateHistory(value: unknown): import("./types").AgentTemplateHistory | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    templateId: text(pick(item, ["template_id", "templateId"])),
    templateName: text(pick(item, ["template_name", "templateName"])),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    versions: list(item.versions).map(normalizeTemplateRevision),
    count: number(item.count),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
  };
}

export function normalizeCandidateSummary(value: unknown): CandidateSummary {
  const item = record(value);
  const source = record(item.source);
  const start = number(pick(item, ["start", "start_time", "clip_start", "suggested_start"]));
  const end = number(pick(item, ["end", "end_time", "clip_end", "suggested_end"]), start);
  const id = text(pick(item, ["id", "candidate_id"]));
  const excerpt = pick(item, ["transcript_preview", "transcript_excerpt", "excerpt"]);
  return {
    id,
    sourceId: text(pick(item, ["source_id", "sourceId"]) ?? pick(source, ["id", "source_id"])),
    profileId: text(pick(item, ["profile_id", "profileId"])) || undefined,
    templateId: text(pick(item, ["template_id", "templateId"])) || undefined,
    templateName: text(pick(item, ["template_name", "templateName"])) || undefined,
    captionOnly: bool(pick(item, ["caption_only", "captionOnly"])),
    autoReframe: bool(pick(item, ["auto_reframe", "autoReframe"])),
    sourceName: text(pick(item, ["source_name", "sourceName"]) ?? pick(source, ["name", "title", "filename"]), "Source"),
    title: text(pick(item, ["title", "name", "short_description"]), id ? `Clip ${id}` : "Untitled clip"),
    description: text(pick(item, ["description", "short_description"])) || undefined,
    start,
    end,
    duration: number(item.duration, Math.max(0, end - start)),
    sourceSpan: number(pick(item, ["source_span", "sourceSpan"]), Math.max(0, end - start)),
    cutCount: number(pick(item, ["cut_count", "cutCount"])),
    timelineRevision: number(pick(item, ["timeline_revision", "timelineRevision"])) || undefined,
    framingAttention: bool(pick(item, ["framing_attention", "framingAttention"])),
    transcriptPreview: typeof excerpt === "string" ? excerpt : text(record(item.transcript).text),
    thumbnailUrl: url(pick(item, ["thumbnail_url", "thumbnailUrl"])) || undefined,
    processing: text(pick(item, ["processing"])) || undefined,
    status: normalizeStatus(item.status),
    scores: normalizeScores(item.scores, item),
    selectionReason: text(pick(item, ["selection_reason", "reason", "explanation"])) || undefined,
    warning: text(pick(item, ["warning", "context_warning"])) || undefined,
    warnings: list(item.warnings).map((warning) => text(warning)).filter(Boolean),
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
    updatedAt: text(pick(item, ["updated_at", "updatedAt"])) || undefined,
    runId: text(pick(item, ["run_id", "runId"])) || undefined,
    requestId: text(pick(item, ["request_id", "requestId"])) || undefined,
    creationOrder: number(pick(item, ["creation_order", "creationOrder"])) || undefined,
    overlapGroupId: text(pick(item, ["overlap_group_id", "overlapGroupId"])) || undefined,
    overlapGroupSize: pick(item, ["overlap_group_size", "overlapGroupSize"]) === undefined ? undefined : number(pick(item, ["overlap_group_size", "overlapGroupSize"]), 1),
    overlapPrimary: pick(item, ["overlap_primary", "overlapPrimary"]) === undefined ? undefined : bool(pick(item, ["overlap_primary", "overlapPrimary"])),
    priorUseCount: pick(item, ["prior_use_count", "priorUseCount"]) === undefined ? undefined : number(pick(item, ["prior_use_count", "priorUseCount"])),
    priorUseMatches: list(pick(item, ["prior_use_matches", "priorUseMatches"])).map(normalizePriorUseMatch),
  };
}

function normalizePriorUseMatch(value: unknown): import("./types").PriorUseMatch {
  const item = record(value);
  const basis = text(pick(item, ["match_basis", "matchBasis"]));
  return {
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    title: text(item.title, "Earlier clip"),
    sourceId: text(pick(item, ["source_id", "sourceId"])),
    sourceName: text(pick(item, ["source_name", "sourceName"]), "Earlier source"),
    status: normalizeStatus(item.status),
    matchBasis: (["approved", "exported", "already_used"].includes(basis) ? basis : "approved") as "approved" | "exported" | "already_used",
    similarity: number(item.similarity),
  };
}

function normalizeCandidatePriorUse(value: unknown): import("./types").CandidatePriorUse | undefined {
  const item = record(value);
  if (!Object.keys(item).length) return undefined;
  return {
    candidateId: text(pick(item, ["candidate_id", "candidateId"])),
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"]), "Clip"),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    matches: list(item.matches).map(normalizePriorUseMatch),
    count: number(item.count),
    thresholdPercent: number(pick(item, ["threshold_percent", "thresholdPercent"]), 72),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    automaticDecision: bool(pick(item, ["automatic_decision", "automaticDecision"])),
  };
}

export function normalizeWord(value: unknown, index: number): TranscriptWord {
  const item = record(value);
  const start = number(pick(item, ["start", "start_time"]));
  return {
    id: text(pick(item, ["id", "word_id"]), `word-${index}-${start}`),
    text: text(pick(item, ["text", "word", "value"])),
    start,
    end: number(pick(item, ["end", "end_time"]), start),
    confidence: pick(item, ["confidence", "probability", "score"]) === undefined ? undefined : number(pick(item, ["confidence", "probability", "score"])),
    speaker: text(pick(item, ["speaker", "speaker_label", "speaker_name"])) || undefined,
  };
}

function normalizeSegment(value: unknown, index: number): TranscriptSegment {
  const item = record(value);
  return {
    id: text(pick(item, ["id", "segment_id"]), `segment-${index}`),
    start: number(pick(item, ["start", "start_time"])),
    end: number(pick(item, ["end", "end_time"])),
    text: text(pick(item, ["text", "transcript"])),
    speaker: text(pick(item, ["speaker", "speaker_label"])) || undefined,
  };
}

function normalizeTextOverlayStyle(value: unknown): TextOverlayStyle {
  const style = record(value);
  const align = text(style.align, "center");
  return {
    fontFamily: text(pick(style, ["fontFamily", "font_family"]), "Montserrat"),
    fontSize: number(pick(style, ["fontSize", "font_size"]), 64),
    fontWeight: number(pick(style, ["fontWeight", "font_weight"]), 900),
    outlineWidth: number(pick(style, ["outlineWidth", "outline_width"]), 0),
    italic: bool(style.italic), underline: bool(style.underline), color: text(style.color, "#ffffff"),
    backgroundColor: text(pick(style, ["backgroundColor", "background_color"]), "#000000"),
    backgroundEnabled: bool(pick(style, ["backgroundEnabled", "background_enabled"])),
    // Rounded drawtext boxes are not supported by the export renderer.
    // Normalize legacy values so preview and export always agree.
    borderRadius: 0,
    width: number(style.width, 75),
    align: (["left", "center", "right"].includes(align) ? align : "center") as TextOverlayStyle["align"],
  };
}

function normalizeTimeline(value: unknown, summary: CandidateSummary, words: TranscriptWord[]): EditTimeline {
  const item = record(value);
  const fallback = createDefaultTimeline(summary.start, summary.end, words);
  const crop = record(item.crop);
  const output = record(item.output);
  const exportDefaults = record(item.export);
  const captions = record(item.captions);
  const style = record(captions.style ?? item.caption_style);
  const rawCaptionWords = list(captions.words);
  const captionWords = (Array.isArray(captions.words) ? rawCaptionWords : words).map((entry, index) => {
    const normalized = normalizeWord(entry, index);
    const original = record(entry);
    return {
      ...normalized,
      originalText: text(pick(original, ["originalText", "original_text"]), words[index]?.text ?? normalized.text),
      lineBreakAfter: bool(pick(original, ["lineBreakAfter", "line_break_after"])),
    };
  });
  const keyframes: CropKeyframe[] = list(pick(item, ["crop_keyframes", "cropKeyframes"])).map((entry, index) => {
    const frame = record(entry);
    return {
      id: text(frame.id, `crop-${index}`),
      time: number(pick(frame, ["time", "timestamp"])),
      x: number(frame.x, 0.5),
      y: number(frame.y, 0.5),
      zoom: number(frame.zoom, 1),
    };
  });
  const cameraScenes: NonNullable<EditTimeline["camera_scenes"]> = list(pick(item, ["camera_scenes", "cameraScenes"])).map((entry, index) => {
    const scene = record(entry);
    const sceneCrop = record(scene.crop);
    const secondary = record(pick(scene, ["secondary_crop", "secondaryCrop"]));
    const fit = record(pick(scene, ["fit_crop", "fitCrop"]));
    const extraCrops = list(pick(scene, ["extra_crops", "extraCrops"])).slice(0, 2).map((entry) => {
      const extra = record(entry);
      return {
        x: number(extra.x, .5),
        y: number(extra.y, .5),
        zoom: number(extra.zoom, 1),
      };
    });
    const source = text(scene.source);
    const sceneLayout = text(scene.layout).replace("-", "_");
    return {
      id: text(scene.id, `scene-${index + 1}`),
      start: number(scene.start),
      end: number(scene.end),
      crop: {
        x: number(sceneCrop.x, .5),
        y: number(sceneCrop.y, .5),
        zoom: number(sceneCrop.zoom, 1),
      },
      ...(["center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"].includes(sceneLayout)
        ? { layout: sceneLayout as EditTimeline["layout"] }
        : {}),
      ...(Object.keys(secondary).length ? { secondary_crop: {
        x: number(secondary.x, .5),
        y: number(secondary.y, .5),
        zoom: number(secondary.zoom, 1),
      } } : {}),
      ...(extraCrops.length ? { extra_crops: extraCrops } : {}),
      ...(Object.keys(fit).length ? { fit_crop: { x: number(fit.x, .5), y: number(fit.y, .5), zoom: number(fit.zoom, 1) } } : {}),
      ...(scene.caption_position != null ? { caption_position: number(scene.caption_position) } : {}),
      ...(typeof scene.motion_enabled === "boolean" ? { motion_enabled: scene.motion_enabled } : {}),
      ...(scene.tracking_target ? { tracking_target: normalizeTrackingTarget(scene.tracking_target) } : {}),
      ...(Object.keys(record(scene.slow_zoom)).length ? { slow_zoom: {
        ...(typeof record(scene.slow_zoom).follow_tracking === "boolean" ? { follow_tracking: bool(record(scene.slow_zoom).follow_tracking) } : {}),
        enabled: bool(record(scene.slow_zoom).enabled), amount: number(record(scene.slow_zoom).amount, 1.2),
        ...(typeof record(scene.slow_zoom).speed === "number" && record(scene.slow_zoom).speed !== 1 ? { speed: number(record(scene.slow_zoom).speed, 1) } : {}),
        x: number(record(scene.slow_zoom).x, .5), y: number(record(scene.slow_zoom).y, .5),
        ...(["all", "primary", "secondary", "tertiary", "quaternary"].includes(text(record(scene.slow_zoom).target))
          ? { target: text(record(scene.slow_zoom).target) as NonNullable<NonNullable<EditTimeline["camera_scenes"]>[number]["slow_zoom"]>["target"] } : {}),
      } } : {}),
      keyframes: normalizeCropKeyframes(scene.keyframes),
      source: (["manual", "agent", "system", "detected", "imported"].includes(source) ? source : undefined) as NonNullable<EditTimeline["camera_scenes"]>[number]["source"],
    };
  }).filter((scene) => scene.end > scene.start);
  const sceneIds = new Set(cameraScenes.map((scene) => scene.id));
  const sceneOrder = list(pick(item, ["scene_order", "sceneOrder"]))
    .map((id) => text(id))
    .filter((id, index, ids) => sceneIds.has(id) && ids.indexOf(id) === index);
  const layout = text(item.layout, fallback.layout).replace("-", "_");
  const clipStart = number(pick(item, ["clip_start", "clipStart", "start"]), fallback.clip_start);
  const clipEnd = number(pick(item, ["clip_end", "clipEnd", "end"]), fallback.clip_end);
  const audioLevels = list(pick(item, ["audio_levels", "audioLevels"])).map((entry, index) => {
    const level = record(entry);
    const start = number(level.start);
    return { id: text(level.id, `level-${index}-${start}`), start, end: number(level.end, start), gain: Math.min(4, Math.max(0, number(level.gain, 1))) };
  }).filter((level) => level.end > level.start);
  return {
    clip_start: clipStart,
    clip_end: clipEnd,
    layout: ["center", "background", "top_bottom", "lotr_story", "show_stack", "split_50_50", "three", "four"].includes(layout) ? (layout as EditTimeline["layout"]) : fallback.layout,
    crop: {
      x: number(crop.x, fallback.crop.x),
      y: number(crop.y, fallback.crop.y),
      zoom: number(crop.zoom, fallback.crop.zoom),
    },
    crop_keyframes: keyframes,
    ...(cameraScenes.length ? { camera_scenes: cameraScenes } : {}),
    ...(item.fit_crop ? { fit_crop: { x: number(record(item.fit_crop).x, .5), y: number(record(item.fit_crop).y, .5), zoom: number(record(item.fit_crop).zoom, 1) } } : {}),
    ...(typeof item.stack_top === "number" ? { stack_top: item.stack_top } : {}),
    ...(sceneOrder.length ? { scene_order: [...sceneOrder, ...cameraScenes.map((scene) => scene.id).filter((id) => !sceneOrder.includes(id))] } : {}),
    volume: number(item.volume, fallback.volume),
    cuts: list(item.cuts).map((cut, index) => {
      const entry = record(cut);
      const start = number(entry.start);
      const source = text(entry.source);
      return {
        id: text(entry.id, `cut-${index}-${start}`),
        start,
        end: number(entry.end, start),
        source: (["manual", "agent", "system", "imported"].includes(source) ? source : undefined) as import("./types").ClipCut["source"],
      };
    }).filter((cut) => cut.end > cut.start),
    censor_ranges: list(pick(item, ["censor_ranges", "censorRanges"])).map((entry, index) => {
      const range = record(entry);
      const start = number(range.start);
      return { id: text(range.id, `censor-${index}-${start}`), start, end: number(range.end, start), source: "system" as const };
    }).filter((range) => range.end > range.start),
    ...(audioLevels.length ? { audio_levels: audioLevels } : {}),
    output: {
      format: (["source", "portrait_9_16", "portrait_4_5", "square_1_1", "landscape_16_9"].includes(text(output.format)) ? text(output.format) : fallback.output.format) as EditTimeline["output"]["format"],
      width: number(output.width, fallback.output.width),
      height: number(output.height, fallback.output.height),
      fps: number(output.fps, fallback.output.fps),
    },
    export: {
      quality: number(exportDefaults.quality, fallback.export.quality),
      folderTemplate: text(pick(exportDefaults, ["folderTemplate", "folder_template"]), fallback.export.folderTemplate),
      filenameTemplate: text(pick(exportDefaults, ["filenameTemplate", "filename_template"]), fallback.export.filenameTemplate),
      ...(text(pick(exportDefaults, ["outputDir", "output_dir"])) ? { outputDir: text(pick(exportDefaults, ["outputDir", "output_dir"])) } : {}),
    },
    ...(() => {
      const rawLogo = record(pick(item, ["brand_logo", "brandLogo"]));
      const asset = text(rawLogo.asset);
      if (!asset) return {};
      const filename = text(rawLogo.filename) || asset.split(/[\\/]/).pop() || "logo.png";
      return {
        brand_logo: {
          asset,
          filename,
          url: url(text(rawLogo.url) || `${API_ROOT}/brand-logos/${encodeURIComponent(filename)}`),
          x: number(rawLogo.x, 50),
          y: number(rawLogo.y, 14),
          width: number(rawLogo.width, 22),
          opacity: number(rawLogo.opacity, 0.95),
          enabled: bool(rawLogo.enabled, true),
        },
      };
    })(),
    captions: {
      words: captionWords,
      ...(Array.isArray(captions.scriptWords) ? { scriptWords: captions.scriptWords.map((entry, index) => { const w = normalizeWord(entry, index); return { ...w, originalText: text(record(entry).originalText, w.text), lineBreakAfter: bool(record(entry).lineBreakAfter) }; }) } : {}),
      style: {
        enabled: bool(style.enabled, DEFAULT_CAPTION_STYLE.enabled),
        fontFamily: text(pick(style, ["fontFamily", "font_family"]), DEFAULT_CAPTION_STYLE.fontFamily),
        fontSize: number(pick(style, ["fontSize", "font_size"]), DEFAULT_CAPTION_STYLE.fontSize),
        fontWeight: number(pick(style, ["fontWeight", "font_weight"]), DEFAULT_CAPTION_STYLE.fontWeight),
        italic: bool(style.italic, DEFAULT_CAPTION_STYLE.italic),
        underline: bool(style.underline, DEFAULT_CAPTION_STYLE.underline),
        outlineWidth: number(pick(style, ["outlineWidth", "outline_width"]), DEFAULT_CAPTION_STYLE.outlineWidth),
        color: text(style.color, DEFAULT_CAPTION_STYLE.color),
        highlightColor: text(pick(style, ["highlightColor", "highlight_color"]), DEFAULT_CAPTION_STYLE.highlightColor),
        outlineColor: text(pick(style, ["outlineColor", "outline_color"]), DEFAULT_CAPTION_STYLE.outlineColor),
        shadowEnabled: bool(pick(style, ["shadowEnabled", "shadow_enabled"]), DEFAULT_CAPTION_STYLE.shadowEnabled),
        shadowColor: text(pick(style, ["shadowColor", "shadow_color"]), DEFAULT_CAPTION_STYLE.shadowColor),
        shadowX: number(pick(style, ["shadowX", "shadow_x"]), DEFAULT_CAPTION_STYLE.shadowX),
        shadowY: number(pick(style, ["shadowY", "shadow_y"]), DEFAULT_CAPTION_STYLE.shadowY),
        shadowBlur: number(pick(style, ["shadowBlur", "shadow_blur"]), DEFAULT_CAPTION_STYLE.shadowBlur),
        verticalPosition: number(pick(style, ["verticalPosition", "vertical_position"]), DEFAULT_CAPTION_STYLE.verticalPosition),
        uppercase: bool(style.uppercase, DEFAULT_CAPTION_STYLE.uppercase),
        maxWordsPerCard: number(pick(style, ["maxWordsPerCard", "max_words_per_card"]), DEFAULT_CAPTION_STYLE.maxWordsPerCard),
        animation: (["none", "highlight", "pop", "fade", "slide_left"].includes(text(style.animation)) ? text(style.animation) : DEFAULT_CAPTION_STYLE.animation) as EditTimeline["captions"]["style"]["animation"],
        animationDurationMs: number(pick(style, ["animationDurationMs", "animation_duration_ms"]), DEFAULT_CAPTION_STYLE.animationDurationMs),
        animationIntensity: number(pick(style, ["animationIntensity", "animation_intensity"]), DEFAULT_CAPTION_STYLE.animationIntensity),
        speakerColors: bool(pick(style, ["speakerColors", "speaker_colors"]), DEFAULT_CAPTION_STYLE.speakerColors),
      },
    },
    keep_pauses: true,
    speech_enhance: bool(pick(item, ["speech_enhance", "speechEnhance"])),
    template_id: text(pick(item, ["template_id", "templateId"])) || undefined,
    tag: text(item.tag) || undefined,
    tag_start: number(pick(item, ["tag_start", "tagStart"]), clipStart),
    tag_end: number(pick(item, ["tag_end", "tagEnd"]), clipEnd),
    tag_position: (() => {
      const position = record(pick(item, ["tag_position", "tagPosition"]));
      return { x: number(position.x, 3.3), y: number(position.y, 13.5) };
    })(),
    text_style: normalizeTextOverlayStyle(pick(item, ["text_style", "textStyle"])),
    text_overlays: list(pick(item, ["text_overlays", "textOverlays"])).map((entry, index) => {
      const overlay = record(entry);
      const start = number(overlay.start, summary.start);
      return {
        id: text(overlay.id, `text-${index}-${start}`), text: text(overlay.text), start,
        end: number(overlay.end, start + 5), x: number(overlay.x, 12.5), y: number(overlay.y, 15),
        style: normalizeTextOverlayStyle(overlay.style),
      };
    }).filter((overlay) => overlay.text && overlay.end > overlay.start),
    overlays: list(item.overlays).map((overlay, index) => {
      const entry = record(overlay);
      const start = number(entry.start);
      return {
        id: text(entry.id, `overlay-${index}-${start}`),
        asset: text(entry.asset),
        start,
        end: number(entry.end, start),
        placement: (entry.placement === "story_bottom" ? "story_bottom" : text(entry.placement, "fullscreen") === "free" ? "free" : "fullscreen") as TimelineOverlay["placement"],
        asset_start: number(pick(entry, ["asset_start", "assetStart"]), 0),
        ...(number(entry.asset_duration) > 0 ? { asset_duration: number(entry.asset_duration) } : {}),
        x: number(entry.x, 12.5),
        y: number(entry.y, 15),
        width: number(entry.width, 75),
        ...(number(entry.height) > 0 ? { height: number(entry.height) } : {}),
      };
    }).filter((overlay) => overlay.asset && overlay.end > overlay.start),
    transition: (() => {
      const transition = record(item.transition);
      const style = text(transition.style, "none");
      return {
        enabled: bool(transition.enabled, style !== "none"),
        style: (["none", "cross_fade", "cross_zoom", "zoom_in", "zoom_out", "fade_in", "fade_out"].includes(style) ? style : "none") as NonNullable<EditTimeline["transition"]>["style"],
        duration: Math.min(.8, Math.max(.1, number(transition.duration, .3))),
      };
    })(),
    music: (() => {
      const music = record(item.music);
      const asset = text(music.asset);
      if (!asset) return undefined;
      return {
        asset,
        name: text(music.name, asset.split(/[\\/]/).at(-1)),
        start: number(music.start, summary.start),
        end: number(music.end, summary.end),
        asset_start: number(pick(music, ["asset_start", "assetStart"]), 0),
        volume: number(music.volume, .2),
        fade_in: number(pick(music, ["fade_in", "fadeIn"]), 0),
        fade_out: number(pick(music, ["fade_out", "fadeOut"]), 0),
        ducking: number(music.ducking, 0),
      };
    })(),
    music_tracks: list(pick(item, ["music_tracks", "musicTracks"])).map((entry, index) => {
      const music = record(entry);
      const asset = text(music.asset);
      const start = number(music.start, summary.start);
      return {
        id: text(music.id, `music-${index}-${start}`),
        asset,
        name: text(music.name, asset.split(/[\\/]/).at(-1)),
        start,
        end: number(music.end, summary.end),
        asset_start: number(pick(music, ["asset_start", "assetStart"]), 0),
        volume: number(music.volume, .2),
        fade_in: number(pick(music, ["fade_in", "fadeIn"]), 0),
        fade_out: number(pick(music, ["fade_out", "fadeOut"]), 0),
        ducking: number(music.ducking, 0),
      };
    }).filter((music) => music.asset && music.end > music.start),
    voiceover: (() => {
      const voiceover = record(item.voiceover);
      const asset = text(voiceover.asset);
      if (!asset) return undefined;
      return {
        asset,
        name: text(voiceover.name, asset.split(/[\\/]/).at(-1)),
        start: number(voiceover.start, summary.start),
        end: number(voiceover.end, summary.end),
        asset_start: number(pick(voiceover, ["asset_start", "assetStart"]), 0),
        volume: number(voiceover.volume, 1),
      };
    })(),
    sound_effects: list(pick(item, ["sound_effects", "soundEffects"])).map((entry, index) => {
      const effect = record(entry);
      const asset = text(effect.asset);
      const style = text(effect.style, "pop");
      const start = number(effect.start, summary.start);
      return {
        id: text(effect.id, `sfx-${index}-${start}`), asset, name: text(effect.name, asset.split(/[\\/]/).at(-1)),
        start, end: number(effect.end, start + .4), asset_start: number(pick(effect, ["asset_start", "assetStart"]), 0),
        volume: number(effect.volume, .55), style: (["pop", "whoosh", "impact"].includes(style) ? style : "pop") as "pop" | "whoosh" | "impact",
      };
    }).filter((effect) => effect.asset && effect.end > effect.start),
  };
}

export function normalizeMontagePiece(value: unknown): import("./types").MontagePiece {
  const item = record(value);
  return {
    index: number(item.index),
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    title: text(item.title, "Part"),
    sourceId: text(pick(item, ["source_id", "sourceId"])) || undefined,
    sourceName: text(pick(item, ["source_name", "sourceName"])) || undefined,
    originStart: number(pick(item, ["origin_start", "originStart"])),
    originEnd: number(pick(item, ["origin_end", "originEnd"])),
    start: number(item.start),
    end: number(item.end),
    maxBefore: number(pick(item, ["max_before", "maxBefore"])),
    maxAfter: number(pick(item, ["max_after", "maxAfter"])),
  };
}

function normalizeMontageContextWord(value: unknown): import("./types").MontageContextWord {
  const item = record(value);
  return {
    id: text(item.id),
    start: number(item.start),
    end: number(item.end),
    text: text(item.text),
    speaker: text(item.speaker) || undefined,
  };
}

export function normalizeMontageInfo(value: unknown): import("./types").MontageInfo | undefined {
  const item = record(value);
  const id = text(item.id);
  if (!id) return undefined;
  return {
    id,
    title: text(item.title, "Montage"),
    jobId: text(pick(item, ["job_id", "jobId"])) || undefined,
    pieces: list(item.pieces).map(normalizeMontagePiece),
  };
}

export function normalizeCandidateDetail(value: unknown): CandidateDetail {
  const envelope = record(value);
  const item = record(envelope.candidate ?? envelope.data ?? value);
  const summary = normalizeCandidateSummary(item);
  const montage = normalizeMontageInfo(item.montage);
  const transcript = record(item.transcript);
  const words = list(item.words ?? transcript.words).map(normalizeWord).filter((word) => word.text);
  const segments = list(item.segments ?? transcript.segments).map(normalizeSegment);
  const source = normalizeSource(item.source ?? { id: summary.sourceId, name: summary.sourceName });
  const sourceId = summary.sourceId || source.id;
  // Clips extended before the script kept up with new footage open with the
  // transcript for those parts filled in from their subtitles.
  const timeline = completeCaptionScript(normalizeTimeline(item.timeline ?? item.edit_timeline, summary, words));
  const rawHistory = list(item.edit_history ?? item.history);
  return {
    ...summary,
    ...(montage ? { montage } : {}),
    framingPoints: list(item.framing_points).map((value) => {
      const point = record(value);
      return { time: number(point.time, Number.NaN), note: text(point.note) };
    }).filter((point) => Number.isFinite(point.time)),
    sourceId,
    sourceName: summary.sourceName || source.name,
    mediaUrl: url(pick(item, ["media_url", "proxy_url", "mediaUrl"]) ?? source.mediaUrl, sourceId ? `${API_ROOT}/sources/${encodeURIComponent(sourceId)}/media?proxy=true` : ""),
    waveformUrl: url(pick(item, ["waveform_url", "waveformUrl"]) ?? source.waveformUrl) || (sourceId ? `${API_ROOT}/sources/${encodeURIComponent(sourceId)}/waveform` : undefined),
    sourceDuration: number(pick(item, ["source_duration", "sourceDuration"]) ?? source.duration, Math.max(timeline.clip_end, summary.end)),
    sourceWidth: number(pick(item, ["source_width", "sourceWidth"]) ?? source.width) || undefined,
    sourceDisplayRatio: number(record(item.source).display_ratio) || undefined,
    sourceHeight: number(pick(item, ["source_height", "sourceHeight"]) ?? source.height) || undefined,
    sourceFps: number(pick(item, ["source_fps", "sourceFps", "fps"]) ?? source.fps) || undefined,
    words: timeline.captions.scriptWords ? [...words.filter(w => w.end < timeline.clip_start || w.start > timeline.clip_end), ...timeline.captions.scriptWords].sort((a, b) => a.start - b.start) : words,
    segments,
    timeline,
    editHistory: rawHistory.map((entry, index) => {
      const history = record(entry);
      return {
        id: text(history.id, `edit-${index}`),
        label: text(pick(history, ["label", "action", "description"]), "Timeline edit"),
        createdAt: text(pick(history, ["created_at", "createdAt"])) || undefined,
      };
    }),
  };
}

export function normalizeJob(value: unknown): ProcessingJob {
  const item = record(value);
  let progress = number(pick(item, ["progress", "progress_percent", "percent"]));
  if (progress > 0 && progress <= 1) progress *= 100;
  const targetStage = text(pick(item, ["target_stage", "targetStage"]));
  const createdCount = pick(item, ["created_count", "createdCount"]);
  const directedCount = pick(item, ["directed_count", "directedCount"]);
  const stepTimings = list(pick(item, ["step_timings", "stepTimings"])).map((entry) => {
    const step = record(entry);
    return {
      step: text(step.step),
      startedAt: text(pick(step, ["started_at", "startedAt"])) || undefined,
      ...(typeof step.seconds === "number" ? { seconds: step.seconds } : {}),
      running: bool(step.running),
    };
  }).filter((step) => step.step);
  return {
    id: text(pick(item, ["id", "job_id"])),
    type: text(pick(item, ["type", "job_type", "kind"]), "processing"),
    label: text(pick(item, ["label", "name", "title", "message"]), "Processing media"),
    profileId: text(pick(item, ["profile_id", "profileId"])) || undefined,
    sourceId: text(pick(item, ["source_id", "sourceId"])) || undefined,
    targetStage: (["proxy", "transcript", "candidates", "caption_clip", "auto_reframe", "codex_auto_clip"].includes(targetStage) ? targetStage : undefined) as ProcessingJob["targetStage"],
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    ...(typeof createdCount === "number" ? {
      createdCount,
      directedCount: typeof directedCount === "number" ? directedCount : undefined,
      createdCandidateIds: list(pick(item, ["created_candidate_ids", "createdCandidateIds"])).map((id) => text(id)).filter(Boolean),
      framingReviewIds: list(pick(item, ["framing_review_ids", "framingReviewIds"])).map((id) => text(id)).filter(Boolean),
    } : {}),
    status: normalizeJobStatus(item.status),
    progress: Math.min(100, Math.max(0, progress)),
    message: text(pick(item, ["message", "detail", "status_message"])) || undefined,
    error: text(pick(item, ["error", "error_message"])) || undefined,
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
    ...(stepTimings.length ? { stepTimings } : {}),
  };
}

function normalizeBatch(value: unknown): BatchJob {
  const item = record(value);
  const items = list(item.items).map((value) => {
    const child = record(value);
    const childTarget = text(pick(child, ["target_stage", "targetStage"]));
    let progress = number(child.progress);
    if (progress > 0 && progress <= 1) progress *= 100;
    return {
      jobId: text(pick(child, ["processing_job_id", "jobId"])),
      sourceId: text(pick(child, ["source_id", "sourceId"])),
      filename: text(child.filename, "Source video"),
      status: normalizeJobStatus(child.status),
      progress: Math.min(100, Math.max(0, progress)),
      stage: text(child.stage) || undefined,
      error: text(child.error) || undefined,
      targetStage: (["proxy", "transcript", "candidates"].includes(childTarget) ? childTarget : undefined) as BatchJob["targetStage"],
    };
  });
  let progress = number(item.progress);
  if (progress > 0 && progress <= 1) progress *= 100;
  const batchTarget = text(pick(item, ["target_stage", "targetStage"]));
  return {
    id: text(item.id),
    name: text(item.name, "Processing batch"),
    profileId: text(pick(item, ["profile_id", "profileId"])),
    status: normalizeJobStatus(item.status),
    progress: Math.min(100, Math.max(0, progress)),
    sourceCount: number(pick(item, ["source_count", "sourceCount"]), items.length),
    completedCount: number(pick(item, ["completed_count", "completedCount"]), items.filter((child) => child.status === "completed").length),
    createdBy: (text(pick(item, ["created_by", "createdBy"])) === "agent" ? "agent" : "human_ui"),
    targetStage: (["proxy", "transcript", "candidates"].includes(batchTarget) ? batchTarget : undefined) as BatchJob["targetStage"],
    error: text(item.error) || undefined,
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
    completedAt: text(pick(item, ["completed_at", "completedAt"])) || undefined,
    items,
  };
}

export function normalizeMoment(value: unknown): import("./types").Moment {
  const item = record(value);
  const evidence = record(item.evidence);
  const usedBy = record(pick(item, ["used_by", "usedBy"]));
  const status = text(item.status);
  return {
    id: text(pick(item, ["moment_id", "id"])),
    sourceId: text(pick(item, ["source_id", "sourceId"])),
    sourceName: text(pick(item, ["source", "source_name", "sourceName"])),
    start: number(pick(item, ["start_s", "start"])),
    end: number(pick(item, ["end_s", "end"])),
    duration: number(pick(item, ["duration_s", "duration"])),
    title: text(item.title, "Untitled moment"),
    kind: text(item.kind, "other"),
    score: number(item.score),
    rankScore: number(pick(item, ["rank_score", "rankScore"]), number(item.score)),
    hook: text(item.hook),
    why: text(item.why),
    evidence: {
      replayPeak: pick(evidence, ["replay_peak", "replayPeak"]) === undefined ? undefined : number(pick(evidence, ["replay_peak", "replayPeak"])),
      chapter: text(evidence.chapter) || undefined,
      laughs: evidence.laughs === undefined ? undefined : number(evidence.laughs),
    },
    status: status === "used" || status === "rejected" ? status : "available",
    statusReason: text(pick(item, ["status_reason", "statusReason"])) || undefined,
    usedBy: text(pick(usedBy, ["candidate_id", "candidateId"])) ? {
      candidateId: text(pick(usedBy, ["candidate_id", "candidateId"])),
      clipStatus: text(pick(usedBy, ["clip_status", "clipStatus"])),
      title: text(usedBy.title),
      finishing: bool(usedBy.finishing),
    } : undefined,
  };
}

export function normalizeMontage(value: unknown): import("./types").Montage {
  const item = record(value);
  let progress = number(item.progress);
  if (progress > 0 && progress <= 1) progress *= 100;
  const clips = list(item.clips).map((clip) => {
    const entry = record(clip);
    return {
      candidateId: text(pick(entry, ["candidate_id", "candidateId"])),
      title: text(entry.title, "Clip"),
      sourceId: text(pick(entry, ["source_id", "sourceId"])) || undefined,
      sourceName: text(pick(entry, ["source_name", "sourceName"])) || undefined,
      duration: number(entry.duration),
      missing: bool(entry.missing),
    };
  });
  const estimated = number(pick(item, ["estimated_duration", "estimatedDuration"]));
  return {
    id: text(item.id),
    jobId: text(pick(item, ["job_id", "jobId"])) || undefined,
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    title: text(item.title, "Montage"),
    status: normalizeJobStatus(item.status),
    progress: Math.min(100, Math.max(0, progress)),
    message: text(item.message) || undefined,
    error: text(item.error) || undefined,
    outputPath: text(pick(item, ["output_path", "outputPath"])) || undefined,
    sourceId: text(pick(item, ["source_id", "sourceId"])) || undefined,
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])) || undefined,
    duration: number(item.duration, estimated),
    estimatedDuration: estimated,
    clipCount: number(pick(item, ["clip_count", "clipCount"]), clips.length),
    clips,
    createdBy: text(pick(item, ["created_by", "createdBy"])) || undefined,
    createdAt: text(pick(item, ["created_at", "createdAt"])) || undefined,
    completedAt: text(pick(item, ["completed_at", "completedAt"])) || undefined,
  };
}

function normalizeExport(value: unknown): ExportJob {
  const item = record(value);
  const renderStyle = record(pick(item, ["render_style", "renderStyle"]));
  const optionalRenderNumber = (names: string[]): number | undefined => {
    const value = pick(renderStyle, names);
    return value === undefined || value === null ? undefined : number(value);
  };
  const normalizedJob = normalizeJob(value);
  const exportId = text(pick(item, ["export_id", "exportId", "id"]));
  const jobId = text(pick(item, ["job_id", "jobId"]), normalizedJob.id);
  return {
    ...normalizedJob,
    // Job actions operate on processing_jobs, while open actions operate on exports.
    id: jobId || normalizedJob.id,
    exportId: exportId || undefined,
    jobId: jobId || undefined,
    candidateId: text(pick(item, ["candidate_id", "candidateId"])) || undefined,
    candidateTitle: text(pick(item, ["candidate_title", "candidateTitle"])) || undefined,
    sourceId: text(pick(item, ["source_id", "sourceId"])) || undefined,
    sourceName: text(pick(item, ["source_name", "sourceName"])) || undefined,
    profileId: text(pick(item, ["profile_id", "profileId"])) || undefined,
    profileName: text(pick(item, ["profile_name", "profileName"])) || undefined,
    isDraft: bool(pick(item, ["is_draft", "isDraft"])),
    outputPath: text(pick(item, ["output_path", "outputPath", "path"])) || undefined,
    completedAt: text(pick(item, ["completed_at", "completedAt"])) || undefined,
    timelineRevision: number(pick(item, ["timeline_revision", "timelineRevision"])) || undefined,
    templateId: text(pick(item, ["template_id", "templateId"])) || undefined,
    templateName: text(pick(item, ["template_name", "templateName"])) || undefined,
    renderStyle: Object.keys(renderStyle).length ? {
      provenanceVersion: optionalRenderNumber(["provenance_version", "provenanceVersion"]),
      fingerprint: text(renderStyle.fingerprint) || undefined,
      fontFamily: text(pick(renderStyle, ["font_family", "fontFamily"])) || undefined,
      fontSize: optionalRenderNumber(["font_size", "fontSize"]),
      uppercase: pick(renderStyle, ["uppercase"]) === undefined ? undefined : bool(renderStyle.uppercase),
      primaryColor: text(pick(renderStyle, ["primary_color", "primaryColor"])) || undefined,
      highlightColor: text(pick(renderStyle, ["highlight_color", "highlightColor"])) || undefined,
      outlineColor: text(pick(renderStyle, ["outline_color", "outlineColor"])) || undefined,
      outlineWidth: optionalRenderNumber(["outline_width", "outlineWidth"]),
      verticalPosition: optionalRenderNumber(["vertical_position", "verticalPosition"]),
      maxWordsPerCard: optionalRenderNumber(["max_words_per_card", "maxWordsPerCard"]),
      animation: text(renderStyle.animation) || undefined,
      animationDurationMs: optionalRenderNumber(["animation_duration_ms", "animationDurationMs"]),
      animationIntensity: optionalRenderNumber(["animation_intensity", "animationIntensity"]),
      format: text(renderStyle.format) || undefined,
      width: optionalRenderNumber(["width"]),
      height: optionalRenderNumber(["height"]),
      fps: optionalRenderNumber(["fps"]),
      layout: text(renderStyle.layout) || undefined,
      cropX: optionalRenderNumber(["crop_x", "cropX"]),
      cropY: optionalRenderNumber(["crop_y", "cropY"]),
      zoom: optionalRenderNumber(["zoom"]),
      quality: optionalRenderNumber(["quality"]),
      folderTemplate: text(pick(renderStyle, ["folder_template", "folderTemplate"])) || undefined,
      filenameTemplate: text(pick(renderStyle, ["filename_template", "filenameTemplate"])) || undefined,
    } : undefined,
    styleSource: (["export_snapshot", "timeline_revision"].includes(text(pick(item, ["style_source", "styleSource"])))
      ? text(pick(item, ["style_source", "styleSource"]))
      : undefined) as ExportJob["styleSource"],
  };
}

function normalizeApprovedExportPreview(value: unknown): ApprovedExportPreview {
  const item = record(value);
  const counts = record(item.counts);
  return {
    profileId: text(pick(item, ["profile_id", "profileId"])),
    profileName: text(pick(item, ["profile_name", "profileName"])),
    templateId: text(pick(item, ["template_id", "templateId"])) || undefined,
    templateName: text(pick(item, ["template_name", "templateName"])) || undefined,
    templateArchived: bool(pick(item, ["template_archived", "templateArchived"])),
    counts: {
      approved: number(counts.approved),
      ready: number(counts.ready),
      alreadyQueued: number(pick(counts, ["already_queued", "alreadyQueued"])),
      alreadyExported: number(pick(counts, ["already_exported", "alreadyExported"])),
      blocked: number(counts.blocked),
      attention: number(counts.attention),
    },
    items: list(item.items).map((value) => {
      const candidate = record(value);
      const state = text(candidate.state);
      return {
        candidateId: text(pick(candidate, ["candidate_id", "candidateId"])),
        candidateTitle: text(pick(candidate, ["candidate_title", "candidateTitle"]), "Approved clip"),
        sourceName: text(pick(candidate, ["source_name", "sourceName"]), "Local source"),
        templateId: text(pick(candidate, ["template_id", "templateId"])) || undefined,
        templateName: text(pick(candidate, ["template_name", "templateName"]), "Saved clip style"),
        timelineRevision: pick(candidate, ["timeline_revision", "timelineRevision"]) === undefined || pick(candidate, ["timeline_revision", "timelineRevision"]) === null
          ? undefined : number(pick(candidate, ["timeline_revision", "timelineRevision"])),
        timelineFingerprint: text(pick(candidate, ["timeline_fingerprint", "timelineFingerprint"])) || undefined,
        state: (["ready", "queued", "exported", "blocked"].includes(state) ? state : "blocked") as import("./types").ApprovedExportState,
        attention: list(candidate.attention).map((entry) => text(entry)).filter(Boolean),
        blockedReasons: list(pick(candidate, ["blocked_reasons", "blockedReasons"])).map((entry) => text(entry)).filter(Boolean),
        currentExportId: text(pick(candidate, ["current_export_id", "currentExportId"])) || undefined,
        currentExportStatus: text(pick(candidate, ["current_export_status", "currentExportStatus"])) || undefined,
      };
    }),
    fingerprint: text(item.fingerprint),
    readOnly: bool(pick(item, ["read_only", "readOnly"])),
    requiresConfirmation: bool(pick(item, ["requires_confirmation", "requiresConfirmation"])),
    message: text(item.message),
  };
}

function normalizeApprovedExportResult(value: unknown): ApprovedExportResult {
  const item = record(value);
  return {
    profileId: text(pick(item, ["profile_id", "profileId"])),
    templateId: text(pick(item, ["template_id", "templateId"])) || undefined,
    requestedCount: number(pick(item, ["requested_count", "requestedCount"])),
    queuedCount: number(pick(item, ["queued_count", "queuedCount"])),
    failedCount: number(pick(item, ["failed_count", "failedCount"])),
    queued: list(item.queued).map((value) => {
      const queued = record(value);
      return {
        candidateId: text(pick(queued, ["candidate_id", "candidateId"])),
        candidateTitle: text(pick(queued, ["candidate_title", "candidateTitle"]), "Approved clip"),
        export: queued.export ? normalizeExport(queued.export) : undefined,
        job: queued.job ? normalizeJob(queued.job) : undefined,
      };
    }),
    failures: list(item.failures).map((value) => {
      const failure = record(value);
      return {
        candidateId: text(pick(failure, ["candidate_id", "candidateId"])),
        candidateTitle: text(pick(failure, ["candidate_title", "candidateTitle"]), "Approved clip"),
        error: text(failure.error),
      };
    }),
    publishingEnabled: bool(pick(item, ["publishing_enabled", "publishingEnabled"])),
    message: text(item.message),
  };
}

export function normalizeBootstrap(value: unknown): BootstrapData {
  const envelope = record(value);
  const item = record(envelope.data ?? value);
  const activeProfile = item.profile ?? item.active_profile;
  const activeProfileObject = record(activeProfile);
  const profiles = list(item.profiles).map(normalizeProfile);
  if (!profiles.length && Object.keys(activeProfileObject).length) profiles.push(normalizeProfile(activeProfileObject));
  const capabilities = record(item.capabilities);
  const rawSetupOffer = pick(item, ["setupOffer", "setup_offer"]);
  return {
    apiVersion: text(pick(item, ["apiVersion", "api_version"])) || undefined,
    appVersion: text(pick(item, ["appVersion", "app_version", "version"])) || undefined,
    setupOffer: rawSetupOffer === undefined ? undefined : bool(rawSetupOffer),
    profiles,
    templates: list(item.templates).map(normalizeTemplate),
    activeProfileId: text(pick(item, ["activeProfileId", "active_profile_id"]) ?? pick(activeProfileObject, ["id", "profile_id"])) || profiles[0]?.id,
    activeSourceId: text(pick(item, ["activeSourceId", "active_source_id"])) || undefined,
    activeLinkImportId: text(item.activeLinkImportId) || undefined,
    sources: list(item.sources).map(normalizeSource),
    candidates: list(item.candidates ?? item.review_queue).map(normalizeCandidateSummary),
    jobs: list(item.jobs ?? item.processing_jobs).map(normalizeJob),
    batches: list(item.batches ?? item.batch_jobs).map(normalizeBatch),
    exports: list(item.exports ?? item.export_jobs).map(normalizeExport),
    montages: list(item.montages).map(normalizeMontage),
    notifications: list(item.notifications).map(normalizeNotification),
    unreadNotifications: number(pick(item, ["unread_notifications", "unreadNotifications"])),
    capabilities: {
      ollamaAvailable: bool(pick(capabilities, ["ollamaAvailable", "ollama_available"])),
      ollamaDetected: bool(pick(capabilities, ["ollamaDetected", "ollama_detected"])),
      ollamaModel: text(pick(capabilities, ["ollamaModel", "ollama_model"])) || undefined,
      ollamaReason: text(pick(capabilities, ["ollamaReason", "ollama_reason"])) || undefined,
      agentEnabled: bool(pick(capabilities, ["agentEnabled", "agent_enabled"]), true),
      hardwareAcceleration: text(pick(capabilities, ["hardwareAcceleration", "hardware_acceleration"])) || undefined,
      channel: text(pick(capabilities, ["channel"])) === "beta" ? "beta" : "stable",
    },
  };
}

export type VideoLinkMode = "auto" | "studio" | "caption" | "auto_reframe";
export interface VideoLinkTransfer {
  id: string;
  mode: VideoLinkMode;
  profileId: string;
  templateId?: string | null;
  model?: string | null;
  state: "working" | "adding" | "cancelling" | "cancelled" | "completed" | "failed" | "duplicate";
  stage: string;
  title: string;
  received: number;
  total: number;
  speed: number;
  directory: string;
  error?: string;
  sourceId?: string;
  jobId?: string;
}

export class ApiError extends Error {
  status: number;
  details?: Record<string, unknown>;

  constructor(message: string, status: number, details?: Record<string, unknown>) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

async function request(path: string, options: RequestInit = {}): Promise<unknown> {
  const response = await fetch(`${API_ROOT}${path}`, {
    ...options,
    headers: {
      ...(typeof options.body === "string" ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  const contentType = response.headers.get("content-type") ?? "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const details = record(payload);
    throw new ApiError(text(pick(details, ["detail", "message", "error"]), `Request failed (${response.status})`), response.status, details);
  }
  return payload;
}

function normalizeAgentResponse(value: unknown, fallbackMessage = "Command accepted.", planIdOverride?: string): AgentResponse {
  const payload = record(value);
  const preview = record(payload.job_preview ?? payload.preview);
  const previewTargetStage = text(pick(preview, ["target_stage", "targetStage"]));
  const explanation = record(pick(payload, ["candidate_explanation", "candidateExplanation"]));
  const explanationScores = record(explanation.scores);
  const rawReviewQueue = pick(payload, ["review_queue", "reviewQueue"]);
  const batch = record(payload.batch);
  return {
    message: text(pick(payload, ["message", "response", "text"]), fallbackMessage),
    planId: planIdOverride ?? (text(pick(payload, ["plan_id", "planId"])) || undefined),
    batchId: text(batch.id) || text(pick(payload, ["batch_id", "batchId"])) || undefined,
    plannerProvider: text(pick(payload, ["planner_provider", "plannerProvider"])) || undefined,
    ollamaFallbackReason: text(pick(payload, ["ollama_fallback_reason", "ollamaFallbackReason"])) || undefined,
    recovered: bool(payload.recovered),
    recoveredRequest: text(pick(payload, ["request_text", "requestText"])) || undefined,
    recoveredAt: text(pick(payload, ["created_at", "createdAt"])) || undefined,
    jobPreview: Object.keys(preview).length
      ? {
          goal: text(pick(preview, ["goal", "interpreted_goal"])) || undefined,
          profile: text(preview.profile) || undefined,
          sources: list(preview.sources).map((item) => text(item)).filter(Boolean),
          expectedVideos: preview.expected_videos === undefined ? undefined : number(preview.expected_videos),
          estimatedStorage: text(preview.estimated_storage) || undefined,
          processing: text(preview.processing) || undefined,
          targetStage: (["proxy", "transcript", "candidates"].includes(previewTargetStage) ? previewTargetStage : undefined) as "proxy" | "transcript" | "candidates" | undefined,
          output: text(preview.output) || undefined,
          ambiguity: text(pick(preview, ["ambiguity", "permission_issue"])) || undefined,
          interpretation: text(preview.interpretation) || undefined,
          plannerProvider: text(pick(preview, ["planner_provider", "plannerProvider"])) || undefined,
          plannerWarnings: list(pick(preview, ["planner_warnings", "plannerWarnings"])).map((item) => text(item)).filter(Boolean),
        }
      : undefined,
    job: payload.job ? normalizeJob(payload.job) : undefined,
    draftOnly: bool(pick(payload, ["draft_only", "draftOnly"])),
    templateRollout: normalizeAgentTemplateRollout(pick(payload, ["template_rollout", "templateRollout"])),
    templateDefaultChange: normalizeAgentTemplateDefaultChange(pick(payload, ["template_default_change", "templateDefaultChange"])),
    templateUpdate: normalizeAgentTemplateUpdate(pick(payload, ["template_update", "templateUpdate"])),
    templateCapture: normalizeAgentTemplateCapture(pick(payload, ["template_capture", "templateCapture"])),
    clipAdjustment: normalizeAgentClipAdjustment(pick(payload, ["clip_adjustment", "clipAdjustment"])),
    cropSuggestion: normalizeAgentCropSuggestion(pick(payload, ["crop_suggestion", "cropSuggestion"])),
    deadAirSuggestion: normalizeAgentDeadAirSuggestion(pick(payload, ["dead_air_suggestion", "deadAirSuggestion"])),
    reactionTailSuggestion: normalizeAgentReactionTailSuggestion(pick(payload, ["reaction_tail_suggestion", "reactionTailSuggestion"])),
    setupSuggestion: normalizeAgentSetupSuggestion(pick(payload, ["setup_suggestion", "setupSuggestion"])),
    hookSuggestion: normalizeAgentHookSuggestion(pick(payload, ["hook_suggestion", "hookSuggestion"])),
    candidateReprocessing: normalizeAgentCandidateReprocessing(pick(payload, ["candidate_reprocessing", "candidateReprocessing"])),
    reviewQueue: rawReviewQueue === undefined ? undefined : list(rawReviewQueue).map(normalizeCandidateSummary),
    reviewQueuePassageCount: pick(payload, ["review_queue_passage_count", "reviewQueuePassageCount"]) === undefined ? undefined : number(pick(payload, ["review_queue_passage_count", "reviewQueuePassageCount"])),
    candidateExplanation: Object.keys(explanation).length ? {
      candidateId: text(pick(explanation, ["candidate_id", "candidateId"])),
      title: text(explanation.title, "Clip explanation"),
      sourceName: text(pick(explanation, ["source_name", "sourceName"])),
      status: normalizeStatus(explanation.status),
      overallScore: number(pick(explanation, ["overall_score", "overallScore"])),
      scores: normalizeScores(explanationScores, explanation),
      rationale: text(explanation.rationale),
      warnings: list(explanation.warnings).map((item) => text(item)).filter(Boolean),
    } : undefined,
    versionComparison: normalizeVersionComparison(pick(payload, ["version_comparison", "versionComparison"])),
    reviewHistory: normalizeReviewHistory(pick(payload, ["review_history", "reviewHistory"])),
    priorUse: normalizeCandidatePriorUse(pick(payload, ["prior_use", "priorUse"])),
    systemReadiness: normalizeSystemReadiness(pick(payload, ["system_readiness", "systemReadiness"])),
    exportReadiness: normalizeExportReadiness(pick(payload, ["export_readiness", "exportReadiness"])),
    exportStatus: normalizeAgentExportStatus(pick(payload, ["export_status", "exportStatus"])),
    templateUsage: normalizeTemplateUsageReport(pick(payload, ["template_usage", "templateUsage"])),
    templateComparison: normalizeTemplateComparison(pick(payload, ["template_comparison", "templateComparison"])),
    templateHistory: normalizeAgentTemplateHistory(pick(payload, ["template_history", "templateHistory"])),
    templateVerification: pick(payload, ["template_verification", "templateVerification"]) === undefined ? undefined : normalizeTemplateVerification(pick(payload, ["template_verification", "templateVerification"])),
    requiresConfirmation: bool(pick(payload, ["requires_confirmation", "requiresConfirmation"])),
  };
}

export interface PlaybackStorageStatus {
  limit_gb: number; used_bytes: number; protected_bytes: number; reclaimable_bytes: number;
  over_budget: boolean; message: string; freed_bytes?: number; deferred?: boolean;
}

let cachedBootstrap: { etag: string; data: BootstrapData } | null = null;
let bootstrapRequestSeq = 0;

export const api = {
  async playbackStorage(): Promise<PlaybackStorageStatus> { return await request('/storage/playback') as PlaybackStorageStatus; },
  async setPlaybackStorageLimit(gb: number): Promise<PlaybackStorageStatus> { return await request(`/storage/playback?limit_gb=${gb}`, {method:'PUT'}) as PlaybackStorageStatus; },
  async cleanPlaybackStorage(): Promise<PlaybackStorageStatus> { return await request('/storage/playback/clean', {method:'POST'}) as PlaybackStorageStatus; },
  async renewPlaybackLease(candidateId: string): Promise<void> { await request(`/candidates/${encodeURIComponent(candidateId)}/playback-lease`, {method:'POST'}); },
  imageMakerHistory: (id: string) => request(`/candidates/${encodeURIComponent(id)}/image-maker`) as Promise<ImageMakerTurn[]>,
  imageMakerSend: (id: string, payload: {request_id:string;message:string;timeline:EditTimeline;aspect:string;include_video?:boolean;source_time?:number}) => request(`/candidates/${encodeURIComponent(id)}/image-maker`, {method:"POST",body:JSON.stringify(payload)}) as Promise<ImageMakerTurn>,
  imageMakerStop: (id: string, turn: string) => request(`/candidates/${encodeURIComponent(id)}/image-maker/${encodeURIComponent(turn)}/stop`, {method:"POST"}),
  async bootstrap(): Promise<BootstrapData> {
    if (typeof fetch === "function") {
      const seq = ++bootstrapRequestSeq;
      const headers: Record<string, string> = {};
      if (cachedBootstrap?.etag) headers["If-None-Match"] = cachedBootstrap.etag;
      const response = await fetch(`${API_ROOT}/bootstrap`, { headers });
      if (response.status === 304 && cachedBootstrap) {
        return cachedBootstrap.data;
      }
      if (!response.ok) {
        const raw = await response.text().catch(() => "");
        let message = raw || `HTTP ${response.status}`;
        let details: Record<string, unknown> | undefined;
        try {
          const parsed = JSON.parse(raw) as { detail?: unknown; message?: unknown };
          if (parsed.detail && typeof parsed.detail === "object" && !Array.isArray(parsed.detail)) {
            details = parsed.detail as Record<string, unknown>;
          }
          if (typeof parsed.detail === "string" && parsed.detail.trim()) message = parsed.detail;
          else if (typeof parsed.message === "string" && parsed.message.trim()) message = parsed.message;
        } catch {
          // keep plain text or HTTP status fallback
        }
        throw new ApiError(message, response.status, details);
      }
      const data = normalizeBootstrap(await response.json());
      const etag = response.headers?.get?.("etag") || "";
      if (seq === bootstrapRequestSeq) {
        cachedBootstrap = etag ? { etag, data } : null;
      }
      return data;
    }
    return normalizeBootstrap(await request("/bootstrap"));
  },
  async rememberActiveProfile(profileId: string): Promise<{ activeProfileId: string; remembered: boolean }> {
    const payload = record(await request("/preferences/active-profile", {
      method: "PUT",
      body: JSON.stringify({ profile_id: profileId }),
    }));
    return {
      activeProfileId: text(pick(payload, ["active_profile_id", "activeProfileId"])),
      remembered: bool(payload.remembered),
    };
  },
  async rememberActiveSource(sourceId: string): Promise<{ activeSourceId: string; remembered: boolean }> {
    const payload = record(await request("/preferences/active-source", {
      method: "PUT",
      body: JSON.stringify({ source_id: sourceId }),
    }));
    return {
      activeSourceId: text(pick(payload, ["active_source_id", "activeSourceId"])),
      remembered: bool(payload.remembered),
    };
  },
  async agentDraft(profileId: string): Promise<{ profileId: string; text: string; updatedAt?: string }> {
    const params = new URLSearchParams({ profile_id: profileId });
    const payload = record(await request(`/preferences/agent-draft?${params.toString()}`));
    return {
      profileId: text(pick(payload, ["profile_id", "profileId"])),
      text: text(payload.text),
      updatedAt: text(pick(payload, ["updated_at", "updatedAt"])) || undefined,
    };
  },
  async rememberAgentDraft(profileId: string, draftText: string): Promise<{ profileId: string; text: string; remembered: boolean }> {
    const payload = record(await request("/preferences/agent-draft", {
      method: "PUT",
      body: JSON.stringify({ profile_id: profileId, text: draftText }),
    }));
    return {
      profileId: text(pick(payload, ["profile_id", "profileId"])),
      text: text(payload.text),
      remembered: bool(payload.remembered),
    };
  },
  async agentTemplatePreference(profileId: string): Promise<{ profileId: string; templateId?: string; updatedAt?: string }> {
    const params = new URLSearchParams({ profile_id: profileId });
    const payload = record(await request(`/preferences/agent-template?${params.toString()}`));
    return {
      profileId: text(pick(payload, ["profile_id", "profileId"])),
      templateId: text(pick(payload, ["template_id", "templateId"])) || undefined,
      updatedAt: text(pick(payload, ["updated_at", "updatedAt"])) || undefined,
    };
  },
  async rememberAgentTemplate(profileId: string, templateId: string): Promise<{ profileId: string; templateId: string; remembered: boolean }> {
    const payload = record(await request("/preferences/agent-template", {
      method: "PUT",
      body: JSON.stringify({ profile_id: profileId, template_id: templateId }),
    }));
    return {
      profileId: text(pick(payload, ["profile_id", "profileId"])),
      templateId: text(pick(payload, ["template_id", "templateId"])),
      remembered: bool(payload.remembered),
    };
  },
  async agentStatus(refresh = false): Promise<AgentRuntimeStatus> {
    const payload = record(await request(`/agent/status${refresh ? "?refresh=true" : ""}`));
    const ranking = record(pick(payload, ["candidate_ranking", "candidateRanking"]));
    const ollama = record(payload.ollama);
    const transcription = record(payload.transcription);
    return {
      defaultPlanner: "deterministic",
      deterministicToolsActive: bool(pick(payload, ["deterministic_tools_active", "deterministicToolsActive"]), true),
      candidateRanking: {
        engine: text(ranking.engine, "transparent deterministic page rules"),
        usesLanguageModel: bool(pick(ranking, ["uses_language_model", "usesLanguageModel"])),
      },
      ollama: {
        detected: bool(ollama.detected),
        available: bool(ollama.available),
        model: text(ollama.model, "Ollama"),
        reason: text(ollama.reason) || undefined,
        optInPerRequest: bool(pick(ollama, ["opt_in_per_request", "optInPerRequest"]), true),
        role: text(ollama.role, "structured command interpretation only"),
      },
      transcription: {
        engine: text(transcription.engine, "faster-whisper"),
        model: text(transcription.model),
        devicePreference: text(pick(transcription, ["device_preference", "devicePreference"])),
        localOnly: bool(pick(transcription, ["local_only", "localOnly"]), true),
      },
      privacy: "local_only",
    };
  },
  async notifications(limit = 100): Promise<AppNotification[]> {
    return list(await request(`/notifications?limit=${encodeURIComponent(limit)}`)).map(normalizeNotification);
  },
  async markNotificationsRead(ids?: string[]): Promise<{ updated: number; unread: number }> {
    const payload = record(await request("/notifications/read", { method: "POST", body: JSON.stringify({ ids }) }));
    return { updated: number(payload.updated), unread: number(payload.unread) };
  },
  async selectSource(): Promise<string | null> {
    const payload = record(await request("/dialog/select-source", { method: "POST" }));
    return text(pick(payload, ["path", "selected_path", "file"])) || null;
  },
  async editorVideoDuration(asset: string): Promise<number> {
    const filename = asset.split(/[\\/]/).at(-1) ?? "";
    const result = record(await request(`/editor-media/${encodeURIComponent(filename)}/metadata`));
    const duration = number(result.duration_seconds);
    if (!(duration > 0) || !Number.isFinite(duration)) throw new Error("Could not read this video's length.");
    return duration;
  },
  async editorMedia(): Promise<EditorMediaAsset[]> {
    return list(await request("/editor-media")).map((value) => {
      const item = record(value);
      const kind = text(item.kind);
      return {
        id: text(item.id),
        name: text(item.name),
        kind: (["image", "video", "audio"].includes(kind) ? kind : "image") as EditorMediaAsset["kind"],
        asset: text(item.asset),
        url: url(item.url),
        sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
        modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
        durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])) || undefined,
      };
    }).filter((item) => item.id && item.asset);
  },
  async musicCatalog(): Promise<MusicCatalogTrack[]> {
    return list(await request("/music/catalog")).map((value) => {
      const item = record(value);
      const category = text(item.category);
      return {
        id: text(item.id),
        name: text(item.name),
        kind: "audio" as const,
        asset: text(item.asset),
        url: url(item.url),
        sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
        modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
        durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])) || undefined,
        category: (["Ambient", "Cinematic", "Comedy", "Upbeat"].includes(category) ? category : "Ambient") as MusicCatalogTrack["category"],
        mood: text(item.mood),
        bpm: number(item.bpm),
        color: text(item.color, "#7f8a98"),
      };
    }).filter((item) => item.id && item.asset);
  },
  async prepareMusic(trackId: string): Promise<MusicCatalogTrack> {
    const payload = record(await request(`/music/${encodeURIComponent(trackId)}/prepare`, { method: "POST" }));
    const item = record(payload.asset);
    const category = text(item.category);
    return {
      id: text(item.id), name: text(item.name), kind: "audio", asset: text(item.asset), url: url(item.url),
      sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
      modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
      durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])) || undefined,
      category: (["Ambient", "Cinematic", "Comedy", "Upbeat"].includes(category) ? category : "Ambient") as MusicCatalogTrack["category"],
      mood: text(item.mood), bpm: number(item.bpm), color: text(item.color, "#7f8a98"),
    };
  },
  async importEditorMedia(): Promise<EditorMediaAsset | null> {
    const payload = record(await request("/dialog/import-editor-media", { method: "POST" }));
    if (bool(payload.cancelled)) return null;
    const item = record(payload.asset);
    const kind = text(item.kind);
    return {
      id: text(item.id),
      name: text(item.name),
      kind: (["image", "video", "audio"].includes(kind) ? kind : "image") as EditorMediaAsset["kind"],
      asset: text(item.asset),
      url: url(item.url),
      sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
      modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
      durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])) || undefined,
    };
  },
  async uploadEditorMedia(file: File): Promise<EditorMediaAsset> {
    const payload = record(await request(`/editor-media/upload?filename=${encodeURIComponent(file.name)}`, { method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" } }));
    const item = record(payload.asset);
    const kind = text(item.kind);
    return {
      id: text(item.id), name: text(item.name),
      kind: (["image", "video", "audio"].includes(kind) ? kind : "image") as EditorMediaAsset["kind"],
      asset: text(item.asset), url: url(item.url), sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
      modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
      durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])) || undefined,
    };
  },
  async generateVoiceover(script: string, voice: "Microsoft George" | "Microsoft Hazel" | "Microsoft Susan" | "Microsoft Zira Desktop", stability: number): Promise<EditorMediaAsset> {
    const payload = record(await request("/voiceover/generate", { method: "POST", body: JSON.stringify({ script, voice, stability }) }));
    const item = record(payload.asset);
    return {
      id: text(item.id), name: text(item.name), kind: "audio", asset: text(item.asset), url: url(item.url),
      sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
      modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
      durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])),
    };
  },
  async generateSoundEffect(style: "pop" | "whoosh" | "impact"): Promise<EditorMediaAsset> {
    const payload = record(await request("/sfx/generate", { method: "POST", body: JSON.stringify({ style }) }));
    const item = record(payload.asset);
    return {
      id: text(item.id), name: text(item.name), kind: "audio", asset: text(item.asset), url: url(item.url),
      sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])),
      modifiedAt: text(pick(item, ["modified_at", "modifiedAt"])) || undefined,
      durationSeconds: number(pick(item, ["duration_seconds", "durationSeconds"])),
    };
  },
  async importLink(url: string, mode: VideoLinkMode, profileId: string, templateId?: string, model?: string): Promise<VideoLinkTransfer> {
    return await request("/link-imports", {
      method: "POST",
      body: JSON.stringify({ url, mode, profile_id: profileId, template_id: templateId, model }),
    }) as VideoLinkTransfer;
  },
  async linkStatus(id: string): Promise<VideoLinkTransfer> {
    return await request("/link-imports/" + encodeURIComponent(id), { signal: AbortSignal.timeout(12000) }) as VideoLinkTransfer;
  },
  async cancelLink(id: string): Promise<VideoLinkTransfer> {
    return await request("/link-imports/" + encodeURIComponent(id) + "/cancel", { method: "POST" }) as VideoLinkTransfer;
  },
  async checkDuplicateSource(path: string): Promise<DuplicateSourceCheck> {
    const payload = record(await request("/sources/check-duplicate", {
      method: "POST",
      body: JSON.stringify({ path }),
    }));
    const sourceValue = payload.source;
    return {
      duplicate: bool(payload.duplicate),
      sha256: text(payload.sha256),
      sourceId: text(pick(payload, ["source_id", "sourceId"])) || undefined,
      source: sourceValue ? normalizeSource(sourceValue) : undefined,
    };
  },
  async relinkSource(sourceId: string, path: string): Promise<SourceRelinkResult> {
    const payload = record(await request(`/sources/${encodeURIComponent(sourceId)}/relink`, {
      method: "PUT",
      body: JSON.stringify({ path }),
    }));
    return {
      source: normalizeSource(payload.source),
      previousPath: text(pick(payload, ["previous_path", "previousPath"])),
      newPath: text(pick(payload, ["new_path", "newPath"])),
      sha256: text(payload.sha256),
      changed: bool(payload.changed),
      projectDataChanged: bool(pick(payload, ["project_data_changed", "projectDataChanged"])),
    };
  },
  async importSource(path: string, profileId?: string, templateId?: string, model?: string, autoClip = true): Promise<{ source?: Source; job?: ProcessingJob }> {
    const payload = record(await request("/sources/import", {
      method: "POST",
      body: JSON.stringify({ path, profile_id: profileId, template_id: templateId, auto_clip: autoClip, model }),
    }));
    const sourceValue = payload.source ?? payload.data;
    return {
      source: sourceValue ? normalizeSource(sourceValue) : undefined,
      job: payload.job ? normalizeJob(payload.job) : undefined,
    };
  },
  async importCaptionClip(path: string, profileId?: string, templateId?: string): Promise<{ source?: Source; job?: ProcessingJob }> {
    const payload = record(await request("/sources/import-caption-clip", {
      method: "POST",
      body: JSON.stringify({ path, profile_id: profileId, template_id: templateId }),
    }));
    const sourceValue = payload.source ?? payload.data;
    return {
      source: sourceValue ? normalizeSource(sourceValue) : undefined,
      job: payload.job ? normalizeJob(payload.job) : undefined,
    };
  },
  async importAutoReframeClip(path: string, profileId?: string, templateId?: string): Promise<{ source?: Source; job?: ProcessingJob }> {
    const payload = record(await request("/sources/import-auto-reframe", {
      method: "POST",
      body: JSON.stringify({ path, profile_id: profileId, template_id: templateId }),
    }));
    const sourceValue = payload.source ?? payload.data;
    return {
      source: sourceValue ? normalizeSource(sourceValue) : undefined,
      job: payload.job ? normalizeJob(payload.job) : undefined,
    };
  },
  async processSource(sourceId: string, profileId: string, templateId?: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/process`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, template_id: templateId }),
    }));
  },
  async autoClipSource(sourceId: string, profileId: string, templateId?: string, model?: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/auto-clip`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, template_id: templateId, model }),
    }));
  },
  async prepareEditPreview(candidateId: string, segments: {sourceStart: number; sourceEnd: number}[], retry = false): Promise<PreparedPlayback> {
    const value = await request(`/candidates/${encodeURIComponent(candidateId)}/edit-preview`, { method: "POST", body: JSON.stringify({segments, retry}) }) as PreparedPlayback;
    return { ...value, media_url: url(value.media_url) };
  },
  async playbackInfo(sourceId: string): Promise<{ optimized: boolean; proxy_ready: boolean; audio_playable: boolean; audio_codec: string; media_url: string; message: string }> {
    const value = record(await request(`/sources/${encodeURIComponent(sourceId)}/playback`));
    // An older server never reports silent originals; assume sound plays.
    return { optimized: bool(value.optimized), proxy_ready: bool(value.proxy_ready), audio_playable: value.audio_playable !== false, audio_codec: text(value.audio_codec), media_url: url(value.media_url), message: text(value.message) };
  },
  async createSourceProxy(sourceId: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/proxy`, { method: "POST" }));
  },
  async transcribeSource(sourceId: string, profileId: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/transcribe`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId }),
    }));
  },
  async analyzeSource(sourceId: string, profileId: string, templateId?: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/analyze`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, template_id: templateId }),
    }));
  },
  async sourceDetails(sourceId: string): Promise<SourceDetails> {
    return normalizeSourceDetails(await request(`/sources/${encodeURIComponent(sourceId)}`));
  },
  async createCandidate(sourceId: string, profileId: string, start: number, end: number): Promise<CandidateSummary> {
    return normalizeCandidateSummary(await request(`/sources/${encodeURIComponent(sourceId)}/candidates`, {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, start, end }),
    }));
  },
  async nameSourceSpeaker(sourceId: string, speakerId: string, displayName?: string, profileId?: string, rememberForProfile = false): Promise<SpeakerNameResult> {
    const speaker = record(await request(`/sources/${encodeURIComponent(sourceId)}/speakers/${encodeURIComponent(speakerId)}`, {
      method: "PUT",
      body: JSON.stringify({
        display_name: displayName?.trim() || null,
        profile_id: profileId,
        remember_for_profile: rememberForProfile,
      }),
    }));
    return {
      id: text(speaker.id),
      label: text(speaker.label),
      displayName: text(pick(speaker, ["display_name", "displayName"])) || undefined,
      confidence: speaker.confidence === undefined || speaker.confidence === null ? undefined : number(speaker.confidence),
      profileId: text(pick(speaker, ["profile_id", "profileId"])) || undefined,
      rememberedForProfile: bool(pick(speaker, ["remembered_for_profile", "rememberedForProfile"])),
    };
  },
  async identifySourceSpeakers(sourceId: string, expectedSpeakers?: number): Promise<ProcessingJob> {
    return normalizeJob(await request(`/sources/${encodeURIComponent(sourceId)}/speakers/identify`, {
      method: "POST",
      body: JSON.stringify({ expected_speakers: expectedSpeakers ?? null }),
    }));
  },
  async candidate(id: string): Promise<CandidateDetail> {
    return normalizeCandidateDetail(await request(`/candidates/${encodeURIComponent(id)}`));
  },
  async previewCandidate(id: string, signal: AbortSignal): Promise<CandidateDetail> {
    return normalizeCandidateDetail(await request(`/candidates/${encodeURIComponent(id)}?preview_only=true`, { signal }));
  },
  async candidateMetadata(id: string): Promise<CandidateSummary> {
    return normalizeCandidateSummary(await request(`/candidates/${encodeURIComponent(id)}/metadata`));
  },
  async systemReadiness(profileId: string): Promise<SystemReadiness> {
    const readiness = normalizeSystemReadiness(await request(`/system/readiness?profile_id=${encodeURIComponent(profileId)}`));
    if (!readiness) throw new ApiError("System readiness was unavailable.", 500);
    return readiness;
  },
  async candidateExportReadiness(id: string): Promise<CandidateExportReadiness> {
    const readiness = normalizeExportReadiness(await request(`/candidates/${encodeURIComponent(id)}/export-readiness`));
    if (!readiness) throw new ApiError("Export readiness was unavailable.", 500);
    return readiness;
  },
  async spellingDictionary(profileId: string): Promise<SpellingEntry[]> {
    return list(await request(`/profiles/${encodeURIComponent(profileId)}/dictionary`)).map((value) => {
      const item = record(value);
      return {
        id: number(item.id),
        incorrect: text(item.incorrect),
        replacement: text(item.replacement),
        useCount: number(pick(item, ["use_count", "useCount"])),
      };
    });
  },
  async profileInsights(profileId: string): Promise<ProfileInsights> {
    const item = record(await request(`/profiles/${encodeURIComponent(profileId)}/insights`));
    const counts = record(item.counts);
    const performanceSummary = record(pick(item, ["performance_summary", "performanceSummary"]));
    const correctionSummary = record(pick(item, ["correction_summary", "correctionSummary"]));
    const rankingProposal = record(pick(item, ["ranking_weight_proposal", "rankingWeightProposal"]));
    const timingProposal = record(pick(item, ["timing_preference_proposal", "timingPreferenceProposal"]));
    const captionDictionaryProposal = record(pick(item, ["caption_dictionary_proposal", "captionDictionaryProposal"]));
    const performanceRankingProposal = record(pick(item, ["performance_ranking_proposal", "performanceRankingProposal"]));
    const performanceCurrentWeights = record(pick(performanceRankingProposal, ["current_weights", "currentWeights"]));
    const performanceSuggestedWeights = record(pick(performanceRankingProposal, ["suggested_weights", "suggestedWeights"]));
    const currentTiming = record(pick(timingProposal, ["current_timing", "currentTiming"]));
    const suggestedTiming = record(pick(timingProposal, ["suggested_timing", "suggestedTiming"]));
    const currentWeights = record(pick(rankingProposal, ["current_weights", "currentWeights"]));
    const suggestedWeights = record(pick(rankingProposal, ["suggested_weights", "suggestedWeights"]));
    const topPerformerValue = pick(performanceSummary, ["top_performer", "topPerformer"]);
    const performanceEvidence = text(pick(performanceSummary, ["evidence_level", "evidenceLevel"]));
    return {
      profileId: text(pick(item, ["profile_id", "profileId"]), profileId),
      generatedAt: text(pick(item, ["generated_at", "generatedAt"])) || undefined,
      counts: {
        total: number(counts.total),
        pending: number(counts.pending),
        decided: number(counts.decided),
        approved: number(counts.approved),
        rejected: number(counts.rejected),
        exported: number(counts.exported),
      },
      approvalRate: item.approval_rate === null || item.approval_rate === undefined ? undefined : number(item.approval_rate),
      averageReviewSeconds: item.average_review_seconds === null || item.average_review_seconds === undefined ? undefined : number(item.average_review_seconds),
      evidenceLevel: (["early", "growing", "established"].includes(text(item.evidence_level)) ? text(item.evidence_level) : "early") as ProfileInsights["evidenceLevel"],
      componentSignals: list(item.component_signals).map((value) => {
        const signal = record(value);
        return {
          component: text(signal.component),
          approvedAverage: signal.approved_average === null || signal.approved_average === undefined ? undefined : number(signal.approved_average),
          rejectedAverage: signal.rejected_average === null || signal.rejected_average === undefined ? undefined : number(signal.rejected_average),
          delta: signal.delta === null || signal.delta === undefined ? undefined : number(signal.delta),
        };
      }),
      rejectionReasons: list(item.rejection_reasons).map((value) => {
        const reason = record(value);
        return { reason: text(reason.reason), count: number(reason.count) };
      }),
      scoreBands: list(item.score_bands).map((value) => {
        const band = record(value);
        return {
          label: text(band.label),
          decided: number(band.decided),
          approved: number(band.approved),
          rejected: number(band.rejected),
          approvalRate: band.approval_rate === null || band.approval_rate === undefined ? undefined : number(band.approval_rate),
        };
      }),
      recommendations: list(item.recommendations).map((value) => text(value)).filter(Boolean),
      rankingWeightProposal: {
        eligible: bool(rankingProposal.eligible),
        proposalId: text(pick(rankingProposal, ["proposal_id", "proposalId"])) || undefined,
        minimumDecisions: number(pick(rankingProposal, ["minimum_decisions", "minimumDecisions"]), 10),
        decided: number(rankingProposal.decided),
        approved: number(rankingProposal.approved),
        rejected: number(rankingProposal.rejected),
        reason: text(rankingProposal.reason),
        maximumShiftPercentagePoints: number(pick(rankingProposal, ["maximum_shift_percentage_points", "maximumShiftPercentagePoints"]), 3),
        currentWeights: Object.fromEntries(Object.entries(currentWeights).map(([key, value]) => [key, number(value)])),
        suggestedWeights: Object.fromEntries(Object.entries(suggestedWeights).map(([key, value]) => [key, number(value)])),
        changes: list(rankingProposal.changes).map((value) => {
          const change = record(value);
          return {
            component: text(change.component),
            current: number(change.current),
            suggested: number(change.suggested),
            change: number(change.change),
            approvedRejectedDelta: number(pick(change, ["approved_rejected_delta", "approvedRejectedDelta"])),
          };
        }),
      },
      timingPreferenceProposal: Object.keys(timingProposal).length ? {
        eligible: bool(timingProposal.eligible),
        proposalId: text(pick(timingProposal, ["proposal_id", "proposalId"])) || undefined,
        minimumAdjustedClips: number(pick(timingProposal, ["minimum_adjusted_clips", "minimumAdjustedClips"]), 5),
        humanEditedClips: number(pick(timingProposal, ["human_edited_clips", "humanEditedClips"])),
        reason: text(timingProposal.reason),
        maximumPaddingShiftMs: number(pick(timingProposal, ["maximum_padding_shift_ms", "maximumPaddingShiftMs"]), 1000),
        minimumDirectionConsistency: number(pick(timingProposal, ["minimum_direction_consistency", "minimumDirectionConsistency"]), .7),
        currentTiming: {
          setupPaddingMs: number(pick(currentTiming, ["setup_padding_ms", "setupPaddingMs"])),
          endingPaddingMs: number(pick(currentTiming, ["ending_padding_ms", "endingPaddingMs"])),
          preserveReaction: bool(pick(currentTiming, ["preserve_reaction", "preserveReaction"])),
        },
        suggestedTiming: {
          setupPaddingMs: number(pick(suggestedTiming, ["setup_padding_ms", "setupPaddingMs"])),
          endingPaddingMs: number(pick(suggestedTiming, ["ending_padding_ms", "endingPaddingMs"])),
          preserveReaction: bool(pick(suggestedTiming, ["preserve_reaction", "preserveReaction"])),
        },
        changes: list(timingProposal.changes).map((value) => {
          const change = record(value);
          return {
            field: text(change.field) as "setup_padding_ms" | "ending_padding_ms",
            currentMs: number(pick(change, ["current_ms", "currentMs"])),
            suggestedMs: number(pick(change, ["suggested_ms", "suggestedMs"])),
            changeMs: number(pick(change, ["change_ms", "changeMs"])),
            sampleCount: number(pick(change, ["sample_count", "sampleCount"])),
            directionConsistency: number(pick(change, ["direction_consistency", "directionConsistency"])),
            averageHumanShiftSeconds: number(pick(change, ["average_human_shift_seconds", "averageHumanShiftSeconds"])),
          };
        }),
      } : undefined,
      captionDictionaryProposal: Object.keys(captionDictionaryProposal).length ? {
        eligible: bool(captionDictionaryProposal.eligible),
        proposalId: text(pick(captionDictionaryProposal, ["proposal_id", "proposalId"])) || undefined,
        minimumCorrectedClips: number(pick(captionDictionaryProposal, ["minimum_corrected_clips", "minimumCorrectedClips"]), 2),
        humanCorrectionCount: number(pick(captionDictionaryProposal, ["human_correction_count", "humanCorrectionCount"])),
        observedClipCount: number(pick(captionDictionaryProposal, ["observed_clip_count", "observedClipCount"])),
        original: text(captionDictionaryProposal.original) || undefined,
        corrected: text(captionDictionaryProposal.corrected) || undefined,
        reason: text(captionDictionaryProposal.reason),
        futureTranscriptionsOnly: bool(pick(captionDictionaryProposal, ["future_transcriptions_only", "futureTranscriptionsOnly"])),
        existingClipsChanged: bool(pick(captionDictionaryProposal, ["existing_clips_changed", "existingClipsChanged"])),
      } : undefined,
      performanceRankingProposal: Object.keys(performanceRankingProposal).length ? {
        eligible: bool(performanceRankingProposal.eligible),
        proposalId: text(pick(performanceRankingProposal, ["proposal_id", "proposalId"])) || undefined,
        minimumTrackedClips: number(pick(performanceRankingProposal, ["minimum_tracked_clips", "minimumTrackedClips"]), 5),
        trackedClips: number(pick(performanceRankingProposal, ["tracked_clips", "trackedClips"])),
        reason: text(performanceRankingProposal.reason),
        maximumShiftPercentagePoints: number(pick(performanceRankingProposal, ["maximum_shift_percentage_points", "maximumShiftPercentagePoints"]), 2),
        usesRawViewsAlone: bool(pick(performanceRankingProposal, ["uses_raw_views_alone", "usesRawViewsAlone"])),
        qualitySignals: list(pick(performanceRankingProposal, ["quality_signals", "qualitySignals"])).map((value) => text(value)).filter(Boolean),
        currentWeights: Object.fromEntries(Object.entries(performanceCurrentWeights).map(([key, value]) => [key, number(value)])),
        suggestedWeights: Object.fromEntries(Object.entries(performanceSuggestedWeights).map(([key, value]) => [key, number(value)])),
        changes: list(performanceRankingProposal.changes).map((value) => {
          const change = record(value);
          return {
            component: text(change.component),
            current: number(change.current),
            suggested: number(change.suggested),
            change: number(change.change),
            performanceRankCorrelation: number(pick(change, ["performance_rank_correlation", "performanceRankCorrelation"])),
          };
        }),
      } : undefined,
      performanceSummary: {
        trackedClips: number(pick(performanceSummary, ["tracked_clips", "trackedClips"])),
        observations: number(performanceSummary.observations),
        latestTotalViews: number(pick(performanceSummary, ["latest_total_views", "latestTotalViews"])),
        averageEngagementRate: performanceSummary.average_engagement_rate === null || performanceSummary.average_engagement_rate === undefined ? undefined : number(performanceSummary.average_engagement_rate),
        averageWatchPercent: performanceSummary.average_watch_percent === null || performanceSummary.average_watch_percent === undefined ? undefined : number(performanceSummary.average_watch_percent),
        evidenceLevel: (["early", "growing", "established"].includes(performanceEvidence) ? performanceEvidence : "early") as ProfileInsights["performanceSummary"]["evidenceLevel"],
        topPerformer: topPerformerValue ? normalizePerformanceEntry(topPerformerValue) : undefined,
      },
      performanceEntries: list(pick(item, ["performance_entries", "performanceEntries"])).map(normalizePerformanceEntry),
      correctionSummary: {
        timelineCount: number(pick(correctionSummary, ["timeline_count", "timelineCount"])),
        editedClips: number(pick(correctionSummary, ["edited_clips", "editedClips"])),
        humanRevisions: number(pick(correctionSummary, ["human_revisions", "humanRevisions"])),
        evidenceLevel: (["early", "growing", "established"].includes(text(pick(correctionSummary, ["evidence_level", "evidenceLevel"]))) ? text(pick(correctionSummary, ["evidence_level", "evidenceLevel"])) : "early") as ProfileInsights["correctionSummary"]["evidenceLevel"],
        trimAdjustedClips: number(pick(correctionSummary, ["trim_adjusted_clips", "trimAdjustedClips"])),
        averageStartShiftSeconds: correctionSummary.average_start_shift_seconds === null || correctionSummary.average_start_shift_seconds === undefined ? undefined : number(correctionSummary.average_start_shift_seconds),
        averageEndShiftSeconds: correctionSummary.average_end_shift_seconds === null || correctionSummary.average_end_shift_seconds === undefined ? undefined : number(correctionSummary.average_end_shift_seconds),
        averageDurationChangeSeconds: correctionSummary.average_duration_change_seconds === null || correctionSummary.average_duration_change_seconds === undefined ? undefined : number(correctionSummary.average_duration_change_seconds),
        startEarlier: number(pick(correctionSummary, ["start_earlier", "startEarlier"])),
        startLater: number(pick(correctionSummary, ["start_later", "startLater"])),
        endEarlier: number(pick(correctionSummary, ["end_earlier", "endEarlier"])),
        endLater: number(pick(correctionSummary, ["end_later", "endLater"])),
        captionCorrections: number(pick(correctionSummary, ["caption_corrections", "captionCorrections"])),
        lineBreakChanges: number(pick(correctionSummary, ["line_break_changes", "lineBreakChanges"])),
        recurringCaptionCorrections: list(pick(correctionSummary, ["recurring_caption_corrections", "recurringCaptionCorrections"])).map((value) => { const entry = record(value); return { original: text(entry.original), corrected: text(entry.corrected), count: number(entry.count) }; }),
        cropAdjustedClips: number(pick(correctionSummary, ["crop_adjusted_clips", "cropAdjustedClips"])),
        averageZoomChange: correctionSummary.average_zoom_change === null || correctionSummary.average_zoom_change === undefined ? undefined : number(correctionSummary.average_zoom_change),
        layoutChangedClips: number(pick(correctionSummary, ["layout_changed_clips", "layoutChangedClips"])),
        captionStyleChangedClips: number(pick(correctionSummary, ["caption_style_changed_clips", "captionStyleChangedClips"])),
        outputFormatChangedClips: number(pick(correctionSummary, ["output_format_changed_clips", "outputFormatChangedClips"])),
        manualCuts: number(pick(correctionSummary, ["manual_cuts", "manualCuts"])),
        guidance: list(correctionSummary.guidance).map((value) => text(value)).filter(Boolean),
        automaticChangesApplied: bool(pick(correctionSummary, ["automatic_changes_applied", "automaticChangesApplied"])),
      },
      automaticChangesApplied: bool(pick(item, ["automatic_changes_applied", "automaticChangesApplied"])),
    };
  },
  async monitors(profileId?: string): Promise<DiscoveryMonitor[]> {
    const query = profileId ? `?profile_id=${encodeURIComponent(profileId)}` : "";
    return list(await request(`/monitors${query}`)).map(normalizeMonitor);
  },
  async createMonitor(profileId: string, name: string, locator: string, permissionBasis: DiscoveryMonitor["permissionBasis"], checkIntervalMinutes = 360): Promise<DiscoveryMonitor> {
    return normalizeMonitor(await request("/monitors", {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, name, kind: "rss_atom", locator, permission_basis: permissionBasis, check_interval_minutes: checkIntervalMinutes }),
    }));
  },
  async setMonitorEnabled(monitorId: string, enabled: boolean): Promise<DiscoveryMonitor> {
    return normalizeMonitor(await request(`/monitors/${encodeURIComponent(monitorId)}/enabled`, { method: "PUT", body: JSON.stringify({ enabled }) }));
  },
  async setMonitorSchedule(monitorId: string, enabled: boolean): Promise<DiscoveryMonitor> {
    return normalizeMonitor(await request(`/monitors/${encodeURIComponent(monitorId)}/schedule`, { method: "PUT", body: JSON.stringify({ enabled }) }));
  },
  async checkMonitor(monitorId: string): Promise<MonitorCheckResult> {
    const payload = record(await request(`/monitors/${encodeURIComponent(monitorId)}/check`, { method: "POST" }));
    return {
      monitor: normalizeMonitor(payload.monitor),
      seen: number(payload.seen),
      newItems: number(payload.new),
      items: list(payload.items).map(normalizeDiscoveredItem),
    };
  },
  async discoveredItems(profileId?: string, query?: string, limit = 100): Promise<DiscoveredItem[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (profileId) params.set("profile_id", profileId);
    if (query) params.set("q", query);
    return list(await request(`/discovered-items?${params.toString()}`)).map(normalizeDiscoveredItem);
  },
  async linkDiscoveredSource(itemId: string, sourceId: string): Promise<DiscoveredItem> {
    return normalizeDiscoveredItem(await request(`/discovered-items/${encodeURIComponent(itemId)}/source`, { method: "PUT", body: JSON.stringify({ source_id: sourceId }) }));
  },
  async unlinkDiscoveredSource(itemId: string): Promise<DiscoveredItem> {
    return normalizeDiscoveredItem(await request(`/discovered-items/${encodeURIComponent(itemId)}/source`, { method: "DELETE" }));
  },
  async recordPerformance(candidateId: string, platform: string, metrics: PerformanceMetrics, observedAt?: string): Promise<PerformanceEntry> {
    return normalizePerformanceEntry(await request(`/candidates/${encodeURIComponent(candidateId)}/performance`, {
      method: "POST",
      body: JSON.stringify({
        platform,
        views: metrics.views,
        likes: metrics.likes,
        comments: metrics.comments,
        shares: metrics.shares,
        saves: metrics.saves,
        average_watch_percent: metrics.averageWatchPercent,
        observed_at: observedAt,
      }),
    }));
  },
  async applyLearningProposal(profileId: string, proposalId: string): Promise<{ applied: boolean; profile: Profile; message: string }> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/learning-proposal/apply`, {
      method: "POST",
      body: JSON.stringify({ proposal_id: proposalId }),
    }));
    return {
      applied: bool(payload.applied),
      profile: normalizeProfile(payload.profile),
      message: text(payload.message),
    };
  },
  async applyTimingLearningProposal(profileId: string, proposalId: string): Promise<{ applied: boolean; profile: Profile; message: string }> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/timing-learning-proposal/apply`, {
      method: "POST",
      body: JSON.stringify({ proposal_id: proposalId }),
    }));
    return {
      applied: bool(payload.applied),
      profile: normalizeProfile(payload.profile),
      message: text(payload.message),
    };
  },
  async applyCaptionDictionaryProposal(profileId: string, proposalId: string): Promise<{ applied: boolean; entry: SpellingEntry; message: string }> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/caption-dictionary-proposal/apply`, {
      method: "POST",
      body: JSON.stringify({ proposal_id: proposalId }),
    }));
    const entry = record(payload.entry);
    return {
      applied: bool(payload.applied),
      entry: {
        id: number(entry.id),
        incorrect: text(entry.incorrect),
        replacement: text(entry.replacement),
        useCount: number(pick(entry, ["use_count", "useCount"])),
      },
      message: text(payload.message),
    };
  },
  async applyPerformanceRankingProposal(profileId: string, proposalId: string): Promise<{ applied: boolean; profile: Profile; message: string }> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/performance-ranking-proposal/apply`, {
      method: "POST",
      body: JSON.stringify({ proposal_id: proposalId }),
    }));
    return {
      applied: bool(payload.applied),
      profile: normalizeProfile(payload.profile),
      message: text(payload.message),
    };
  },
  async templates(profileId?: string, includeArchived = false): Promise<ClipTemplate[]> {
    const params = new URLSearchParams();
    if (profileId) params.set("profile_id", profileId);
    if (includeArchived) params.set("include_archived", "true");
    const query = params.size ? `?${params.toString()}` : "";
    return list(await request(`/templates${query}`)).map(normalizeTemplate);
  },
  async archiveTemplate(templateId: string): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/templates/${encodeURIComponent(templateId)}/archive`, { method: "POST" }));
  },
  async unarchiveTemplate(templateId: string): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/templates/${encodeURIComponent(templateId)}/unarchive`, { method: "POST" }));
  },
  async templateBackups(): Promise<import("./types").TemplateBackup[]> {
    return list(await request("/template-backups")).map(normalizeTemplateBackup);
  },
  async backupTemplate(templateId: string): Promise<import("./types").TemplateBackupResult> {
    const payload = record(await request(`/templates/${encodeURIComponent(templateId)}/backup`, { method: "POST" }));
    return { backup: normalizeTemplateBackup(payload.backup), folder: text(payload.folder), message: text(payload.message) };
  },
  async restoreTemplateBackup(fileName: string, targetProfileId: string, makeDefault = false): Promise<import("./types").TemplateBackupRestoreResult> {
    const payload = record(await request(`/template-backups/${encodeURIComponent(fileName)}/restore`, {
      method: "POST",
      body: JSON.stringify({ target_profile_id: targetProfileId, make_default: makeDefault }),
    }));
    return {
      restored: bool(payload.restored),
      matchedExisting: bool(pick(payload, ["matched_existing", "matchedExisting"])),
      template: normalizeTemplate(payload.template),
      revisionCount: number(pick(payload, ["revision_count", "revisionCount"])),
      madeDefault: bool(pick(payload, ["made_default", "madeDefault"])),
      backup: normalizeTemplateBackup(payload.backup),
      message: text(payload.message),
    };
  },
  async openTemplateBackupFolder(): Promise<void> {
    await request("/template-backups/open-folder", { method: "POST" });
  },
  async libraryBackups(): Promise<import("./types").LibraryBackup[]> {
    return list(await request("/library-backups")).map(normalizeLibraryBackup);
  },
  async backupLibrary(): Promise<import("./types").LibraryBackupResult> {
    const payload = record(await request("/library-backups", { method: "POST" }));
    return { backup: normalizeLibraryBackup(payload.backup), message: text(payload.message) };
  },
  async verifyLibraryBackup(fileName: string): Promise<import("./types").LibraryBackup> {
    return normalizeLibraryBackup(await request(`/library-backups/${encodeURIComponent(fileName)}/verify`));
  },
  async openLibraryBackupFolder(): Promise<void> {
    await request("/library-backups/open-folder", { method: "POST" });
  },
  async fonts(): Promise<LocalFontCatalogue> {
    const payload = record(await request("/fonts"));
    const fonts = list(payload.fonts).map((value) => text(value)).filter(Boolean);
    const customFonts = list(pick(payload, ["custom_fonts", "customFonts"])).map((value) => {
      const item = record(value);
      return {
        id: text(item.id), family: text(item.family), fileName: text(pick(item, ["file_name", "fileName"])),
        sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])), url: url(item.url),
      };
    }).filter((item) => item.id && item.family);
    return {
      fonts,
      ...(customFonts.length ? { customFonts } : {}),
      count: number(payload.count, fonts.length),
      source: text(payload.source) === "windows_registry" ? "windows_registry" : "safe_fallback",
      localOnly: bool(pick(payload, ["local_only", "localOnly"]), true),
    };
  },
  async uploadFont(file: File): Promise<import("./types").CustomFont> {
    const payload = record(await request(`/fonts/upload?filename=${encodeURIComponent(file.name)}`, {
      method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" },
    }));
    const item = record(payload.font);
    return {
      id: text(item.id), family: text(item.family), fileName: text(pick(item, ["file_name", "fileName"])),
      sizeBytes: number(pick(item, ["size_bytes", "sizeBytes"])), url: url(item.url),
    };
  },
  async uploadBrandLogo(file: File): Promise<{ filename: string; asset: string; url: string }> {
    const payload = record(await request(`/brand-logos/upload?filename=${encodeURIComponent(file.name)}`, {
      method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" },
    }));
    const item = record(payload.logo);
    return {
      filename: text(item.filename),
      asset: text(item.asset),
      url: url(text(item.url)),
    };
  },
  async uploadAiTemplateReference(file: File): Promise<{
    id: string;
    filename: string;
    kind: "image" | "video";
    width: number;
    height: number;
    fps: number | null;
    duration: number | null;
    frameCount: number;
    previewUrl: string;
  }> {
    const payload = record(await request(`/templates/ai-references/upload?filename=${encodeURIComponent(file.name)}`, {
      method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" },
    }));
    const item = record(payload.reference);
    return {
      id: text(item.id),
      filename: text(item.filename),
      kind: text(item.kind) === "video" ? "video" : "image",
      width: number(item.width),
      height: number(item.height),
      fps: item.fps != null ? number(item.fps) : null,
      duration: item.duration != null ? number(item.duration) : null,
      frameCount: number(pick(item, ["frame_count", "frameCount"]), 1),
      previewUrl: url(text(pick(item, ["preview_url", "previewUrl"]))),
    };
  },
  async generateAiTemplate(body: {
    referenceIds: string[];
    notes?: string;
    model?: string;
    profileId?: string;
    previousDraft?: Record<string, unknown> | null;
    refinement?: string;
  }): Promise<{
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
  }> {
    const payload = record(await request("/templates/ai-generate", {
      method: "POST",
      body: JSON.stringify({
        reference_ids: body.referenceIds,
        notes: body.notes ?? "",
        model: body.model || null,
        profile_id: body.profileId || null,
        previous_draft: body.previousDraft ?? null,
        refinement: body.refinement || null,
      }),
    }));
    const clipping = record(pick(payload, ["ai_clipping", "aiClipping"]));
    const maxSec = pick(clipping, ["max_clip_seconds", "maxClipSeconds"]);
    const backdrop = text(pick(payload, ["preview_backdrop_url", "previewBackdropUrl"]));
    return {
      templateName: text(pick(payload, ["template_name", "templateName"]), "AI Brand Style"),
      showNameSuggestion: text(pick(payload, ["show_name_suggestion", "showNameSuggestion"])),
      summary: text(payload.summary),
      observations: list(payload.observations).map((entry) => text(entry)).filter(Boolean),
      fontMatchNote: text(pick(payload, ["font_match_note", "fontMatchNote"])),
      templateConfig: record(pick(payload, ["template_config", "templateConfig"])),
      aiClipping: {
        maxClipSeconds: typeof maxSec === "number" && Number.isFinite(maxSec) ? maxSec : null,
        aiInstructions: text(pick(clipping, ["ai_instructions", "aiInstructions"])),
      },
      modelUsed: text(pick(payload, ["model_used", "modelUsed"])),
      providerUsed: text(pick(payload, ["provider_used", "providerUsed"])),
      previewBackdropUrl: backdrop ? url(backdrop) : null,
    };
  },
  async templateRevisions(templateId: string): Promise<TemplateRevision[]> {
    return list(await request(`/templates/${encodeURIComponent(templateId)}/revisions`)).map(normalizeTemplateRevision);
  },
  async restoreTemplateRevision(templateId: string, revision: number): Promise<TemplateRestoreResult> {
    const payload = record(await request(`/templates/${encodeURIComponent(templateId)}/revisions/${revision}/restore`, { method: "POST" }));
    return {
      template: normalizeTemplate(payload.template),
      restored: bool(payload.restored),
      sourceRevision: number(pick(payload, ["source_revision", "sourceRevision"])),
      createdRevision: number(pick(payload, ["created_revision", "createdRevision"])),
      message: text(payload.message),
    };
  },
  async profilePresets(): Promise<ProfilePreset[]> {
    return list(await request("/profile-presets")).map(normalizeProfilePreset);
  },
  async createProfile(name: string, baseProfileId?: string, presetId?: string): Promise<Profile> {
    return normalizeProfile(await request("/profiles", {
      method: "POST",
      body: JSON.stringify({ name, base_profile_id: baseProfileId, preset_id: presetId }),
    }));
  },
  async createTemplate(profileId: string, name: string, config: Record<string, unknown>, makeDefault = true): Promise<ClipTemplate> {
    return normalizeTemplate(await request("/templates", {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, name, config, make_default: makeDefault }),
    }));
  },
  async updateProfileConfig(profileId: string, config: Record<string, unknown>): Promise<Profile> {
    return normalizeProfile(await request(`/profiles/${encodeURIComponent(profileId)}/config`, {
      method: "PUT",
      body: JSON.stringify({ config }),
    }));
  },
  async duplicateTemplate(templateId: string, name?: string, makeDefault = false): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/templates/${encodeURIComponent(templateId)}/duplicate`, {
      method: "POST",
      body: JSON.stringify({ name, make_default: makeDefault }),
    }));
  },
  async compareTemplates(leftTemplateId: string, rightTemplateId: string): Promise<TemplateComparison> {
    const normalized = normalizeTemplateComparison(await request(`/templates/${encodeURIComponent(leftTemplateId)}/compare/${encodeURIComponent(rightTemplateId)}`));
    if (!normalized) throw new ApiError("Template comparison was unavailable.", 500);
    return normalized;
  },
  async templateUsage(profileId: string, templateId?: string): Promise<TemplateUsageReport> {
    const params = new URLSearchParams();
    if (templateId) params.set("template_id", templateId);
    const suffix = params.size ? `?${params.toString()}` : "";
    const normalized = normalizeTemplateUsageReport(await request(`/profiles/${encodeURIComponent(profileId)}/template-usage${suffix}`));
    if (!normalized) throw new ApiError("Template usage was unavailable.", 500);
    return normalized;
  },
  async verifyTemplateRender(templateId: string): Promise<TemplateVerification> {
    return normalizeTemplateVerification(await request(`/templates/${encodeURIComponent(templateId)}/verify-render`, { method: "POST" }));
  },
  async templateVerifications(profileId: string): Promise<TemplateVerification[]> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/template-verifications`));
    return list(payload.verifications).map(normalizeTemplateVerification);
  },
  templateVerificationFrameUrl(templateId: string, fingerprint: string): string {
    return `${API_ROOT}/templates/${encodeURIComponent(templateId)}/verification-frame?fingerprint=${encodeURIComponent(fingerprint)}`;
  },
  templateVerificationVideoUrl(templateId: string, fingerprint: string): string {
    return `${API_ROOT}/templates/${encodeURIComponent(templateId)}/verification-video?fingerprint=${encodeURIComponent(fingerprint)}`;
  },
  async copyTemplateToProfile(templateId: string, targetProfileId: string, name?: string, makeDefault = false): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/templates/${encodeURIComponent(templateId)}/copy-to-profile`, {
      method: "POST",
      body: JSON.stringify({ target_profile_id: targetProfileId, name, make_default: makeDefault }),
    }));
  },
  async updateTemplate(template: ClipTemplate): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/templates/${encodeURIComponent(template.id)}`, {
      method: "PUT",
      body: JSON.stringify({ name: template.name, config: template.config }),
    }));
  },
  async setDefaultTemplate(profileId: string, templateId: string): Promise<ClipTemplate> {
    return normalizeTemplate(await request(`/profiles/${encodeURIComponent(profileId)}/default-template/${encodeURIComponent(templateId)}`, { method: "PUT" }));
  },
  async previewTemplateRollout(templateId: string, statuses: import("./types").TemplateRolloutStatus[]): Promise<import("./types").TemplateRolloutResult> {
    return normalizeTemplateRollout(await request(`/templates/${encodeURIComponent(templateId)}/rollout-preview`, { method: "POST", body: JSON.stringify({ statuses }) }));
  },
  async applyTemplateRollout(templateId: string, statuses: import("./types").TemplateRolloutStatus[]): Promise<import("./types").TemplateRolloutResult> {
    return normalizeTemplateRollout(await request(`/templates/${encodeURIComponent(templateId)}/apply-to-clips`, { method: "POST", body: JSON.stringify({ statuses }) }));
  },
  async polishCaptions(id: string, timingOnly = false): Promise<ProcessingJob> {
    return normalizeJob(await request(`/candidates/${encodeURIComponent(id)}/captions/polish${timingOnly ? "?timing_only=true" : ""}`, { method: "POST" }));
  },
  async captionPolishResult(id: string, jobId: string): Promise<{ status: string; stage: string; error?: string; result: import("./components/CaptionPolish").PolishResult | null }> {
    return await request(`/candidates/${encodeURIComponent(id)}/captions/polish/${encodeURIComponent(jobId)}`) as { status: string; stage: string; error?: string; result: import("./components/CaptionPolish").PolishResult | null };
  },
  async applyCaptionPolish(id: string, jobId: string): Promise<void> {
    await request(`/candidates/${encodeURIComponent(id)}/captions/polish/${encodeURIComponent(jobId)}/apply`, { method: "POST" });
  },
  async rememberSpelling(profileId: string, incorrect: string, replacement: string): Promise<SpellingEntry> {
    const item = record(await request(`/profiles/${encodeURIComponent(profileId)}/dictionary`, {
      method: "POST",
      body: JSON.stringify({ incorrect, replacement }),
    }));
    return {
      id: number(item.id),
      incorrect: text(item.incorrect),
      replacement: text(item.replacement),
      useCount: number(pick(item, ["use_count", "useCount"])),
    };
  },
  async forgetSpelling(profileId: string, entryId: number): Promise<void> {
    await request(`/profiles/${encodeURIComponent(profileId)}/dictionary/${encodeURIComponent(entryId)}`, { method: "DELETE" });
  },
  /** Measures each part's loudness and returns matching levels. Saves nothing. */
  async suggestAudioLevels(id: string, timeline: Pick<EditTimeline, "clip_start" | "clip_end" | "volume">): Promise<import("./lib/audioLevels").AudioLevelSuggestion> {
    const payload = record(await request(`/candidates/${encodeURIComponent(id)}/audio-levels/suggest`, {
      method: "POST",
      body: JSON.stringify({ timeline: { clip_start: timeline.clip_start, clip_end: timeline.clip_end, volume: timeline.volume } }),
    }));
    const loudness = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : undefined;
    return {
      targetLufs: number(pick(payload, ["target_lufs", "targetLufs"]), -14),
      summary: text(payload.summary),
      levels: list(pick(payload, ["audio_levels", "audioLevels"])).map((entry, index) => {
        const level = record(entry);
        const start = number(level.start);
        return { id: text(level.id, `level-auto-${index}`), start, end: number(level.end, start), gain: Math.min(4, Math.max(0, number(level.gain, 1))) };
      }).filter((level) => level.end > level.start),
      parts: list(payload.parts).map((entry, index) => {
        const part = record(entry);
        return {
          label: text(part.label, `Part ${index + 1}`), start: number(part.start), end: number(part.end),
          loudness: loudness(part.loudness), gain: number(part.gain, 1), note: text(part.note),
        };
      }),
    };
  },
  async saveTimeline(id: string, timeline: EditTimeline, expectedRevision?: number): Promise<number> {
    const query = expectedRevision === undefined ? "" : `?expected_revision=${encodeURIComponent(expectedRevision)}`;
    const payload = record(await request(`/candidates/${encodeURIComponent(id)}/timeline${query}`, { method: "PUT", body: JSON.stringify(timeline) }));
    return number(pick(payload, ["revision", "timeline_revision"]), expectedRevision === undefined ? 0 : expectedRevision + 1);
  },
  async framingStatus(id: string): Promise<import("./lib/useFramingSync").FramingStatus> {
    return await request(`/portrait/clips/${encodeURIComponent(id)}/editing-status`) as import("./lib/useFramingSync").FramingStatus;
  },
  async timelineRevisions(id: string, options: { before?: number; hideAutosaves?: boolean; limit?: number } = {}): Promise<TimelineRevisionSummary[]> {
    const params = new URLSearchParams();
    if (options.before) params.set("before_revision", String(options.before));
    if (options.hideAutosaves) params.set("hide_autosaves", "true");
    if (options.limit) params.set("limit", String(options.limit));
    const payload = await request(`/candidates/${encodeURIComponent(id)}/timeline/revisions${params.size ? `?${params}` : ""}`);
    return (Array.isArray(payload) ? payload : []).map((item) => {
      const row = record(item);
      return {
        revision: number(pick(row, ["revision"])),
        author: text(pick(row, ["author"])) || "human_ui",
        reason: text(pick(row, ["reason"])),
        createdAt: text(pick(row, ["created_at", "createdAt"])),
        sceneCount: number(pick(row, ["scene_count", "sceneCount"])),
        cutCount: number(pick(row, ["cut_count", "cutCount"])),
        sourceSpan: number(pick(row, ["source_span", "sourceSpan"])) || undefined,
        duration: number(pick(row, ["duration"])),
      };
    });
  },
  async restoreTimelineRevision(id: string, revision: number): Promise<void> {
    await request(`/candidates/${encodeURIComponent(id)}/timeline/revisions/${encodeURIComponent(revision)}/restore`, { method: "POST" });
  },
  async analyseCameraTracking(id: string, timeline: EditTimeline, focus: CameraFocus, movementSpeed: CameraMovement): Promise<CameraTrackingResult> {
    return normalizeCameraTracking(await request(`/candidates/${encodeURIComponent(id)}/camera-tracking/analyse`, {
      method: "POST",
      body: JSON.stringify({ timeline, focus, movement_speed: movementSpeed }),
    }));
  },
  async trackCameraSubject(
    id: string,
    timeline: EditTimeline,
    sceneStart: number,
    sceneEnd: number,
    seed: { x: number; y: number; width: number; height: number },
    movementSpeed: CameraMovement,
    seedTime?: number,
  ): Promise<SubjectTrackingResult> {
    return normalizeSubjectTracking(await request(`/candidates/${encodeURIComponent(id)}/camera-tracking/track-subject`, {
      method: "POST",
      body: JSON.stringify({
        timeline,
        scene_start: sceneStart,
        scene_end: sceneEnd,
        seed_time: seedTime,
        seed,
        movement_speed: movementSpeed,
      }),
    }));
  },
  async setCandidateStatus(id: string, status: CandidateStatus, rejectionReason?: string, timeSpentMs?: number): Promise<CandidateSummary | undefined> {
    const payload = await request(`/candidates/${encodeURIComponent(id)}/status`, {
      method: "POST",
      body: JSON.stringify({ status, rejection_reason: rejectionReason, time_spent_ms: timeSpentMs }),
    });
    const item = record(payload);
    return Object.keys(item).length ? normalizeCandidateSummary(item.candidate ?? item) : undefined;
  },
  async approvedExportPreview(profileId: string, templateId?: string): Promise<ApprovedExportPreview> {
    const params = new URLSearchParams();
    if (templateId) params.set("template_id", templateId);
    const query = params.size ? `?${params.toString()}` : "";
    return normalizeApprovedExportPreview(await request(
      `/profiles/${encodeURIComponent(profileId)}/approved-export-preview${query}`,
    ));
  },
  async queueApprovedExports(profileId: string, fingerprint: string, templateId?: string): Promise<ApprovedExportResult> {
    return normalizeApprovedExportResult(await request(
      `/profiles/${encodeURIComponent(profileId)}/approved-exports`,
      {
        method: "POST",
        body: JSON.stringify({ fingerprint, ...(templateId ? { template_id: templateId } : {}) }),
      },
    ));
  },
  async exportDestinations(): Promise<import("./types").ExportDestinationList> {
    const payload = record(await request("/export-destinations"));
    return {
      root: text(payload.root),
      destinations: list(payload.destinations).map((item) => {
        const destination = record(item);
        return {
          id: text(destination.id),
          name: text(destination.name),
          path: text(destination.path),
        };
      }).filter((item) => item.id && item.name && item.path),
    };
  },
  async selectFolder(initialDir?: string): Promise<string | undefined> {
    const payload = record(await request("/dialog/select-folder", {
      method: "POST",
      body: JSON.stringify(initialDir ? { initial_dir: initialDir } : {}),
    }));
    return text(payload.path) || undefined;
  },
  async openExportDirectory(path?: string): Promise<{ opened: boolean; path: string }> {
    const payload = record(await request("/exports/open-folder", {
      method: "POST",
      body: JSON.stringify(path ? { path } : {}),
    }));
    return { opened: bool(payload.opened), path: text(payload.path) };
  },
  async openProfileFolder(profileId: string): Promise<{ opened: string }> {
    const payload = record(await request(`/profiles/${encodeURIComponent(profileId)}/open-folder`, {
      method: "POST",
    }));
    return { opened: text(payload.opened) };
  },
  async exportCandidate(
    id: string,
    quality?: number,
    destination?: string,
    variant?: "original_16_9",
    resolution?: "720p" | "1080p" | "4k",
  ): Promise<ExportJob | undefined> {
    const payload = record(await request(`/candidates/${encodeURIComponent(id)}/export`, {
      method: "POST",
      body: JSON.stringify({
        ...(quality === undefined ? {} : { quality }),
        ...(destination ? { destination } : {}),
        ...(variant ? { variant } : {}),
        ...(resolution ? { resolution } : {}),
      }),
    }));
    const job = payload.export ?? payload.job ?? payload;
    return Object.keys(record(job)).length ? normalizeExport(job) : undefined;
  },
  async openExport(exportId: string): Promise<void> {
    await request(`/exports/${encodeURIComponent(exportId)}/open`, { method: "POST" });
  },
  async openExportFolder(exportId: string): Promise<void> {
    await request(`/exports/${encodeURIComponent(exportId)}/open-folder`, { method: "POST" });
  },
  async montages(profileId?: string, limit = 100): Promise<import("./types").Montage[]> {
    const params = new URLSearchParams({ limit: String(Math.max(1, Math.min(500, limit))) });
    if (profileId) params.set("profile_id", profileId);
    return list(await request(`/montages?${params.toString()}`)).map(normalizeMontage);
  },
  async listMoments(profileId: string, statuses: import("./types").MomentStatus[] = ["available"], limit = 60, sourceId?: string): Promise<import("./types").MomentList> {
    const params = new URLSearchParams({ profile_id: profileId, status: statuses.join(","), limit: String(limit) });
    if (sourceId) params.set("source_id", sourceId);
    const payload = record(await request(`/moments?${params.toString()}`));
    const coverage = record(payload.coverage);
    return {
      moments: list(payload.moments).map(normalizeMoment),
      totalMatching: number(pick(payload, ["total_matching", "totalMatching"])),
      coverage: payload.coverage ? {
        indexed: number(coverage.indexed),
        unindexed: list(coverage.unindexed).map((value) => text(value)),
        stale: list(coverage.stale).map((value) => text(value)),
        episodes: number(coverage.episodes),
      } : undefined,
    };
  },
  async markMoment(momentId: string, status: "rejected" | "available", reason = ""): Promise<void> {
    await request(`/moments/${encodeURIComponent(momentId)}/status`, { method: "POST", body: JSON.stringify({ status, reason }) });
  },
  async makeMomentClip(momentId: string): Promise<{ candidateId: string; jobId: string }> {
    const payload = record(await request(`/moments/${encodeURIComponent(momentId)}/clip`, { method: "POST", body: JSON.stringify({}) }));
    return { candidateId: text(pick(payload, ["candidate_id", "candidateId"])), jobId: text(pick(payload, ["job_id", "jobId"])) };
  },
  async queueMomentIndex(profileId: string, sourceIds?: string[]): Promise<number> {
    const payload = record(await request("/moments/index-jobs", {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, ...(sourceIds ? { source_ids: sourceIds } : {}) }),
    }));
    return number(payload.queued);
  },
  async createMontage(profileId: string, title: string, candidateIds: string[]): Promise<import("./types").Montage> {
    return normalizeMontage(await request("/montages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profileId, title, candidate_ids: candidateIds }),
    }));
  },
  async renderMontage(montageId: string): Promise<import("./types").Montage> {
    return normalizeMontage(await request(`/montages/${encodeURIComponent(montageId)}/render`, { method: "POST" }));
  },
  async deleteMontage(montageId: string): Promise<void> {
    await request(`/montages/${encodeURIComponent(montageId)}`, { method: "DELETE" });
  },
  async openMontage(montageId: string): Promise<void> {
    await request(`/montages/${encodeURIComponent(montageId)}/open`, { method: "POST" });
  },
  async montage(montageId: string): Promise<import("./types").Montage> {
    return normalizeMontage(await request(`/montages/${encodeURIComponent(montageId)}`));
  },
  async montagePieceContext(montageId: string, pieceIndex: number, beforeSeconds = 60, afterSeconds = 60): Promise<import("./types").MontagePieceContext> {
    const params = new URLSearchParams({ before_s: String(beforeSeconds), after_s: String(afterSeconds) });
    const payload = record(await request(`/montages/${encodeURIComponent(montageId)}/pieces/${pieceIndex}/context?${params.toString()}`));
    return {
      ...normalizeMontagePiece(payload),
      before: list(payload.before).map(normalizeMontageContextWord),
      after: list(payload.after).map(normalizeMontageContextWord),
    };
  },
  async extendMontagePiece(montageId: string, pieceIndex: number, beforeSeconds: number, afterSeconds: number): Promise<{ montage: import("./types").Montage; job: ProcessingJob }> {
    const payload = record(await request(`/montages/${encodeURIComponent(montageId)}/pieces/${pieceIndex}/extend`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ before_s: beforeSeconds, after_s: afterSeconds }),
    }));
    return { montage: normalizeMontage(payload.montage), job: normalizeJob(payload.job) };
  },
  async job(jobId: string): Promise<ProcessingJob> {
    return normalizeJob(await request(`/jobs/${encodeURIComponent(jobId)}`));
  },
  async openMontageFolder(montageId: string): Promise<void> {
    await request(`/montages/${encodeURIComponent(montageId)}/open-folder`, { method: "POST" });
  },
  async exports(profileId?: string, candidateId?: string, limit = 200): Promise<ExportJob[]> {
    const params = new URLSearchParams({ limit: String(Math.max(1, Math.min(500, limit))) });
    if (profileId) params.set("profile_id", profileId);
    if (candidateId) params.set("candidate_id", candidateId);
    return list(await request(`/exports?${params.toString()}`)).map(normalizeExport);
  },
  async exportStatus(exportId: string): Promise<ExportJob> {
    return normalizeExport(await request(`/exports/${encodeURIComponent(exportId)}`));
  },
  async jobAction(id: string, action: "cancel" | "retry" | "pause" | "resume"): Promise<ProcessingJob | undefined> {
    const payload = await request(`/jobs/${encodeURIComponent(id)}/${action}`, { method: "POST" });
    return Object.keys(record(payload)).length ? normalizeJob(record(payload).job ?? payload) : undefined;
  },
  async batchAction(id: string, action: "cancel" | "retry" | "pause" | "resume"): Promise<BatchJob> {
    return normalizeBatch(await request(`/batches/${encodeURIComponent(id)}/${action}`, { method: "POST" }));
  },
  async compareCandidateVersions(id: string, fromRevision?: number, toRevision?: number): Promise<CandidateVersionComparison> {
    const params = new URLSearchParams();
    if (fromRevision !== undefined) params.set("from_revision", String(fromRevision));
    if (toRevision !== undefined) params.set("to_revision", String(toRevision));
    const query = params.size ? `?${params.toString()}` : "";
    const comparison = normalizeVersionComparison(await request(`/candidates/${encodeURIComponent(id)}/versions/compare${query}`));
    if (!comparison) throw new ApiError("Version comparison was unavailable.", 500);
    return comparison;
  },
  async candidateReviewHistory(id: string): Promise<import("./types").CandidateReviewHistory> {
    const history = normalizeReviewHistory(await request(`/candidates/${encodeURIComponent(id)}/review-history`));
    if (!history) throw new ApiError("Review history was unavailable.", 500);
    return history;
  },
  async candidatePriorUse(id: string): Promise<import("./types").CandidatePriorUse> {
    const report = normalizeCandidatePriorUse(await request(`/candidates/${encodeURIComponent(id)}/prior-use`));
    if (!report) throw new ApiError("Prior-use evidence was unavailable.", 500);
    return report;
  },
  async agentCommand(command: string, useOllama: boolean, sourceIds: string[] = [], profileId = "profile-comedy", candidateId?: string, templateId?: string): Promise<AgentResponse> {
    const payload = record(await request("/agent/command", {
      method: "POST",
      body: JSON.stringify({ text: command, use_ollama: useOllama, source_ids: sourceIds, profile_id: profileId, candidate_id: candidateId, template_id: templateId }),
    }));
    return normalizeAgentResponse(payload);
  },
  async transcribeVoice(audio: Blob): Promise<VoiceTranscript> {
    const response = await fetch(`${API_ROOT}/agent/voice/transcribe`, {
      method: "POST",
      headers: { "Content-Type": audio.type || "audio/webm" },
      body: audio,
    });
    const contentType = response.headers.get("content-type") ?? "";
    const payload = contentType.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) {
      const details = record(payload);
      throw new ApiError(text(pick(details, ["detail", "message", "error"]), `Request failed (${response.status})`), response.status);
    }
    const item = record(payload);
    return {
      text: text(item.text),
      language: text(item.language) || undefined,
      confidence: item.confidence === null || item.confidence === undefined ? undefined : number(item.confidence),
      wordCount: number(pick(item, ["word_count", "wordCount"])),
      model: text(item.model) || undefined,
      device: text(item.device) || undefined,
      localOnly: bool(pick(item, ["local_only", "localOnly"])),
    };
  },
  async confirmAgentPlan(planId: string): Promise<AgentResponse> {
    const payload = record(await request(`/agent/plans/${encodeURIComponent(planId)}/confirm`, { method: "POST" }));
    return normalizeAgentResponse(payload, "The local batch has started.", planId);
  },
  async pendingAgentPlans(profileId: string, limit = 10): Promise<AgentResponse[]> {
    const params = new URLSearchParams({ profile_id: profileId, limit: String(Math.max(1, Math.min(10, limit))) });
    return list(await request(`/agent/plans/pending?${params.toString()}`)).map((item) => normalizeAgentResponse(item, "Recovered a recent plan."));
  },
  async dismissAgentPlan(planId: string): Promise<void> {
    await request(`/agent/plans/${encodeURIComponent(planId)}/dismiss`, { method: "POST" });
  },
};
