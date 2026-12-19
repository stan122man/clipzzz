import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { ArrowUpRight, Check, ChevronDown, Clapperboard, FolderOpen, Link2, LoaderCircle, Maximize2, Minimize2, Play, Trash2, Upload } from "lucide-react";
import { api } from "../api";
import type { CandidateSummary, ClipTemplate, ProcessingJob, Profile, Source } from "../types";
import { newestClipFirst, reviewGroups, type ReviewGroup } from "../lib/clipReview";
import { formatRuntime } from "../lib/timeline";
import { StudioReview, type ReviewPosition } from "./StudioReview";
import { openShowSetup } from "./SetupWizard";
import type { EditorChatContext } from "../lib/useEditorAgent";
import { CodexChatPanel } from "./CodexChatPanel";
import { clipProcessingProps } from "./ClipProcessing";
import { fullShowTitle } from "../lib/showLibrary";
import "./StudioHome.css";

interface StudioHomeProps {
  active?: boolean;
  preserveReview?: boolean;
  editorOpen?: boolean;
  onCloseEditor?: () => void;
  editorClip?: { id: string; title: string; profileId?: string; sourceTime: number; clipTime: number; selectedSceneCount: number };
  beforeSend?: (profileId: string) => Promise<EditorChatContext | undefined>;
  onToolEvent?: (toolName: string, phase: "start" | "done", context?: EditorChatContext) => void;
  onTurnComplete?: (context?: EditorChatContext) => Promise<void>;
  editorBusy?: boolean;
  editorError?: string | null;
  onRetryEditor?: () => void;
  profiles: Profile[];
  activeProfileId?: string;
  onProfileChange: (profileId: string) => void;
  candidates: CandidateSummary[];
  jobs?: ProcessingJob[];
  studioImportJobId?: string;
  reviewPosition?: RefObject<ReviewPosition>;
  sources: Source[];
  templates: ClipTemplate[];
  importBusy: boolean;
  onImport: () => void;
  onImportLink?: () => void;
  onOpenCandidate: (candidateId: string, order: string[], clipTime?: number) => void;
  onOpenLibrary: () => void;
  onOpenSetup: () => void;
  onActivity: () => Promise<unknown> | void;
}

const SPLIT_STORAGE_KEY = "stanley.studio.splitPct";
const FULLSCREEN_STORAGE_KEY = "stanley.studio.chatFullscreen";
const DEFAULT_SPLIT_PCT = 52;
const MIN_SPLIT_PCT = 22;
const MAX_SPLIT_PCT = 78;

function clampSplit(value: number): number {
  return Math.min(MAX_SPLIT_PCT, Math.max(MIN_SPLIT_PCT, value));
}

function readStoredSplit(): number {
  try {
    const raw = Number(window.localStorage.getItem(SPLIT_STORAGE_KEY));
    return Number.isFinite(raw) && raw >= MIN_SPLIT_PCT && raw <= MAX_SPLIT_PCT ? raw : DEFAULT_SPLIT_PCT;
  } catch {
    return DEFAULT_SPLIT_PCT;
  }
}

