export type CandidateStatus = "new" | "reviewing" | "approved" | "rejected" | "exported";
export type JobStatus = "queued" | "running" | "paused" | "completed" | "failed" | "cancelled";
export type LayoutMode = "center" | "background" | "top_bottom" | "lotr_story" | "show_stack" | "split_50_50" | "three" | "four";

export interface Profile {
  id: string;
  name: string;
  captionTheme?: string;
  defaultTemplateId?: string;
  config?: Record<string, unknown>;
}

export interface ProfilePreset {
  id: string;
  name: string;
  description: string;
  accent: string;
  templateName: string;
  summary: {
    font: string;
    animation: string;
    format: string;
    layout: string;
    quality: number;
    fontSize: number;
    primaryColor: string;
    highlightColor: string;
    outlineColor: string;
    uppercase: boolean;
    verticalPosition: number;
  };
}

export interface LocalFontCatalogue {
  fonts: string[];
  customFonts?: CustomFont[];
  count: number;
  source: "windows_registry" | "safe_fallback";
  localOnly: boolean;
}

export interface CustomFont {
  id: string;
  family: string;
  fileName: string;
  sizeBytes: number;
  url: string;
}

export interface ClipTemplate {
  id: string;
  profileId: string;
  slug: string;
  name: string;
  config: Record<string, unknown>;
  archived?: boolean;
  archivedAt?: string;
}

export interface TemplateRevision {
  id: string;
  templateId: string;
  revision: number;
  name: string;
  config: Record<string, unknown>;
  actor: "human_ui" | "agent" | "system";
  reason: string;
  createdAt: string;
  isCurrent: boolean;
  changes: string[];
}

export interface TemplateRestoreResult {
  template: ClipTemplate;
  restored: boolean;
  sourceRevision: number;
  createdRevision: number;
  message: string;
}

export interface TemplateBackup {
  fileName: string;
  templateName: string;
  sourceProfileName: string;
  exportedAt: string;
  revisionCount: number;
  sizeBytes: number;
  valid: boolean;
  archivedSource: boolean;
  summary: {
    font?: string;
    animation?: string;
    format?: string;
    layout?: string;
    quality?: number;
  };
  error?: string;
}

export interface TemplateBackupResult {
  backup: TemplateBackup;
  folder: string;
  message: string;
}

export interface TemplateBackupRestoreResult {
  restored: boolean;
  matchedExisting: boolean;
  template: ClipTemplate;
  revisionCount: number;
  madeDefault: boolean;
  backup: TemplateBackup;
  message: string;
}

export interface LibraryBackup {
  fileName: string;
  createdAt: string;
  verifiedAt?: string;
  sizeBytes: number;
  sha256?: string;
  schemaVersion?: number;
  appVersion?: string;
  origin: "manual" | "automatic";
  tableCounts: Record<string, number>;
  valid: boolean;
  containsMedia: boolean;
  restoreRequiresAppClosed: boolean;
  error?: string;
}

export interface LibraryBackupResult {
  backup: LibraryBackup;
  message: string;
}

export interface TemplateComparison {
  left: { id: string; name: string; profileId: string; profileName: string; isDefault: boolean; archived: boolean };
  right: { id: string; name: string; profileId: string; profileName: string; isDefault: boolean; archived: boolean };
  same: boolean;
  differenceCount: number;
  changes: Array<{ key: string; section: "output" | "captions" | "layout" | "export"; label: string; left: string; right: string }>;
  readOnly: boolean;
  message: string;
}

export interface TemplateUsageItem {
  templateId: string;
  name: string;
  archived: boolean;
  isDefault: boolean;
  effectiveClipCount: number;
  assignedOnlyCount: number;
  savedTimelineCount: number;
  statusCounts: Record<CandidateStatus, number>;
}

export interface TemplateUsageReport {
  profile: { id: string; name: string };
  templates: TemplateUsageItem[];
  totals: { candidateCount: number; assignedOnlyCount: number; savedTimelineCount: number; unassignedCount: number; unknownReferenceCount: number };
  readOnly: boolean;
}

export interface TemplateVerification {
  templateId: string;
  templateName: string;
  profileId: string;
  archived: boolean;
  fingerprint: string;
  contractVersion: number;
  verified: boolean;
  cached: boolean;
  verifiedAt: string;
  font: { requested: string; installedInWindows: boolean; rendererSelected?: string };
  presentation: { animation: string; format: string; width: number; height: number; fps: number; layout: string; quality: number; videoCodec: string; audioCodec: string };
  checks: Array<{ key: string; label: string; passed: boolean; detail: string }>;
  personalMediaUsed: boolean;
  projectDataChanged: boolean;
  message: string;
}

export type TemplateRolloutStatus = "new" | "reviewing" | "approved";

export interface TemplateRolloutResult {
  template: ClipTemplate;
  statuses: TemplateRolloutStatus[];
  candidateCount: number;
  statusCounts: Partial<Record<TemplateRolloutStatus, number>>;
  alreadyApplied: number;
  approvedReturnToReview: number;
  changes: string[];
  preserves: string[];
  updated?: number;
  unchanged?: number;
  returnedToReview?: number;
  message?: string;
}

export interface AgentTemplateRollout extends TemplateRolloutResult {
  phase: "preview" | "applied";
  profileName?: string;
  scope?: "page" | "current_clip";
  candidateId?: string;
  candidateTitle?: string;
}

