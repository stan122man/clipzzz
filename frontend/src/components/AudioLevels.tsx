import { LoaderCircle, RotateCcw, SlidersHorizontal } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { audioLevelParts, MAX_AUDIO_GAIN, setAudioLevel } from "../lib/audioLevels";
import type { CandidateDetail, EditTimeline } from "../types";

interface AudioLevelsProps {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  currentTime: number;
  onTimeline: (timeline: EditTimeline) => void;
  onSeek?: (time: number) => void;
}

/** Per-part levels for the clip's own sound, plus one-click matching. */
export function AudioLevels({ candidate, timeline, currentTime, onTimeline, onSeek }: AudioLevelsProps) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  // Measuring takes a moment; apply the result to whatever the editor holds by then.
  const latest = useRef(timeline);
  latest.current = timeline;
  const openClip = useRef(candidate.id);
  openClip.current = candidate.id;
  useEffect(() => { setMessage(""); setError(""); setBusy(false); }, [candidate.id]);

  const isMontage = (candidate.montage?.pieces.length ?? 0) > 1;
  const parts = audioLevelParts(timeline, candidate.montage?.pieces, currentTime);
  const withLevels = (current: EditTimeline, levels: NonNullable<EditTimeline["audio_levels"]>): EditTimeline => {
    const { audio_levels: _previous, ...rest } = current;
    return levels.length ? { ...rest, audio_levels: levels } : rest;
  };

  const evenOut = async () => {
    const clipId = candidate.id;
    setBusy(true); setError(""); setMessage("");
    try {
      const suggestion = await api.suggestAudioLevels(clipId, latest.current);
      if (openClip.current !== clipId) return;
      onTimeline(withLevels(latest.current, suggestion.levels));
      const limited = suggestion.parts.some((part) => part.note.includes("quieter"));
      setMessage(suggestion.levels.length
        ? `Evened out ${suggestion.levels.length} ${suggestion.levels.length === 1 ? "part" : "parts"}.${limited ? " One could not be raised all the way without distorting." : ""}`
        : suggestion.summary || "Levels already match.");
    } catch (reason) {
      if (openClip.current === clipId) setError(reason instanceof Error ? reason.message : "Could not measure this clip's sound");
    } finally {
      if (openClip.current === clipId) setBusy(false);
    }
  };

  return <section className="audio-levels">
    <span>PART LEVELS</span>
    <small>{isMontage ? "Match the parts of this montage, or set each one yourself." : "Match the clip to the usual social loudness, or change one chunk."}</small>
    <button className="auto-sfx-button" disabled={busy || timeline.volume <= 0} onClick={() => void evenOut()} type="button">
      {busy ? <LoaderCircle className="spin" size={13} /> : <SlidersHorizontal size={13} />}{busy ? "Measuring…" : "Even out levels"}
    </button>
    {error && <p className="tool-error">{error}</p>}
    {message && <p className="setup-success" role="status">{message}</p>}
    {!!parts.length && <div className="audio-level-list">{parts.map((part) => <div key={part.key}>
      <button onClick={() => onSeek?.(part.start)} title="Jump to this part" type="button">{part.label}</button>
      <b>{Math.round(part.gain * 100)}%</b>
      <input
        aria-label={`Level for ${part.label}`} max={MAX_AUDIO_GAIN} min="0" step=".05" type="range" value={part.gain}
        onChange={(event) => { setMessage(""); onTimeline(withLevels(timeline, setAudioLevel(timeline.audio_levels, part.start, part.end, Number(event.target.value)))); }}
      />
    </div>)}</div>}
    {!!timeline.audio_levels?.length && <button className="audio-level-reset" onClick={() => { setMessage(""); onTimeline(withLevels(timeline, [])); }} type="button"><RotateCcw size={12} /> Reset part levels</button>}
  </section>;
}
