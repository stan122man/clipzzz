import { useEffect, useRef, useState } from "react";
import { audioAssetUrl } from "../lib/audioAsset";
import type { TimelineMusic } from "../types";
import "./MusicStartPicker.css";

function timestamp(seconds: number) {
  const tenths = Math.round(seconds * 10);
  return `${Math.floor(tenths / 600)}:${((tenths % 600) / 10).toFixed(1).padStart(4, "0")}`;
}

export function MusicStartPicker({ track, onChange }: { track: TimelineMusic; onChange: (start: number) => void }) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [draft, setDraft] = useState(timestamp(track.asset_start));
  const [duration, setDuration] = useState<number | null>(null);
  const [cursor, setCursor] = useState(track.asset_start);
  const [error, setError] = useState("");

  useEffect(() => {
    setDraft(timestamp(track.asset_start));
    setError("");
    const audio = audioRef.current;
    if (audio && audio.readyState >= 1) {
      audio.currentTime = Number.isFinite(audio.duration) && audio.duration > 0 ? track.asset_start % audio.duration : track.asset_start;
    }
  }, [track.asset_start]);

  const commit = (value: number) => {
    if (!Number.isFinite(value) || value < 0) {
      setError("Enter seconds or a time such as 1:30.");
      return;
    }
    if (duration !== null && value >= duration) {
      setError(`Choose a point before the song ends at ${timestamp(duration)}.`);
      return;
    }
    setError("");
    setDraft(timestamp(value));
    if (value !== track.asset_start) onChange(value);
  };
  const commitDraft = () => {
    if (draft === timestamp(track.asset_start)) return;
    const value = draft.trim();
    if (/^\d+(?:\.\d+)?$/.test(value)) commit(Number(value));
    else if (/^\d+:[0-5]\d(?:\.\d+)?$/.test(value)) {
      const [minutes, seconds] = value.split(":").map(Number);
      commit(minutes * 60 + seconds);
    } else setError("Enter seconds or a time such as 1:30.");
  };

  return <div className="music-start-picker">
    <label><small>Start song at</small><input aria-label="Start song at" aria-invalid={Boolean(error)}
      placeholder="0:00.0" value={draft} onChange={(event) => setDraft(event.target.value)}
      onBlur={commitDraft} onKeyDown={(event) => {
        if (event.key === "Enter") { event.preventDefault(); event.currentTarget.blur(); }
        if (event.key === "Escape") { setDraft(timestamp(track.asset_start)); setError(""); }
      }} /></label>
    <small>Enter a time like 1:30, or listen and scrub below. This changes the part of the song, not its position on your clip.</small>
    <audio aria-label="Choose song starting point" controls preload="metadata" ref={audioRef}
      src={audioAssetUrl(track.asset, true)} onLoadedMetadata={(event) => {
        const audio = event.currentTarget;
        if (Number.isFinite(audio.duration) && audio.duration > 0) {
          setDuration(audio.duration);
          audio.currentTime = track.asset_start % audio.duration;
          setCursor(audio.currentTime);
        }
        audio.volume = .35;
      }} onTimeUpdate={(event) => setCursor(event.currentTarget.currentTime)}
      onSeeked={(event) => setCursor(event.currentTarget.currentTime)} />
    <button type="button" disabled={duration === null} onClick={() => {
      const audio = audioRef.current;
      if (!audio) return;
      audio.pause();
      commit(audio.currentTime);
    }}>Use this point · {timestamp(cursor)}</button>
    {error && <small role="alert" className="music-start-error">{error}</small>}
    <small>The song loops if it reaches the end.</small>
  </div>;
}