export interface AgentTemplateDefaultChange {
  phase: "preview" | "applied";
  profileId: string;
  profileName: string;
  template: ClipTemplate;
  previousTemplate?: ClipTemplate;
  changed: boolean;
  futureClipsOnly: boolean;
  existingClipsChanged: number;
}

export interface AgentTemplateSettingChange {
  key: string;
  label: string;
  before: string;
  after: string;
}

export interface AgentTemplateUpdate {
  phase: "preview" | "applied";
  profileId: string;
  profileName: string;
  previousTemplate: ClipTemplate;
  template: ClipTemplate;
  changes: AgentTemplateSettingChange[];
  changeCount: number;
  changed: boolean;
  isDefault: boolean;
  affectsFutureClips: boolean;
  existingClipsChanged: number;
  createdRevision?: number;
}

export interface AgentTemplateCapture {
  phase: "preview" | "created";
  candidateId: string;
  candidateTitle: string;
  profileId: string;
  profileName: string;
  name: string;
  config: Record<string, unknown>;
  settings: Array<{ key: string; label: string; value: string }>;
  sourceRevision: number;
  willCreate: boolean;
  existingClipChanged: boolean;
  pageDefaultChanged: boolean;
  matchedTemplate?: ClipTemplate;
  template?: ClipTemplate;
  createdRevision?: number;
}

export interface AgentTemplateHistory {
  templateId: string;
  templateName: string;
  profileId: string;
  profileName: string;
  versions: TemplateRevision[];
  count: number;
  readOnly: boolean;
}

export interface AgentClipAdjustment {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  statusBefore: CandidateStatus;
  statusAfter?: CandidateStatus;
  before: { start: number; end: number; duration: number };
  after: { start: number; end: number; duration: number };
  setupAddedSeconds: number;
  reactionAddedSeconds: number;
  sourceBoundaryLimited: boolean;
  returnsToReview: boolean;
  preserves: string[];
  revision?: number;
}

export interface AgentCropSuggestion {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  analyzerVersion?: string;
  mediaKind?: "proxy" | "original";
  confidence?: "low" | "medium" | "high";
  sampleCount: number;
  faceSamples: number;
  faceCoverage: number;
  multipleFaceSamples: number;
  sceneChanges: number;
  sceneMarkers: Array<{ time: number; visualDistance: number }>;
  keyframes: CropKeyframe[];
  keyframeCount: number;
  existingKeyframeCount: number;
  replacesExistingKeyframes: boolean;
  usable: boolean;
  changed: boolean;
  returnsToReview: boolean;
  warnings: string[];
  preserves: string[];
  readOnly: boolean;
  revision?: number;
  statusAfter?: CandidateStatus;
}

export interface AgentDeadAirSuggestion {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  analyzerVersion?: string;
  existingCutCount: number;
  newCutCount: number;
  examinedGapCount: number;
  audibleGapCount: number;
  removedSeconds: number;
  durationBefore: number;
  durationAfter: number;
  newCuts: ClipCut[];
  usable: boolean;
  changed: boolean;
  returnsToReview: boolean;
  warnings: string[];
  preserves: string[];
  readOnly: boolean;
  revision?: number;
  statusAfter?: CandidateStatus;
}

export interface AgentReactionTailSuggestion {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  analyzerVersion?: string;
  beforeEnd: number;
  proposedEnd: number;
  extensionSeconds: number;
  audibleSeconds: number;
  inspectedSeconds: number;
  nextSpeechSeconds?: number;
  speechBoundaryLimited: boolean;
  sourceBoundaryLimited: boolean;
  usable: boolean;
  changed: boolean;
  returnsToReview: boolean;
  warnings: string[];
  preserves: string[];
  readOnly: boolean;
  revision?: number;
  statusAfter?: CandidateStatus;
}

export interface AgentSetupSuggestion {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  analyzerVersion?: string;
  currentStart: number;
  proposedStart: number;
  extensionSeconds: number;
  gapSeconds: number;
  segmentStart?: number;
  segmentEnd?: number;
  speaker?: string;
  excerpt?: string;
  addedWordCount: number;
  usable: boolean;
  changed: boolean;
  returnsToReview: boolean;
  warnings: string[];
  preserves: string[];
  readOnly: boolean;
  revision?: number;
  statusAfter?: CandidateStatus;
}

export interface AgentHookSuggestion {
  phase: "preview" | "applied";
  candidateId: string;
  candidateTitle: string;
  profileName?: string;
  analyzerVersion?: string;
  currentStart: number;
  proposedStart: number;
  trimmedSeconds: number;
  removedWordCount: number;
  currentHookScore: number;
  proposedHookScore: number;
  scoreImprovement: number;
  currentReasons: string[];
  proposedReasons: string[];
  segmentStart?: number;
  speaker?: string;
  excerpt?: string;
  usable: boolean;
  changed: boolean;
  returnsToReview: boolean;
  warnings: string[];
  preserves: string[];
  readOnly: boolean;
  revision?: number;
  statusAfter?: CandidateStatus;
}

export interface AgentCandidateReprocessingSource {
  sourceId: string;
  filename: string;
  proposedCount: number;
  newCount: number;
  existingCount: number;
}

export interface AgentCandidateReprocessing {
  phase: "preview" | "applied";
  profileId: string;
  profileName: string;
  defaultTemplateName: string;
  sources: AgentCandidateReprocessingSource[];
  proposedCount: number;
  newCount: number;
  existingCount: number;
  transcriptReused: boolean;
  localOnly: boolean;
  preserves: string[];
}