function readStoredFullscreen(): boolean {
  try {
    return window.localStorage.getItem(FULLSCREEN_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

interface DropdownOption {
  id: string;
  label: string;
  badge?: string;
}

function StudioDropdown({
  label,
  ariaLabel,
  value,
  options,
  disabled = false,
  onChange,
}: {
  label: string;
  ariaLabel: string;
  value: string;
  options: DropdownOption[];
  disabled?: boolean;
  onChange: (nextId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const selected = options.find((opt) => opt.id === value) ?? options[0];

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className={`studio-dropdown${open ? " is-open" : ""}`} ref={rootRef}>
      <button
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={ariaLabel}
        className="studio-ctx-pill studio-dropdown-trigger"
        disabled={disabled || !options.length}
        onClick={() => setOpen((current) => !current)}
        title={selected ? `${label}: ${selected.label}` : label}
        type="button"
      >
        <span>{label}</span>
        <strong>{selected?.label ?? "None"}</strong>
        <ChevronDown className="studio-dropdown-chevron" size={13} />
      </button>

      {open && (
        <div aria-label={ariaLabel} className="studio-dropdown-menu" role="listbox">
          {options.map((option) => {
            const active = option.id === selected?.id;
            return (
              <button
                aria-selected={active}
                className={`studio-dropdown-option${active ? " is-selected" : ""}`}
                key={option.id}
                onClick={() => {
                  onChange(option.id);
                  setOpen(false);
                }}
                role="option"
                type="button"
              >
                <span className="studio-dropdown-option-label">{option.label}</span>
                {option.badge && <span className="studio-dropdown-option-badge">{option.badge}</span>}
                <span aria-hidden="true" className="studio-dropdown-check">
                  {active ? <Check size={13} /> : null}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function StudioHomeComponent({
  active = true,
  preserveReview = false,
  editorOpen = false, onCloseEditor, editorClip, beforeSend, onToolEvent, onTurnComplete, editorBusy, editorError, onRetryEditor,
  profiles,
  activeProfileId,
  onProfileChange,
  candidates,
  jobs,
  studioImportJobId,
  reviewPosition,
  sources,
  templates,
  importBusy,
  onImport,
  onImportLink,
  onOpenCandidate,
  onOpenLibrary,
  onActivity,
}: StudioHomeProps) {
  const API_ROOT = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [openingFolder, setOpeningFolder] = useState(false);
  const [splitPct, setSplitPct] = useState<number>(() => readStoredSplit());
  const [chatFullscreen, setChatFullscreen] = useState<boolean>(() => readStoredFullscreen());
  const [resizing, setResizing] = useState(false);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const splitPctRef = useRef(splitPct);
  splitPctRef.current = splitPct;
  const splitterCleanupRef = useRef<(() => void) | null>(null);

  const profileId = activeProfileId || profiles[0]?.id;
  const imported = studioImportJobId && jobs?.find(job => job.id === studioImportJobId && job.profileId === profileId);
  const attached = imported && sources.find(source => source.id === imported.sourceId);

  const persistSplit = useCallback((next: number) => {
    const clamped = clampSplit(next);
    splitPctRef.current = clamped;
    setSplitPct(clamped);
    try { window.localStorage.setItem(SPLIT_STORAGE_KEY, String(Math.round(clamped * 10) / 10)); } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    if (!active || chatFullscreen) {
      splitterCleanupRef.current?.();
      splitterCleanupRef.current = null;
    }
  }, [active, chatFullscreen]);

  useEffect(() => () => {
    splitterCleanupRef.current?.();
    splitterCleanupRef.current = null;
  }, []);

  const toggleFullscreen = useCallback(() => {
    setChatFullscreen((current) => {
      const next = !current;
      try { window.localStorage.setItem(FULLSCREEN_STORAGE_KEY, next ? "1" : "0"); } catch { /* ignore */ }
      return next;
    });
  }, []);

  const handleSplitterPointerDown = useCallback((event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !gridRef.current) return;
    event.preventDefault();
    splitterCleanupRef.current?.();
    const target = event.currentTarget;
    target.setPointerCapture?.(event.pointerId);
    setResizing(true);

    const updateFromClientX = (clientX: number) => {
      const grid = gridRef.current;
      const rect = grid?.getBoundingClientRect();
      if (!grid || !rect || rect.width <= 0) return;
      const clamped = clampSplit(((clientX - rect.left) / rect.width) * 100);
      splitPctRef.current = clamped;
      grid.style.setProperty("--studio-split", `${clamped}%`);
    };

    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      setResizing(false);
    };
    const onMove = (moveEvent: globalThis.PointerEvent) => updateFromClientX(moveEvent.clientX);
    const onUp = () => {
      cleanup();
      splitterCleanupRef.current = null;
      persistSplit(splitPctRef.current);
    };

    splitterCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }, [persistSplit]);

  const handleSplitterKeyDown = useCallback((event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowLeft") { event.preventDefault(); persistSplit(splitPctRef.current - 4); }
    else if (event.key === "ArrowRight") { event.preventDefault(); persistSplit(splitPctRef.current + 4); }
    else if (event.key === "Home") { event.preventDefault(); persistSplit(30); }
    else if (event.key === "End") { event.preventDefault(); persistSplit(70); }
    else if (event.key === "Enter") { event.preventDefault(); persistSplit(DEFAULT_SPLIT_PCT); }
  }, [persistSplit]);

  const deleteClip = async (candidateId: string) => {
    setDeletingId(candidateId);
    setDeleteError(null);
    try {
      const response = await fetch(`${API_ROOT}/candidates/${encodeURIComponent(candidateId)}`, { method: "DELETE" });
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        setDeleteError((detail as { detail?: string }).detail
          ?? "Delete failed — this app window is talking to an outdated backend. Close every Clipzzz window and relaunch from the shortcut.");
        return;
      }
      await onActivity();
    } catch {
      setDeleteError("Delete failed — the app backend is not reachable. Close every Clipzzz window and relaunch from the shortcut.");
    } finally {
      setDeletingId(null);
      setConfirmDeleteId(null);
    }
  };

  const [galleryLimit, setGalleryLimit] = useState(30);
  useEffect(() => { setGalleryLimit(30); }, [profileId]);
  const profile = profiles.find((item) => item.id === profileId);
  const allProfileCandidates = useMemo(() => candidates
    .filter((item) => item.profileId === profileId)
    .sort(newestClipFirst), [candidates, profileId]);
  const profileCandidates = useMemo(() => allProfileCandidates.slice(0, galleryLimit), [allProfileCandidates, galleryLimit]);
  const readyCandidateIds = useMemo(() => allProfileCandidates.filter((clip) => !clip.processing).map((clip) => clip.id), [allProfileCandidates]);
  const newestReady = allProfileCandidates.find((clip) => !clip.processing);
  const groups = useMemo(() => {
    const requests = profileId ? reviewGroups(profileId, allProfileCandidates, jobs ?? []) : [];
    // A request ID is optional. In particular, earlier chat clips have neither
    // a request nor a run, so an old Auto Clip must never be the default filter.
    const newest = allProfileCandidates[0];
    if (!newest) return requests;
    const recent: ReviewGroup = { id: "recent", createdAt: newest.createdAt ?? "", clips: allProfileCandidates };
    return [recent, ...requests];
  }, [profileId, allProfileCandidates, jobs]);
  const [choice, setChoice] = useState<{ profileId?: string; id: string; newest?: CandidateSummary }>();
  const localPosition = useRef<ReviewPosition>({ scroll: 0, clipTime: 0, muted: false });
  const position = reviewPosition ?? localPosition;
  const gallery = useRef<HTMLDivElement>(null);
  const galleryScroll = useRef(0);
  // A fresh visit starts at the newest clip. Returning from the editor is
  // different: restore the exact filter, selection and playhead we came from.
  const pinned = choice?.profileId === profileId ? choice : undefined;
  const pinnedGroup = pinned && groups.find((item) => item.id === pinned.id);
  const review = pinned?.id === "gallery" ? undefined : pinnedGroup ?? groups[0];
  const reviewContainsNewest = Boolean(
    review && review.id !== "recent" && newestReady && review.clips.some((clip) => clip.id === newestReady.id),
  );
  const hasNewer = !!(
    pinned && newestReady && !reviewContainsNewest
    && (!pinned.newest || newestClipFirst(newestReady, pinned.newest) < 0)
  );
  const leftStudio = !active && !preserveReview;
  const expired = !!choice && !pinnedGroup && pinned?.id !== "gallery";
  useLayoutEffect(() => {
    // Forget a filter if we left Studio, changed shows or deleted its last clip.
    if (!leftStudio && !expired) return;
    if (leftStudio) position.current = { scroll: 0, clipTime: 0, muted: position.current.muted };
    setChoice(undefined);
    galleryScroll.current = 0;
  }, [leftStudio, expired, position]);
  const choose = (id: string) => {
    if (id !== "gallery" && id !== review?.id) {
      position.current = { scroll: 0, clipTime: 0, muted: position.current.muted };
    }
    setChoice(id === "recent" ? undefined : { profileId, id, newest: newestReady });
  };
  const holdReview = (selectedId?: string) => {
    if (review && (!pinnedGroup || (hasNewer && selectedId === newestReady?.id))) {
      setChoice({ profileId, id: review.id, newest: newestReady });
    }
  };
  useLayoutEffect(() => {
    if (!active || chatFullscreen || review || !gallery.current) return;
    gallery.current.scrollTop = galleryScroll.current;
    const cursor = [...gallery.current.querySelectorAll<HTMLButtonElement>("button[data-clip-id]")]
      .find((button) => button.dataset.clipId === position.current.id);
    cursor?.scrollIntoView?.({ block: "nearest" });
  }, [active, chatFullscreen, profileId, review?.id, position]);
  const profileTemplates = templates.filter((item) => !profileId || item.profileId === profileId);
  const defaultTemplate = profileTemplates.find((item) => item.id === profile?.defaultTemplateId) ?? profileTemplates[0];

  const showOptions = useMemo<DropdownOption[]>(() => {
    const counts = new Map<string, number>();
    for (const item of candidates) {
      if (item.profileId) counts.set(item.profileId, (counts.get(item.profileId) ?? 0) + 1);
    }
    return profiles.map((item) => {
      const count = counts.get(item.id) ?? 0;
      return { id: item.id, label: item.name, badge: count > 0 ? String(count) : undefined };
    });
  }, [candidates, profiles]);

  const openShowFolder = async () => {
    if (!profileId || openingFolder) return;
    setOpeningFolder(true);
    try {
      await api.openProfileFolder(profileId);
    } catch {
      /* best-effort desktop folder open */
    } finally {
      setOpeningFolder(false);
    }
  };

  const studioHeaderStart = active ? (
    <div className="studio-header-pickers">
      <div data-tour="show-switcher">
        <StudioDropdown
          ariaLabel="Show"
          label="Show"
          onChange={onProfileChange}
          options={showOptions}
          value={profileId ?? ""}
        />
      </div>
      <button
        aria-label="Open show file location"
        className="studio-ctx-pill studio-folder-btn"
        data-tour="show-folder"
        disabled={!profileId || openingFolder}
        onClick={() => void openShowFolder()}
        title="Open this show's folder on your PC — drop episodes here and ask the AI to process or clip specific moments"
        type="button"
      >
        {openingFolder ? <LoaderCircle className="spin" size={13} /> : <FolderOpen size={13} />}
        <span>Show folder</span>
      </button>
    </div>
  ) : undefined;

  const studioHeaderActions = active ? (
    <button
      aria-label={chatFullscreen ? "Show clips panel" : "Expand chat to full screen"}
      aria-pressed={chatFullscreen}
      className="studio-header-btn"
      onClick={toggleFullscreen}
      title={chatFullscreen ? "Show clips panel" : "Full-screen chat"}
      type="button"
    >
      {chatFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
      <span>{chatFullscreen ? "Show clips" : "Full screen"}</span>
    </button>
  ) : undefined;

  const gridStyle = active && !chatFullscreen
    ? ({ "--studio-split": `${splitPct}%` } as CSSProperties)
    : undefined;

  return (
    <div
      className={`studio-grid${active ? " studio-split-view" : " studio-grid-background"}${active && chatFullscreen ? " is-fullscreen" : ""}`}
      data-resizing={resizing ? "true" : undefined}
      ref={gridRef}
      style={gridStyle}
    >
      <section aria-label="Codex studio chat" className="studio-chat">
        <CodexChatPanel
          activeProfileId={profileId}
          studioImport={imported && attached ? { id: imported.id, name: attached.name, status: imported.status } : undefined}
          brandTemplateId={defaultTemplate?.id}
          inline={active}
          defaultHistoryOpen={false}
          historyOverlay={active}
          scopeHistoryToProfile={active}
          headerStart={studioHeaderStart}
          headerActions={studioHeaderActions}
          editorClip={editorClip}
          beforeSend={beforeSend}
          onToolEvent={onToolEvent}
          onTurnComplete={onTurnComplete}
          editorBusy={editorBusy}
          editorError={editorError}
          onRetryEditor={onRetryEditor}
          onClose={onCloseEditor}
          onActivity={onActivity}
          onProfileChange={onProfileChange}
          open={active || editorOpen}
          profiles={profiles}
          templates={templates}
        />
      </section>

      {active && !chatFullscreen && (
        <div
          aria-label="Resize chat and clips panels"
          aria-orientation="vertical"
          aria-valuemax={MAX_SPLIT_PCT}
          aria-valuemin={MIN_SPLIT_PCT}
          aria-valuenow={Math.round(splitPct)}
          className="studio-splitter"
          onDoubleClick={() => persistSplit(DEFAULT_SPLIT_PCT)}
          onKeyDown={handleSplitterKeyDown}
          onPointerDown={handleSplitterPointerDown}
          role="separator"
          tabIndex={0}
          title="Drag to resize · double-click to reset"
        />
      )}

      {active && !chatFullscreen && (
        <aside aria-label="Clips" className="studio-rail" data-tour="clips-rail">
          <div className="studio-clips-header">
            <div className="studio-clips-heading">
              <Clapperboard size={15} />
              <strong>{profile ? profile.name : "Clips"}</strong>
              <span className="studio-clips-count">{allProfileCandidates.length}</span>
            </div>
            <div className="studio-view-buttons">
              {groups.length > 0 &&
                <button className="studio-clips-all-btn" onClick={() => choose(review ? "gallery" : groups[0].id)} type="button">
                    {review ? "Gallery" : hasNewer ? "New clips" : profileCandidates.length ? "Recent clips" : "Review"}
                </button>}
              <button className="studio-clips-all-btn" onClick={onOpenLibrary} type="button">
                All clips <ArrowUpRight size={13} />
              </button>
            </div>
          </div>

          {review ? <StudioReview key={`${profileId}/${review.id}`} group={review} groups={groups}
            position={position} onChoose={choose} onEngage={holdReview} hasNewer={hasNewer}
            followNewest={!pinnedGroup} onEdit={onOpenCandidate} /> :
          <div className="studio-clips-body" ref={gallery} onScroll={(event) => { galleryScroll.current = event.currentTarget.scrollTop; }}>
            {deleteError && <div className="studio-delete-error">{deleteError}</div>}

            {profileCandidates.length === 0 ? (
              <div className="studio-clip-empty">
                {!profile ? (
                  <>
                    <Clapperboard size={22} />
                    <strong>Start with a show</strong>
                    <p>Give your clips a home and save a style for future episodes.</p>
                    <button className="primary-button" onClick={openShowSetup} type="button">Create a show</button>
                  </>
                ) : sources.length === 0 ? (
                  <>
                    <FolderOpen size={22} />
                    <strong>Start with an episode</strong>
                    <p>Import a long-form video, then ask the AI editor to clip the best moments in your show style.</p>
                    <div className="studio-import-actions">
                      <button className="primary-button" disabled={importBusy} onClick={onImport} type="button">
                        {importBusy ? <LoaderCircle className="spin" size={14} /> : <Upload size={14} />} Import episode
                      </button>
                      {onImportLink && <button className="secondary-button" disabled={importBusy} onClick={onImportLink} type="button">
                        <Link2 size={14} /> Paste a link
                      </button>}
                    </div>
                  </>
                ) : (
                  <>
                    <Play size={22} />
                    <strong>No clips yet</strong>
                    <p>Ask the AI editor on the left to find the best moments in your imported episodes.</p>
                  </>
                )}
              </div>
            ) : (
              <div className="studio-clip-gallery">
                {profileCandidates.map((item) => (
                  <div className="studio-portrait-card" key={item.id}>
                    <button
                      className={`studio-portrait-open${item.processing ? " clip-processing" : ""}`}
                      data-clip-id={item.id}
                      onClick={() => onOpenCandidate(item.id, readyCandidateIds)}
                      type="button"
                      {...clipProcessingProps(item)}
                    >
                      <div className="studio-portrait-media">
                        {item.thumbnailUrl ? (
                          <img alt="" loading="lazy" src={item.thumbnailUrl} />
                        ) : (
                          <span className="studio-portrait-placeholder"><Clapperboard size={22} /></span>
                        )}
                        <span className="studio-portrait-duration" title={item.cutCount ? `${formatRuntime(item.end - item.start, true)} source before cuts` : undefined}>{formatRuntime(item.duration, Boolean(item.cutCount))}</span>
                        {item.processing ? (
                          <span className="studio-portrait-processing">
                            <LoaderCircle aria-label="Still processing" className="spin" size={18} />
                            <span>{item.processing}…</span>
                          </span>
                        ) : (
                          <span aria-hidden="true" className="studio-portrait-play">
                            <span><Play fill="currentColor" size={14} /></span>
                          </span>
                        )}
                      </div>
                      <div className="studio-portrait-info">
                        <strong title={item.title}>{item.title}</strong>
                        <small title={item.sourceName}>
                          {fullShowTitle(item.sourceName, profile?.name) || item.sourceName}
                        </small>
                      </div>
                    </button>

                    {confirmDeleteId === item.id ? (
                      <div className="studio-portrait-confirm">
                        <span>Delete this clip?</span>
                        <div>
                          <button
                            className="danger-button"
                            disabled={deletingId === item.id}
                            onClick={() => void deleteClip(item.id)}
                            type="button"
                          >
                            {deletingId === item.id ? <LoaderCircle className="spin" size={12} /> : "Delete"}
                          </button>
                          <button className="secondary-button" onClick={() => setConfirmDeleteId(null)} type="button">
                            Keep
                          </button>
                        </div>
                      </div>
                    ) : (
                      <button
                        aria-label={`Delete clip ${item.title}`}
                        className="studio-portrait-delete"
                        onClick={() => setConfirmDeleteId(item.id)}
                        title="Delete clip"
                        type="button"
                      >
                        <Trash2 size={13} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
            {allProfileCandidates.length > profileCandidates.length && (
              <div className="clips-see-more-row">
                <button className="secondary-button" onClick={() => setGalleryLimit((limit) => limit + 30)} type="button">
                  Show {Math.min(30, allProfileCandidates.length - profileCandidates.length)} more ({allProfileCandidates.length - profileCandidates.length} left)
                </button>
              </div>
            )}
          </div>}
        </aside>
      )}
    </div>
  );
}

// Mounted for the whole session (the chat keeps its place while hidden), so it
// must not redraw every time the editor above it does.
export const StudioHome = memo(StudioHomeComponent);
