import { trimMusicToClip } from "./lib/timeline";
import { useFramingSync } from "./lib/useFramingSync";
import { EditorAgentHost } from "./components/EditorAgentHost";
import { EditorAiCursor } from "./components/EditorAiCursor";
import { timelineSaveConflict, updateSaveConflict, type SaveConflictState } from "./lib/saveConflict";
import { SaveConflictDialog } from "./components/SaveConflictDialog";
import { usePreparedPlayback } from "./lib/usePreparedPlayback";
import { speechPauseCut } from "./lib/speechCuts";
import { hasPlaybackMedia, videoSourceTime, refSourceTime } from "./lib/playbackMedia";
import { editCaptionText, ensureCaptionScript, insertCaptionWords, type WordSide } from "./lib/captionEditing";
import { effectiveClipDuration, playbackResumeTime, sourceTimeToClipTime } from "./lib/timeline";
import { VersionHistory } from "./components/VersionHistory";
import { requestedVideoTime, seekVideo } from "./lib/videoSeek";
import { restoreTranscriptRange } from "./lib/restoreTranscript";
import { lazy, startTransition, Suspense, useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  ArrowLeft,
  Bell,
  Captions,
  Check,
  ChevronDown,
  CircleAlert,
  CloudOff,
  Download,
  Film,
  FolderOpen,
  Home,
  Inbox,
  Info,
  Keyboard,
  Link2,
  LoaderCircle,
  MessageSquareWarning,
  Palette,
  Redo2,
  RefreshCcw,
  Save,
  ScanFace,
  Settings2,
  Sparkles,
  History,
  Undo2,
  Upload,
  X,
} from "lucide-react";
import { api } from "./api";
import type { LinkResult } from "./components/VideoLinkImport";
import brandLogo from "./assets/branding/stanley-crab-128.png";
import { useBackgroundRefresh } from "./lib/useBackgroundRefresh";
import { PreviewStage } from "./components/PreviewStage";
import { CaptionPolish } from "./components/CaptionPolish";
import { type QuickAction } from "./components/InspectorPanel";
import type { EditorTool } from "./components/EditorToolDock";
import { EditorClipNavigation } from "./components/EditorClipNavigation";
import { ExtendClipModal, type ExtendClipApplyOptions } from "./components/ExtendClipModal";
import { ExtendPartModal } from "./components/ExtendPartModal";
import { useEditorAgent } from "./lib/useEditorAgent";
import { StudioHome } from "./components/StudioHome";
import type { ReviewPosition } from "./components/StudioReview";
import { NotificationsPanel } from "./components/NotificationsPanel";
import { ExportDestinationDialog, type ExportResolution } from "./components/ExportDestinationDialog";
import { openShowSetup, SetupWizardHost } from "./components/SetupWizard";
import { OPEN_TOUR_EVENT, StudioTour, hasSeenStudioTour } from "./components/StudioTour";
import { HelpCenter } from "./components/HelpCenter";
import { useAppUpdates } from "./components/AppUpdates";
import { StartupSplash } from "./components/StartupSplash";
import { TopBarCrab } from "./components/TopBarCrab";
import { CustomFontFaces } from "./components/CustomFontFaces";
import type { LibraryPosition } from "./components/PrimaryWorkspacePages";
import { categoryForProfile, type ClipCategoryKey } from "./lib/showLibrary";
import type { AppNotification, BatchJob, BootstrapData, CameraScene, CandidateDetail, DiscoveredItem, DuplicateSourceCheck, EditTimeline, ExportDestination, Montage, ProcessingJob, TranscriptWord } from "./types";
import { addCut, cameraScenesFromTracking, clamp, clipTimeToSourceTime, normalizeCameraScenes } from "./lib/timeline";
import { spliceTranscriptBits } from "./lib/extendClip";
import { EMPTY_HISTORY, historyReducer } from "./lib/timelineHistory";
import { useStableHandlers } from "./lib/useStableHandlers";
import { ErrorBoundary, isModuleLoadError, ReloadScreen } from "./components/ErrorBoundary";
import { clipProcessingMessage } from "./components/ClipProcessing";
import { TimelineSaveQueue } from "./lib/timelineSaveQueue";
import { newestUnseenNotification } from "./lib/notificationUpdates";
import { showWindowsAlert } from "./lib/desktopNotifications";
import { activityItemsForProfile, failedActivityCount, liveActivityCount, mergeActivityItems, pausedActivityCount } from "./lib/activityScope";

// Keep Studio and its player available without loading the full editing tools,
// brand designer and settings on every launch. Each module loads just once.
const ActivityPage = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.ActivityPage })));
const BrandTemplatePickerDialog = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.BrandTemplatePickerDialog })));
const DiscoveryPage = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.DiscoveryPage })));
const HomePage = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.HomePage })));
const ImportAssignmentDialog = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.ImportAssignmentDialog })));
const VideoLinkImport = lazy(() => import("./components/VideoLinkImport"));
const InsightsPage = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.InsightsPage })));
const ProfileHub = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.ProfileHub })));
const ProfileSetupPage = lazy(() => import("./components/WorkspacePages").then(m => ({ default: m.ProfileSetupPage })));
const CategoryClipsPage = lazy(() => import("./components/PrimaryWorkspacePages").then(m => ({ default: m.CategoryClipsPage })));
const SettingsPage = lazy(() => import("./components/PrimaryWorkspacePages").then(m => ({ default: m.SettingsPage })));
const AgentPanel = lazy(() => import("./components/AgentPanel").then(m => ({ default: m.AgentPanel })));
const opening = <div className="editor-state" role="status"><LoaderCircle className="spin" size={22} /> Loading…</div>;

type SaveState = "saved" | "dirty" | "saving" | "error";
type WorkspaceView = "studio" | "home" | "profile" | "review" | "activity" | "settings" | "setup" | "insights" | "discovery" | "editor";

const WORKSPACE_VIEWS = new Set<WorkspaceView>(["studio", "home", "profile", "review", "activity", "settings", "setup", "insights", "discovery", "editor"]);

function initialWorkspaceLocation(): { view: WorkspaceView; sourceId?: string; candidateId?: string; templateId?: string } {
  const params = new URLSearchParams(window.location.search);
  const candidateId = params.get("candidate") || undefined;
  const requestedView = params.get("view") as WorkspaceView | null;
  return {
    view: candidateId ? "editor" : requestedView && WORKSPACE_VIEWS.has(requestedView) ? requestedView : "studio",
    sourceId: params.get("source") || undefined,
    candidateId,
    templateId: params.get("template") || undefined,
  };
}

function isTextEntry(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
}

function timelineContentKey(timeline: EditTimeline): string {
  return JSON.stringify({
    clip_start: timeline.clip_start,
    clip_end: timeline.clip_end,
    cuts: timeline.cuts,
    words: timeline.captions.words.map((word) => ({
      id: word.id,
      text: word.text,
      start: word.start,
      end: word.end,
    })),
  });
}