export interface Source {
  id: string;
  name: string;
  path?: string;
  duration: number;
  width?: number;
  height?: number;
  fps?: number;
  thumbnailUrl?: string;
  mediaUrl?: string;
  waveformUrl?: string;
  originalAvailable?: boolean;
  createdAt?: string;
}

export interface DuplicateSourceCheck {
  duplicate: boolean;
  sha256: string;
  sourceId?: string;
  source?: Source;
}

export interface CandidateScores {
  overall: number;
  hook?: number;
  clarity?: number;
  payoff?: number;
  context?: number;
  relevance?: number;
}

export interface CandidateSummary {
  id: string;
  sourceId: string;
  profileId?: string;
  templateId?: string;
  templateName?: string;
  captionOnly?: boolean;
  autoReframe?: boolean;
  sourceName: string;
  title: string;
  description?: string;
  start: number;
  end: number;
  /** Playback length, not source in/out. */
  duration: number;
  sourceSpan?: number;
  cutCount?: number;
  timelineRevision?: number;
  framingAttention?: boolean;
  transcriptPreview: string;
  thumbnailUrl?: string;
  /** Set while an AI is still editing or framing the clip: what it is doing. The clip cannot be opened until it clears. */
  processing?: string;
  status: CandidateStatus;
  scores: CandidateScores;
  selectionReason?: string;
  warning?: string;
  warnings?: string[];
  /** When the clip was made. Editing changes `updatedAt`, never this. */
  createdAt?: string;
  updatedAt?: string;
  runId?: string;
  requestId?: string;
  creationOrder?: number;
  overlapGroupId?: string;
  overlapGroupSize?: number;
  overlapPrimary?: boolean;
  priorUseCount?: number;
  priorUseMatches?: PriorUseMatch[];
}

export interface PriorUseMatch {
  candidateId: string;
  title: string;
  sourceId: string;
  sourceName: string;
  status: CandidateStatus;
  matchBasis: "approved" | "exported" | "already_used";
  similarity: number;
}

export interface CandidatePriorUse {
  candidateId: string;
  candidateTitle: string;
  profileId: string;
  matches: PriorUseMatch[];
  count: number;
  thresholdPercent: number;
  readOnly: boolean;
  automaticDecision: boolean;
}

export interface TranscriptWord {
  id: string;
  text: string;
  start: number;
  end: number;
  confidence?: number;
  speaker?: string;
}

export interface TranscriptSegment {
  id: string;
  start: number;
  end: number;
  text: string;
  speaker?: string;
}

export interface SourceTranscriptWord extends TranscriptWord {
  ordinal: number;
  segmentId?: string;
  normalizedText?: string;
}

export interface SourceTranscriptSegment extends TranscriptSegment {
  ordinal: number;
  confidence?: number;
  words: SourceTranscriptWord[];
}

export interface SourceSpeaker {
  id: string;
  label: string;
  displayName?: string;
  confidence?: number;
}

export interface SpeakerNameResult extends SourceSpeaker {
  profileId?: string;
  rememberedForProfile: boolean;
}

export interface SourceTechnicalDetails {
  extension?: string;
  sizeBytes: number;
  sha256?: string;
  duration: number;
  width: number;
  height: number;
  fps: number;
  videoCodec?: string;
  audioCodec?: string;
  status?: string;
  proxyReady: boolean;
  audioReady: boolean;
  waveformReady: boolean;
  originalAvailable?: boolean;
  sourceRelinkCount?: number;
}

export interface SourceRelinkResult {
  source: Source;
  previousPath: string;
  newPath: string;
  sha256: string;
  changed: boolean;
  projectDataChanged: boolean;
}

export interface SourceDetails extends Source {
  technical: SourceTechnicalDetails;
  transcript?: {
    id: string;
    engine: string;
    model?: string;
    language?: string;
    text: string;
    confidence?: number;
    segmentCount: number;
    wordCount: number;
    segments: SourceTranscriptSegment[];
    ungroupedWords: SourceTranscriptWord[];
    speakers: SourceSpeaker[];
    createdAt?: string;
  };
}

export interface CropPosition {
  x: number;
  y: number;
  zoom: number;
}

export interface CropKeyframe extends CropPosition {
  id: string;
  time: number;
}

/** One camera edit. Framing inside a scene is isolated from every other scene. */
export interface TrackingTarget { source_width: number; source_height: number; keyframes: { time: number; x: number; y: number }[]; }

export interface CameraScene {
  id: string;
  start: number;
  end: number;
  /** Optional scene-only layout. Missing means use the clip's saved default. */
  layout?: LayoutMode;
  crop: CropPosition;
  /** Position and size of the fitted foreground layer. Kept separate so a
   *  Fill crop does not jump when the scene is switched to Fit. */
  fit_crop?: CropPosition;
  /** Independent lower crop for the true 50/50 layout. Falls back to a mirror. */
  secondary_crop?: CropPosition;
  /** Additional independent crops used by Opus' Three and Four layouts. */
  extra_crops?: CropPosition[];
  /** Optional automatic movement contained entirely inside this scene. */
  keyframes?: CropKeyframe[];
  /** false locks this scene's camera still; keyframes are kept for re-enabling. */
  motion_enabled?: boolean;
  /** Separate, reversible push-in on the composed footage, not text layers. */
  tracking_target?: TrackingTarget;
  /** `speed`: 1 (or absent) spreads the zoom over the whole chunk; 2 reaches full zoom half-way and holds; 0.5 is still zooming at the cut. */
  slow_zoom?: { follow_tracking?: boolean; enabled: boolean; amount: number; speed?: number; x: number; y: number; target?: "all" | "primary" | "secondary" | "tertiary" | "quaternary" };
  /** Optional scene-only subtitle height. Missing means use the clip style. */
  caption_position?: number;
  source?: "manual" | "agent" | "system" | "detected" | "imported";
}

