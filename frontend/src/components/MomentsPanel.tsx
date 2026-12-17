import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpenCheck, ChevronDown, ChevronRight, Laugh, LoaderCircle, Repeat2, RotateCcw, Scissors, ThumbsDown, Trophy } from "lucide-react";
import { api } from "../api";
import type { Moment, MomentList, MomentStatus } from "../types";
import "./MomentsPanel.css";

const TABS: Array<{ status: MomentStatus; label: string }> = [
  { status: "available", label: "Best unused" },
  { status: "used", label: "Already clipped" },
  { status: "rejected", label: "Not funny" },
];
const COLLAPSED = 8;

function clock(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const rest = String(whole % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

/** "Field.Notes.S05E08.1080p.WEB.mkv" -> "S05E08"; podcast names lose their YouTube id. */
export function episodeLabel(name: string): string {
  const episode = name.match(/S(\d{1,2})[ ._-]?E(\d{1,3})/i);
  if (episode) return `S${episode[1].padStart(2, "0")}E${episode[2].padStart(2, "0")}`;
  const base = name.replace(/\.[a-z0-9]{2,4}$/i, "").replace(/\s*\[[\w-]{11}\]\s*$/, "").trim();
  // Only dotted file names are rewritten; a title with spaces keeps "feat. Tom".
  return (/\s/.test(base) ? base : base.replace(/[._]+/g, " ")).replace(/\s{2,}/g, " ").trim() || "Episode";
}

interface MomentsPanelProps {
  profileId: string;
  profileName: string;
  onOpenCandidate: (candidateId: string) => void;
}

export function MomentsPanel({ profileId, profileName, onOpenCandidate }: MomentsPanelProps) {
  const [status, setStatus] = useState<MomentStatus>("available");
  const [data, setData] = useState<MomentList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<Record<string, "making" | "rejecting" | "restoring">>({});
  const [notice, setNotice] = useState("");
  const [episode, setEpisode] = useState("all");
  const [expanded, setExpanded] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const request = useRef(0);

  const load = useCallback(async () => {
    const ticket = ++request.current;
    try {
      const result = await api.listMoments(profileId, [status], 100);
      if (ticket === request.current) {
        setData(result);
        setError("");
      }
    } catch (caught) {
      if (ticket === request.current) setError(caught instanceof Error ? caught.message : "Moments could not be loaded.");
    }
  }, [profileId, status]);

  useEffect(() => {
    setData(null);
    setEpisode("all");
    setExpanded(false);
    void load();
  }, [load]);

  // Clips made from here are framed in the background; refresh until they are ready.
  const finishing = (data?.moments ?? []).some((moment) => moment.usedBy?.finishing) || Object.values(busy).includes("making");
  useEffect(() => {
    if (!finishing) return;
    const timer = window.setInterval(() => void load(), 8000);
    return () => window.clearInterval(timer);
  }, [finishing, load]);

  const episodes = useMemo(() => {
    const seen = new Map<string, string>();
    (data?.moments ?? []).forEach((moment) => seen.set(moment.sourceId, episodeLabel(moment.sourceName)));
    return [...seen.entries()].sort((left, right) => left[1].localeCompare(right[1]));
  }, [data]);
  const filtered = (data?.moments ?? []).filter((moment) => episode === "all" || moment.sourceId === episode);
  const shown = expanded ? filtered : filtered.slice(0, COLLAPSED);
  const coverage = data?.coverage;
  const toRead = coverage ? coverage.unindexed.length + coverage.stale.length : 0;

  const act = async (moment: Moment, action: "making" | "rejecting" | "restoring") => {
    const ticket = request.current;
    setBusy((current) => ({ ...current, [moment.id]: action }));
    setNotice("");
    try {
      if (action === "making") {
        await api.makeMomentClip(moment.id);
        if (request.current === ticket) {
          setNotice(`Making “${moment.title}”. It is being framed now and will open from Already clipped when ready.`);
        }
      } else {
        await api.markMoment(moment.id, action === "rejecting" ? "rejected" : "available", action === "rejecting" ? "not funny" : "");
      }
      if (request.current === ticket) {
        setData((current) => current ? { ...current, moments: current.moments.filter((item) => item.id !== moment.id), totalMatching: Math.max(0, current.totalMatching - 1) } : current);
      }
    } catch (caught) {
      if (request.current === ticket) {
        setError(caught instanceof Error ? caught.message : "That did not work.");
      }
    } finally {
      setBusy((current) => {
        const next = { ...current };
        delete next[moment.id];
        return next;
      });
    }
  };

  const readMore = async () => {
    setIndexing(true);
    try {
      const queued = await api.queueMomentIndex(profileId);
      setNotice(queued ? `Reading ${queued} more episode${queued === 1 ? "" : "s"} in the background. New moments appear here as each one finishes.` : "Every episode on this page has already been read.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Indexing could not be started.");
    } finally {
      setIndexing(false);
    }
  };

  return <section aria-label={`Moments to clip for ${profileName}`} className="moments-panel">
    <header className="moments-panel-heading">
      <div>
        <Trophy size={17} />
        <h2>Moments to clip</h2>
        {data && <span className="moments-count">{data.totalMatching}</span>}
      </div>
      {coverage && <p>
        <BookOpenCheck size={13} /> Ranked from {coverage.indexed} of {coverage.episodes} episode{coverage.episodes === 1 ? "" : "s"} read in full
        {toRead > 0 && <button className="moments-link-button" disabled={indexing} onClick={() => void readMore()} type="button">
          {indexing ? <LoaderCircle className="spin" size={12} /> : null} Read {toRead} more
        </button>}
      </p>}
    </header>
    <div className="moments-toolbar">
      <nav aria-label="Moment lists" className="moments-tabs">
        {TABS.map((tab) => <button aria-pressed={tab.status === status} key={tab.status} onClick={() => setStatus(tab.status)} type="button">{tab.label}</button>)}
      </nav>
      {episodes.length > 1 && <label className="moments-episode-filter">
        <span>Episode</span>
        <select aria-label="Filter moments by episode" onChange={(event) => setEpisode(event.target.value)} value={episode}>
          <option value="all">All episodes</option>
          {episodes.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>}
    </div>
    {notice && <p className="moments-notice" role="status">{notice}</p>}
    {error && <p className="moments-error" role="alert">{error}</p>}
    {!data && !error && <p className="moments-empty"><LoaderCircle className="spin" size={14} /> Loading moments…</p>}
    {data && !filtered.length && <div className="moments-empty">
      {status === "available"
        ? coverage && coverage.indexed === 0
          ? <>No {profileName} episodes have been read in full yet. {toRead > 0 && <button className="primary-button" disabled={indexing} onClick={() => void readMore()} type="button">Read episodes now</button>}</>
          : <>Every indexed moment here is already clipped or marked not funny.{toRead > 0 ? " Read more episodes to find new ones." : ""}</>
        : status === "used" ? "No clips have been made from these moments yet." : "Nothing is marked not funny."}
    </div>}
    {shown.length > 0 && <ol className="moments-list">
      {shown.map((moment, index) => {
        const state = busy[moment.id];
        return <li className={`moment-row moment-${moment.status}`} key={moment.id}>
          <span aria-label={`Rank ${index + 1}, AI score ${Math.round(moment.score)} out of 100`} className="moment-rank"
            title="AI score out of 100. The order also counts replay peaks and laughs.">
            <strong>{index + 1}</strong><small>{Math.round(moment.score)}</small>
          </span>
          <div className="moment-body">
            <strong className="moment-title">{moment.title}</strong>
            <span className="moment-meta">
              <span>{episodeLabel(moment.sourceName)}</span>
              <span>{clock(moment.start)}–{clock(moment.end)}</span>
              <span>{clock(moment.duration)} long</span>
              <span className={`moment-kind moment-kind-${moment.kind}`}>{moment.kind}</span>
              {moment.evidence.replayPeak ? <span className="moment-evidence" title={moment.evidence.chapter ? `Most-replayed part of “${moment.evidence.chapter}”` : "Viewers rewatched this part most"}><Repeat2 size={12} /> Replay peak {moment.evidence.replayPeak.toFixed(2)}</span> : null}
              {moment.evidence.laughs ? <span className="moment-evidence" title="Laughs tagged in the official subtitles"><Laugh size={12} /> {moment.evidence.laughs} laugh{moment.evidence.laughs === 1 ? "" : "s"}</span> : null}
            </span>
            {moment.hook && <q className="moment-hook">{moment.hook}</q>}
            {moment.why && <p className="moment-why">{moment.why}</p>}
            {moment.status === "rejected" && moment.statusReason && <p className="moment-why">Marked: {moment.statusReason}</p>}
          </div>
          <div className="moment-actions">
            {moment.status === "available" && <>
              <button className="primary-button" disabled={Boolean(state)} onClick={() => void act(moment, "making")} type="button">
                {state === "making" ? <LoaderCircle className="spin" size={13} /> : <Scissors size={13} />} Make clip
              </button>
              <button className="secondary-button" disabled={Boolean(state)} onClick={() => void act(moment, "rejecting")} title="Never offer this moment again" type="button">
                <ThumbsDown size={13} /> Not funny
              </button>
            </>}
            {moment.status === "used" && moment.usedBy && (moment.usedBy.finishing
              ? <span className="moment-finishing"><LoaderCircle className="spin" size={13} /> Finishing…</span>
              : <button className="secondary-button" onClick={() => onOpenCandidate(moment.usedBy!.candidateId)} type="button">
                Open clip <ChevronRight size={13} />
              </button>)}
            {moment.status === "rejected" && <button className="secondary-button" disabled={Boolean(state)} onClick={() => void act(moment, "restoring")} type="button">
              <RotateCcw size={13} /> Restore
            </button>}
          </div>
        </li>;
      })}
    </ol>}
    {filtered.length > COLLAPSED && <button className="moments-more" onClick={() => setExpanded((value) => !value)} type="button">
      <ChevronDown className={expanded ? "flipped" : undefined} size={14} /> {expanded ? "Show fewer" : `Show all ${filtered.length}`}
    </button>}
  </section>;
}