export function App() {
  const initialLocation = useMemo(initialWorkspaceLocation, []);
  const [bootstrap, setBootstrap] = useState<BootstrapData | null>(null);
  const [bootstrapLoading, setBootstrapLoading] = useState(true);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [activeProfileId, setActiveProfileId] = useState("");
  const [activeCandidateId, setActiveCandidateId] = useState<string | undefined>(initialLocation.candidateId);
  const [activeSourceId, setActiveSourceId] = useState<string | undefined>(initialLocation.sourceId);
  const [reviewTemplateId, setReviewTemplateId] = useState<string | undefined>(initialLocation.templateId);
  const [view, setView] = useState<WorkspaceView>(initialLocation.view);
  const viewRef = useRef<WorkspaceView>(view);
  viewRef.current = view;
  const [editorReturnView, setEditorReturnView] = useState<Exclude<WorkspaceView, "editor">>("review");
  const [clipCategory, setClipCategory] = useState<ClipCategoryKey>("all");
  // Kept here, not in the library page, so opening a clip and coming back returns to the same full show.
  const [openFullShow, setOpenFullShow] = useState<string | null>(null);
  const libraryPosition = useRef<LibraryPosition | null>(null);
  const [editorOrder, setEditorOrder] = useState<string[]>();
  const pendingPosition = useRef(0);
  const reviewPosition = useRef<ReviewPosition>({ scroll: 0, clipTime: 0, muted: false });
  const [candidate, setCandidate] = useState<CandidateDetail | null>(null);
  const [editorPanels, setEditorPanels] = useState<typeof import("./components/EditorPanels")>();
  const [candidateLoading, setCandidateLoading] = useState(false);
  const [candidateError, setCandidateError] = useState<string | null>(null);
  const [candidateAttempt, retryCandidate] = useReducer((attempt: number) => attempt + 1, 0);
  const [history, dispatchHistory] = useReducer(historyReducer, EMPTY_HISTORY);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versionBusy, setVersionBusy] = useState<number | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const playhead = useRef(currentTime);
  playhead.current = currentTime;
  const [playing, setPlaying] = useState(false);
  const [activeBoundary, setActiveBoundary] = useState<"start" | "end">("start");
  const [saveConflict, setSaveConflict] = useState<SaveConflictState | null>(null);
  const saveConflictRef = useRef(saveConflict);
  saveConflictRef.current = saveConflict;
  const [resolvingSaveConflict, setResolvingSaveConflict] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [importBusy, setImportBusy] = useState(false);
  const [importMenuOpen, setImportMenuOpen] = useState(false);
  const [linkPrompt, setLinkPrompt] = useState<string | null>(null);
  const [linkSlot, setLinkSlot] = useState<HTMLDivElement | null>(null);
  const linkImportOpen = linkPrompt !== null;
  const setLinkImportOpen = useCallback((open: boolean) => setLinkPrompt(open ? "" : null), []);
  const [studioImportJobId, setStudioImportJobId] = useState<string>();
  const [linkTransferId, setLinkTransferId] = useState(() => {
    try { return sessionStorage.getItem("clipzzz.linkImport") ?? ""; } catch { return ""; }
  });
  useEffect(() => {
    // Reloads resume polling by opaque ID, never by persisting the pasted URL.
    try {
      if (linkTransferId) sessionStorage.setItem("clipzzz.linkImport", linkTransferId);
      else sessionStorage.removeItem("clipzzz.linkImport");
    } catch { /* Private browsing or storage disabled. */ }
  }, [linkTransferId]);
  useEffect(() => {
    if ((view !== "studio" && view !== "review") || linkImportOpen || linkTransferId) return;
    const pasteVideo = (event: ClipboardEvent) => {
      if (event.defaultPrevented || document.querySelector('[role="dialog"],[aria-modal="true"]')) return;
      if (event.target instanceof Element && event.target.closest("input,textarea,select,[contenteditable],[role=textbox]")) return;
      const text = event.clipboardData?.getData("text/plain").trim() ?? "";
      if (!/^(?:https?:\/\/|(?:www\.|m\.)?(?:youtube\.com|youtu\.be)\/)\S+$/i.test(text) || text.length > 8192) return;
      // An explicit paste on the workspace only fills the form. The user still
      // chooses the show and confirms before any request goes to the video host.
      event.preventDefault();
      setImportMenuOpen(false);
      setLinkPrompt(text);
    };
    window.addEventListener("paste", pasteVideo);
    return () => window.removeEventListener("paste", pasteVideo);
  }, [linkImportOpen, linkTransferId, view]);
  const [captionImportBusy, setCaptionImportBusy] = useState(false);
  const [captionImportJobId, setCaptionImportJobId] = useState<string | null>(null);
  const [autoReframeBusy, setAutoReframeBusy] = useState(false);
  const [autoReframeJobId, setAutoReframeJobId] = useState<string | null>(null);
  const [pendingImport, setPendingImport] = useState<{ path: string; duplicateCheck: DuplicateSourceCheck; discovery?: Pick<DiscoveredItem, "id" | "title" | "profileId"> } | null>(null);
  const [pendingQuickImport, setPendingQuickImport] = useState<{ mode: "caption" | "auto_reframe"; path: string } | null>(null);
  const [exportBusy, setExportBusy] = useState(false);
  const [exportPickerOpen, setExportPickerOpen] = useState(false);
  const [exportDestinations, setExportDestinations] = useState<ExportDestination[]>([]);
  const [exportDestinationRoot, setExportDestinationRoot] = useState("");
  const [exportDestinationLoading, setExportDestinationLoading] = useState(false);
  const [exportDestinationError, setExportDestinationError] = useState<string | null>(null);
  const [agentOpen, setAgentOpen] = useState(false);
  const [codexOpen, setCodexOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const openHelp = useCallback(() => { setNotificationOpen(false); setHelp(true); }, []);
  const [notificationOpen, setNotificationOpen] = useState(false);
  const [extendOpen, setExtendOpen] = useState(false);
  const [canvasDragging, setCanvasDragging] = useState(false);
  const [editorTool, setEditorTool] = useState<EditorTool | null>(null);
  const [reframeSceneRequest, setReframeSceneRequest] = useState(0);
  const [selectedMusicId, setSelectedMusicId] = useState("primary");
  const [musicRequest, setMusicRequest] = useState(0);
  const [selectedTextId, setSelectedTextId] = useState<string | null>(null);
  const [selectedOverlayId, setSelectedOverlayId] = useState<string | null>(null);
  const [selectedTimelineItemKind, setSelectedTimelineItemKind] = useState<"music" | "text" | "overlay" | "tag" | null>(null);
  const [selectedCameraSceneIds, setSelectedCameraSceneIds] = useState<string[]>([]);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const [tourOpen, setTourOpen] = useState(false);
  const [toast, setToast] = useState<{ kind: AppNotification["severity"]; message: string; notification?: AppNotification } | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const lastSavedMapRef = useRef<Map<string, string>>(new Map());
  const timeline = history.present;
  const smoothPlayback = usePreparedPlayback(view === "editor" ? candidate : null, timeline, playing, videoRef, setCurrentTime);
  const timelineRef = useRef<EditTimeline | null>(timeline);
  const candidateRef = useRef<CandidateDetail | null>(candidate);
  const activeCandidateIdRef = useRef(activeCandidateId);
  const navigationRequestRef = useRef(0);
  const framingLockedRef = useRef({ current: false });
  const saveQueueRef = useRef<TimelineSaveQueue | null>(null);
  const observedNotificationIdsRef = useRef<Set<string> | null>(null);
  const persistedProfileIdRef = useRef<string | undefined>(undefined);
  const persistedSourceIdRef = useRef<string | undefined>(undefined);
  if (!saveQueueRef.current) {
    saveQueueRef.current = new TimelineSaveQueue((id, next, expectedRevision) => api.saveTimeline(id, next, expectedRevision));
  }
  timelineRef.current = timeline;
  candidateRef.current = candidate;
  activeCandidateIdRef.current = activeCandidateId;

  const selectCameraView = useCallback(() => {
    setSelectedTextId(null);
    setSelectedOverlayId(null);
    setSelectedTimelineItemKind(null);
    setEditorTool(null);
  }, []);

  const persistTimeline = useCallback(async (candidateId: string, next: EditTimeline, confirmedRevision?: number, explicitSave = true): Promise<void> => {
    const serialized = JSON.stringify(next);
    const previousSaved = lastSavedMapRef.current.get(candidateId);
    let contentChanged = false;
    if (previousSaved) {
      try {
        contentChanged = timelineContentKey(JSON.parse(previousSaved) as EditTimeline) !== timelineContentKey(next);
      } catch {
        contentChanged = true;
      }
    }
    if (
      confirmedRevision === undefined
      && previousSaved === serialized
      && !saveQueueRef.current!.hasPending(candidateId)
      && saveConflictRef.current?.candidateId !== candidateId
    ) return;
    if (activeCandidateIdRef.current === candidateId) setSaveState("saving");
    try {
      const result = await saveQueueRef.current!.save(candidateId, next, confirmedRevision);
      lastSavedMapRef.current.set(candidateId, result.serialized);
      setSaveConflict((current) => current?.candidateId === candidateId && current.currentRevision <= result.revision ? null : current);
      if (contentChanged) {
        try {
          const refreshed = await api.candidateMetadata(candidateId);
          setCandidate((current) => current?.id === candidateId ? { ...current, ...refreshed } : current);
          setBootstrap((current) => current ? {
            ...current,
            candidates: current.candidates.map((item) => item.id === candidateId
              ? { ...item, ...refreshed } : item),
          } : current);
        } catch {
          // The edit is already safe. The next ordinary refresh will pick up
          // the updated excerpt, runtime and score if this lightweight read fails.
        }
      }
      if (activeCandidateIdRef.current === candidateId) {
        if (saveQueueRef.current!.hasPending(candidateId)) {
          setSaveState("saving");
        } else {
          const currentValue = timelineRef.current ? JSON.stringify(timelineRef.current) : "";
          setSaveState(currentValue === result.serialized ? "saved" : "dirty");
        }
      }
    } catch (caught) {
      if (activeCandidateIdRef.current === candidateId) {
        setSaveState("error");
        const conflict = timelineSaveConflict(caught);
        if (conflict) {
          setSaveConflict((previous) => updateSaveConflict(previous, { candidateId, ...conflict }, explicitSave));
          setExportPickerOpen(false);
          // A background recovery save must not interrupt playback again once
          // the user has dismissed this conflict. The dialog pauses on opening.
        }
      }
      throw caught;
    }
  }, []);

  const flushCurrentTimeline = useCallback(async (forAgent = false): Promise<void> => {
    if (framingLockedRef.current.current || (!forAgent && editorAgent.locked.current)) throw new Error("Wait for the AI edit to finish and load before changing or leaving this clip.");
    // If an edit lands while a save is in flight, persist that newer full
    // snapshot too before review, export, or navigation continues.
    while (candidateRef.current && timelineRef.current) {
      const candidateId = candidateRef.current.id;
      const snapshot = timelineRef.current;
      const serialized = JSON.stringify(snapshot);
      await persistTimeline(candidateId, snapshot);
      if (candidateRef.current?.id !== candidateId || !timelineRef.current || JSON.stringify(timelineRef.current) === serialized) return;
    }
  }, [persistTimeline]);

  const updates = useAppUpdates(flushCurrentTimeline, () => setNotificationOpen(false));

  const applyAgentDetail = (detail: CandidateDetail, undoBase?: EditTimeline) => {
      if (candidateRef.current?.id !== detail.id) return;
      const changed = JSON.stringify(timelineRef.current) !== JSON.stringify(detail.timeline)
        || (undoBase !== undefined && JSON.stringify(undoBase) !== JSON.stringify(detail.timeline));
      if (changed) {
        videoRef.current?.pause(); setPlaying(false);
        const position = sourceTimeToClipTime(timelineRef.current!, currentTime);
        setCurrentTime(clipTimeToSourceTime(detail.timeline, Math.min(position, effectiveClipDuration(detail.timeline))));
        // Keep the previous human state as one undo step; saved Versions also remain available.
        dispatchHistory({ type: "commit", timeline: detail.timeline, ...(undoBase ? { base: undoBase } : {}) });
        setSelectedCameraSceneIds([]);
      }
      timelineRef.current = detail.timeline;
      candidateRef.current = detail;
      setCandidate(detail);
      lastSavedMapRef.current.set(detail.id, JSON.stringify(detail.timeline));
      saveQueueRef.current!.initialize(detail.id, detail.timelineRevision);
      setSaveConflict((current) => current?.candidateId === detail.id ? null : current);
      setSaveState("saved");
    };

  const applyLiveAgentDetail = (detail: CandidateDetail) => {
      if (candidateRef.current?.id !== detail.id) return;
      if (JSON.stringify(timelineRef.current) === JSON.stringify(detail.timeline)) return;
      const position = sourceTimeToClipTime(timelineRef.current!, currentTime);
      setCurrentTime(clipTimeToSourceTime(detail.timeline, Math.min(position, effectiveClipDuration(detail.timeline))));
      // Preview updates the live canvas & timeline without adding intermediate undo steps;
      // final applyAgentDetail commits the whole AI turn as one clean Ctrl+Z step.
      dispatchHistory({ type: "preview", timeline: detail.timeline });
      timelineRef.current = detail.timeline;
      candidateRef.current = detail;
      setCandidate(detail);
      lastSavedMapRef.current.set(detail.id, JSON.stringify(detail.timeline));
      saveQueueRef.current!.initialize(detail.id, detail.timelineRevision);
      setSaveConflict((current) => current?.candidateId === detail.id ? null : current);
      setSaveState("saved");
    };

  const editorAgent = useEditorAgent({
    snapshot: () => view === "editor" && candidateRef.current && timelineRef.current ? {
      candidate: candidateRef.current, timeline: timelineRef.current,
      sourceTime: currentTime,
      clipTime: sourceTimeToClipTime(timelineRef.current, currentTime),
      // The timeline may display a virtual whole-clip chunk before any camera
      // scenes are saved. Only real saved IDs can scope a bounded agent edit.
      sceneIds: selectedCameraSceneIds.filter((id) => timelineRef.current!.camera_scenes?.some((scene) => scene.id === id)),
    } : null,
    save: async () => {
      await flushCurrentTimeline(true);
      return candidateRef.current ? saveQueueRef.current!.revisionFor(candidateRef.current.id) : undefined;
    },
    read: async (id) => {
      if ((await api.framingStatus(id)).active) throw new Error("Visual framing is still running. Wait for it to finish, then retry loading the saved edit.");
      return api.candidate(id);
    },
    readLive: (id) => api.candidate(id),
    apply: applyAgentDetail,
    applyLive: applyLiveAgentDetail,
  });

  const framingSync = useFramingSync({
    candidateId: view === "editor" ? candidate?.id : undefined,
    status: api.framingStatus, read: api.candidate, apply: applyAgentDetail,
    revision: () => candidateRef.current ? saveQueueRef.current!.revisionFor(candidateRef.current.id) : undefined,
    clean: () => Boolean(candidateRef.current && timelineRef.current
      && !saveQueueRef.current!.hasPending(candidateRef.current.id)
      && lastSavedMapRef.current.get(candidateRef.current.id) === JSON.stringify(timelineRef.current)),
    ownAgentBusy: () => editorAgent.locked.current,
  });
  framingLockedRef.current = framingSync.locked;

  const selectCandidate = useCallback(async (candidateId: string, order?: string[], clipTime = 0): Promise<void> => {
    if (!candidateId) return;
    const summary = bootstrap?.candidates.find((item) => item.id === candidateId);
    if (summary?.processing) {
      // An AI is still editing or framing it: the editor would open locked on
      // a half-finished clip. It opens once that work has saved.
      setToast({ kind: "error", message: clipProcessingMessage(summary) });
      return;
    }
    const request = ++navigationRequestRef.current;
    try {
      await flushCurrentTimeline();
      if (request !== navigationRequestRef.current) return;
      pendingPosition.current = clipTime;
      activeCandidateIdRef.current = candidateId;
      setActiveCandidateId(candidateId);
      if (summary?.sourceId) setActiveSourceId(summary.sourceId);
      if (summary?.profileId) setActiveProfileId(summary.profileId);
      if (viewRef.current !== "editor") {
        setEditorOrder(order);
        setEditorReturnView(viewRef.current === "studio" ? "studio" : "review");
      }
      setView("editor");
      const location = new URL(window.location.href);
      location.searchParams.set("view", "editor");
      location.searchParams.set("candidate", candidateId);
      if (summary?.sourceId) location.searchParams.set("source", summary.sourceId);
      window.history.replaceState(window.history.state, "", location);
    } catch (caught) {
      if (request === navigationRequestRef.current) {
        setToast({ kind: "error", message: caught instanceof Error ? `${caught.message} Your clip is still open.` : "Changes could not be saved, so the clip stayed open." });
      }
    }
  }, [bootstrap?.candidates, flushCurrentTimeline]);

  const subpageReturnViewRef = useRef<Exclude<WorkspaceView, "editor">>("settings");
  const navigateToView = useCallback(async (nextView: Exclude<WorkspaceView, "editor">, sourceId?: string, templateId?: string): Promise<void> => {
    const request = ++navigationRequestRef.current;
    try {
      if (view === "editor") await flushCurrentTimeline();
      if (request !== navigationRequestRef.current) return;
      const subpages: WorkspaceView[] = ["activity", "setup", "discovery", "insights"];
      if (subpages.includes(nextView) && !subpages.includes(view) && view !== "editor") {
        subpageReturnViewRef.current = view;
      }
      const current = candidateRef.current;
      if (view === "editor" && current) {
        if (nextView === "studio" && timelineRef.current) {
          reviewPosition.current.id = current.id;
          reviewPosition.current.clipTime = sourceTimeToClipTime(timelineRef.current, playhead.current);
        } else if (nextView === "review" && libraryPosition.current?.ids.includes(current.id)) {
          libraryPosition.current.cursor = current.id;
        }
      } else if (nextView === "review" && view !== "review") {
        libraryPosition.current = null;
      }
      setPlaying(false);
      // Keep the current page visible until a first-time destination is ready.
      // Leaving a live editor stays immediate after the save has flushed.
      if (view === "editor") setView(nextView);
      else startTransition(() => setView(nextView));
      setActiveSourceId(sourceId);
      setReviewTemplateId(nextView === "review" ? templateId : undefined);
      const location = new URL(window.location.href);
      location.searchParams.set("view", nextView);
      location.searchParams.delete("candidate");
      if (sourceId) location.searchParams.set("source", sourceId); else location.searchParams.delete("source");
      if (nextView === "review" && templateId) location.searchParams.set("template", templateId); else location.searchParams.delete("template");
      window.history.replaceState(window.history.state, "", location);
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? `${caught.message} Your clip is still open.` : "Changes could not be saved, so the clip stayed open." });
    }
  }, [flushCurrentTimeline, view]);

  const bootstrapRequestsRef = useRef(0);
  const bootstrapIsBusy = useCallback(() => bootstrapRequestsRef.current > 0, []);
  const loadBootstrap = useCallback(async (showLoading = false) => {
    bootstrapRequestsRef.current += 1;
    if (showLoading) setBootstrapLoading(true);
    try {
      const data = await api.bootstrap();
      const observedNotificationIds = observedNotificationIdsRef.current;
      const newNotification = newestUnseenNotification(observedNotificationIds, data.notifications);
      if (newNotification) {
        void showWindowsAlert(newNotification);
        setToast({
          kind: newNotification.severity,
          message: `${newNotification.title}: ${newNotification.message}`,
          notification: newNotification,
        });
      }
      observedNotificationIdsRef.current = new Set(data.notifications.map((item) => item.id));
      setBootstrap(data);
      if (data.activeLinkImportId) setLinkTransferId(data.activeLinkImportId);
      persistedProfileIdRef.current = data.activeProfileId;
      persistedSourceIdRef.current = data.activeSourceId;
      setBootstrapError(null);
      const requestedCandidateId = new URLSearchParams(window.location.search).get("candidate");
      const requestedCandidate = data.candidates.find((item) => item.id === requestedCandidateId);
      setActiveProfileId((current) => current || requestedCandidate?.profileId || data.activeProfileId || data.profiles[0]?.id || "");
      // A link to a clip an AI is still working on lands on the clip list instead.
      if (requestedCandidate && !requestedCandidate.processing) {
        setActiveCandidateId(requestedCandidate.id);
        setActiveSourceId(requestedCandidate.sourceId);
        setView("editor");
      } else if (requestedCandidate?.processing) {
        setActiveCandidateId(undefined);
        setView("review");
        const nextUrl = new URL(window.location.href);
        nextUrl.searchParams.delete("candidate");
        window.history.replaceState({}, "", nextUrl);
        setToast({ kind: "info", message: `${requestedCandidate.title} is still being prepared (${requestedCandidate.processing}). It will open once ready.` });
      }
    } catch (caught) {
      setBootstrapError(caught instanceof Error ? caught.message : "Clipzzz could not reach its local service.");
    } finally {
      bootstrapRequestsRef.current -= 1;
      setBootstrapLoading(false);
    }
  }, []);

  useEffect(() => { void loadBootstrap(true); }, [loadBootstrap]);

  useEffect(() => {
    if (!bootstrap || !activeProfileId || persistedProfileIdRef.current === activeProfileId) return;
    const profileId = activeProfileId;
    persistedProfileIdRef.current = profileId;
    void api.rememberActiveProfile(profileId).then((result) => {
      setBootstrap((current) => current ? { ...current, activeProfileId: result.activeProfileId } : current);
    }).catch(() => {
      if (persistedProfileIdRef.current === profileId) persistedProfileIdRef.current = undefined;
    });
  }, [activeProfileId, bootstrap]);

  useEffect(() => {
    if (!bootstrap || !activeSourceId || persistedSourceIdRef.current === activeSourceId) return;
    const sourceId = activeSourceId;
    persistedSourceIdRef.current = sourceId;
    void api.rememberActiveSource(sourceId).then((result) => {
      setBootstrap((current) => current ? { ...current, activeSourceId: result.activeSourceId } : current);
    }).catch(() => {
      if (persistedSourceIdRef.current === sourceId) persistedSourceIdRef.current = undefined;
    });
  }, [activeSourceId, bootstrap]);

  useEffect(() => {
    const onPopState = () => {
      if (candidateRef.current && timelineRef.current && !framingLockedRef.current.current && !editorAgent.locked.current) {
        void persistTimeline(candidateRef.current.id, timelineRef.current, undefined, false).catch(() => undefined);
      }
      const location = initialWorkspaceLocation();
      setView(location.view);
      setActiveSourceId(location.sourceId);
      setReviewTemplateId(location.templateId);
      if (location.candidateId) setActiveCandidateId(location.candidateId);
      setPlaying(false);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [editorAgent.locked, persistTimeline]);

  // A clip an AI is still editing or framing is live work too: keep checking
  // often, so its card unlocks seconds after the work saves, not half a minute.
  const clipsProcessing = useMemo(() => Boolean(bootstrap?.candidates.some((item) => item.processing)), [bootstrap?.candidates]);
  const hasLiveWork = Boolean(clipsProcessing
    || bootstrap?.jobs.some((job) => ["queued", "running"].includes(job.status))
    || bootstrap?.exports.some((job) => ["queued", "running"].includes(job.status)));
  useBackgroundRefresh(loadBootstrap, hasLiveWork, playing, bootstrapIsBusy);

  useEffect(() => {
    if (!captionImportJobId || !bootstrap) return;
    const job = bootstrap.jobs.find((item) => item.id === captionImportJobId);
    if (!job || ["queued", "running", "paused"].includes(job.status)) return;
    setCaptionImportJobId(null);
    if (job.status === "completed" && job.candidateId) {
      setToast({ kind: "success", message: "Speech captions are ready. Opening the clip editor." });
      void selectCandidate(job.candidateId);
      return;
    }
    setToast({ kind: "error", message: job.error || "Clipzzz could not add captions to this clip." });
  }, [bootstrap, captionImportJobId, selectCandidate]);

  useEffect(() => {
    if (!autoReframeJobId || !bootstrap) return;
    const job = bootstrap.jobs.find((item) => item.id === autoReframeJobId);
    if (!job || ["queued", "running", "paused"].includes(job.status)) return;
    setAutoReframeJobId(null);
    if (job.status === "completed" && job.candidateId) {
      setToast({ kind: "success", message: "Captions and 9:16 camera scenes are ready. Opening the clip editor." });
      void selectCandidate(job.candidateId);
      return;
    }
    setToast({ kind: "error", message: job.error || "Clipzzz could not automatically reframe this clip." });
  }, [autoReframeJobId, bootstrap, selectCandidate]);

  useEffect(() => {
    setVersionsOpen(false);
    if (view !== "editor" || !activeCandidateId) {
      setCandidate(null);
      return;
    }
    let active = true;
    setCandidateLoading(true);
    setCandidateError(null);
    setPlaying(false);
    // Fetch the editing controls and the clip together. Don't open the player,
    // then suspend it a second time to fetch the timeline and transcript.
    Promise.all([api.candidate(activeCandidateId), import("./components/EditorPanels")]).then(([detail, panels]) => {
      if (!active) return;
      setEditorPanels(panels);
      setCandidate(detail);
      dispatchHistory({ type: "reset", timeline: detail.timeline });
      setCurrentTime(clipTimeToSourceTime(detail.timeline, pendingPosition.current));
      pendingPosition.current = 0;
      setSelectedMusicId("primary");
      setSelectedTextId(null);
      setSelectedOverlayId(null);
      setSelectedTimelineItemKind(null);
      setSelectedCameraSceneIds([]);
      setSaveState("saved");
      setSaveConflict((current) => current?.candidateId === detail.id ? null : current);
      lastSavedMapRef.current.set(detail.id, JSON.stringify(detail.timeline));
      saveQueueRef.current!.initialize(detail.id, detail.timelineRevision);
    }).catch((caught) => {
      if (!active) return;
      // Don't leave the previous clip editable under the new clip's URL.
      setCandidate(null);
      setCandidateError(caught instanceof Error ? caught.message : "The clip could not be loaded.");
    }).finally(() => { if (active) setCandidateLoading(false); });
    return () => { active = false; };
  }, [activeCandidateId, view, candidateAttempt]);

  useEffect(() => {
    if (!candidate || !timeline) return;
    // A drag in progress shows its unfinished state here too. Resting the
    // pointer for 0.7 s mid-drag used to save that half-dragged clip as a
    // version; it is saved when the drag is released.
    if (history.previewing) return;
    const serialized = JSON.stringify(timeline);
    const savedValue = lastSavedMapRef.current.get(candidate.id);
    if (savedValue === undefined) return;
    if (serialized === savedValue) {
      if (saveQueueRef.current!.hasPending(candidate.id)) setSaveState("saving");
      else setSaveState(saveConflictRef.current?.candidateId === candidate.id ? "error" : "saved");
      return;
    }
    setSaveState("dirty");
    const timeout = window.setTimeout(() => {
      setSaveState("saving");
      if (framingLockedRef.current.current) { setSaveState("dirty"); return; }
      void persistTimeline(candidate.id, timeline, undefined, false).catch(() => undefined);
    }, 700);
    return () => window.clearTimeout(timeout);
  }, [candidate, persistTimeline, timeline, framingSync.message, history.previewing]);

  useEffect(() => {
    if (saveConflict?.open && saveConflict.candidateId === candidate?.id) {
      videoRef.current?.pause();
      setPlaying(false);
    }
  }, [saveConflict?.open, saveConflict?.candidateId, candidate?.id]);

  useEffect(() => {
    if (saveState === "saved" && !(saveConflict && saveConflict.candidateId === candidate?.id)) return;
    const confirmPendingSave = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", confirmPendingSave);
    return () => window.removeEventListener("beforeunload", confirmPendingSave);
  }, [saveState, saveConflict, candidate?.id]);

  useEffect(() => {
    if (!toast) return;
    const timeout = window.setTimeout(() => setToast(null), toast.notification ? 9000 : 4200);
    return () => window.clearTimeout(timeout);
  }, [toast]);

  const seek = useCallback((time: number) => {
    replayAudioRef.current?.pause();
    const safe = Math.max(0, time);
    if (videoRef.current) seekVideo(videoRef.current, safe);
    setCurrentTime(safe);
  }, []);

  const togglePlay = useCallback(() => {
    replayAudioRef.current?.pause();
    const video = videoRef.current;
    const current = timelineRef.current;
    if (!video) return;
    if (video.paused) {
      if (current) {
        const atPreparedEnd = hasPlaybackMedia(video) && (video.ended || video.currentTime >= video.duration - .001);
        seekVideo(video, atPreparedEnd ? videoSourceTime(video, 0) : playbackResumeTime(current, requestedVideoTime(video)));
      }
      void video.play();
    } else {
      video.pause();
    }
  }, []);

  const sanitizeTimeline = useCallback((next: EditTimeline): EditTimeline => {
    const sourceFps = candidate?.sourceFps && candidate.sourceFps > 0 ? candidate.sourceFps : 30;
    const cameraScenes = normalizeCameraScenes(next, next.clip_start, next.clip_end, 1 / sourceFps);
    const validSceneIds = new Set((cameraScenes ?? []).map((scene) => scene.id));
    const requestedSceneOrder = (next.scene_order ?? []).filter((id, index, ids) => validSceneIds.has(id) && ids.indexOf(id) === index);
    const completedSceneOrder = next.scene_order?.length && cameraScenes?.length
      ? [...requestedSceneOrder, ...cameraScenes.map((scene) => scene.id).filter((id) => !requestedSceneOrder.includes(id))]
      : undefined;
    const sourceSceneOrder = cameraScenes?.map((scene) => scene.id) ?? [];
    const sceneOrder = completedSceneOrder?.some((id, index) => sourceSceneOrder[index] !== id)
      ? completedSceneOrder
      : undefined;
    const normalizedCuts = (next.cuts ?? [])
      .map((cut) => ({ ...cut, start: Math.max(cut.start, next.clip_start), end: Math.min(cut.end, next.clip_end) }))
      .filter((cut) => cut.end - cut.start >= 0.05)
      .sort((a, b) => a.start - b.start);
    const cuts = normalizedCuts.length === (next.cuts ?? []).length
      && normalizedCuts.every((cut, index) => {
        const original = next.cuts[index];
        return original && cut.id === original.id && cut.start === original.start && cut.end === original.end && cut.source === original.source;
      })
      ? next.cuts
      : normalizedCuts;
    const cropKeyframes = next.crop_keyframes.every((frame) => frame.time >= next.clip_start && frame.time <= next.clip_end)
      ? next.crop_keyframes
      : next.crop_keyframes.filter((frame) => frame.time >= next.clip_start && frame.time <= next.clip_end);
    return {
      ...next,
      ...trimMusicToClip(next),
      keep_pauses: true,
      crop_keyframes: cropKeyframes,
      ...(cameraScenes ? { camera_scenes: cameraScenes } : {}),
      ...(sceneOrder ? { scene_order: sceneOrder } : { scene_order: undefined }),
      cuts,
    };
  }, [candidate?.sourceFps]);
  const commitTimeline = useCallback((next: EditTimeline, base?: EditTimeline) => {
    if (editorAgent.locked.current || framingLockedRef.current.current) return;
    const sanitized = sanitizeTimeline(next);
    dispatchHistory({ type: "commit", timeline: sanitized, base });
  }, [sanitizeTimeline]);
  // For the tool panels, whose sliders, colour pickers and text boxes report
  // every step of a gesture: the time lets one gesture be one undo step.
  const commitLiveTimeline = useCallback((next: EditTimeline) => {
    if (editorAgent.locked.current || framingLockedRef.current.current) return;
    dispatchHistory({ type: "commit", timeline: sanitizeTimeline(next), at: performance.now() });
  }, [sanitizeTimeline]);
  const stepHistory = useCallback((action: "undo" | "redo") => {
    if (editorAgent.locked.current || framingLockedRef.current.current) return;
    dispatchHistory({ type: action });
  }, []);
  const previewTimeline = useCallback((next: EditTimeline) => { if (!editorAgent.locked.current && !framingLockedRef.current.current) dispatchHistory({ type: "preview", timeline: sanitizeTimeline(next) }); }, [sanitizeTimeline]);
  const openExtendClip = useCallback(() => setExtendOpen(true), []);
  const applyExtendedClip = useCallback(async (base: EditTimeline, options: ExtendClipApplyOptions) => {
    const detail = candidateRef.current;
    if (!detail) throw new Error("The clip is no longer open.");
    const candidateId = detail.id;
    const additions = options.additions;
    if (!additions.length) return;
    const baseSpliced = sanitizeTimeline(spliceTranscriptBits(base, detail.words, detail.sourceDuration, additions));
    if (!options.autoFrame) {
      commitTimeline(baseSpliced, base);
      setSelectedCameraSceneIds([]);
      setToast({ kind: "success", message: `Added ${additions.length} ${additions.length === 1 ? "bit" : "bits"} to the clip.` });
      return;
    }
    try {
      // Analyse only each newly added bit's own tight range so pulling a hook
      // from 40 minutes away stays instant and never scans skipped episode gaps.
      const detectedById = new Map<string, CameraScene[]>();
      for (const bit of additions) {
        const bitWords = baseSpliced.captions.words.filter((word) => word.end >= bit.start - 0.05 && word.start <= bit.end + 0.05);
        const probeTimeline: EditTimeline = {
          ...base,
          clip_start: bit.start,
          clip_end: bit.end,
          tag_start: bit.start,
          tag_end: bit.end,
          cuts: [],
          crop_keyframes: [],
          camera_scenes: [],
          scene_order: undefined,
          censor_ranges: [],
          audio_levels: [],
          captions: { ...base.captions, words: bitWords, scriptWords: undefined },
        };
        const analysis = await api.analyseCameraTracking(candidateId, probeTimeline, "auto", "smooth");
        if (candidateRef.current?.id !== candidateId) throw new Error("The open clip changed before framing finished.");
        const detected = cameraScenesFromTracking(analysis);
        if (detected.length) detectedById.set(bit.id, detected);
      }
      const framed = sanitizeTimeline(
        spliceTranscriptBits(base, detail.words, detail.sourceDuration, additions, detectedById),
      );
      commitTimeline(framed, base);
      setSelectedCameraSceneIds([]);
      const sceneCount = framed.camera_scenes?.length ?? 1;
      setToast({ kind: "success", message: `Added ${additions.length} ${additions.length === 1 ? "bit" : "bits"} with ${sceneCount} auto-framed camera scene${sceneCount === 1 ? "" : "s"}.` });
    } catch (reason) {
      if (candidateRef.current?.id !== candidateId) throw reason;
      // Never lose the requested transcript bits just because local visual
      // analysis failed. Save them and let the user retry framing in Camera.
      commitTimeline(baseSpliced, base);
      setSelectedCameraSceneIds([]);
      setToast({ kind: "error", message: "Transcript bits added, but automatic framing could not finish. Open Camera to retry it." });
    }
  }, [commitTimeline, sanitizeTimeline]);
  const selectTranscriptRange = useCallback((start: number, end: number) => {
    const current = timelineRef.current;
    const detail = candidateRef.current;
    if (!current) return;
    // Whisper word ends land early - breathe past the final word so its last
    // syllable survives, stopping short of the next word.
    const next = detail?.words.find((word) => word.start > end + 0.05);
    const paddedEnd = detail
      ? Math.min(end + 0.3, next ? Math.max(end, next.start - 0.05) : end + 0.3, detail.sourceDuration)
      : end;
    commitTimeline({ ...current, clip_start: start, clip_end: paddedEnd });
  }, [commitTimeline]);
  const trimTranscriptBoundary = useCallback((boundary: "start" | "end", time: number) => {
    const current = timelineRef.current;
    const detail = candidateRef.current;
    if (!current || !detail) return;
    // Whisper word ends land early, so ending EXACTLY on the word clips its
    // last syllable. Breathe ~0.3s past it, stopping short of the next word.
    const breathe = (end: number): number => {
      const next = detail.words.find((word) => word.start > end + 0.05);
      return Math.min(end + 0.3, next ? Math.max(end, next.start - 0.05) : end + 0.3, detail.sourceDuration);
    };
    const value = boundary === "start"
      ? clamp(time, 0, current.clip_end - 0.1)
      : clamp(breathe(time), current.clip_start + 0.1, detail.sourceDuration);
    // A removed section swallowing the new boundary is restored, otherwise the
    // clip would still start/end somewhere else and the tap would look dead.
    // Cuts that don't touch the boundary (deliberate pause trims) survive.
    const cuts = current.cuts.filter((cut) => !(cut.start <= value + 0.05 && cut.end >= value - 0.05));
    commitTimeline(boundary === "start"
      ? { ...current, clip_start: value, cuts }
      : { ...current, clip_end: value, cuts });
  }, [commitTimeline]);

  const profileCandidates = useMemo(() => (bootstrap?.candidates ?? []).filter((item) => !item.profileId || item.profileId === activeProfileId), [activeProfileId, bootstrap?.candidates]);
  const profileSourceIds = useMemo(() => new Set([
    ...profileCandidates.map((item) => item.sourceId),
    ...(bootstrap?.jobs ?? []).filter((item) => item.profileId === activeProfileId && item.sourceId).map((item) => item.sourceId!),
  ]), [activeProfileId, bootstrap?.jobs, profileCandidates]);
  const profileSources = useMemo(() => (bootstrap?.sources ?? []).filter((source) => profileSourceIds.has(source.id)), [bootstrap?.sources, profileSourceIds]);
  const visibleCandidates = useMemo(() => {
    if (!editorOrder) return profileCandidates.filter((item) => !item.processing && (!activeSourceId || item.sourceId === activeSourceId));
    // Snapshot the originating grid. Polling and editing can change scores or
    // dates, but must not shuffle Next/Previous or admit unrelated episodes.
    const available = new Map(bootstrap?.candidates.map((item) => [item.id, item]));
    return editorOrder.flatMap((id) => {
      const item = available.get(id);
      return item && (!item.processing || item.id === activeCandidateId) ? [item] : [];
    });
  }, [activeCandidateId, activeSourceId, bootstrap?.candidates, editorOrder, profileCandidates]);

  const moveCandidate = useCallback(async (direction: -1 | 1) => {
    const currentCandidateId = activeCandidateIdRef.current;
    if (!visibleCandidates.length || !currentCandidateId) return;
    const index = visibleCandidates.findIndex((item) => item.id === currentCandidateId);
    if (index < 0) return;
    const next = visibleCandidates[clamp(index + direction, 0, visibleCandidates.length - 1)];
    if (next && next.id !== currentCandidateId) await selectCandidate(next.id);
  }, [selectCandidate, visibleCandidates]);

  const handleImport = useCallback(async (discovery?: Pick<DiscoveredItem, "id" | "title" | "profileId">) => {
    setImportBusy(true);
    try {
      const path = await api.selectSource();
      if (!path) return;
      const duplicateCheck = await api.checkDuplicateSource(path);
      startTransition(() => setPendingImport({ path, duplicateCheck, discovery }));
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "Clipzzz could not safely verify the selected video." });
    } finally {
      setImportBusy(false);
    }
  }, []);

  const handleCaptionImport = useCallback(async () => {
    const profile = bootstrap?.profiles.find((item) => item.id === activeProfileId);
    if (!profile) {
      setToast({ kind: "error", message: "Choose a show page before adding captions." });
      return;
    }
    setCaptionImportBusy(true);
    try {
      const path = await api.selectSource();
      if (!path) return;
      startTransition(() => setPendingQuickImport({ mode: "caption", path }));
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The clip could not be prepared for captions." });
    } finally {
      setCaptionImportBusy(false);
    }
  }, [activeProfileId, bootstrap?.profiles]);

  const handleAutoReframeImport = useCallback(async () => {
    const profile = bootstrap?.profiles.find((item) => item.id === activeProfileId);
    if (!profile) {
      setToast({ kind: "error", message: "Choose a show page before auto reframing a clip." });
      return;
    }
    setAutoReframeBusy(true);
    try {
      const path = await api.selectSource();
      if (!path) return;
      startTransition(() => setPendingQuickImport({ mode: "auto_reframe", path }));
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The clip could not be auto reframed." });
    } finally {
      setAutoReframeBusy(false);
    }
  }, [activeProfileId, bootstrap?.profiles]);

  const confirmQuickImport = useCallback(async (profileId: string, templateId: string) => {
    if (!pendingQuickImport) return;
    const mode = pendingQuickImport.mode;
    if (mode === "caption") setCaptionImportBusy(true); else setAutoReframeBusy(true);
    try {
      const result = mode === "caption"
        ? await api.importCaptionClip(pendingQuickImport.path, profileId, templateId)
        : await api.importAutoReframeClip(pendingQuickImport.path, profileId, templateId);
      if (!result.job) throw new Error(mode === "caption" ? "Clipzzz did not start the caption job." : "Clipzzz did not start the auto reframe job.");
      setBootstrap((current) => current ? {
        ...current,
        sources: result.source && !current.sources.some((item) => item.id === result.source!.id) ? [result.source, ...current.sources] : current.sources,
        jobs: [result.job!, ...current.jobs.filter((item) => item.id !== result.job!.id)],
      } : current);
      setPendingQuickImport(null);
      setActiveProfileId(profileId);
      if (result.source) setActiveSourceId(result.source.id);
      if (mode === "caption") setCaptionImportJobId(result.job.id); else setAutoReframeJobId(result.job.id);
      setToast({ kind: "success", message: mode === "caption" ? "Adding speech captions with the chosen brand template. The clip will open automatically." : "Adding captions and directing 9:16 camera scenes with the chosen brand template." });
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : mode === "caption" ? "The clip could not be prepared for captions." : "The clip could not be auto reframed." });
    } finally {
      if (mode === "caption") setCaptionImportBusy(false); else setAutoReframeBusy(false);
    }
  }, [pendingQuickImport]);

  const finishLinkImport = useCallback(async ({ mode, profileId, sourceId, jobId }: LinkResult) => {
    setActiveProfileId(profileId);
    setActiveSourceId(sourceId);
    if (mode === "caption" && jobId) setCaptionImportJobId(jobId);
    if (mode === "studio") setStudioImportJobId(jobId);
    if (mode === "auto_reframe" && jobId) setAutoReframeJobId(jobId);
    const messages = {
      auto: "Video imported. The clipping agent is scanning the full episode.",
      studio: "Video imported. Once the transcript is ready, ask Studio for a specific moment.",
      caption: "Video imported. The clip will open when the captions are ready.",
      auto_reframe: "Video imported. Adding captions and reframing for 9:16.",
    };
    setToast({ kind: "success", message: messages[mode] });
    await loadBootstrap();
    if (mode === "studio") await navigateToView("studio", sourceId);
    if (mode === "auto") {
      setClipCategory(categoryForProfile(bootstrap?.profiles ?? [], profileId));
      setOpenFullShow(null);
      await navigateToView("review");
    }
  }, [bootstrap?.profiles, loadBootstrap, navigateToView]);

  const confirmImport = useCallback(async (profileId: string, templateId: string, model?: string) => {
    if (!pendingImport) return;
    setImportBusy(true);
    try {
      const result = await api.importSource(pendingImport.path, profileId, templateId, model);
      if (result.job) setBootstrap((current) => current ? { ...current, jobs: [result.job!, ...current.jobs] } : current);
      let discoveryLinked = true;
      if (pendingImport.discovery) {
        if (!result.source) discoveryLinked = false;
        else {
          try { await api.linkDiscoveredSource(pendingImport.discovery.id, result.source.id); }
          catch { discoveryLinked = false; }
        }
      }
      setPendingImport(null);
      setActiveProfileId(profileId);
      setToast(discoveryLinked
        ? { kind: "success", message: pendingImport.discovery ? "Episode linked. The clipping agent is scanning the full episode in the background." : "Video imported. The clipping agent is scanning the full episode in the background." }
        : { kind: "error", message: "Processing started, but the discovery item could not be linked. Return to Discovery and link the imported project manually." });
      await loadBootstrap();
      setClipCategory(categoryForProfile(bootstrap?.profiles ?? [], profileId));
      // Show the library itself: the new full show is the first card there.
      setOpenFullShow(null);
      await navigateToView("review");
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The video could not be imported." });
    } finally {
      setImportBusy(false);
    }
  }, [bootstrap?.profiles, loadBootstrap, navigateToView, pendingImport]);

  const linkExistingDiscoveryImport = useCallback(async (sourceId: string) => {
    if (!pendingImport?.discovery) return;
    setImportBusy(true);
    try {
      await api.linkDiscoveredSource(pendingImport.discovery.id, sourceId);
      setPendingImport(null);
      setToast({ kind: "success", message: "Episode linked to the existing project. No processing was started." });
      await loadBootstrap();
      await navigateToView("review", sourceId);
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The episode could not be linked to this project." });
    } finally {
      setImportBusy(false);
    }
  }, [loadBootstrap, navigateToView, pendingImport]);

  const reprocessExistingImport = useCallback(async (sourceId: string, profileId: string, templateId: string, model?: string) => {
    setImportBusy(true);
    try {
      const job = await api.autoClipSource(sourceId, profileId, templateId, model);
      setBootstrap((current) => current ? { ...current, jobs: [job, ...current.jobs.filter((item) => item.id !== job.id)] } : current);
      let discoveryLinked = true;
      if (pendingImport?.discovery) {
        try { await api.linkDiscoveredSource(pendingImport.discovery.id, sourceId); }
        catch { discoveryLinked = false; }
      }
      setPendingImport(null);
      setActiveProfileId(profileId);
      setToast(discoveryLinked
        ? { kind: "success", message: pendingImport?.discovery ? "Episode linked. The clipping agent is scanning the full episode." : "Fresh clip run queued. The clipping agent is scanning the full episode." }
        : { kind: "error", message: "Processing started, but the discovery item could not be linked. Return to Discovery and link the project manually." });
      await loadBootstrap();
      setClipCategory(categoryForProfile(bootstrap?.profiles ?? [], profileId));
      // Show the library itself: the new full show is the first card there.
      setOpenFullShow(null);
      await navigateToView("review");
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The existing project could not be reprocessed." });
    } finally {
      setImportBusy(false);
    }
  }, [bootstrap?.profiles, loadBootstrap, navigateToView, pendingImport]);

  const loadExportDestinations = useCallback(async () => {
    setExportDestinationLoading(true);
    setExportDestinationError(null);
    try {
      const result = await api.exportDestinations();
      setExportDestinationRoot(result.root);
      setExportDestinations(result.destinations);
    } catch (caught) {
      setExportDestinationError(caught instanceof Error ? caught.message : "The export folders could not be loaded.");
    } finally {
      setExportDestinationLoading(false);
    }
  }, []);

  const openingExportRef = useRef(false);
  const openExportPicker = useCallback(async () => {
    if (openingExportRef.current || !candidateRef.current || !timelineRef.current) return;
    if (saveConflictRef.current?.candidateId === candidateRef.current?.id && saveConflictRef.current) {
      setSaveConflict({ ...saveConflictRef.current, open: true });
      return;
    }
    openingExportRef.current = true;
    setExportBusy(true);
    const candidateId = candidateRef.current.id;
    try {
      // Export is also a save action, even if the folder chooser is cancelled.
      // Flush waits for pending autosaves and any newer edits made during them.
      await flushCurrentTimeline();
      if (candidateRef.current?.id !== candidateId) return;
      setExportPickerOpen(true);
      void loadExportDestinations();
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "Changes could not be saved. Nothing was exported." });
    } finally {
      openingExportRef.current = false;
      setExportBusy(false);
    }
  }, [flushCurrentTimeline, loadExportDestinations]);

  const handleExport = useCallback(async (destination: string, resolution?: ExportResolution) => {
    const targetCandidate = candidateRef.current ?? candidate;
    if (!targetCandidate || !timelineRef.current) return;
    const targetCandidateId = targetCandidate.id;
    setExportBusy(true);
    try {
      await flushCurrentTimeline();
      const liveTimeline = candidateRef.current?.id === targetCandidateId ? timelineRef.current : null;
      if (!liveTimeline) return;
      const currentOutput = liveTimeline.output;
      const already1080 = currentOutput.format === "source" || Math.min(currentOutput.width, currentOutput.height) === 1080;
      const sendResolution = resolution && !(resolution === "1080p" && already1080) ? resolution : undefined;
      const job = sendResolution
        ? await api.exportCandidate(targetCandidateId, undefined, destination, undefined, sendResolution)
        : await api.exportCandidate(targetCandidateId, undefined, destination);
      if (job) setBootstrap((current) => current ? { ...current, exports: [job, ...current.exports.filter((item) => item.id !== job.id)] } : current);
      setExportPickerOpen(false);
      setToast({ kind: "success", message: job?.outputPath ? `Export queued to ${job.outputPath}` : `Export queued to ${exportDestinationRoot}. Open Activity to reveal it.` });
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The export could not be queued." });
    } finally {
      setExportBusy(false);
    }
  }, [candidate, exportDestinationRoot, flushCurrentTimeline]);

  const handleManualSave = useCallback(async () => {
    if (!candidateRef.current || !timelineRef.current) return;
    try {
      await flushCurrentTimeline();
      setSaveState("saved");
      setToast({ kind: "success", message: "Changes saved." });
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "Changes could not be saved." });
    }
  }, [flushCurrentTimeline]);

  const keepOnScreenEdit = useCallback(async () => {
    if (!saveConflict || resolvingSaveConflict || editorAgent.locked.current || framingLockedRef.current.current) return;
    const snapshot = timelineRef.current;
    if (!snapshot || candidateRef.current?.id !== saveConflict.candidateId) return;
    setResolvingSaveConflict(true);
    try {
      await persistTimeline(saveConflict.candidateId, snapshot, saveConflict.currentRevision);
      setSaveConflict(null);
      setToast({ kind: "success", message: "Your on-screen edit is saved. The other version is kept in Versions. You can export now." });
    } catch (reason) {
      setToast({ kind: "error", message: reason instanceof Error ? reason.message : "Save failed. Your on-screen edit is still here." });
    } finally { setResolvingSaveConflict(false); }
  }, [persistTimeline, resolvingSaveConflict, saveConflict]);

  const handleJobAction = useCallback(async (job: ProcessingJob, action: "cancel" | "retry" | "pause" | "resume") => {
    try {
      const updated = await api.jobAction(job.id, action);
      if (updated) setBootstrap((current) => current ? {
        ...current,
        jobs: current.jobs.map((item) => item.id === job.id ? updated : item),
        exports: current.exports.map((item) => item.id === job.id ? { ...item, ...updated } : item),
      } : current);
      else await loadBootstrap();
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : `Could not ${action} the job.` });
    }
  }, [loadBootstrap]);

  const handleMontageAction = useCallback(async (montage: Montage, action: "retry" | "delete") => {
    try {
      if (action === "retry") {
        await api.renderMontage(montage.id);
        setToast({ kind: "success", message: `Building “${montage.title}” again.` });
        await loadBootstrap();
      } else {
        await api.deleteMontage(montage.id);
        await loadBootstrap();
      }
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "The montage action failed." });
    }
  }, [loadBootstrap]);

  const handleBatchAction = useCallback(async (batch: BatchJob, action: "cancel" | "retry" | "pause" | "resume") => {
    try {
      const updated = await api.batchAction(batch.id, action);
      setBootstrap((current) => current ? { ...current, batches: current.batches.map((item) => item.id === batch.id ? updated : item) } : current);
      await loadBootstrap();
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : `Could not ${action} the batch.` });
    }
  }, [loadBootstrap]);

  const editCaptionWord = useCallback((wordId: string, text: string) => {
    const current = timelineRef.current;
    if (!current) return;
    commitTimeline(editCaptionText(ensureCaptionScript(current, candidateRef.current?.words ?? []), wordId, text));
  }, [commitTimeline]);

  const insertCaption = useCallback((wordId: string, side: WordSide, text: string) => {
    const current = timelineRef.current;
    if (!current) return;
    commitTimeline(insertCaptionWords(ensureCaptionScript(current, candidateRef.current?.words ?? []), wordId, side, text));
  }, [commitTimeline]);

  const toggleWordSubtitle = useCallback((word: TranscriptWord) => {
    const current = timelineRef.current;
    if (!current) return;
    const exists = current.captions.words.some((caption) => caption.id === word.id);
    const words = exists
      ? current.captions.words.filter((caption) => caption.id !== word.id)
      : [...current.captions.words, {
          ...word,
          originalText: word.text,
          lineBreakAfter: false,
        }].sort((left, right) => left.start - right.start);
    commitTimeline({ ...current, captions: { ...current.captions, words } });
  }, [commitTimeline]);

  const setWordSubtitles = useCallback((selectedWords: TranscriptWord[], visible: boolean) => {
    const current = timelineRef.current;
    if (!current || !selectedWords.length) return;
    const selectedIds = new Set(selectedWords.map((word) => word.id));
    const existingIds = new Set(current.captions.words.map((word) => word.id));
    const words = visible
      ? [
          ...current.captions.words,
          ...selectedWords.filter((word) => !existingIds.has(word.id)).map((word) => ({
            ...word,
            originalText: word.text,
            lineBreakAfter: false,
          })),
        ].sort((left, right) => left.start - right.start)
      : current.captions.words.filter((word) => !selectedIds.has(word.id));
    commitTimeline({ ...current, captions: { ...current.captions, words } });
  }, [commitTimeline]);

  const adjustCaptionTiming = useCallback((wordIds: string[], start: number, end: number) => {
    const current = timelineRef.current;
    if (!current || !wordIds.length) return;
    const targets = current.captions.words.filter((word) => wordIds.includes(word.id));
    if (!targets.length) return;
    const oldStart = Math.min(...targets.map((word) => word.start));
    const oldEnd = Math.max(...targets.map((word) => word.end));
    const oldSpan = Math.max(0.001, oldEnd - oldStart);
    const newSpan = Math.max(0.05, end - start);
    // Stretch each word proportionally into the new window so interior
    // word boundaries keep their relative rhythm.
    const remap = (time: number) => start + ((time - oldStart) / oldSpan) * newSpan;
    commitTimeline({
      ...current,
      captions: {
        ...current.captions,
        words: current.captions.words.map((word) => wordIds.includes(word.id)
          ? { ...word, start: remap(word.start), end: Math.max(remap(word.start), remap(word.end)) }
          : word),
      },
    });
  }, [commitTimeline]);

  const removeRange = useCallback((start: number, end: number) => {
    const current = timelineRef.current;
    if (!current) return;
    commitTimeline({ ...current, cuts: addCut(current.cuts, start, end) });
  }, [commitTimeline]);

  const removeAllPauses = useCallback(() => {
    const current = timelineRef.current;
    const detail = candidateRef.current;
    if (!current || !detail) return;
    let cuts = current.cuts;
    for (let index = 1; index < detail.words.length; index += 1) {
      const gapStart = detail.words[index - 1].end;
      const gapEnd = detail.words[index].start;
      if (gapEnd - gapStart >= 0.45 && gapStart >= current.clip_start && gapEnd <= current.clip_end) {
        const pause = speechPauseCut(gapStart, gapEnd);
        if (pause) cuts = addCut(cuts, pause.start, pause.end);
      }
    }
    if (cuts !== current.cuts) commitTimeline({ ...current, cuts });
  }, [commitTimeline]);

  const applySpeechCleanup = useCallback((pauseThreshold: number, removeFillers: boolean) => {
    const current = timelineRef.current;
    const detail = candidateRef.current;
    if (!current || !detail) return;
    let cuts = current.cuts;
    for (let index = 1; index < detail.words.length; index += 1) {
      const gapStart = detail.words[index - 1].end;
      const gapEnd = detail.words[index].start;
      if (gapEnd - gapStart >= pauseThreshold && gapStart >= current.clip_start && gapEnd <= current.clip_end) {
        const pause = speechPauseCut(gapStart, gapEnd);
        if (pause) cuts = addCut(cuts, pause.start, pause.end);
      }
    }
    if (removeFillers) {
      const fillerWords = new Set(["um", "uh", "erm", "er", "ah", "hmm", "basically", "literally"]);
      for (const word of detail.words) {
        const normalized = word.text.toLocaleLowerCase().replace(/[^a-z']/g, "");
        if (fillerWords.has(normalized) && word.start >= current.clip_start && word.end <= current.clip_end) cuts = addCut(cuts, word.start, word.end);
      }
    }
    if (cuts !== current.cuts) commitTimeline({ ...current, cuts });
  }, [commitTimeline]);

  const restoreCut = useCallback((cutId: string) => {
    const current = timelineRef.current;
    if (!current) return;
    commitTimeline({ ...current, cuts: current.cuts.filter((cut) => cut.id !== cutId) });
  }, [commitTimeline]);

  const restoreTranscriptSelection = useCallback((start: number, end: number, words: TranscriptWord[]) => {
    const current = timelineRef.current;
    if (current) commitTimeline(restoreTranscriptRange(current, start, end, words));
  }, [commitTimeline]);

  const [extendPartBoundary, setExtendPartBoundary] = useState<number | null>(null);
  const extendMontagePart = useCallback(async (pieceIndex: number, beforeSeconds: number, afterSeconds: number) => {
    const detail = candidateRef.current;
    const montageId = detail?.montage?.id;
    if (!detail || !montageId) throw new Error("This clip is not a montage.");
    const candidateId = detail.id;
    // The rebuild re-times the saved timeline, so every local edit must be on
    // the server first or it would be lost under the new revision.
    await flushCurrentTimeline();
    const { job } = await api.extendMontagePiece(montageId, pieceIndex, beforeSeconds, afterSeconds);
    const deadline = Date.now() + 30 * 60 * 1000;
    let status = job.status;
    let error = job.error;
    while (["queued", "running", "paused"].includes(status) && Date.now() < deadline) {
      if (candidateRef.current?.id !== candidateId || viewRef.current !== "editor") return;
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
      if (candidateRef.current?.id !== candidateId || viewRef.current !== "editor") return;
      const latest = await api.job(job.id);
      status = latest.status;
      error = latest.error;
    }
    if (status !== "completed") throw new Error(error || "Adding the footage did not finish.");
    if (candidateRef.current?.id !== candidateId || viewRef.current !== "editor") return;
    const refreshed = await api.candidate(candidateId);
    if (candidateRef.current?.id !== candidateId || viewRef.current !== "editor") return;
    videoRef.current?.pause();
    setPlaying(false);
    setCandidate(refreshed);
    dispatchHistory({ type: "reset", timeline: refreshed.timeline });
    setSelectedCameraSceneIds([]);
    setSaveState("saved");
    setSaveConflict((current) => current?.candidateId === refreshed.id ? null : current);
    lastSavedMapRef.current.set(refreshed.id, JSON.stringify(refreshed.timeline));
    saveQueueRef.current!.initialize(refreshed.id, refreshed.timelineRevision);
    void loadBootstrap();
    setToast({ kind: "success", message: `Added ${(beforeSeconds + afterSeconds).toFixed(1)}s from the episode. Your scenes and captions were kept.` });
  }, [flushCurrentTimeline, loadBootstrap]);

  const replayAudioRef = useRef<HTMLAudioElement | null>(null);
  const stopReplayAudio = useCallback(() => {
    const audio = replayAudioRef.current;
    replayAudioRef.current = null;
    if (!audio) return;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }, []);
  useEffect(() => () => stopReplayAudio(), [candidate?.id, stopReplayAudio]);
  const replayCaption = useCallback((start: number, end: number) => {
    const detail = candidateRef.current;
    if (!detail) return;
    videoRef.current?.pause();
    stopReplayAudio();
    const audio = new Audio(detail.mediaUrl);
    replayAudioRef.current = audio;
    const stop = Math.min(detail.sourceDuration, end + .8);
    const onTimeUpdate = () => {
      if (replayAudioRef.current !== audio || audio.currentTime >= stop) {
        audio.pause();
        audio.removeEventListener("timeupdate", onTimeUpdate);
      }
    };
    audio.addEventListener("loadedmetadata", () => {
      if (replayAudioRef.current !== audio) return;
      audio.currentTime = Math.max(0, start - .8);
      void audio.play().catch(() => setToast({ kind: "error", message: "Could not replay this audio. Try the preview player." }));
    }, { once: true });
    audio.addEventListener("timeupdate", onTimeUpdate);
    audio.load();
  }, [stopReplayAudio]);

  const applyPolishedCaptions = useCallback(async (jobId: string) => {
    const id = activeCandidateIdRef.current;
    if (!id) return;
    await flushCurrentTimeline();
    await api.applyCaptionPolish(id, jobId);
    if (activeCandidateIdRef.current !== id || viewRef.current !== "editor") return;
    const detail = await api.candidate(id);
    if (activeCandidateIdRef.current !== id || viewRef.current !== "editor") return;
    videoRef.current?.pause();
    setCandidate(detail);
    dispatchHistory({ type: "reset", timeline: detail.timeline });
    setSaveState("saved");
    setSaveConflict((current) => current?.candidateId === id ? null : current);
    lastSavedMapRef.current.set(id, JSON.stringify(detail.timeline));
    saveQueueRef.current!.initialize(id, detail.timelineRevision);
    setToast({ kind: "success", message: "Polished subtitles applied. Your previous captions are in Versions." });
  }, [flushCurrentTimeline]);

  const captionAccuracyPanel = useMemo(() => candidate && timeline ? <CaptionPolish key={candidate.id} candidateId={candidate.id} profileId={candidate.profileId || activeProfileId} words={timeline.captions.words} beforeStart={flushCurrentTimeline} onApply={applyPolishedCaptions} onReplay={replayCaption} /> : null,
    [candidate?.id, candidate?.profileId, activeProfileId, timeline?.captions.words, flushCurrentTimeline, applyPolishedCaptions, replayCaption]);

  const restoreVersion = useCallback(async (revision: number) => {
    const id = activeCandidateIdRef.current;
    if (!id) return;
    setVersionBusy(revision);
    try {
      await flushCurrentTimeline();
      if (activeCandidateIdRef.current !== id) return;
      await api.restoreTimelineRevision(id, revision);
      const detail = await api.candidate(id);
      void loadBootstrap();
      if (activeCandidateIdRef.current !== id || viewRef.current !== "editor") return;
      videoRef.current?.pause();
      setPlaying(false);
      const position = timelineRef.current ? sourceTimeToClipTime(timelineRef.current, playhead.current) : 0;
      const nextTime = clipTimeToSourceTime(detail.timeline, position);
      if (videoRef.current) seekVideo(videoRef.current, nextTime);
      setCurrentTime(nextTime);
      timelineRef.current = detail.timeline;
      candidateRef.current = detail;
      setCandidate(detail);
      dispatchHistory({ type: "reset", timeline: detail.timeline });
      setSelectedCameraSceneIds([]);
      setSaveState("saved");
      setSaveConflict((current) => current?.candidateId === detail.id ? null : current);
      lastSavedMapRef.current.set(detail.id, JSON.stringify(detail.timeline));
      saveQueueRef.current!.initialize(detail.id, detail.timelineRevision);
      setVersionsOpen(false);
      setToast({ kind: "success", message: `Version ${revision} restored. The state it replaced stays in Versions too.` });
    } catch (caught) {
      setToast({ kind: "error", message: caught instanceof Error ? caught.message : "That version could not be restored." });
    } finally {
      setVersionBusy(null);
    }
  }, [flushCurrentTimeline, loadBootstrap]);

  const applyQuickAction = useCallback((action: QuickAction) => {
    if (!candidate || !timeline) return;
    let next = timeline;
    if (action === "more_setup") next = { ...timeline, clip_start: Math.max(0, timeline.clip_start - 3) };
    if (action === "previous_exchange") next = { ...timeline, clip_start: Math.max(0, timeline.clip_start - 6) };
    if (action === "keep_laughter") next = { ...timeline, clip_end: Math.min(candidate.sourceDuration, timeline.clip_end + 2.5) };
    if (action === "end_on_reaction") next = { ...timeline, clip_end: Math.min(candidate.sourceDuration, timeline.clip_end + 2) };
    if (action === "start_on_hook") {
      const firstWord = candidate.words.find((word) => word.end >= timeline.clip_start);
      if (firstWord) next = { ...timeline, clip_start: firstWord.start };
    }
    commitTimeline(next);
  }, [candidate, commitTimeline, timeline]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || view !== "editor" || saveConflict?.open) return;
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "s") {
        // Save from anywhere in the editor, including while typing a caption.
        event.preventDefault();
        if (event.repeat || !candidateRef.current || !timelineRef.current) return;
        if (saveConflict && saveConflict.candidateId === candidateRef.current.id) setSaveConflict({ ...saveConflict, open: true });
        else void handleManualSave();
        return;
      }
      if (extendOpen) {
        if (event.key === "Escape") { event.preventDefault(); setExtendOpen(false); }
        return;
      }
      if (keyboardOpen) {
        if (event.key === "Escape") { event.preventDefault(); setKeyboardOpen(false); }
        return;
      }
      if (exportPickerOpen) {
        if (event.key === "Escape") { event.preventDefault(); setExportPickerOpen(false); }
        return;
      }
      if (help || notificationOpen || document.querySelector("[aria-modal='true']")) return;
      if (codexOpen && event.key === "Escape") { event.preventDefault(); setCodexOpen(false); return; }
      if (agentOpen) {
        if (event.key === "Escape") { event.preventDefault(); setAgentOpen(false); }
        return;
      }
      if (isTextEntry(event.target) || !timelineRef.current) return;
      if (event.repeat && ["n", "p"].includes(event.key.toLowerCase())) return;
      const current = timelineRef.current;
      const position = videoRef.current ? requestedVideoTime(videoRef.current) : playhead.current;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        stepHistory(event.shiftKey ? "redo" : "undo");
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "y") {
        event.preventDefault();
        stepHistory("redo");
        return;
      }
      // Ctrl+O, Ctrl+L and the like are not editing shortcuts: only bare keys
      // may trim, jump or change clip.
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.code === "Space") {
        event.preventDefault();
        const video = videoRef.current;
        if (video?.paused) { togglePlay(); } else video?.pause();
      } else if (event.key.toLowerCase() === "k") {
        const video = videoRef.current;
        if (video?.paused) { togglePlay(); } else video?.pause();
      }
      else if (event.key.toLowerCase() === "j") { seek(Math.max(current.clip_start, position - 2)); videoRef.current?.pause(); }
      else if (event.key.toLowerCase() === "l") { seek(Math.min(current.clip_end, position + 2)); void videoRef.current?.play(); }
      else if (event.key.toLowerCase() === "i") { commitTimeline({ ...current, clip_start: clamp(position, 0, current.clip_end - 0.1) }); setActiveBoundary("start"); }
      else if (event.key.toLowerCase() === "o") { commitTimeline({ ...current, clip_end: clamp(position, current.clip_start + 0.1, candidate?.sourceDuration ?? position) }); setActiveBoundary("end"); }
      else if (event.key.toLowerCase() === "n") void moveCandidate(1);
      else if (event.key.toLowerCase() === "p") void moveCandidate(-1);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [agentOpen, codexOpen, exportPickerOpen, help, keyboardOpen, notificationOpen, saveConflict, candidate?.sourceDuration, candidate?.sourceFps, commitTimeline, extendOpen, handleManualSave, moveCandidate, seek, stepHistory, togglePlay, view]);

  const liveJobs = useMemo(
    () => liveActivityCount(mergeActivityItems(bootstrap?.jobs ?? [], bootstrap?.exports ?? [])),
    [bootstrap?.exports, bootstrap?.jobs],
  );
  const pausedJobs = useMemo(
    () => pausedActivityCount(mergeActivityItems(bootstrap?.jobs ?? [], bootstrap?.exports ?? [])),
    [bootstrap?.exports, bootstrap?.jobs],
  );
  const activeProfileJobs = useMemo(
    () => liveActivityCount(activityItemsForProfile(
      activeProfileId,
      bootstrap?.jobs ?? [],
      bootstrap?.exports ?? [],
      profileSourceIds,
    )),
    [activeProfileId, bootstrap?.exports, bootstrap?.jobs, profileSourceIds],
  );
  const activeProfileFailures = useMemo(
    () => failedActivityCount(activityItemsForProfile(
      activeProfileId,
      bootstrap?.jobs ?? [],
      bootstrap?.exports ?? [],
      profileSourceIds,
    )),
    [activeProfileId, bootstrap?.exports, bootstrap?.jobs, profileSourceIds],
  );

  // The editor re-renders several times a second while the playhead moves.
  // The chat (mounted even while hidden, with its whole history) and the tool
  // dock are expensive to redraw, so they get props that stay equal until
  // something they actually show changes.
  const chatShowsPlayhead = view === "editor" && codexOpen;
  const chatSourceSecond = chatShowsPlayhead ? Math.floor(currentTime) : 0;
  const chatClipSecond = chatShowsPlayhead && timeline ? Math.floor(sourceTimeToClipTime(timeline, currentTime)) : 0;
  const selectedSceneCount = selectedCameraSceneIds.length;
  const editorClipId = candidate?.id;
  const editorClipTitle = candidate?.title;
  const editorClipProfileId = candidate?.profileId;
  const editorClip = useMemo(() => (view === "editor" && editorClipId
    // The chat header shows the playhead to the second while it is open. What
    // is sent with a message is read at send time, to the frame.
    ? { id: editorClipId, title: editorClipTitle ?? "", profileId: editorClipProfileId, sourceTime: chatSourceSecond, clipTime: chatClipSecond, selectedSceneCount }
    : undefined), [view, editorClipId, editorClipTitle, editorClipProfileId, chatSourceSecond, chatClipSecond, selectedSceneCount]);
  const studioHandlers = useStableHandlers({
    onCloseEditor: () => setCodexOpen(false),
    beforeSend: editorAgent.beforeSend,
    onToolEvent: editorAgent.reportTool,
    onTurnComplete: editorAgent.complete,
    onRetryEditor: () => void editorAgent.retry(),
    onActivity: () => loadBootstrap(),
    onImport: () => void handleImport(),
    onImportLink: () => setLinkImportOpen(true),
    onOpenCandidate: (id: string, order: string[], clipTime?: number) => void selectCandidate(id, order, clipTime),
    onOpenLibrary: () => {
      setClipCategory(categoryForProfile(bootstrap?.profiles ?? [], activeProfileId));
      setOpenFullShow(null);
      void navigateToView("review");
    },
    onOpenSetup: () => void navigateToView("setup"),
    onProfileChange: (profileId: string) => setActiveProfileId(profileId),
  });
  const toolDockHandlers = useStableHandlers({
    onQuickAction: applyQuickAction,
    onSelectedMusicId: (id: string) => { setSelectedMusicId(id); setSelectedTimelineItemKind("music"); },
    onSelectedOverlayId: (id: string | null) => { setSelectedOverlayId(id); setSelectedTimelineItemKind(id ? "overlay" : null); },
    onSelectedTextId: (id: string | null) => { setSelectedTextId(id); setSelectedTimelineItemKind(id ? "text" : null); },
  });

  useEffect(() => {
    const onOpenTour = () => {
      void navigateToView("studio");
      window.setTimeout(() => setTourOpen(true), 120);
    };
    window.addEventListener(OPEN_TOUR_EVENT, onOpenTour);
    return () => window.removeEventListener(OPEN_TOUR_EVENT, onOpenTour);
  }, [navigateToView]);

  if (bootstrapLoading && !bootstrap) {
    return <StartupSplash />;
  }

  if (bootstrapError && !bootstrap) {
    return <main className="startup-screen error"><div className="brand-mark"><CloudOff size={23} /></div><strong>Local service is unavailable</strong><span>{bootstrapError}</span><button className="primary-button" onClick={() => void loadBootstrap(true)} type="button"><RefreshCcw size={14} /> Try again</button><small>Start the Clipzzz backend on 127.0.0.1, then reconnect.</small></main>;
  }

  const data = bootstrap!;
  const activeProfile = data.profiles.find((profile) => profile.id === activeProfileId) ?? data.profiles[0];
  const pendingExistingSourceId = pendingImport?.duplicateCheck.source?.id ?? pendingImport?.duplicateCheck.sourceId;
  const existingImportProfileIds = pendingExistingSourceId ? data.profiles
    .filter((profile) => data.candidates.some((item) => item.sourceId === pendingExistingSourceId && item.profileId === profile.id)
      || data.jobs.some((item) => item.sourceId === pendingExistingSourceId && item.profileId === profile.id))
    .map((profile) => profile.id) : [];
  const editorCandidateIndex = visibleCandidates.findIndex((item) => item.id === candidate?.id);
  const openProfile = (profileId: string) => {
    setActiveProfileId(profileId);
    void navigateToView("profile");
  };
  const openProject = (sourceId?: string, profileId?: string) => {
    if (profileId) setActiveProfileId(profileId);
    void navigateToView("review", sourceId);
  };
  const openNotifications = () => {
    setAgentOpen(false); setNotificationOpen(true);
    void api.notifications().then((notifications) => setBootstrap((current) => current ? { ...current, notifications, unreadNotifications: notifications.filter((item) => !item.read).length } : current)).catch(() => undefined);
  };
  const markNotificationsRead = async (ids?: string[]) => {
    try {
      const result = await api.markNotificationsRead(ids);
      setBootstrap((current) => current ? { ...current, unreadNotifications: result.unread, notifications: current.notifications.map((item) => !ids || ids.includes(item.id) ? { ...item, read: true } : item) } : current);
    } catch {
      // Non-fatal: keep notification drawer/navigation usable even if read-sync fails.
    }
  };
  const openNotification = async (notification: AppNotification) => {
    if (!notification.read) await markNotificationsRead([notification.id]);
    if (notification.profileId && data.profiles.some((profile) => profile.id === notification.profileId)) setActiveProfileId(notification.profileId);
    setNotificationOpen(false);
    if (notification.actionView) await navigateToView(notification.actionView);
  };
  return (
    <div className="app-shell">
      <CustomFontFaces />
      <header className={`topbar ${view === "editor" ? "editor-command-bar" : ""}`}>
        {view === "editor" ? <>
          <button
            aria-label={editorReturnView === "studio" ? "Back to Studio" : editorReturnView === "review" ? "All clips" : "Back"}
            className="editor-command-back"
            onClick={() => void (editorReturnView === "review"
              ? navigateToView("review", candidate?.sourceId ?? activeSourceId, reviewTemplateId)
              : navigateToView(editorReturnView))}
            title={editorReturnView === "studio" ? "Back to Studio" : editorReturnView === "review" ? "Back to all clips" : "Back"}
            type="button"
          ><ArrowLeft size={16} /></button>
          <div className="editor-command-title">{candidate ? <strong>{candidate.title}</strong> : <strong>Clip editor</strong>}</div>
          <div className="topbar-spacer" />
          {linkTransferId && !linkImportOpen && <div ref={setLinkSlot} className="link-import-slot" />}
          <button aria-label="Edit with AI" aria-expanded={codexOpen} className="secondary-button editor-agent-button" disabled={!candidate || candidateLoading} onClick={() => { setNotificationOpen(false); setAgentOpen(false); setCodexOpen((current) => !current); }} title="Edit this clip using your Studio chats" type="button"><Sparkles size={16} /> Edit with AI</button>
          {updates.indicator}
          <button aria-label={`Notifications${data.unreadNotifications ? `, ${data.unreadNotifications} unread` : ""}`} className="icon-button topbar-icon notification-button" onClick={openNotifications} type="button"><Bell size={16} />{data.unreadNotifications > 0 && <i>{Math.min(99, data.unreadNotifications)}</i>}</button>
          <button aria-label="Report a problem" className="icon-button topbar-icon" onClick={() => void openHelp()} title="Help & feedback · Report a bug, request a feature, message on X or troubleshoot" type="button"><MessageSquareWarning size={17} /></button>
          <button aria-label="Undo" className="icon-button topbar-icon" disabled={!history.past.length} onClick={() => stepHistory("undo")} title="Undo (Ctrl+Z)" type="button"><Undo2 size={16} /></button>
          <button aria-label="Redo" className="icon-button topbar-icon" disabled={!history.future.length} onClick={() => stepHistory("redo")} title="Redo (Ctrl+Y)" type="button"><Redo2 size={16} /></button>
          <div className="version-history-command">
            <button aria-label="Version history" className="icon-button topbar-icon" disabled={!candidate || candidateLoading || versionBusy !== null}
              onClick={() => setVersionsOpen((open) => !open)} title="Versions — restore an earlier save of this clip" type="button"><History size={16} /></button>
            {versionsOpen && candidate && candidate.id === activeCandidateId && <VersionHistory key={candidate.id}
              id={candidate.id} flush={flushCurrentTimeline} busy={versionBusy} onClose={() => setVersionsOpen(false)}
              onRestore={(revision) => void restoreVersion(revision)} />}
          </div>
          <button aria-label="Keyboard" className="icon-button topbar-icon" onClick={() => setKeyboardOpen(true)} title="Keyboard shortcuts" type="button"><Keyboard size={16} /></button>
          <button className={`save-changes-button save-${saveConflict && saveConflict.candidateId === candidate?.id ? "error" : saveState}`} disabled={!candidate || !timeline || saveState === "saving"} title={saveConflict && saveConflict.candidateId === candidate?.id ? "Your edit needs a save choice. Keep this window open." : saveState === "saved" ? "Everything is saved (Ctrl+S)" : "Save changes (Ctrl+S)"} onClick={() => {
            if (saveConflict && saveConflict.candidateId === candidate?.id) setSaveConflict({ ...saveConflict, open: true });
            else void handleManualSave();
          }} type="button">{saveConflict && saveConflict.candidateId === candidate?.id ? "Resolve save" : saveState === "saving" ? "Saving…" : saveState === "error" ? "Retry save" : saveState === "saved" ? "Saved" : "Save changes"}</button>
          {candidate && <>
            <EditorClipNavigation
              canNext={editorCandidateIndex >= 0 && editorCandidateIndex < visibleCandidates.length - 1}
              canPrevious={editorCandidateIndex > 0}
              onNext={() => void moveCandidate(1)}
              onPrevious={() => void moveCandidate(-1)}
            />
            <button className="export-button" disabled={exportBusy} onClick={() => void openExportPicker()} title="Save changes and choose an export folder" type="button">{exportBusy ? <LoaderCircle className="spin" size={15} /> : <Download size={15} />} Export</button>
          </>}
        </> : <>
          <button className="wordmark brand-home-button" onClick={() => void navigateToView("studio")} type="button"><span className="brand-mark brand-logo"><img alt="" src={brandLogo} /></span><strong>CLIPZZZ</strong>{data.capabilities.channel === "beta" ? <span className="local-badge beta-badge">BETA</span> : <span className="local-badge">LOCAL</span>}</button>
          <div className="topbar-divider" />
          <nav aria-label="Main navigation" className="global-nav">
            <button className={view === "studio" ? "active" : ""} onClick={() => void navigateToView("studio")} type="button"><Sparkles size={15} /> Studio</button>
            <button className={view === "review" ? "active" : ""} onClick={() => void navigateToView("review")} type="button"><Inbox size={15} /> Clips</button>
            <button className={view === "setup" ? "active" : ""} data-tour="nav-templates" onClick={() => void navigateToView("setup")} title="Edit the saved reel designs for the selected clip category" type="button"><Palette size={15} /> Brand templates</button>
            <button className={view === "settings" || view === "activity" || view === "home" || view === "profile" || view === "insights" || view === "discovery" ? "active" : ""} data-tour="nav-settings" onClick={() => void navigateToView("settings")} type="button"><Settings2 size={15} /> Settings</button>
          </nav>
          <div className="topbar-spacer topbar-crab-host"><TopBarCrab /></div>
          {linkTransferId && !linkImportOpen && <div ref={setLinkSlot} className="link-import-slot" />}
          {liveJobs > 0 && <span className="processing-chip"><i /> {liveJobs} {pausedJobs === liveJobs ? "paused" : "active"}</span>}
          {updates.indicator}
          <button aria-label={`Notifications${data.unreadNotifications ? `, ${data.unreadNotifications} unread` : ""}`} className="secondary-button notification-button topbar-compact-action" onClick={openNotifications} title="Alerts" type="button"><Bell size={15} /> Alerts{data.unreadNotifications > 0 && <i>{Math.min(99, data.unreadNotifications)}</i>}</button>
          <button className="secondary-button topbar-compact-action help-nav-button" onClick={() => void openHelp()} title="Help & feedback · Report a bug, request a feature, message on X or troubleshoot" type="button"><MessageSquareWarning size={16} /> Report a problem</button>
          <div className="import-menu-wrap" data-tour="import-video">
            <button
              aria-expanded={importMenuOpen}
              aria-haspopup="menu"
              className="primary-button import-button"
              disabled={importBusy || captionImportBusy || autoReframeBusy}
              onClick={() => setImportMenuOpen((current) => !current)}
              type="button"
            >
              {importBusy || captionImportBusy || autoReframeBusy ? <LoaderCircle className="spin" size={15} /> : <Upload size={15} />} Import video <ChevronDown size={14} />
            </button>
            {importMenuOpen && <>
              <button aria-label="Close import menu" className="import-menu-backdrop" onClick={() => setImportMenuOpen(false)} type="button" />
              <div className="import-menu" role="menu">
                <button onClick={() => { setImportMenuOpen(false); setLinkImportOpen(true); }} role="menuitem" type="button">
                  <Link2 size={16} />
                  <span><strong>{linkTransferId ? "View link import" : "Paste a link"}</strong><small>{linkTransferId ? "Check the progress of your video" : "Import from YouTube or a public video URL"}</small></span>
                </button>
                <button disabled={importBusy} onClick={() => { setImportMenuOpen(false); void handleImport(); }} role="menuitem" type="button">
                  <Upload size={16} />
                  <span><strong>Clip full show</strong><small>Import a long video and find the best clips automatically</small></span>
                </button>
                <button disabled={autoReframeBusy} onClick={() => { setImportMenuOpen(false); void handleAutoReframeImport(); }} role="menuitem" type="button">
                  <ScanFace size={16} />
                  <span><strong>Auto reframe</strong><small>Import a finished 16:9 clip, caption it and direct its camera for 9:16</small></span>
                </button>
                <button disabled={captionImportBusy} onClick={() => { setImportMenuOpen(false); void handleCaptionImport(); }} role="menuitem" type="button">
                  <Captions size={16} />
                  <span><strong>Caption a clip</strong><small>Import a finished clip and add speech captions only</small></span>
                </button>
              </div>
            </>}
          </div>
        </>}
      </header>

      <EditorAgentHost mode={view === "studio" ? "studio" : view === "editor" && codexOpen ? "floating" : "hidden"}><StudioHome
        active={view === "studio"}
        preserveReview={view === "editor" && editorReturnView === "studio"}
        editorOpen={view === "editor" && codexOpen}
        editorClip={editorClip}
        editorBusy={editorAgent.busy}
        editorError={editorAgent.error}
        activeProfileId={activeProfileId || undefined}
        candidates={data.candidates}
        jobs={data.jobs}
        reviewPosition={reviewPosition}
        studioImportJobId={studioImportJobId}
        importBusy={importBusy}
        profiles={data.profiles}
        sources={profileSources}
        templates={data.templates}
        {...studioHandlers}
      /></EditorAgentHost>

      <ErrorBoundary area="This page" resetKey={view}>
      <Suspense fallback={opening}>
      {view === "home" && <HomePage activeProfileId={activeProfileId} candidates={data.candidates} exports={data.exports} importBusy={importBusy} jobs={data.jobs} lastProjectId={data.activeSourceId} onImport={() => void handleImport()} onOpenActivity={(profileId) => { setActiveProfileId(profileId); void navigateToView("activity"); }} onOpenDiscovery={(profileId) => { setActiveProfileId(profileId); void navigateToView("discovery"); }} onOpenProfile={openProfile} onOpenProject={(sourceId, profileId) => openProject(sourceId, profileId)} profiles={data.profiles} sources={data.sources} templates={data.templates} />}
      {view === "profile" && activeProfile && <ProfileHub activeJobs={activeProfileJobs} candidates={profileCandidates} exports={data.exports} failedJobs={activeProfileFailures} importBusy={importBusy} jobs={data.jobs.filter((item) => item.profileId === activeProfile.id)} onHome={() => void navigateToView("home")} onImport={() => void handleImport()} onOpenActivity={() => void navigateToView("activity")} onOpenDiscovery={() => void navigateToView("discovery")} onOpenInsights={() => void navigateToView("insights")} onOpenProject={(sourceId) => openProject(sourceId)} onOpenSetup={() => void navigateToView("setup")} profile={activeProfile} sources={profileSources} templates={data.templates} />}
      {view === "review" && <CategoryClipsPage candidates={data.candidates} importBusy={importBusy} jobs={data.jobs}
        montages={data.montages ?? []} onMontageAction={(montage, action) => void handleMontageAction(montage, action)}
        onCategoryChange={(category, profileId) => { setClipCategory(category); if (profileId) setActiveProfileId(profileId); }}
        onOpenCandidate={(id) => void selectCandidate(id, libraryPosition.current?.ids)} positionRef={libraryPosition}
        onOpenFullShow={setOpenFullShow} onUpload={() => void handleImport()} openFullShow={openFullShow}
        profiles={data.profiles} selectedCategory={clipCategory} sources={data.sources} />}
      {view === "setup" && !activeProfile && <main className="primary-workspace-page">
        <section className="primary-empty-state">
          <Palette size={32} /><h2>Create a show</h2>
          <p>Give your show a name to start saving its captions, camera settings and clip style.</p>
          <button type="button" className="primary-button" onClick={openShowSetup}>Create a show</button>
        </section>
      </main>}
      {view === "activity" && <ActivityPage batches={data.batches} exports={data.exports} jobs={data.jobs} onBack={() => void navigateToView(subpageReturnViewRef.current)} onBatchAction={(batch, action) => void handleBatchAction(batch, action)} onJobAction={(job, action) => void handleJobAction(job, action)} onOpenProject={() => { void navigateToView("review"); }} />}
      {view === "settings" && <SettingsPage activeProfileId={activeProfileId} appVersion={data.appVersion} onOpenUpdates={updates.show} capabilities={data.capabilities} exports={data.exports} jobs={data.jobs} onOpenActivity={() => void navigateToView("activity")} onOpenTemplates={() => void navigateToView("setup")} onProfileChange={setActiveProfileId} profiles={data.profiles} templates={data.templates} />}
      {view === "setup" && activeProfile && <ProfileSetupPage candidates={data.candidates} onBack={() => void navigateToView(subpageReturnViewRef.current)} onChanged={() => void loadBootstrap()} onProfileChange={(profileId) => setActiveProfileId(profileId)} onViewTemplateClips={(templateId) => void navigateToView("review", undefined, templateId)} profile={activeProfile} profiles={data.profiles} />}
      {view === "insights" && activeProfile && <InsightsPage candidates={profileCandidates} onBack={() => void navigateToView(subpageReturnViewRef.current)} onProfileUpdated={(updated) => setBootstrap((current) => current ? { ...current, profiles: current.profiles.map((item) => item.id === updated.id ? updated : item) } : current)} profile={activeProfile} />}
      {view === "discovery" && activeProfile && <DiscoveryPage onBack={() => void navigateToView(subpageReturnViewRef.current)} onChooseLocalFile={(item) => void handleImport({ id: item.id, title: item.title, profileId: item.profileId })} onOpenProject={(sourceId) => openProject(sourceId)} profile={activeProfile} sources={profileSources} />}

      </Suspense>
      </ErrorBoundary>

      {view === "editor" && <ErrorBoundary area="The editor" resetKey={activeCandidateId}><div className={`editor-focus-grid${canvasDragging ? " canvas-dragging" : ""}`}>
        <main className="editor-column">
          {candidateLoading && <div className="editor-state"><LoaderCircle className="spin" size={22} /><strong>Loading clip workspace…</strong></div>}
          {candidateError && !candidateLoading && (isModuleLoadError(candidateError) ? <ReloadScreen clip /> : (
            <div className="editor-state error" role="alert">
              <CircleAlert size={24} />
              <strong>Couldn’t open this clip</strong>
              <p>{candidateError}</p>
              <button className="secondary-button" onClick={retryCandidate} type="button"><RefreshCcw size={14} /> Retry</button>
            </div>
          ))}
          {!candidateLoading && !candidateError && (!candidate || !timeline) && (
            <div className="editor-state empty"><div className="empty-orbit"><Film size={28} /><Sparkles size={15} /></div><strong>{data.candidates.length ? "Choose a clip to begin" : "Turn a long video into your next clip"}</strong><p>{data.candidates.length ? "Choose any saved clip from the clip library." : "Import an authorised local MP4, MOV, MKV, or WebM. Processing stays on this PC."}</p>{!data.candidates.length && <button className="primary-button" disabled={importBusy} onClick={() => void handleImport()} type="button"><FolderOpen size={15} /> Choose local video</button>}</div>
          )}
          {!candidateLoading && candidate && timeline && editorPanels && (
            <div className="editor-content-scroll">
                <div className="script-and-preview">
                  <editorPanels.TranscriptPanel
                    accuracyPanel={captionAccuracyPanel}
                    cameraScenes={timeline.camera_scenes}
                    candidate={candidate}
                    captionWords={timeline.captions.words}
                    sceneOrder={timeline.scene_order}
                    scriptWords={timeline.captions.scriptWords}
                    onInsertWords={insertCaption}
                    clipEnd={timeline.clip_end}
                    clipStart={timeline.clip_start}
                    currentTime={currentTime}
                    onAdjustTiming={adjustCaptionTiming}
                    onEditWord={editCaptionWord}
                    onExtendClip={openExtendClip}
                    montage={candidate.montage}
                    onExtendPart={candidate.montage ? setExtendPartBoundary : undefined}
                    cuts={timeline.cuts}
                    onRemoveAllPauses={removeAllPauses}
                    onSpeechCleanup={applySpeechCleanup}
                    onRemoveRange={removeRange}
                    onRestoreCut={restoreCut}
                    onRestoreRange={restoreTranscriptSelection}
                    onSeek={seek}
                    onSetWordSubtitles={setWordSubtitles}
                    onToggleWordSubtitle={toggleWordSubtitle}
                    onSelectRange={selectTranscriptRange}
                    onTrimBoundary={trimTranscriptBoundary}
                  />
                  <PreviewStage onCanvasDrag={setCanvasDragging} onMediaError={smoothPlayback.onPlaybackError} updating={smoothPlayback.updating} playback={smoothPlayback.playback} preparing={smoothPlayback.preparing} prepareProgress={smoothPlayback.progress} prepareError={smoothPlayback.error} onRetryPreview={smoothPlayback.retry} onMediaReady={(url) => { const time = refSourceTime(videoRef, currentTime); videoRef.current?.pause(); setCandidate(old => old?.id === candidate.id ? { ...old, mediaUrl: url } : old); setCurrentTime(time); }} candidate={candidate} currentTime={currentTime} onCommitTimeline={commitTimeline} onOpenCamera={() => setEditorTool("tracking")} onOpenMedia={() => setEditorTool("media")} onPlayingChange={setPlaying} onPreviewTimeline={previewTimeline} onSelectCamera={selectCameraView} onSelectCanvasAsset={(kind, id) => {
                    if (kind === "captions") { setSelectedTimelineItemKind(null); setEditorTool("captions"); }
                    else if (kind === "tag") { setSelectedTextId(null); setSelectedOverlayId(null); setSelectedTimelineItemKind("tag"); setSelectedCameraSceneIds([]); setEditorTool("brand"); }
                    else if (kind === "text") { setSelectedTextId(id ?? null); setSelectedTimelineItemKind(id ? "text" : null); setEditorTool("text"); }
                    else { setSelectedOverlayId(id ?? null); setSelectedTimelineItemKind(id ? "overlay" : null); setEditorTool("broll"); }
                  }} onSelectedSceneIdsChange={setSelectedCameraSceneIds} onTimeChange={setCurrentTime} playing={playing} reframeRequest={reframeSceneRequest} selectedCanvasAssetId={selectedTimelineItemKind === "text" ? selectedTextId : selectedTimelineItemKind === "overlay" ? selectedOverlayId : null} selectedCanvasAssetKind={editorTool === "captions" ? "captions" : selectedTimelineItemKind === "tag" ? "tag" : selectedTimelineItemKind === "text" ? "text" : selectedTimelineItemKind === "overlay" ? "overlay" : null} selectedSceneIds={selectedCameraSceneIds} timeline={timeline} videoRef={videoRef} />
                </div>
                <editorPanels.EditorTimeline onAddMusic={() => { setEditorTool("audio"); setMusicRequest((value) => value + 1); }} playback={smoothPlayback.playback} preparingPlayback={smoothPlayback.preparing} videoRef={videoRef} activeBoundary={activeBoundary} candidate={candidate} currentTime={currentTime} onActiveBoundary={setActiveBoundary} onCommitTimeline={commitTimeline} onExtendClip={openExtendClip} onPreviewTimeline={previewTimeline} onReframeScene={() => setReframeSceneRequest((request) => request + 1)} onSeek={seek} onSelectCamera={selectCameraView} onSelectedSceneIdsChange={setSelectedCameraSceneIds} onSelectLayer={(kind, id) => { setSelectedTimelineItemKind(id ? kind : null); if (kind === "text") { setSelectedTextId(id); if (id) setEditorTool("text"); } else { setSelectedOverlayId(id); if (id) setEditorTool("broll"); } }} onSelectMusic={(id) => { setSelectedMusicId(id); setSelectedTimelineItemKind("music"); setEditorTool("audio"); }} onSelectTag={(selected = true) => { setSelectedTimelineItemKind(selected ? "tag" : null); setSelectedTextId(null); setSelectedOverlayId(null); setSelectedCameraSceneIds([]); if (selected) setEditorTool("brand"); }} onTogglePlay={togglePlay} playing={playing} selectedItemKind={selectedTimelineItemKind} selectedMusicId={selectedMusicId} selectedOverlayId={selectedOverlayId} selectedSceneIds={selectedCameraSceneIds} selectedTextId={selectedTextId} tagSelected={selectedTimelineItemKind === "tag"} timeline={timeline} />
            </div>
          )}
        </main>

        {candidate && timeline && editorPanels ? <editorPanels.EditorToolDock musicRequest={musicRequest} activeTool={editorTool} candidate={candidate} currentTime={editorTool ? currentTime : 0} onActiveTool={setEditorTool} onSeek={seek} onTimeline={commitLiveTimeline} {...toolDockHandlers} selectedMusicId={selectedMusicId} selectedOverlayId={selectedOverlayId} selectedSceneIds={selectedCameraSceneIds} selectedTextId={selectedTextId} timeline={timeline} /> : <aside className="editor-tool-dock editor-tool-placeholder"><Keyboard size={18} /></aside>}
      </div></ErrorBoundary>}

      {view === "editor" && <EditorAiCursor activity={editorAgent.activity} pulseTarget={editorAgent.pulseTarget} />}
      {view === "editor" && editorAgent.error && !codexOpen && <div className="editor-agent-working" role="status"><Sparkles size={14} /><span>AI changes need to reload before editing.</span><button className="secondary-button" onClick={() => setCodexOpen(true)} type="button">Open chat</button></div>}
      {view === "editor" && framingSync.message && !editorAgent.error && <div className="editor-agent-working" role="status"><Sparkles size={14} /><span>{framingSync.message}</span></div>}

      {keyboardOpen && <div className="modal-backdrop keyboard-shortcuts-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setKeyboardOpen(false); }}><div aria-label="Keyboard shortcuts" aria-modal="true" className="keyboard-shortcuts-dialog" role="dialog"><header><div><strong>Keyboard shortcuts</strong><span>Move through the editor without leaving the timeline.</span></div><button aria-label="Close keyboard shortcuts" className="icon-button subtle" onClick={() => setKeyboardOpen(false)} type="button"><X size={15} /></button></header><div><span><kbd>Space / K</kbd><b>Play / pause</b></span><span><kbd>← / →</kbd><b>Move one frame (Shift: one second)</b></span><span><kbd>↑ / ↓</kbd><b>Previous / next chunk</b></span><span><kbd>J / L</kbd><b>Back / forward 2 seconds</b></span><span><kbd>I / O</kbd><b>Set clip start / end at playhead</b></span><span><kbd>D / Ctrl B</kbd><b>Split scene</b></span><span><kbd>X</kbd><b>Reframe scene</b></span><span><kbd>Delete</kbd><b>Remove the highlighted chunk or selected layer</b></span><span><kbd>Esc</kbd><b>Clear chunk selection</b></span><span><kbd>1 / Home / End</kbd><b>Timeline start / end</b></span><span><kbd>+ / − / 0</kbd><b>Zoom in / out / fit</b></span><span><kbd>S</kbd><b>Toggle Snap Editing</b></span><span><kbd>Ctrl Z</kbd><b>Undo</b></span><span><kbd>Ctrl Y</kbd><b>Redo</b></span><span><kbd>Ctrl S</kbd><b>Save now</b></span><span><kbd>P / N</kbd><b>Previous / next clip</b></span></div></div></div>}

      {saveConflict?.open && candidate?.id === saveConflict.candidateId && <SaveConflictDialog busy={resolvingSaveConflict} currentRevision={saveConflict.currentRevision} recoverySaved={saveConflict.recoverySaved} onClose={() => setSaveConflict({ ...saveConflict, open: false })} onKeep={() => void keepOnScreenEdit()} />}

      {updates.dialog}
      {help && <HelpCenter onClose={() => setHelp(false)} />}
      <SetupWizardHost
        initialOffer={data.setupOffer}
        onComplete={() => {
          void loadBootstrap();
          if (!hasSeenStudioTour()) {
            void navigateToView("studio");
            window.setTimeout(() => setTourOpen(true), 180);
          }
        }}
        onOpenBrandTemplate={(profileId) => { void loadBootstrap().then(() => { setActiveProfileId(profileId); void navigateToView("setup"); }); }}
        onShowCreated={(profileId) => { void loadBootstrap(); if (profileId) setActiveProfileId(profileId); }}
      />
      <StudioTour open={tourOpen && view === "studio"} onClose={() => setTourOpen(false)} />
      {exportPickerOpen && <ExportDestinationDialog busy={exportBusy} destinations={exportDestinations} error={exportDestinationError} loading={exportDestinationLoading} onClose={() => setExportPickerOpen(false)} onExport={(destination, resolution) => void handleExport(destination, resolution)} onRefresh={() => void loadExportDestinations()} outputFormat={timeline?.output.format} outputHeight={timeline?.output.height} outputWidth={timeline?.output.width} root={exportDestinationRoot} />}

      <NotificationsPanel notifications={data.notifications} onClose={() => setNotificationOpen(false)} onMarkAllRead={() => void markNotificationsRead()} onOpenNotification={(notification) => void openNotification(notification)} open={notificationOpen} unread={data.unreadNotifications} />
      {notificationOpen && <button aria-label="Close notifications panel" className="drawer-backdrop notification-backdrop" onClick={() => setNotificationOpen(false)} type="button" />}

      <ErrorBoundary
        area="This dialog"
        modal
        onDismiss={() => { setAgentOpen(false); setPendingImport(null); setPendingQuickImport(null); }}
        resetKey={agentOpen ? "agent" : pendingImport?.path ?? pendingQuickImport?.path}
      >
      <Suspense fallback={null}>
      {agentOpen && <AgentPanel activeCandidateId={activeCandidateId} activeProfileId={activeProfileId} loadDraft={api.agentDraft} loadTemplatePreference={api.agentTemplatePreference} ollamaAvailable={data.capabilities.ollamaAvailable} ollamaModel={data.capabilities.ollamaModel} onClose={() => setAgentOpen(false)} onCommand={async (command, useOllama, sourceIds, profileId, candidateId, templateId) => {
        const response = await api.agentCommand(command, useOllama, sourceIds, profileId, candidateId, templateId);
        if (response.job) setBootstrap((current) => current ? { ...current, jobs: [response.job!, ...current.jobs] } : current);
        return response;
      }} onConfirmPlan={async (planId) => {
        const targetCandidateId = activeCandidateIdRef.current;
        await flushCurrentTimeline();
        const response = await api.confirmAgentPlan(planId);
        await loadBootstrap();
        if (targetCandidateId && (response.clipAdjustment || response.templateRollout)) {
          if (activeCandidateIdRef.current !== targetCandidateId || viewRef.current !== "editor") return response;
          const detail = await api.candidate(targetCandidateId);
          if (activeCandidateIdRef.current !== targetCandidateId || viewRef.current !== "editor") return response;
          videoRef.current?.pause();
          setPlaying(false);
          setCandidate(detail);
          dispatchHistory({ type: "reset", timeline: detail.timeline });
          setCurrentTime(clipTimeToSourceTime(detail.timeline, 0));
          setSelectedCameraSceneIds([]);
          setSaveState("saved");
          setSaveConflict((current) => current?.candidateId === detail.id ? null : current);
          lastSavedMapRef.current.set(detail.id, JSON.stringify(detail.timeline));
          saveQueueRef.current!.initialize(detail.id, detail.timelineRevision);
        }
        return response;
      }} open={agentOpen} profiles={data.profiles} saveDraft={api.rememberAgentDraft} saveTemplatePreference={api.rememberAgentTemplate} sources={data.sources} templates={data.templates} />}
      {agentOpen && <button aria-label="Close agent panel" className="drawer-backdrop" onClick={() => setAgentOpen(false)} type="button" />}

      {pendingImport && <ImportAssignmentDialog busy={importBusy} discoveryTitle={pendingImport.discovery?.title} duplicateCheck={pendingImport.duplicateCheck} existingInDestination={Boolean(pendingImport.discovery && pendingImport.duplicateCheck.source && data.candidates.some((item) => item.sourceId === pendingImport.duplicateCheck.source!.id && item.profileId === pendingImport.discovery!.profileId))} existingProfileIds={existingImportProfileIds} fixedProfileId={pendingImport.discovery?.profileId} initialProfileId={pendingImport.discovery?.profileId ?? activeProfileId} onCancel={() => setPendingImport(null)} onConfirm={(profileId, templateId, model) => void confirmImport(profileId, templateId, model)} onLinkExisting={(sourceId) => void linkExistingDiscoveryImport(sourceId)} onReprocess={(sourceId, profileId, templateId, model) => void reprocessExistingImport(sourceId, profileId, templateId, model)} path={pendingImport.path} profiles={data.profiles} templates={data.templates} />}
      {pendingQuickImport && <BrandTemplatePickerDialog busy={captionImportBusy || autoReframeBusy} initialProfileId={activeProfileId} mode={pendingQuickImport.mode} onCancel={() => setPendingQuickImport(null)} onConfirm={(profileId, templateId) => void confirmQuickImport(profileId, templateId)} path={pendingQuickImport.path} profiles={data.profiles} templates={data.templates} />}
      {(linkImportOpen || linkTransferId) && <VideoLinkImport
        open={linkImportOpen} statusSlot={linkSlot} initialUrl={linkPrompt ?? ""} transferId={linkTransferId} initialProfileId={activeProfileId}
        profiles={data.profiles} templates={data.templates} onOpen={setLinkImportOpen}
        onTransfer={setLinkTransferId} onComplete={finishLinkImport} onRefresh={loadBootstrap}
        onLocal={mode => {
          if (mode === "auto_reframe") void handleAutoReframeImport();
          else if (mode === "caption") void handleCaptionImport();
          else void handleImport();
        }}
      />}

      </Suspense>
      </ErrorBoundary>

      {extendPartBoundary !== null && candidate?.montage && (
        <ExtendPartModal
          boundary={extendPartBoundary}
          montage={candidate.montage}
          onApply={extendMontagePart}
          onClose={() => setExtendPartBoundary(null)}
        />
      )}
      {extendOpen && candidate && timeline && (
        <ExtendClipModal
          candidate={candidate}
          onApply={(options) => applyExtendedClip(timeline, options)}
          onClose={() => setExtendOpen(false)}
          onSeek={seek}
          timeline={timeline}
        />
      )}

      {toast && <div aria-live="polite" className={`toast ${toast.kind}${toast.notification ? " live-notification-toast" : ""}`}>
        {toast.kind === "success" ? <Check size={15} /> : toast.kind === "info" ? <Info size={15} /> : <CircleAlert size={15} />}
        <span>{toast.message}</span>
        {toast.notification?.actionView && <button className="toast-action" onClick={() => {
          const notification = toast.notification;
          setToast(null);
          if (notification) void openNotification(notification);
        }} type="button">Open {toast.notification.actionView === "activity" ? "Activity" : toast.notification.actionView === "discovery" ? "Discovery" : "Clips"}</button>}
        <button aria-label="Dismiss notification" onClick={() => setToast(null)} type="button"><X size={13} /></button>
      </div>}
    </div>
  );
}