export interface TimelineRevisionSummary {
  revision: number;
  author: string;
  reason: string;
  createdAt: string;
  sceneCount: number;
  cutCount: number;
  duration: number;
  sourceSpan?: number;
}

export type CameraFocus = "auto" | "face" | "body";
export type CameraMovement = "locked" | "smooth" | "responsive";

export interface CameraTrackingScene {
  id: string;
  index: number;
  start: number;
  end: number;
  previewTime: number;
  focus: "face" | "body" | "centre";
  confidence: "low" | "medium" | "high";
  coverage: number;
  subjectCount: number;
  keyframeCount: number;
  groupRatio?: number;
  speaker?: string;
  speakerCount?: number;
  recommendedLayout?: "center" | "background";
  layoutReason?: string;
  crop: CropPosition;
}

export interface CameraTrackingResult {
  analyzerVersion: string;
  mediaKind?: "proxy" | "original";
  focus: CameraFocus;
  movementSpeed: CameraMovement;
  confidence: "low" | "medium" | "high";
  sampleCount: number;
  subjectSamples: number;
  faceSamples: number;
  bodySamples: number;
  sceneChanges: number;
  recommendedLayout?: "center" | "background";
  layoutReason?: string;
  scenes: CameraTrackingScene[];
  keyframes: CropKeyframe[];
  keyframeCount: number;
  existingKeyframeCount: number;
  replacesExistingKeyframes: boolean;
  usable: boolean;
  warnings: string[];
  message: string;
}

export interface SubjectTrackingResult {
  trackingTarget?: TrackingTarget;
  analyzerVersion: string;
  tracker: string;
  sceneStart: number;
  sceneEnd: number;
  movementSpeed: CameraMovement;
  sampleCount: number;
  trackedSamples: number;
  coverage: number;
  confidence: "low" | "medium" | "high";
  keyframes: CropKeyframe[];
  keyframeCount: number;
  usable: boolean;
  warnings: string[];
  message: string;
}

/** A range removed from the middle of the clip (dead air, false starts). */
export interface ClipCut {
  id: string;
  start: number;
  end: number;
  source?: "manual" | "agent" | "system" | "imported";
}

/** A source-timed stretch of the clip's own sound played louder or quieter. */
export interface AudioLevel {
  id: string;
  start: number;
  end: number;
  /** 1 leaves the sound unchanged; 2 doubles it; 0 mutes it. */
  gain: number;
}

export interface CaptionWord extends TranscriptWord {
  originalText: string;
  lineBreakAfter?: boolean;
}

export interface CaptionStyle {
  enabled: boolean;
  fontFamily: string;
  fontSize: number;
  fontWeight: number;
  italic: boolean;
  underline: boolean;
  outlineWidth: number;
  color: string;
  highlightColor: string;
  outlineColor: string;
  shadowEnabled: boolean;
  shadowColor: string;
  shadowX: number;
  shadowY: number;
  shadowBlur: number;
  verticalPosition: number;
  uppercase: boolean;
  maxWordsPerCard: number;
  animation: "none" | "highlight" | "pop" | "fade" | "slide_left";
  animationDurationMs: number;
  animationIntensity: number;
  speakerColors: boolean;
}

export interface EditTimeline {
  template_id?: string;
  clip_start: number;
  clip_end: number;
  layout: LayoutMode;
  crop: CropPosition;
  fit_crop?: CropPosition;
  /** stacked layout: the top frame's share of the picture height (0.12–0.45). Absent means the standard 0.24. */
  stack_top?: number;
  crop_keyframes: CropKeyframe[];
  camera_scenes?: CameraScene[];
  /** Playback/export order for camera scenes. Source ranges stay immutable. */
  scene_order?: string[];
  volume: number;
  /** Per-part levels on top of `volume`; parts without one play unchanged. */
  audio_levels?: AudioLevel[];
  speech_enhance?: boolean;
  censor_ranges?: ClipCut[];
  cuts: ClipCut[];
  output: {
    format: "source" | "portrait_9_16" | "portrait_4_5" | "square_1_1" | "landscape_16_9";
    width: number;
    height: number;
    fps: number;
  };
  export: {
    quality: number;
    folderTemplate: string;
    filenameTemplate: string;
    outputDir?: string;
  };
  brand_logo?: BrandLogoConfig;
  captions: {
    /** Polished script includes intentionally hidden words for reversible edits. */
    scriptWords?: CaptionWord[];
    words: CaptionWord[];
    style: CaptionStyle;
  };
  keep_pauses: boolean;
  tag?: string;
  /** Source-time range during which the episode tag is visible. Older edits
   * without these fields continue to show it for the complete clip. */
  tag_start?: number;
  tag_end?: number;
  tag_position?: { x: number; y: number };
  text_style?: TextOverlayStyle;
  text_overlays?: TextOverlay[];
  overlays?: TimelineOverlay[];
  transition?: SceneTransition;
  music?: TimelineMusic;
  /** Additional soundtrack segments. `music` remains the first segment for old saved timelines. */
  music_tracks?: TimelineMusicSegment[];
  voiceover?: TimelineMusic;
  sound_effects?: TimelineSoundEffect[];
}

