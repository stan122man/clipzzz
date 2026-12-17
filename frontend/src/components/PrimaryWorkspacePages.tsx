import { useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { formatRuntime } from "../lib/timeline";
import { clipDay, inRequestOrder } from "../lib/clipReview";
import { fullShowTitle, libraryCategories, type ClipCategoryKey } from "../lib/showLibrary";
import {
  ArrowLeft,
  BarChart3,
  Bot,
  Captions,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Film,
  FolderOpen,
  HardDrive,
  LayoutGrid,
  LoaderCircle,
  Palette,
  RefreshCcw,
  Search,
  Settings2,
  Sparkles,
  SunMoon,
  Trash2,
  Upload,
  WandSparkles,
} from "lucide-react";
import { api } from "../api";
import { ThemeSettings } from "./ThemeSettings";
import { AppearanceSettings } from "./AppearanceSettings";
import { FrontierAiSettings } from "./FrontierAiSettings";
import { LocalAiSettings } from "./LocalAiSettings";
import { StorageSettings } from "./StorageSettings";
import { UsageAnalyticsSettings } from "./UsageAnalyticsSettings";
import { THEMES } from "../lib/themes";
import "./SettingsPage.css";
import { ClipProcessingNote, clipProcessingProps } from "./ClipProcessing";
import type {
  AgentRuntimeStatus,
  CandidateSummary,
  Capabilities,
  ClipTemplate,
  ExportJob,
  Montage,
  ProcessingJob,
  Profile,
  Source,
} from "../types";
import { modelChoices, saveCodexPreference } from "./CodexChatPanel";
import { ModelPicker } from "./ModelPicker";
import { effortSpecForModel, loadAgentModels, normalizeEffortForModel, readSavedAgentModel, useAgentModels } from "../lib/agentModels";
import { OPEN_SETUP_EVENT, openSetupFolder } from "./SetupWizard";
import { OPEN_TOUR_EVENT } from "./StudioTour";

function newestFirst(left?: string, right?: string): number {
  return (right ?? "").localeCompare(left ?? "");
}

function useTwoRowLimit(fallbackCols = 4): [number, (node: HTMLDivElement | null) => void] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [limit, setLimit] = useState(fallbackCols * 2);
  useEffect(() => {
    if (!el || typeof window === "undefined") return;
    const measure = () => {
      const cols = window.getComputedStyle(el).gridTemplateColumns.trim();
      if (!cols || cols === "none") return;
      const count = cols.split(/\s+/).filter((token) => token && token !== "0px").length;
      if (count > 0) setLimit(count * 2);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [limit, setEl];
}

function formatMadeDate(value?: string): string {
  const day = clipDay(value);
  return day ? `Made ${day}` : "Saved clip";
}

export function ClipArtwork({ candidate, source, durationOverride }: { candidate: CandidateSummary; source?: Source; durationOverride?: number }) {
  // A still that fails to load (the episode file is offline) falls back to
  // the old paused-video picture rather than a broken image.
  const [failedImage, setFailedImage] = useState<string>();
  const still = candidate.thumbnailUrl || source?.thumbnailUrl;
  const image = still && still !== failedImage ? still : undefined;
  const artworkRef = useRef<HTMLDivElement>(null);
  const [nearViewport, setNearViewport] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (image || !source?.mediaUrl || !artworkRef.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setNearViewport(entry.isIntersecting), { rootMargin: "200px" });
    observer.observe(artworkRef.current);
    return () => observer.disconnect();
  }, [image, source?.mediaUrl]);
  const displayDuration = durationOverride && durationOverride > 0 ? durationOverride : candidate.duration;
  return <div className="primary-clip-artwork" ref={artworkRef}>
    {image ? <img alt="" decoding="async" loading="lazy" onError={() => setFailedImage(image)} src={image} /> : source?.mediaUrl && nearViewport ? <video aria-hidden="true" muted onLoadedMetadata={(event) => {
      try { event.currentTarget.currentTime = Math.min(candidate.start + 0.3, event.currentTarget.duration || candidate.start); } catch { /* metadata preview only */ }
    }} playsInline preload="metadata" src={source.mediaUrl} /> : <Film size={26} />}
    <span title={!durationOverride && candidate.cutCount ? `${formatRuntime(candidate.end - candidate.start, true)} source before cuts` : undefined}>
      {formatRuntime(displayDuration, !durationOverride && Boolean(candidate.cutCount))}
    </span>
  </div>;
}

export interface LibraryPosition {
  category: ClipCategoryKey;
  query: string;
  showAllFullShows: boolean;
  showAllSingleClips: boolean;
  scrollTop: number;
  batchKey: string | null;
  ids: string[];
  cursor: string;
}

interface CategoryClipsPageProps {
  profiles: Profile[];
  sources: Source[];
  candidates: CandidateSummary[];
  jobs: ProcessingJob[];
  montages?: Montage[];
  importBusy: boolean;
  selectedCategory: ClipCategoryKey;
  onCategoryChange: (category: ClipCategoryKey, profileId?: string) => void;
  onOpenCandidate: (candidateId: string) => void;
  /** The editor replaces this page. Capture the actual grid, not a source filter. */
  positionRef?: React.RefObject<LibraryPosition | null>;
  onMontageAction?: (montage: Montage, action: MontageAction) => void;
  onUpload: () => void;
  /** The full show being browsed. Held by the app so returning from the editor lands back on its clips. */
  openFullShow?: string | null;
  onOpenFullShow?: (key: string | null) => void;
}

export type MontageAction = "retry" | "delete";

function formatMontageLength(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(whole / 60);
  const rest = whole % 60;
  return minutes ? `${minutes}m ${rest.toString().padStart(2, "0")}s` : `${rest}s`;
}

export function MontageCard({ montage, artwork, artworkSource, onAction, onOpenCandidate }: {
  montage: Montage;
  /** Clip whose frame stands in for the montage: the montage clip itself once built, else its first moment. */
  artwork?: CandidateSummary;
  artworkSource?: Source;
  onAction?: (action: MontageAction) => void;
  onOpenCandidate?: (candidateId: string) => void;
}) {
  const live = ["queued", "running", "paused"].includes(montage.status);
  const done = montage.status === "completed";
  const canOpen = done && Boolean(montage.candidateId && onOpenCandidate);
  const statusLabel = montage.status === "running" ? "building" : montage.status;
  const summary = montage.error
    ? montage.error
    : live
      ? montage.message || "Building the montage…"
      : done
        ? "Open in the editor to reorder, reframe or recaption its scenes."
        : montage.message || statusLabel;
  return <article aria-label={`Montage ${montage.title}`} className={`primary-clip-card montage-clip-card montage-${montage.status}`}>
    <button className="montage-clip-open" data-clip-id={montage.candidateId} disabled={!canOpen} onClick={() => montage.candidateId && onOpenCandidate?.(montage.candidateId)} title={canOpen ? "Open in the editor" : summary} type="button">
      {artwork
        ? <ClipArtwork candidate={{ ...artwork, duration: montage.duration }} source={artworkSource} />
        : <div className="primary-clip-artwork"><Film size={26} /><span>{formatRuntime(montage.duration)}</span></div>}
      <span className="primary-clip-card-copy">
        <small>{montage.profileName ?? "Montage"} · Montage · {montage.clipCount} moment{montage.clipCount === 1 ? "" : "s"}</small>
        <strong>{montage.title}</strong>
        <p className={montage.error ? "job-error" : undefined}>{summary}</p>
        <footer>
          <span className={`montage-status-pill ${montage.status}`}>{statusLabel}{live ? ` ${Math.round(montage.progress)}%` : ""}</span>
          {canOpen && <span>Open editor <ChevronRight size={13} /></span>}
        </footer>
      </span>
    </button>
    {live && <div className="progress-track montage-clip-progress"><span style={{ width: `${montage.progress}%` }} /></div>}
    <div className="montage-clip-actions">
      {(montage.status === "failed" || montage.status === "cancelled") && <button onClick={() => onAction?.("retry")} type="button"><RefreshCcw size={12} /> Retry build</button>}
      <button className="danger" disabled={live} onClick={() => onAction?.("delete")} title="Forget this montage (its clip stays in the library)" type="button"><Trash2 size={12} /> Remove</button>
    </div>
  </article>;
}

interface EpisodeBatch {
  sourceId: string;
  runId: string;
  profileId?: string;
  clips: CandidateSummary[];
  job?: ProcessingJob;
  latest: string;
  source?: Source;
}

// Different parts of the app write "2026-10-05 18:22:01" and "2026-10-05T18:22:01Z"; compare them as one format.
const sortableTime = (value?: string) => (value ?? "").replace("T", " ").replace(/Z$/, "");

/** When the full show was clipped: the run's start, else its first clip. Editing a clip later never changes it. */
function clippedAt(batch: EpisodeBatch): string {
  if (batch.job?.createdAt) return batch.job.createdAt;
  const made = batch.clips.map((clip) => clip.createdAt ?? "").filter(Boolean).sort((left, right) => sortableTime(left).localeCompare(sortableTime(right)));
  return made[0] ?? batch.latest;
}

function ClipCategoryTabs({
  categories,
  activeKey,
  counts,
  onSelect,
}: {
  categories: Array<{ key: ClipCategoryKey; label: string; profile?: Profile }>;
  activeKey: ClipCategoryKey;
  counts: Map<ClipCategoryKey, number>;
  onSelect: (key: ClipCategoryKey, profileId?: string) => void;
}) {
  const railRef = useRef<HTMLDivElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [scrollState, setScrollState] = useState({ left: false, right: false });
  const [menuOpen, setMenuOpen] = useState(false);
  const [showFilter, setShowFilter] = useState("");

  const allCategory = categories.find((cat) => cat.key === "all");
  const showCategories = useMemo(() => categories.filter((cat) => cat.key !== "all"), [categories]);
  const hasOverflow = scrollState.left || scrollState.right;

  const updateScrollState = () => {
    const rail = railRef.current;
    if (!rail) return;
    const maxScroll = Math.max(0, rail.scrollWidth - rail.clientWidth);
    const left = rail.scrollLeft > 4;
    const right = maxScroll - rail.scrollLeft > 4;
    setScrollState((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  };

  useEffect(() => {
    updateScrollState();
    const rail = railRef.current;
    if (!rail) return;
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(() => updateScrollState());
      observer.observe(rail);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", updateScrollState);
    return () => window.removeEventListener("resize", updateScrollState);
  }, [categories.length]);

  useEffect(() => {
    const rail = railRef.current;
    if (!rail) return;
    const onWheel = (event: WheelEvent) => {
      if (rail.scrollWidth <= rail.clientWidth) return;
      if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) {
        event.preventDefault();
        rail.scrollLeft += event.deltaY;
      }
    };
    rail.addEventListener("wheel", onWheel, { passive: false });
    return () => rail.removeEventListener("wheel", onWheel);
  }, []);

  useEffect(() => {
    const rail = railRef.current;
    if (!rail) return;
    const activeButton = rail.querySelector<HTMLButtonElement>('button[aria-pressed="true"]');
    if (activeButton && typeof activeButton.scrollIntoView === "function") {
      activeButton.scrollIntoView({ behavior: "smooth", inline: "nearest", block: "nearest" });
    }
  }, [activeKey]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapRef.current?.contains(event.target)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const scrollByDirection = (direction: -1 | 1) => {
    const rail = railRef.current;
    if (!rail) return;
    const step = Math.max(220, Math.round(rail.clientWidth * .65));
    if (typeof rail.scrollBy === "function") rail.scrollBy({ left: direction * step, behavior: "smooth" });
    else rail.scrollLeft += direction * step;
  };

  const filteredMenuShows = useMemo(() => {
    const needle = showFilter.trim().toLowerCase();
    if (!needle) return showCategories;
    return showCategories.filter((cat) => cat.label.toLowerCase().includes(needle));
  }, [showCategories, showFilter]);

  return (
    <div className="clip-category-tabs-wrap" ref={wrapRef}>
      <nav aria-label="Clip categories" className={`clip-category-tabs${hasOverflow ? " is-overflowing" : ""}`}>
        {allCategory && (
          <button
            aria-pressed={allCategory.key === activeKey}
            className="clip-category-tab-pinned"
            key={allCategory.key}
            onClick={() => onSelect(allCategory.key, allCategory.profile?.id)}
            type="button"
          >
            <span>{allCategory.label}</span>
            <strong>{counts.get(allCategory.key) ?? 0}</strong>
          </button>
        )}
        {hasOverflow && <span aria-hidden="true" className="clip-category-divider" />}
        {scrollState.left && (
          <button
            aria-label="Scroll shows left"
            className="clip-category-scroll-btn"
            onClick={() => scrollByDirection(-1)}
            title="Scroll shows left"
            type="button"
          >
            <ChevronLeft size={15} />
          </button>
        )}
        <div
          className={`clip-category-rail${scrollState.left ? " fade-left" : ""}${scrollState.right ? " fade-right" : ""}`}
          onScroll={updateScrollState}
          ref={railRef}
        >
          {showCategories.map((category) => (
            <button
              aria-pressed={category.key === activeKey}
              key={category.key}
              onClick={() => onSelect(category.key, category.profile?.id)}
              type="button"
            >
              <span>{category.label}</span>
              <strong>{counts.get(category.key) ?? 0}</strong>
            </button>
          ))}
        </div>
        {scrollState.right && (
          <button
            aria-label="Scroll shows right"
            className="clip-category-scroll-btn"
            onClick={() => scrollByDirection(1)}
            title="Scroll shows right"
            type="button"
          >
            <ChevronRight size={15} />
          </button>
        )}
        {hasOverflow && (
          <button
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            aria-label="Browse all shows"
            className={`clip-category-more-btn${menuOpen ? " is-open" : ""}`}
            onClick={() => {
              setMenuOpen((open) => !open);
              setShowFilter("");
            }}
            title="Browse all shows"
            type="button"
          >
            <span>Shows</span>
            <ChevronDown size={13} />
          </button>
        )}
      </nav>
      {menuOpen && (
        <div aria-label="All shows" className="clip-category-overflow-menu" role="menu">
          {showCategories.length >= 8 && (
            <label className="clip-category-menu-search">
              <Search size={13} />
              <input
                aria-label="Filter shows"
                autoFocus
                onChange={(event) => setShowFilter(event.target.value)}
                placeholder="Filter shows…"
                type="text"
                value={showFilter}
              />
            </label>
          )}
          <div className="clip-category-menu-grid">
            {filteredMenuShows.map((category) => (
              <button
                aria-pressed={category.key === activeKey}
                className={category.key === activeKey ? "is-active" : ""}
                key={`menu-${category.key}`}
                onClick={() => {
                  onSelect(category.key, category.profile?.id);
                  setMenuOpen(false);
                }}
                role="menuitem"
                type="button"
              >
                <span>{category.label}</span>
                <strong>{counts.get(category.key) ?? 0}</strong>
              </button>
            ))}
            {!filteredMenuShows.length && <p className="clip-category-menu-empty">No matching shows</p>}
          </div>
        </div>
      )}
    </div>
  );
}

export function CategoryClipsPage({ profiles, sources, candidates, jobs, montages = [], importBusy, selectedCategory, onCategoryChange, onOpenCandidate, positionRef, onMontageAction, onUpload, openFullShow, onOpenFullShow }: CategoryClipsPageProps) {
  const [returnTo] = useState(() => positionRef?.current?.category === selectedCategory
    && (openFullShow === undefined || positionRef.current.batchKey === openFullShow) ? positionRef.current : null);
  const page = useRef<HTMLElement>(null);
  const [query, setQuery] = useState(returnTo?.query ?? "");
  const deferredQuery = useDeferredValue(query);
  const [localBatchKey, setLocalBatchKey] = useState<string | null>(returnTo?.batchKey ?? null);
  const [showAllFullShows, setShowAllFullShows] = useState(returnTo?.showAllFullShows ?? false);
  const [showAllSingleClips, setShowAllSingleClips] = useState(returnTo?.showAllSingleClips ?? false);
  const [singleClipPageLimit, setSingleClipPageLimit] = useState(30);
  const [fullShowsLimit, fullShowsGridRef] = useTwoRowLimit(4);
  const [singleClipsLimit, singleClipsGridRef] = useTwoRowLimit(4);
  const sourceById = useMemo(() => new Map(sources.map((source) => [source.id, source])), [sources]);
  const profileById = useMemo(() => new Map(profiles.map((profile) => [profile.id, profile])), [profiles]);
  const candidateById = useMemo(() => new Map(candidates.map((candidate) => [candidate.id, candidate])), [candidates]);
  const selectedBatchKey = openFullShow !== undefined ? openFullShow : localBatchKey;
  const setSelectedBatchKey = (key: string | null) => { if (onOpenFullShow) onOpenFullShow(key); else setLocalBatchKey(key); };
  const categories = useMemo(() => libraryCategories(profiles), [profiles]);
  useLayoutEffect(() => {
    if (!returnTo || !page.current) return;
    page.current.scrollTop = returnTo.scrollTop;
    const cursor = [...page.current.querySelectorAll<HTMLButtonElement>("button[data-clip-id]")]
      .find((button) => button.dataset.clipId === returnTo.cursor);
    cursor?.focus({ preventScroll: true });
    cursor?.scrollIntoView?.({ block: "nearest" });
  }, [returnTo]);
  const activeCategory = categories.find((category) => category.key === selectedCategory) ?? categories[0];
  // Switching show closes the open full show; simply coming back to this page must not.
  const shownCategory = useRef(selectedCategory);
  useEffect(() => {
    if (shownCategory.current === selectedCategory) return;
    shownCategory.current = selectedCategory;
    setSelectedBatchKey(null);
    setShowAllFullShows(false);
    setShowAllSingleClips(false);
    setSingleClipPageLimit(30);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCategory]);
  const inCategory = (profileId?: string) => activeCategory.key === "all" || Boolean(activeCategory.profile && profileId === activeCategory.profile.id);

  const batches = useMemo(() => {
    const groups = new Map<string, EpisodeBatch>();
    candidates.forEach((item) => {
      if (!item.runId || !inCategory(item.profileId)) return;
      const key = `${item.sourceId}::${item.runId}`;
      const entry = groups.get(key) ?? { sourceId: item.sourceId, runId: item.runId, profileId: item.profileId, clips: [], latest: "" };
      entry.clips.push(item);
      if ((item.updatedAt ?? "") > entry.latest) entry.latest = item.updatedAt ?? "";
      groups.set(key, entry);
    });
    jobs.forEach((job) => {
      if (job.targetStage !== "codex_auto_clip" || !job.sourceId || !inCategory(job.profileId)) return;
      if (!["queued", "running", "paused", "failed", "completed"].includes(job.status)) return;
      const key = `${job.sourceId}::${job.id}`;
      const entry = groups.get(key) ?? { sourceId: job.sourceId, runId: job.id, profileId: job.profileId, clips: [], latest: job.createdAt ?? "" };
      entry.job = job;
      groups.set(key, entry);
    });
    return [...groups.values()]
      .map((entry) => {
        const prepared = { ...entry, source: sourceById.get(entry.sourceId), clips: inRequestOrder(entry.clips, entry.job) };
        return { batch: prepared, sortKey: sortableTime(clippedAt(prepared)) };
      })
      // Newest clipped show first. Not "last edited": opening an old show's clip must not move that show to the front.
      .sort((left, right) => newestFirst(left.sortKey, right.sortKey))
      .map((item) => item.batch);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeCategory.key, activeCategory.profile?.id, candidates, jobs, sourceById]);

  const looseClips = useMemo(() => {
    const normalized = deferredQuery.trim().toLocaleLowerCase();
    return candidates
      .filter((candidate) => inCategory(candidate.profileId))
      .filter((candidate) => normalized ? `${candidate.title} ${candidate.sourceName} ${candidate.transcriptPreview}`.toLocaleLowerCase().includes(normalized) : !candidate.runId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeCategory.key, activeCategory.profile?.id, candidates, deferredQuery]);

  const visibleMontages = useMemo(() => {
    const normalized = deferredQuery.trim().toLocaleLowerCase();
    return montages
      .filter((montage) => inCategory(montage.profileId))
      .filter((montage) => !normalized || `${montage.title} ${montage.clips.map((clip) => clip.title).join(" ")}`.toLocaleLowerCase().includes(normalized))
      .sort((left, right) => newestFirst(left.createdAt, right.createdAt));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeCategory.key, activeCategory.profile?.id, montages, deferredQuery]);

  const singleClipItems = useMemo(() => {
    const montageCandidateIds = new Set(
      visibleMontages.map((montage) => montage.candidateId).filter((id): id is string => Boolean(id)),
    );
    const items: Array<
      | { kind: "clip"; key: string; sortDate?: string; candidate: CandidateSummary }
      | { kind: "montage"; key: string; sortDate?: string; montage: Montage }
    > = [
      ...looseClips
        .filter((candidate) => !montageCandidateIds.has(candidate.id))
        .map((candidate) => ({ kind: "clip" as const, key: candidate.id, sortDate: candidate.createdAt ?? candidate.updatedAt, candidate })),
      ...visibleMontages.map((montage) => ({ kind: "montage" as const, key: `montage:${montage.id}`, sortDate: montage.createdAt, montage })),
    ];
    return items.sort((left, right) => newestFirst(sortableTime(left.sortDate), sortableTime(right.sortDate))
      || (right.kind === "clip" ? right.candidate.creationOrder ?? 0 : 0) - (left.kind === "clip" ? left.candidate.creationOrder ?? 0 : 0));
  }, [looseClips, visibleMontages]);

  const categoryCounts = useMemo(() => {
    const byProfile = new Map<string, number>();
    for (const candidate of candidates) {
      if (candidate.profileId) byProfile.set(candidate.profileId, (byProfile.get(candidate.profileId) ?? 0) + 1);
    }
    return new Map(categories.map((category) => [
      category.key,
      category.key === "all"
        ? candidates.length
        : category.profile
          ? byProfile.get(category.profile.id) ?? 0
          : 0,
    ]));
  }, [candidates, categories]);

  const selectedBatch = batches.find((batch) => `${batch.sourceId}::${batch.runId}` === selectedBatchKey);
  const effectiveSingleLimit = query.trim()
    ? singleClipItems.length
    : showAllSingleClips
      ? Math.max(singleClipsLimit, singleClipPageLimit)
      : singleClipsLimit;
  const displayed = singleClipItems.slice(0, effectiveSingleLimit);
  const openClip = (id: string) => {
    if (positionRef) {
      const ids = selectedBatch
        ? selectedBatch.clips.filter((item) => !item.processing).map((item) => item.id)
        : displayed.flatMap((item) => {
          if (item.kind === "clip") return item.candidate.processing ? [] : [item.candidate.id];
          return item.montage.status === "completed" && item.montage.candidateId ? [item.montage.candidateId] : [];
        });
      positionRef.current = { category: selectedCategory, query, showAllFullShows, showAllSingleClips,
        scrollTop: page.current?.scrollTop ?? 0, batchKey: selectedBatchKey, ids, cursor: id };
    }
    onOpenCandidate(id);
  };
  if (selectedBatch) {
    const batchActive = selectedBatch.job && ["queued", "running", "paused"].includes(selectedBatch.job.status);
    return <main className="primary-workspace-page clips-categories-page" ref={page}>
      <button className="primary-page-back" onClick={() => setSelectedBatchKey(null)} type="button"><ArrowLeft size={15} /> Your clips</button>
      <header className="primary-workspace-heading"><div><span>Full show · {profileById.get(selectedBatch.profileId ?? "")?.name.replace(/\s+clips$/i, "") ?? "Auto Clip"}</span><h1>{fullShowTitle(selectedBatch.source?.name ?? selectedBatch.clips[0]?.sourceName, profileById.get(selectedBatch.profileId ?? "")?.name)}</h1><p>{selectedBatch.clips.length} clip{selectedBatch.clips.length === 1 ? "" : "s"} made from this full show{batchActive ? " so far — it is still working" : ""}.</p></div><button className="primary-button" disabled={importBusy} onClick={onUpload} type="button"><Upload size={15} /> Clip another full show</button></header>
      {selectedBatch.clips.length ? <div className="primary-clip-grid">{selectedBatch.clips.map((candidate) => <button className={`primary-clip-card${candidate.processing ? " clip-processing" : ""}`} data-clip-id={candidate.id} key={candidate.id} onClick={() => openClip(candidate.id)} type="button" {...clipProcessingProps(candidate)}>
        <ClipArtwork candidate={candidate} source={selectedBatch.source} />
        <span className="primary-clip-card-copy"><small>{profileById.get(candidate.profileId ?? "")?.name ?? "Auto Clip"}</small><strong>{candidate.title}</strong><p>{candidate.processing ? `${candidate.processing}. It opens when it is finished.` : candidate.transcriptPreview || "Open this clip in the editor."}</p><footer><span>Score {Math.round(candidate.scores.overall)}</span>{candidate.processing ? <ClipProcessingNote candidate={candidate} /> : <span>Open editor <ChevronRight size={13} /></span>}</footer></span>
      </button>)}</div> : selectedBatch.job?.status === "failed" ? <section className="primary-empty-state"><WandSparkles size={30} /><h2>This run needs attention</h2><p>{selectedBatch.job.error || "Open Activity in Settings to see what stopped this run, then retry it."}</p></section> : batchActive ? <section className="primary-empty-state"><LoaderCircle className="spin" size={30} /><h2>The clipping agent is working</h2><p>It is reading the full episode and choosing complete viral moments. New clips appear here the moment they are made — you can leave this page.</p></section> : <section className="primary-empty-state"><WandSparkles size={30} /><h2>No strong clips found</h2><p>The agent scanned the full episode but did not find a moment strong enough to make without adding filler.</p></section>}
    </main>;
  }

  return <main className="primary-workspace-page clips-categories-page" ref={page}>
    <header className="primary-workspace-heading">
      <div><span>Clip library</span><h1>Your clips</h1><p>Every finished and AI-made clip, organised by content type and newest first.</p></div>
      <button className="primary-button" disabled={importBusy} onClick={onUpload} type="button">{importBusy ? <LoaderCircle className="spin" size={15} /> : <WandSparkles size={15} />} Auto clip a video</button>
    </header>
    <ClipCategoryTabs
      activeKey={activeCategory.key}
      categories={categories}
      counts={categoryCounts}
      onSelect={onCategoryChange}
    />
    <div className="primary-library-toolbar">
      <label><Search size={16} /><input aria-label="Search clips" onChange={(event) => setQuery(event.target.value)} placeholder={`Search ${activeCategory.label}`} value={query} /></label>
      <span><LayoutGrid size={14} /> {singleClipItems.length} clip{singleClipItems.length === 1 ? "" : "s"}</span>
    </div>
    {/* Full shows lead the page: every auto-clipped episode opens to show all clips made from it. */}
    {!query.trim() && batches.length ? <>
      <div className="auto-clip-project-heading"><div><Sparkles size={17} /><h2>Full shows</h2></div><span>{batches.length}</span></div>
      <div className="auto-clip-project-grid" ref={fullShowsGridRef}>{(showAllFullShows ? batches : batches.slice(0, fullShowsLimit)).map((batch) => {
        const active = batch.job && ["queued", "running", "paused"].includes(batch.job.status);
        const profileName = profileById.get(batch.profileId ?? "")?.name;
        const artwork = batch.clips[0];
        const title = fullShowTitle(batch.source?.name ?? batch.clips[0]?.sourceName, profileName);
        const fullDuration = batch.source?.duration;
        return <button className="auto-clip-project-card" key={`${batch.sourceId}::${batch.runId}`} onClick={() => setSelectedBatchKey(`${batch.sourceId}::${batch.runId}`)} title={`Open ${title} to see every clip made from it`} type="button">
          <div className="auto-clip-project-art">
            {artwork ? (
              <ClipArtwork candidate={artwork} durationOverride={fullDuration} source={batch.source} />
            ) : batch.source?.thumbnailUrl ? (
              <div className="primary-clip-artwork">
                <img alt="" src={batch.source.thumbnailUrl} />
                {fullDuration ? <span>{formatRuntime(fullDuration)}</span> : null}
              </div>
            ) : (
              <span><Film size={32} /></span>
            )}
            {active && <i>{batch.job?.status === "paused" ? "Paused" : `${Math.round(batch.job?.progress ?? 0)}%`}</i>}
          </div>
          <div><small>Full show · {profileName?.replace(/\s+clips$/i, "") ?? "Auto Clip"}</small><h3>{title}</h3><p>{batch.job?.status === "failed" && !batch.clips.length ? "This run needs attention" : active ? `The agent is working… ${batch.clips.length ? `${batch.clips.length} clip${batch.clips.length === 1 ? "" : "s"} so far` : "scanning the full episode"}` : `${batch.clips.length} clip${batch.clips.length === 1 ? "" : "s"} made`}</p><footer><span>{formatMadeDate(clippedAt(batch)).replace(/^Made /, "Clipped ")}</span><ChevronRight size={15} /></footer></div>
        </button>;
      })}</div>
      {batches.length > fullShowsLimit && (
        <div className="clips-see-more-row">
          <button
            className="secondary-button clips-see-more-btn"
            onClick={() => setShowAllFullShows((current) => !current)}
            type="button"
          >
            {showAllFullShows ? "Show fewer full shows" : `See more full shows (${batches.length - fullShowsLimit} more)`}
          </button>
        </div>
      )}
    </> : null}
    {singleClipItems.length ? <>
      <div className="auto-clip-project-heading"><div><Film size={17} /><h2>Single clips</h2></div><span>{singleClipItems.length}</span></div>
      <div className="primary-clip-grid" ref={singleClipsGridRef}>{displayed.map((item) => {
        if (item.kind === "montage") {
          const montage = item.montage;
          const artwork = (montage.candidateId ? candidateById.get(montage.candidateId) : undefined)
            ?? montage.clips.map((clip) => candidateById.get(clip.candidateId)).find(Boolean);
          return <MontageCard artwork={artwork} artworkSource={artwork ? sourceById.get(artwork.sourceId) : undefined} key={item.key} montage={montage} onAction={onMontageAction ? (action) => onMontageAction(montage, action) : undefined} onOpenCandidate={openClip} />;
        }
        const candidate = item.candidate;
        return <button className={`primary-clip-card${candidate.processing ? " clip-processing" : ""}`} data-clip-id={candidate.id} key={item.key} onClick={() => openClip(candidate.id)} type="button" {...clipProcessingProps(candidate)}>
          <ClipArtwork candidate={candidate} source={sourceById.get(candidate.sourceId)} />
          <span className="primary-clip-card-copy"><small>{activeCategory.key === "all" ? profileById.get(candidate.profileId ?? "")?.name ?? "Uncategorised" : candidate.sourceName}</small><strong>{candidate.title}</strong><p>{candidate.processing ? `${candidate.processing}. It opens when it is finished.` : candidate.transcriptPreview || "Open this clip in the editor."}</p><footer><span>{formatMadeDate(item.sortDate)}</span>{candidate.processing ? <ClipProcessingNote candidate={candidate} /> : <span>Open editor <ChevronRight size={13} /></span>}</footer></span>
        </button>;
      })}</div>
      {!query.trim() && singleClipItems.length > singleClipsLimit && (
        <div className="clips-see-more-row">
          {showAllSingleClips && singleClipItems.length > displayed.length && (
            <button
              className="secondary-button clips-see-more-btn"
              onClick={() => setSingleClipPageLimit((limit) => limit + 30)}
              type="button"
            >
              Show {Math.min(30, singleClipItems.length - displayed.length)} more ({singleClipItems.length - displayed.length} left)
            </button>
          )}
          <button
            className="secondary-button clips-see-more-btn"
            onClick={() => {
              if (showAllSingleClips) {
                setShowAllSingleClips(false);
                setSingleClipPageLimit(30);
              } else {
                setShowAllSingleClips(true);
                setSingleClipPageLimit(Math.max(30, singleClipsLimit + 30));
              }
            }}
            type="button"
          >
            {showAllSingleClips ? "Show fewer single clips" : `See more single clips (${singleClipItems.length - singleClipsLimit} more)`}
          </button>
        </div>
      )}
    </> : batches.length && !query.trim() ? null : <section className="primary-empty-state"><Film size={30} /><h2>No clips here yet</h2><p>{query ? "Try a different search." : `Upload a full episode or ask the agent in Studio to make clips for ${activeCategory.label}.`}</p>{!query && <button className="primary-button" disabled={importBusy} onClick={onUpload} type="button"><Upload size={15} /> Upload long-form video</button>}</section>}
  </main>;
}

interface SettingsPageProps {
  activeProfileId?: string;
  appVersion?: string;
  onOpenUpdates?: () => void;
  capabilities: Capabilities;
  exports: ExportJob[];
  jobs: ProcessingJob[];
  profiles: Profile[];
  templates: ClipTemplate[];
  onOpenActivity: () => void;
  onOpenTemplates: () => void;
  onProfileChange: (profileId: string) => void;
}

function storedPreference(key: string, fallback: string): string {
  try { return window.localStorage.getItem(key) || fallback; } catch { return fallback; }
}

type SettingsTab = "ai" | "usage" | "appearance" | "themes" | "storage" | "system";

export function SettingsPage({ activeProfileId, appVersion, onOpenUpdates, capabilities, exports, jobs, profiles, templates, onOpenActivity, onOpenTemplates, onProfileChange }: SettingsPageProps) {
  const [activeTab, setActiveTab] = useState<SettingsTab>("ai");
  const [runtime, setRuntime] = useState<AgentRuntimeStatus | null>(null);
  const [runtimeBusy, setRuntimeBusy] = useState(false);
  const [exportRoot, setExportRoot] = useState("");
  const [episodesRoot, setEpisodesRoot] = useState("");
  const [folderBusy, setFolderBusy] = useState<"episodes" | "clips" | null>(null);
  const [folderError, setFolderError] = useState("");
  const agentModels = useAgentModels();
  const [model, setModel] = useState(() => readSavedAgentModel());
  const [thinking, setThinking] = useState(() => normalizeEffortForModel(storedPreference("stanley.codex.defaultThinking", "medium"), readSavedAgentModel()));
  const effortSpec = useMemo(() => effortSpecForModel(model, agentModels), [agentModels, model]);
  const effectiveThinking = useMemo(() => normalizeEffortForModel(thinking, model, agentModels), [agentModels, model, thinking]);
  const refreshRuntime = async () => {
    setRuntimeBusy(true);
    try { setRuntime(await api.agentStatus(true)); } catch { /* keep the last known local-tool status */ } finally { setRuntimeBusy(false); }
  };
  const openLocalFolder = async (which: "episodes" | "clips") => {
    if (folderBusy) return;
    setFolderBusy(which);
    setFolderError("");
    try {
      await openSetupFolder(which);
    } catch (caught) {
      setFolderError(caught instanceof Error ? caught.message : "Could not open that folder.");
    } finally {
      setFolderBusy(null);
    }
  };
  useEffect(() => {
    void api.agentStatus().then(setRuntime).catch(() => undefined);
    void api.exportDestinations().then((result) => setExportRoot(result.root)).catch(() => undefined);
    const apiRoot = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
    void fetch(`${apiRoot}/setup/status`)
      .then((res) => (res.ok ? res.json() : null))
      .then((payload) => {
        if (payload?.folders?.episodes) setEpisodesRoot(String(payload.folders.episodes));
        if (payload?.folders?.clips) setExportRoot((current) => current || String(payload.folders.clips));
      })
      .catch(() => undefined);
  }, []);
  useEffect(() => {
    const onPreference = (event: Event) => {
      const detail = (event as CustomEvent<{ key?: string; value?: string }>).detail;
      if (detail?.key === "model" && detail.value) setModel(detail.value);
      if (detail?.key === "thinking" && detail.value) {
        setThinking(detail.value);
      }
    };
    window.addEventListener("stanley-codex-preference", onPreference);
    return () => window.removeEventListener("stanley-codex-preference", onPreference);
  }, []);
  const profile = profiles.find((item) => item.id === activeProfileId) ?? profiles[0];
  const profileTemplateCount = templates.filter((item) => item.profileId === profile?.id && !item.archived).length;
  const activeJobs = jobs.filter((job) => ["queued", "running", "paused"].includes(job.status)).length + exports.filter((job) => ["queued", "running", "paused"].includes(job.status)).length;
  const systemReady = Boolean(capabilities.agentEnabled && (runtime?.transcription.localOnly ?? true));
  const gpuActive = /nvidia|cuda|nvenc|gpu|metal|vaapi/i.test(capabilities.hardwareAcceleration || "");

  return (
    <main className="primary-workspace-page settings-page">
      <header className="primary-workspace-heading">
        <div>
          <span>Clipzzz setup</span>
          <h1>Settings</h1>
          <p>Manage AI defaults, appearance, themes, storage, and local tools.</p>
        </div>
        <section className="settings-updates">
          <span className="settings-version">Version {appVersion || "local"}</span>
          {onOpenUpdates && <button className="secondary-button" onClick={onOpenUpdates} type="button">Check for updates</button>}
        </section>
      </header>

      <div className="settings-shell">
        <nav aria-label="Settings sections" className="settings-sidebar" role="tablist">
          <button
            aria-selected={activeTab === "ai"}
            className="settings-nav-item"
            onClick={() => setActiveTab("ai")}
            role="tab"
            type="button"
          >
            <span><Bot size={15} /> AI &amp; Shows</span>
          </button>
          <button
            aria-selected={activeTab === "usage"}
            className="settings-nav-item"
            onClick={() => setActiveTab("usage")}
            role="tab"
            type="button"
          >
            <span><BarChart3 size={15} /> Usage &amp; Analytics</span>
          </button>
          <button
            aria-selected={activeTab === "appearance"}
            className="settings-nav-item"
            onClick={() => setActiveTab("appearance")}
            role="tab"
            type="button"
          >
            <span><SunMoon size={15} /> Appearance</span>
          </button>
          <button
            aria-selected={activeTab === "themes"}
            className="settings-nav-item"
            onClick={() => setActiveTab("themes")}
            role="tab"
            type="button"
          >
            <span><Palette size={15} /> Themes</span>
            <span className="settings-nav-count">{THEMES.length}</span>
          </button>
          <button
            aria-selected={activeTab === "storage"}
            className="settings-nav-item"
            onClick={() => setActiveTab("storage")}
            role="tab"
            type="button"
          >
            <span><HardDrive size={15} /> Storage &amp; Files</span>
          </button>
          <button
            aria-selected={activeTab === "system"}
            className="settings-nav-item"
            onClick={() => setActiveTab("system")}
            role="tab"
            type="button"
          >
            <span><Cpu size={15} /> System &amp; Tools</span>
            <span aria-hidden="true" className={`settings-nav-dot${systemReady ? "" : " is-off"}`} />
          </button>
        </nav>

        <div className="settings-pane" role="tabpanel">
          {activeTab === "ai" && (
            <>
              <section className="settings-card settings-ai-card">
                <header>
                  <span><Bot size={18} /></span>
                  <div>
                    <h2>AI editor defaults</h2>
                    <p>Used when you start a new Studio or clip conversation.</p>
                  </div>
                </header>
                <div className="settings-fields">
                  <div className="settings-profile-select">
                    <span>Default model</span>
                    <ModelPicker
                      ariaLabel="AI model"
                      className="settings-model-picker"
                      models={modelChoices(agentModels.models, model)}
                      onChange={(nextModel) => { setModel(nextModel); saveCodexPreference("model", nextModel); }}
                      onOpen={() => void loadAgentModels()}
                      placement="down"
                      value={model}
                    />
                    <small>Pick your everyday AI editor — applies to new Studio and clip chats.</small>
                  </div>
                  <div className="settings-profile-select">
                    <span>{effortSpec.heading}</span>
                    {effortSpec.options.length > 0 ? (
                      <div aria-label={effortSpec.heading} className="settings-thinking-pills" role="group">
                        {effortSpec.options.map((entry) => (
                          <button
                            aria-pressed={effectiveThinking === entry.id}
                            key={entry.id}
                            onClick={() => { setThinking(entry.id); saveCodexPreference("thinking", entry.id); }}
                            type="button"
                          >
                            {entry.shortLabel}
                          </button>
                        ))}
                      </div>
                    ) : (
                      <div className="settings-effort-auto" role="status">Managed automatically by this model</div>
                    )}
                    <small>{effortSpec.hint}</small>
                  </div>
                </div>
                <div className="settings-divider-row">
                  <div>
                    <strong>Connected account &amp; setup</strong>
                    <span>Link ChatGPT, Claude, Gemini or Grok, re-run setup, or replay the quick Studio tour.</span>
                  </div>
                  <div className="settings-divider-actions">
                    <button
                      className="secondary-button"
                      onClick={() => window.dispatchEvent(new Event(OPEN_TOUR_EVENT))}
                      type="button"
                    >
                      <Sparkles size={13} /> Take quick tour
                    </button>
                    <button
                      className="secondary-button"
                      onClick={() => window.dispatchEvent(new Event(OPEN_SETUP_EVENT))}
                      type="button"
                    >
                      Run setup wizard
                    </button>
                  </div>
                </div>
              </section>

              <FrontierAiSettings
                onSelectModel={(id) => { setModel(id); saveCodexPreference("model", id); }}
                selectedModel={model}
              />

              <LocalAiSettings
                onSelectModel={(id) => { setModel(id); saveCodexPreference("model", id); }}
                selectedModel={model}
              />

              <section className="settings-card settings-content-card">
                <header>
                  <span><Palette size={18} /></span>
                  <div>
                    <h2>Shows &amp; brand templates</h2>
                    <p>Each show keeps its own captions, framing presets, and episodes folder.</p>
                  </div>
                </header>
                <div className="settings-show-row">
                  <select
                    aria-label="Content type"
                    onChange={(event) => onProfileChange(event.target.value)}
                    value={profile?.id ?? ""}
                  >
                    {profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                  <span className="settings-template-badge">
                    {profileTemplateCount} brand template{profileTemplateCount === 1 ? "" : "s"}
                  </span>
                </div>
                <div className="settings-card-actions">
                  <button className="primary-button" onClick={onOpenTemplates} type="button">
                    <Palette size={14} /> Edit brand templates
                  </button>
                  <button
                    className="secondary-button"
                    disabled={folderBusy === "episodes"}
                    onClick={() => void openLocalFolder("episodes")}
                    type="button"
                  >
                    <FolderOpen size={14} /> {folderBusy === "episodes" ? "Opening…" : "Open episodes folder"}
                  </button>
                </div>
                {folderError && <p className="storage-over-note" role="status">{folderError}</p>}
              </section>
            </>
          )}

          {activeTab === "usage" && <UsageAnalyticsSettings />}

          {activeTab === "appearance" && <AppearanceSettings />}

          {activeTab === "themes" && <ThemeSettings />}

          {activeTab === "storage" && (
            <>
              <StorageSettings />
              <section className="settings-card">
                <header>
                  <span><HardDrive size={18} /></span>
                  <div>
                    <h2>Exports &amp; background work</h2>
                    <p>Where finished MP4s and full episodes live, plus active background jobs.</p>
                  </div>
                </header>
                <dl className="settings-facts">
                  <div>
                    <dt>Export folder</dt>
                    <dd className="settings-fact-path" title={exportRoot}>
                      <span>{exportRoot || "Checking…"}</span>
                      <button
                        className="settings-inline-open"
                        disabled={folderBusy === "clips" || !exportRoot}
                        onClick={() => void openLocalFolder("clips")}
                        type="button"
                      >
                        <FolderOpen size={12} /> Open
                      </button>
                    </dd>
                  </div>
                  {episodesRoot && (
                    <div>
                      <dt>Episodes folder</dt>
                      <dd className="settings-fact-path" title={episodesRoot}>
                        <span>{episodesRoot}</span>
                        <button
                          className="settings-inline-open"
                          disabled={folderBusy === "episodes"}
                          onClick={() => void openLocalFolder("episodes")}
                          type="button"
                        >
                          <FolderOpen size={12} /> Open
                        </button>
                      </dd>
                    </div>
                  )}
                  <div><dt>Background work</dt><dd>{activeJobs ? `${activeJobs} active or paused` : "Nothing running"}</dd></div>
                  <div><dt>Privacy</dt><dd>100% local media &amp; rendering</dd></div>
                </dl>
                {folderError && <p className="storage-over-note" role="status">{folderError}</p>}
                <button className="secondary-button settings-wide-action" onClick={onOpenActivity} type="button">
                  <Settings2 size={14} /> Processing controls
                </button>
              </section>
            </>
          )}

          {activeTab === "system" && (
            <section className="settings-card">
              <header>
                <span><Cpu size={18} /></span>
                <div>
                  <h2>Local engine &amp; tools</h2>
                  <p>Health check of the AI and video tools running on this computer.</p>
                </div>
                <button
                  className="secondary-button"
                  disabled={runtimeBusy}
                  onClick={() => void refreshRuntime()}
                  title="Check local tools again"
                  type="button"
                >
                  <RefreshCcw className={runtimeBusy ? "spin" : ""} size={13} /> Recheck
                </button>
              </header>
              <div>
                <div className="settings-tool-row">
                  <div>
                    <strong>AI editor (Codex / Claude)</strong>
                    <small>{capabilities.agentEnabled ? "Connected and ready" : "Not connected yet — link ChatGPT or Claude"}</small>
                  </div>
                  <div className="settings-tool-actions">
                    {!capabilities.agentEnabled && (
                      <button
                        className="secondary-button"
                        onClick={() => window.dispatchEvent(new Event(OPEN_SETUP_EVENT))}
                        type="button"
                      >
                        Run setup wizard
                      </button>
                    )}
                    <span className={`settings-status-pill ${capabilities.agentEnabled ? "is-ready" : "is-off"}`}>
                      {capabilities.agentEnabled ? "Ready" : "Unavailable"}
                    </span>
                  </div>
                </div>
                <div className="settings-tool-row">
                  <div>
                    <strong>Speech transcription</strong>
                    <small>
                      {runtime
                        ? `${runtime.transcription.engine} · ${runtime.transcription.model} · ${runtime.transcription.devicePreference}`
                        : "Checking local engine…"}
                    </small>
                  </div>
                  <span className={`settings-status-pill ${runtime?.transcription.localOnly ? "is-ready" : ""}`}>
                    {runtime?.transcription.localOnly ? "Ready" : "Checking"}
                  </span>
                </div>
                <div className="settings-tool-row">
                  <div>
                    <strong>Hardware acceleration</strong>
                    <small>{capabilities.hardwareAcceleration || "Automatic"}</small>
                  </div>
                  <span className={`settings-status-pill ${gpuActive ? "is-ready" : ""}`}>
                    {gpuActive ? "GPU active" : "CPU"}
                  </span>
                </div>
                {runtime?.ollama.available && (
                  <div className="settings-tool-row">
                    <div>
                      <strong>Ollama</strong>
                      <small>{runtime.ollama.model} available as an optional local planner</small>
                    </div>
                    <span className="settings-status-pill is-ready">Ready</span>
                  </div>
                )}
              </div>
            </section>
          )}
        </div>
      </div>
    </main>
  );
}

export { categoryForProfile, fullShowTitle, type ClipCategoryKey } from "../lib/showLibrary";