export interface BrandLogoConfig {
  asset: string;
  filename: string;
  url: string;
  x: number;
  y: number;
  width: number;
  opacity: number;
  enabled: boolean;
}

export interface TextOverlayStyle {
  outlineWidth?: number;
  fontFamily: string;
  fontSize: number;
  fontWeight: number;
  italic: boolean;
  underline: boolean;
  color: string;
  backgroundColor: string;
  backgroundEnabled: boolean;
  borderRadius: number;
  width: number;
  align: "left" | "center" | "right";
}

export interface TextOverlay {
  id: string;
  text: string;
  start: number;
  end: number;
  x: number;
  y: number;
  style: TextOverlayStyle;
}

export interface SceneTransition {
  enabled: boolean;
  style: "none" | "cross_fade" | "cross_zoom" | "zoom_in" | "zoom_out" | "fade_in" | "fade_out";
  duration: number;
}

export interface TimelineMusic {
  asset: string;
  name: string;
  start: number;
  end: number;
  asset_start: number;
  volume: number;
  fade_in?: number;
  fade_out?: number;
  /** 0 disables speech-aware ducking; 1 applies the full compressor mix. */
  ducking?: number;
}

export interface TimelineMusicSegment extends TimelineMusic {
  id: string;
}

export interface TimelineSoundEffect extends TimelineMusic {
  id: string;
  style: "pop" | "whoosh" | "impact";
}

export interface TimelineOverlay {
  id: string;
  asset: string;
  start: number;
  end: number;
  placement: "fullscreen" | "free" | "story_bottom";
  asset_start?: number;
  /** Original video duration, preserved through splitting and saves. */
  asset_duration?: number;
  /** Top-left position and size as percentages of the canvas. Missing height uses the media's aspect ratio. */
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

export interface EditorMediaAsset {
  id: string;
  name: string;
  kind: "image" | "video" | "audio";
  asset: string;
  url: string;
  sizeBytes: number;
  modifiedAt?: string;
  durationSeconds?: number;
}

export interface MusicCatalogTrack extends EditorMediaAsset {
  category: "Ambient" | "Cinematic" | "Comedy" | "Upbeat";
  mood: string;
  bpm: number;
  color: string;
}

/** One part of a montage clip: where it sits on the clip and where it came from. */
export interface MontagePiece {
  index: number;
  candidateId?: string;
  title: string;
  sourceId?: string;
  sourceName?: string;
  /** Bounds in the origin episode (seconds). */
  originStart: number;
  originEnd: number;
  /** Bounds on the montage clip's timeline (seconds). */
  start: number;
  end: number;
  /** How much more of the episode is available on each side (seconds). */
  maxBefore: number;
  maxAfter: number;
}

export interface MontageContextWord {
  id: string;
  start: number;
  end: number;
  text: string;
  speaker?: string;
}

export interface MontagePieceContext extends MontagePiece {
  before: MontageContextWord[];
  after: MontageContextWord[];
}

export interface MontageInfo {
  id: string;
  title: string;
  jobId?: string;
  pieces: MontagePiece[];
}

export interface CandidateDetail extends CandidateSummary {
  framingPoints?: Array<{ time: number; note: string }>;
  /** Present when this clip is a built montage: its parts and their episodes. */
  montage?: MontageInfo;
  mediaUrl: string;
  waveformUrl?: string;
  sourceDuration: number;
  sourceWidth?: number;
  sourceDisplayRatio?: number;
  sourceHeight?: number;
  sourceFps?: number;
  words: TranscriptWord[];
  segments: TranscriptSegment[];
  timeline: EditTimeline;
  editHistory?: Array<{ id: string; label: string; createdAt?: string }>;
}

export interface ProcessingJob {
  id: string;
  type: string;
  label: string;
  profileId?: string;
  sourceId?: string;
  targetStage?: "proxy" | "transcript" | "candidates" | "caption_clip" | "auto_reframe" | "codex_auto_clip";
  candidateId?: string;
  createdCount?: number;
  directedCount?: number;
  createdCandidateIds?: string[];
  framingReviewIds?: string[];
  status: JobStatus;
  progress: number;
  message?: string;
  error?: string;
  createdAt?: string;
  /** How long each step took, in order. `seconds` is absent while the step runs or when a restart cut it off. */
  stepTimings?: JobStepTiming[];
}

export interface JobStepTiming {
  step: string;
  startedAt?: string;
  seconds?: number;
  running: boolean;
}

export interface ExportJob extends ProcessingJob {
  /** Stable export record used by export-specific API routes. */
  exportId?: string;
  /** Processing job used by cancel/retry routes. `id` mirrors this value. */
  jobId?: string;
  candidateId?: string;
  candidateTitle?: string;
  sourceName?: string;
  profileId?: string;
  profileName?: string;
  isDraft?: boolean;
  outputPath?: string;
  completedAt?: string;
  timelineRevision?: number;
  templateId?: string;
  templateName?: string;
  renderStyle?: {
    provenanceVersion?: number;
    fingerprint?: string;
    fontFamily?: string;
    fontSize?: number;
    uppercase?: boolean;
    primaryColor?: string;
    highlightColor?: string;
    outlineColor?: string;
    outlineWidth?: number;
    verticalPosition?: number;
    maxWordsPerCard?: number;
    animation?: string;
    animationDurationMs?: number;
    animationIntensity?: number;
    format?: string;
    width?: number;
    height?: number;
    fps?: number;
    layout?: string;
    cropX?: number;
    cropY?: number;
    zoom?: number;
    quality?: number;
    folderTemplate?: string;
    filenameTemplate?: string;
  };
  styleSource?: "export_snapshot" | "timeline_revision";
}

export interface ExportDestination {
  id: string;
  name: string;
  path: string;
}

export interface ExportDestinationList {
  root: string;
  destinations: ExportDestination[];
}

export interface MontageClip {
  candidateId: string;
  title: string;
  sourceId?: string;
  sourceName?: string;
  duration: number;
  missing: boolean;
}

export type MomentStatus = "available" | "used" | "rejected";

/** One strong moment from an episode's full-read moment index. */
export interface Moment {
  id: string;
  sourceId: string;
  sourceName: string;
  start: number;
  end: number;
  duration: number;
  title: string;
  kind: string;
  /** The AI's 0–100 judgement of standalone-short potential. */
  score: number;
  /** Score boosted by audience evidence (replay peaks, laughs); the list is sorted by it. */
  rankScore: number;
  hook: string;
  why: string;
  evidence: { replayPeak?: number; chapter?: string; laughs?: number };
  status: MomentStatus;
  statusReason?: string;
  /** The clip covering this moment, once one exists. */
  usedBy?: { candidateId: string; clipStatus: string; title: string; finishing: boolean };
}

export interface MomentList {
  moments: Moment[];
  totalMatching: number;
  coverage?: { indexed: number; unindexed: string[]; stale: string[]; episodes: number };
}

/** Several finished clips (from one or many episodes) joined into one video. */
export interface Montage {
  id: string;
  jobId?: string;
  profileId: string;
  profileName?: string;
  title: string;
  status: JobStatus;
  progress: number;
  message?: string;
  error?: string;
  outputPath?: string;
  /** The imported montage source, once built. */
  sourceId?: string;
  /** The single editable clip the montage became, once completed. */
  candidateId?: string;
  candidateTitle?: string;
  /** Final length once built, otherwise the summed clip estimate. */
  duration: number;
  estimatedDuration: number;
  clipCount: number;
  clips: MontageClip[];
  createdBy?: string;
  createdAt?: string;
  completedAt?: string;
}

export type ApprovedExportState = "ready" | "queued" | "exported" | "blocked";

export interface ApprovedExportItem {
  candidateId: string;
  candidateTitle: string;
  sourceName: string;
  templateId?: string;
  templateName: string;
  timelineRevision?: number;
  timelineFingerprint?: string;
  state: ApprovedExportState;
  attention: string[];
  blockedReasons: string[];
  currentExportId?: string;
  currentExportStatus?: string;
}

export interface ApprovedExportPreview {
  profileId: string;
  profileName: string;
  templateId?: string;
  templateName?: string;
  templateArchived: boolean;
  counts: {
    approved: number;
    ready: number;
    alreadyQueued: number;
    alreadyExported: number;
    blocked: number;
    attention: number;
  };
  items: ApprovedExportItem[];
  fingerprint: string;
  readOnly: boolean;
  requiresConfirmation: boolean;
  message: string;
}

export interface ApprovedExportResult {
  profileId: string;
  templateId?: string;
  requestedCount: number;
  queuedCount: number;
  failedCount: number;
  queued: Array<{ candidateId: string; candidateTitle: string; export?: ExportJob; job?: ProcessingJob }>;
  failures: Array<{ candidateId: string; candidateTitle: string; error: string }>;
  publishingEnabled: boolean;
  message: string;
}

export interface BatchJobItem {
  jobId: string;
  sourceId: string;
  filename: string;
  status: JobStatus;
  progress: number;
  stage?: string;
  error?: string;
  targetStage?: "proxy" | "transcript" | "candidates";
}

export interface BatchJob {
  id: string;
  name: string;
  profileId: string;
  status: JobStatus;
  progress: number;
  sourceCount: number;
  completedCount: number;
  createdBy: "human_ui" | "agent";
  targetStage?: "proxy" | "transcript" | "candidates";
  error?: string;
  createdAt?: string;
  completedAt?: string;
  items: BatchJobItem[];
}

export interface Capabilities {
  ollamaAvailable: boolean;
  ollamaDetected?: boolean;
  ollamaModel?: string;
  ollamaReason?: string;
  agentEnabled: boolean;
  hardwareAcceleration?: string;
  /** Display channel so side-by-side installs are unmistakable. */
  channel?: "stable" | "beta";
}

export interface AgentRuntimeStatus {
  defaultPlanner: "deterministic";
  deterministicToolsActive: boolean;
  candidateRanking: { engine: string; usesLanguageModel: boolean };
  ollama: {
    detected: boolean;
    available: boolean;
    model: string;
    reason?: string;
    optInPerRequest: boolean;
    role: string;
  };
  transcription: {
    engine: string;
    model: string;
    devicePreference: string;
    localOnly: boolean;
  };
  privacy: "local_only";
}

export interface SpellingEntry {
  id: number;
  incorrect: string;
  replacement: string;
  useCount: number;
}

export interface BootstrapData {
  apiVersion?: string;
  appVersion?: string;
  profiles: Profile[];
  templates: ClipTemplate[];
  activeProfileId?: string;
  activeSourceId?: string;
  activeLinkImportId?: string;
  sources: Source[];
  candidates: CandidateSummary[];
  jobs: ProcessingJob[];
  batches: BatchJob[];
  exports: ExportJob[];
  montages?: Montage[];
  notifications: AppNotification[];
  unreadNotifications: number;
  capabilities: Capabilities;
  setupOffer?: boolean;
}

export interface CandidateVersion {
  revision: number;
  author: "human_ui" | "agent" | "system";
  reason: string;
  createdAt: string;
}

export interface CandidateVersionChange {
  kind: string;
  label: string;
  before: string;
  after: string;
  details: string[];
}

export interface CandidateVersionComparison {
  candidateId: string;
  candidateTitle: string;
  profileId: string;
  profileName: string;
  revisionCount: number;
  fromVersion?: CandidateVersion;
  toVersion?: CandidateVersion;
  changes: CandidateVersionChange[];
  changeCount: number;
  readOnly: boolean;
  message: string;
}

export interface CandidateReviewDecision {
  id: string;
  actor: "human_ui" | "agent";
  decision: "reviewing" | "approved" | "rejected";
  reason?: string;
  timeSpentMs?: number;
  createdAt: string;
}

export interface CandidateReviewHistory {
  candidateId: string;
  candidateTitle: string;
  sourceName: string;
  profileId: string;
  profileName: string;
  currentStatus: CandidateStatus;
  latestDecision?: CandidateReviewDecision;
  decisions: CandidateReviewDecision[];
  decisionCount: number;
  readOnly: boolean;
  humanApprovalRequired: boolean;
  message: string;
}

export interface AgentExportStatus {
  profileId: string;
  profileName: string;
  candidateId?: string;
  exports: ExportJob[];
  count: number;
  readOnly: boolean;
  folderOpened: boolean;
  openedExportId?: string;
}

export interface CandidateExportReadiness {
  candidateId: string;
  candidateTitle: string;
  profileId: string;
  profileName: string;
  candidateStatus: CandidateStatus;
  draftReady: boolean;
  finalReady: boolean;
  blockedCount: number;
  attentionCount: number;
  checks: Array<{
    key: string;
    label: string;
    status: "ready" | "attention" | "blocked";
    detail: string;
  }>;
  readOnly: boolean;
  message: string;
}

export interface SystemReadiness {
  profileId: string;
  profileName: string;
  overall: "ready" | "attention" | "blocked";
  blockedCount: number;
  attentionCount: number;
  optionalCount: number;
  checks: Array<{
    key: string;
    label: string;
    status: "ready" | "attention" | "blocked" | "optional";
    detail: string;
  }>;
  checkedAt: string;
  readOnly: boolean;
  message: string;
}

export interface AgentResponse {
  message: string;
  planId?: string;
  batchId?: string;
  recovered?: boolean;
  recoveredRequest?: string;
  recoveredAt?: string;
  plannerProvider?: string;
  ollamaFallbackReason?: string;
  jobPreview?: {
    goal?: string;
    profile?: string;
    sources?: string[];
    expectedVideos?: number;
    estimatedStorage?: string;
    processing?: string;
    targetStage?: "proxy" | "transcript" | "candidates";
    output?: string;
    ambiguity?: string;
    interpretation?: string;
    plannerProvider?: string;
    plannerWarnings?: string[];
  };
  job?: ProcessingJob;
  draftOnly?: boolean;
  templateRollout?: AgentTemplateRollout;
  templateDefaultChange?: AgentTemplateDefaultChange;
  templateUpdate?: AgentTemplateUpdate;
  templateCapture?: AgentTemplateCapture;
  clipAdjustment?: AgentClipAdjustment;
  cropSuggestion?: AgentCropSuggestion;
  deadAirSuggestion?: AgentDeadAirSuggestion;
  reactionTailSuggestion?: AgentReactionTailSuggestion;
  setupSuggestion?: AgentSetupSuggestion;
  hookSuggestion?: AgentHookSuggestion;
  candidateReprocessing?: AgentCandidateReprocessing;
  reviewQueue?: CandidateSummary[];
  reviewQueuePassageCount?: number;
  candidateExplanation?: {
    candidateId: string;
    title: string;
    sourceName: string;
    status: CandidateStatus;
    overallScore: number;
    scores: CandidateScores;
    rationale: string;
    warnings: string[];
  };
  versionComparison?: CandidateVersionComparison;
  reviewHistory?: CandidateReviewHistory;
  priorUse?: CandidatePriorUse;
  systemReadiness?: SystemReadiness;
  exportReadiness?: CandidateExportReadiness;
  exportStatus?: AgentExportStatus;
  templateUsage?: TemplateUsageReport;
  templateComparison?: TemplateComparison;
  templateHistory?: AgentTemplateHistory;
  templateVerification?: TemplateVerification;
  requiresConfirmation?: boolean;
}

export interface VoiceTranscript {
  text: string;
  language?: string;
  confidence?: number;
  wordCount: number;
  model?: string;
  device?: string;
  localOnly: boolean;
}

export interface PerformanceMetrics {
  views?: number;
  likes?: number;
  comments?: number;
  shares?: number;
  saves?: number;
  averageWatchPercent?: number;
}

export interface PerformanceEntry {
  id: string;
  candidateId: string;
  candidateTitle: string;
  exportId?: string;
  platform: string;
  observedAt: string;
  metrics: PerformanceMetrics;
}

export interface DiscoveryMonitor {
  id: string;
  profileId: string;
  name: string;
  kind: "rss_atom" | "authorised_metadata";
  locator: string;
  permissionBasis: "official_api" | "public_feed" | "owned_or_licensed";
  enabled: boolean;
  scheduleEnabled: boolean;
  checkIntervalMinutes: number;
  nextCheckAt?: string;
  lastCheckedAt?: string;
  lastSuccessAt?: string;
  lastError?: string;
  createdAt?: string;
}

export interface DiscoveredItem {
  id: string;
  monitorId: string;
  monitorName: string;
  profileId: string;
  externalId: string;
  title: string;
  description: string;
  author?: string;
  publishedAt?: string;
  sourceUrl?: string;
  status: "metadata_only" | "local_file_required" | "linked";
  localSourceId?: string;
  discoveredAt?: string;
  lastSeenAt?: string;
}

export interface MonitorCheckResult {
  monitor: DiscoveryMonitor;
  seen: number;
  newItems: number;
  items: DiscoveredItem[];
}

export interface AppNotification {
  id: string;
  kind: "job" | "export" | "batch" | "monitor" | "system";
  severity: "info" | "success" | "error";
  title: string;
  message: string;
  entityId?: string;
  profileId?: string;
  actionView?: "activity" | "discovery" | "review";
  read: boolean;
  readAt?: string;
  createdAt?: string;
}

export interface ProfileInsights {
  profileId: string;
  generatedAt?: string;
  counts: {
    total: number;
    pending: number;
    decided: number;
    approved: number;
    rejected: number;
    exported: number;
  };
  approvalRate?: number;
  averageReviewSeconds?: number;
  evidenceLevel: "early" | "growing" | "established";
  componentSignals: Array<{
    component: string;
    approvedAverage?: number;
    rejectedAverage?: number;
    delta?: number;
  }>;
  rejectionReasons: Array<{ reason: string; count: number }>;
  scoreBands: Array<{ label: string; decided: number; approved: number; rejected: number; approvalRate?: number }>;
  recommendations: string[];
  rankingWeightProposal: {
    eligible: boolean;
    proposalId?: string;
    minimumDecisions: number;
    decided: number;
    approved: number;
    rejected: number;
    reason: string;
    maximumShiftPercentagePoints: number;
    currentWeights: Record<string, number>;
    suggestedWeights: Record<string, number>;
    changes: Array<{
      component: string;
      current: number;
      suggested: number;
      change: number;
      approvedRejectedDelta: number;
    }>;
  };
  timingPreferenceProposal?: {
    eligible: boolean;
    proposalId?: string;
    minimumAdjustedClips: number;
    humanEditedClips: number;
    reason: string;
    maximumPaddingShiftMs: number;
    minimumDirectionConsistency: number;
    currentTiming: { setupPaddingMs: number; endingPaddingMs: number; preserveReaction: boolean };
    suggestedTiming: { setupPaddingMs: number; endingPaddingMs: number; preserveReaction: boolean };
    changes: Array<{
      field: "setup_padding_ms" | "ending_padding_ms";
      currentMs: number;
      suggestedMs: number;
      changeMs: number;
      sampleCount: number;
      directionConsistency: number;
      averageHumanShiftSeconds: number;
    }>;
  };
  captionDictionaryProposal?: {
    eligible: boolean;
    proposalId?: string;
    minimumCorrectedClips: number;
    humanCorrectionCount: number;
    observedClipCount: number;
    original?: string;
    corrected?: string;
    reason: string;
    futureTranscriptionsOnly: boolean;
    existingClipsChanged: boolean;
  };
  performanceRankingProposal?: {
    eligible: boolean;
    proposalId?: string;
    minimumTrackedClips: number;
    trackedClips: number;
    reason: string;
    maximumShiftPercentagePoints: number;
    usesRawViewsAlone: boolean;
    qualitySignals: string[];
    currentWeights: Record<string, number>;
    suggestedWeights: Record<string, number>;
    changes: Array<{
      component: string;
      current: number;
      suggested: number;
      change: number;
      performanceRankCorrelation: number;
    }>;
  };
  performanceSummary: {
    trackedClips: number;
    observations: number;
    latestTotalViews: number;
    averageEngagementRate?: number;
    averageWatchPercent?: number;
    evidenceLevel: "early" | "growing" | "established";
    topPerformer?: PerformanceEntry;
  };
  performanceEntries: PerformanceEntry[];
  correctionSummary: {
    timelineCount: number;
    editedClips: number;
    humanRevisions: number;
    evidenceLevel: "early" | "growing" | "established";
    trimAdjustedClips: number;
    averageStartShiftSeconds?: number;
    averageEndShiftSeconds?: number;
    averageDurationChangeSeconds?: number;
    startEarlier: number;
    startLater: number;
    endEarlier: number;
    endLater: number;
    captionCorrections: number;
    lineBreakChanges: number;
    recurringCaptionCorrections: Array<{ original: string; corrected: string; count: number }>;
    cropAdjustedClips: number;
    averageZoomChange?: number;
    layoutChangedClips: number;
    captionStyleChangedClips: number;
    outputFormatChangedClips: number;
    manualCuts: number;
    guidance: string[];
    automaticChangesApplied: boolean;
  };
  automaticChangesApplied: boolean;
}

export const REJECTION_REASONS = [
  "Weak opening",
  "Missing context",
  "No payoff",
  "Already used",
  "Bad crop",
  "Wrong page",
  "Too risky",
  "Funny but unlikely to perform",
] as const;
