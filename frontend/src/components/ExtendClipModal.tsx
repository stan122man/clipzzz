import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftToLine,
  ArrowRightToLine,
  ChevronDown,
  ChevronUp,
  LoaderCircle,
  LocateFixed,
  Play,
  Plus,
  Search,
  X,
} from "lucide-react";
import type { CandidateDetail, EditTimeline, TranscriptWord } from "../types";
import type { ExtendBitAddition, ExtendPlacement } from "../lib/extendClip";
import { clamp, formatTime, visibleSourceSegments } from "../lib/timeline";
import "./ExtendClipModal.css";

export interface ExtendClipApplyOptions {
  additions: ExtendBitAddition[];
  autoFrame: boolean;
}

interface ExtendClipModalProps {
  candidate: CandidateDetail;
  timeline: EditTimeline;
  onApply: (options: ExtendClipApplyOptions) => Promise<void>;
  onSeek: (time: number) => void;
  onClose: () => void;
}

interface TranscriptBlock {
  id: string;
  start: number;
  end: number;
  wordStartIndex: number;
  wordEndIndex: number;
  words: TranscriptWord[];
  textLower: string;
}

const WINDOW_BLOCKS = 70;

/** Group individual words into readable paragraphs without locking selection to sentences. */
function buildBlocks(words: TranscriptWord[]): TranscriptBlock[] {
  const blocks: TranscriptBlock[] = [];
  let startIndex = 0;
  let bucket: TranscriptWord[] = [];

  const flush = () => {
    if (!bucket.length) return;
    blocks.push({
      id: bucket[0].id,
      start: bucket[0].start,
      end: bucket.at(-1)!.end,
      wordStartIndex: startIndex,
      wordEndIndex: startIndex + bucket.length - 1,
      words: bucket,
      textLower: bucket.map((word) => word.text).join(" ").toLocaleLowerCase(),
    });
    startIndex += bucket.length;
    bucket = [];
  };

  for (const word of words) {
    const previous = bucket.at(-1);
    const gap = previous ? word.start - previous.end : 0;
    const endedSentence = previous ? /[.!?]["')\]]*$/.test(previous.text) : false;
    if (previous && (gap >= 1.1 || (endedSentence && bucket.length >= 14) || bucket.length >= 26)) {
      flush();
    }
    bucket.push(word);
  }
  flush();
  return blocks;
}

function snippetForWords(words: TranscriptWord[], start: number, end: number): string {
  const inside = words.filter((word) => {
    const mid = (word.start + word.end) / 2;
    return mid >= start - 0.03 && mid <= end + 0.03;
  });
  if (!inside.length) return "Selected bit";
  const text = inside.map((word) => word.text).join(" ");
  return text.length > 36 ? `${text.slice(0, 33).trimEnd()}…` : text;
}

export function ExtendClipModal({ candidate, timeline, onApply, onSeek, onClose }: ExtendClipModalProps) {
  const [placement, setPlacement] = useState<ExtendPlacement | null>(null);
  const [additions, setAdditions] = useState<ExtendBitAddition[]>([]);
  const [query, setQuery] = useState("");
  const [activeMatchOrdinal, setActiveMatchOrdinal] = useState(0);
  const [selection, setSelection] = useState<{ from: number; to: number } | null>(null);
  const [autoFrame, setAutoFrame] = useState(true);
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState("");
  const draggingRef = useRef(false);
  const dragAnchorRef = useRef<number | null>(null);
  const nextIdRef = useRef(1);
  const blockRefs = useRef(new Map<string, HTMLDivElement | null>());

  const words = candidate.words;
  const blocks = useMemo(() => buildBlocks(words), [words]);
  const existingSegments = useMemo(() => visibleSourceSegments(timeline), [timeline]);

  const [windowStart, setWindowStart] = useState(0);

  const centerOnBlock = useCallback((blockIndex: number) => {
    const maxStart = Math.max(0, blocks.length - WINDOW_BLOCKS);
    setWindowStart(clamp(blockIndex - Math.floor(WINDOW_BLOCKS / 3), 0, maxStart));
    const block = blocks[blockIndex];
    if (block) {
      window.setTimeout(() => {
        blockRefs.current.get(block.id)?.scrollIntoView?.({ block: "center" });
      }, 0);
    }
  }, [blocks]);

  const centerOnTime = useCallback((time: number, seekVideo = true) => {
    const index = blocks.findIndex((block) => block.end >= time);
    centerOnBlock(index < 0 ? Math.max(0, blocks.length - 1) : index);
    if (seekVideo) onSeek(time);
  }, [blocks, centerOnBlock, onSeek]);

  const choosePlacement = (side: ExtendPlacement) => {
    setPlacement(side);
    const anchorTime = side === "before"
      ? (existingSegments[0]?.sourceStart ?? timeline.clip_start)
      : (existingSegments.at(-1)?.sourceEnd ?? timeline.clip_end);
    centerOnTime(anchorTime, false);
  };

  const normalizedQuery = query.trim().toLocaleLowerCase();
  const matchBlockIndices = useMemo(() => {
    if (!normalizedQuery) return [];
    const hits: number[] = [];
    blocks.forEach((block, index) => {
      if (block.textLower.includes(normalizedQuery)) hits.push(index);
    });
    return hits;
  }, [blocks, normalizedQuery]);

  const matchBlockSet = useMemo(() => new Set(matchBlockIndices), [matchBlockIndices]);
  const activeMatchBlockIndex = matchBlockIndices.length
    ? matchBlockIndices[activeMatchOrdinal % matchBlockIndices.length]
    : -1;

  useEffect(() => {
    setActiveMatchOrdinal(0);
  }, [normalizedQuery]);

  useEffect(() => {
    if (activeMatchBlockIndex < 0) return;
    centerOnBlock(activeMatchBlockIndex);
    const block = blocks[activeMatchBlockIndex];
    if (block) onSeek(block.start);
  }, [activeMatchBlockIndex, blocks, centerOnBlock, onSeek]);

  useEffect(() => {
    const stopDrag = () => {
      draggingRef.current = false;
      dragAnchorRef.current = null;
    };
    window.addEventListener("pointerup", stopDrag);
    window.addEventListener("pointercancel", stopDrag);
    window.addEventListener("blur", stopDrag);
    return () => {
      window.removeEventListener("pointerup", stopDrag);
      window.removeEventListener("pointercancel", stopDrag);
      window.removeEventListener("blur", stopDrag);
    };
  }, []);

  const stepMatch = (delta: -1 | 1) => {
    if (!matchBlockIndices.length) return;
    setActiveMatchOrdinal((current) => (current + delta + matchBlockIndices.length) % matchBlockIndices.length);
  };

  const visibleBlocks = useMemo(
    () => blocks.slice(windowStart, windowStart + WINDOW_BLOCKS),
    [blocks, windowStart],
  );

  const selectedBounds = useMemo(() => {
    if (!selection || !words.length) return null;
    const low = clamp(Math.min(selection.from, selection.to), 0, words.length - 1);
    const high = clamp(Math.max(selection.from, selection.to), 0, words.length - 1);
    const first = words[low];
    const last = words[high];
    const start = first.start;
    const end = Math.max(first.start + 0.08, last.end);
    const count = high - low + 1;
    const previewWords = words.slice(low, Math.min(high + 1, low + 10)).map((word) => word.text).join(" ");
    const preview = count > 10 ? `${previewWords}…` : previewWords;
    return { low, high, start, end, count, preview };
  }, [selection, words]);

  const handleWordPointerDown = (wordIndex: number, shiftKey: boolean) => {
    const word = words[wordIndex];
    if (!word) return;
    onSeek(word.start);
    if (shiftKey && selection) {
      setSelection({ from: selection.from, to: wordIndex });
      return;
    }
    draggingRef.current = true;
    dragAnchorRef.current = wordIndex;
    setSelection({ from: wordIndex, to: wordIndex });
  };

  const handleWordPointerEnter = (wordIndex: number) => {
    if (!draggingRef.current || dragAnchorRef.current === null) return;
    setSelection({ from: dragAnchorRef.current, to: wordIndex });
  };

  const queueSelectedBit = () => {
    if (!selectedBounds || !placement) return;
    setApplyError("");
    const id = `ext-bit-${nextIdRef.current++}`;
    setAdditions((current) => [
      ...current,
      { id, start: selectedBounds.start, end: selectedBounds.end, placement },
    ]);
    setSelection(null);
  };

  const removeAddition = (id: string) => {
    setApplyError("");
    setAdditions((current) => current.filter((item) => item.id !== id));
  };

  const pendingAdditions = useMemo(() => {
    if (!placement) return additions;
    if (!selectedBounds) return additions;
    return [
      ...additions,
      { id: "ext-bit-active", start: selectedBounds.start, end: selectedBounds.end, placement },
    ];
  }, [additions, placement, selectedBounds]);

  const totalAddedSeconds = pendingAdditions.reduce((sum, item) => sum + (item.end - item.start), 0);
  const canApply = pendingAdditions.length > 0 && !applying;

  const apply = async () => {
    if (!canApply) return;
    setApplying(true);
    setApplyError("");
    try {
      await onApply({ additions: pendingAdditions, autoFrame });
      onClose();
    } catch (reason) {
      setApplyError(reason instanceof Error ? reason.message : "The selected transcript bits could not be added.");
      setApplying(false);
    }
  };

  const wordIsInExistingClip = (word: TranscriptWord) => {
    const mid = (word.start + word.end) / 2;
    return existingSegments.some((segment) => mid >= segment.sourceStart - 0.02 && mid <= segment.sourceEnd + 0.02);
  };

  const wordIsInQueuedBits = (word: TranscriptWord) => {
    const mid = (word.start + word.end) / 2;
    return additions.some((item) => mid >= item.start - 0.02 && mid <= item.end + 0.02);
  };

  // Step 1: Ask where to place added bits before opening the transcript picker.
  if (!placement) {
    return (
      <div className="modal-backdrop" role="presentation">
        <div aria-labelledby="extend-title" aria-modal="true" className="extend-dialog extend-choice-dialog" role="dialog">
          <header>
            <div>
              <h2 id="extend-title">Extend clip</h2>
              <p>Where should the new bit go? You can grab words from anywhere in the episode.</p>
            </div>
            <button aria-label="Close" className="icon-button subtle" onClick={onClose} type="button"><X size={16} /></button>
          </header>

          <div className="extend-choice-grid">
            <button
              className="extend-choice-card"
              onClick={() => choosePlacement("before")}
              type="button"
            >
              <span className="extend-choice-icon"><ArrowLeftToLine size={20} /></span>
              <strong>Add before start</strong>
              <small>Places whatever you pick at the very start of your clip — even if it comes from later in the episode.</small>
            </button>

            <button
              className="extend-choice-card"
              onClick={() => choosePlacement("after")}
              type="button"
            >
              <span className="extend-choice-icon"><ArrowRightToLine size={20} /></span>
              <strong>Add after end</strong>
              <small>Places whatever you pick at the very end of your clip — even if it comes from earlier in the episode.</small>
            </button>
          </div>

          <footer className="extend-choice-footer">
            <button className="secondary-button" onClick={onClose} type="button">Cancel</button>
          </footer>
        </div>
      </div>
    );
  }

  const placementLabel = placement === "before" ? "before start" : "after end";

  return (
    <div className="modal-backdrop" role="presentation">
      <div aria-labelledby="extend-title" aria-modal="true" className="extend-dialog extend-picker-dialog" role="dialog">
        <header>
          <div>
            <h2 id="extend-title">Add {placementLabel}</h2>
            <p>Drag across any exact words (or Shift-click a range) anywhere in the episode. Anything you add goes {placementLabel}.</p>
          </div>
          <div className="extend-header-controls">
            <div className="extend-placement-switch" role="group" aria-label="Where new bits are added">
              <button
                aria-pressed={placement === "before"}
                className={placement === "before" ? "active" : ""}
                disabled={applying}
                onClick={() => setPlacement("before")}
                type="button"
              >
                <ArrowLeftToLine size={13} /> Before start
              </button>
              <button
                aria-pressed={placement === "after"}
                className={placement === "after" ? "active" : ""}
                disabled={applying}
                onClick={() => setPlacement("after")}
                type="button"
              >
                <ArrowRightToLine size={13} /> After end
              </button>
            </div>
            <button aria-label="Close" className="icon-button subtle" disabled={applying} onClick={onClose} type="button"><X size={16} /></button>
          </div>
        </header>

        <section className="extend-transcript-pane" aria-label="Source transcript picker">
          <div className="extend-search-bar">
            <label>
              <Search size={14} />
              <input
                aria-label="Search source transcript"
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && matchBlockIndices.length) {
                    event.preventDefault();
                    stepMatch(event.shiftKey ? -1 : 1);
                  }
                }}
                placeholder="Search any phrase in the episode (Enter for next)"
                value={query}
              />
              {query && <button aria-label="Clear source transcript search" onClick={() => setQuery("")} type="button"><X size={12} /></button>}
            </label>
            {normalizedQuery && matchBlockIndices.length > 0 && (
              <div className="extend-match-nav">
                <button aria-label="Previous match" onClick={() => stepMatch(-1)} type="button"><ChevronUp size={13} /></button>
                <button aria-label="Next match" onClick={() => stepMatch(1)} type="button"><ChevronDown size={13} /></button>
              </div>
            )}
            <button
              className="extend-jump-button"
              onClick={() => centerOnTime(
                placement === "before"
                  ? (existingSegments[0]?.sourceStart ?? timeline.clip_start)
                  : (existingSegments.at(-1)?.sourceEnd ?? timeline.clip_end),
              )}
              title="Jump transcript back to your clip"
              type="button"
            >
              <LocateFixed size={13} /> Clip
            </button>
            <span className="extend-search-count">
              {normalizedQuery
                ? (matchBlockIndices.length ? `${(activeMatchOrdinal % matchBlockIndices.length) + 1}/${matchBlockIndices.length}` : "0 matches")
                : `${windowStart + 1}–${Math.min(blocks.length, windowStart + WINDOW_BLOCKS)} / ${blocks.length}`}
            </span>
          </div>

          <div className="extend-word-stream">
            {normalizedQuery && !matchBlockIndices.length && (
              <p className="extend-empty">No phrases match “{query.trim()}”.</p>
            )}
            {windowStart > 0 && (
              <button className="extend-page-button" onClick={() => setWindowStart((current) => Math.max(0, current - WINDOW_BLOCKS))} type="button">
                <ChevronUp size={13} /> Show earlier transcript
              </button>
            )}
            {visibleBlocks.map((block, offset) => {
              const blockIndex = windowStart + offset;
              const isMatch = matchBlockSet.has(blockIndex);
              const isActiveMatch = blockIndex === activeMatchBlockIndex;
              return (
                <div
                  className={`extend-block${isMatch ? " is-match" : ""}${isActiveMatch ? " is-active-match" : ""}`}
                  key={block.id}
                  ref={(node) => { blockRefs.current.set(block.id, node); }}
                >
                  <button
                    className="extend-block-time"
                    onClick={() => {
                      setSelection({ from: block.wordStartIndex, to: block.wordEndIndex });
                      onSeek(block.start);
                    }}
                    title={`Select this paragraph (${formatTime(block.start)} – ${formatTime(block.end)})`}
                    type="button"
                  >
                    {formatTime(block.start)}
                  </button>
                  <div className="extend-block-words">
                    {block.words.map((word, wordOffset) => {
                      const wordIndex = block.wordStartIndex + wordOffset;
                      const inExisting = wordIsInExistingClip(word);
                      const inQueued = wordIsInQueuedBits(word);
                      const isSelected = Boolean(
                        selectedBounds && wordIndex >= selectedBounds.low && wordIndex <= selectedBounds.high,
                      );
                      const matchesToken = Boolean(
                        normalizedQuery && word.text.toLocaleLowerCase().includes(normalizedQuery),
                      );
                      return (
                        <button
                          className={`extend-word${inExisting ? " is-kept" : ""}${inQueued ? " is-added" : ""}${isSelected ? " is-selected" : ""}${matchesToken ? " is-search-hit" : ""}`}
                          key={word.id}
                          onPointerDown={(event) => {
                            event.preventDefault();
                            handleWordPointerDown(wordIndex, event.shiftKey);
                          }}
                          onPointerEnter={() => handleWordPointerEnter(wordIndex)}
                          type="button"
                        >
                          {word.text}
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}
            {windowStart + WINDOW_BLOCKS < blocks.length && (
              <button className="extend-page-button" onClick={() => setWindowStart((current) => Math.min(blocks.length - 1, current + WINDOW_BLOCKS))} type="button">
                <ChevronDown size={13} /> Show later transcript
              </button>
            )}
          </div>

          {selectedBounds && (
            <div className="extend-selection-bar" role="region" aria-label="Selected words actions">
              <div className="extend-selection-info">
                <strong>
                  {selectedBounds.count} {selectedBounds.count === 1 ? "word" : "words"} · {(selectedBounds.end - selectedBounds.start).toFixed(1)}s
                </strong>
                <span>“{selectedBounds.preview}”</span>
              </div>
              <div className="extend-selection-actions">
                <button
                  className="extend-action-btn"
                  onClick={() => onSeek(selectedBounds.start)}
                  title="Seek preview to the start of this selection"
                  type="button"
                >
                  <Play size={13} /> Preview
                </button>
                <button
                  className="extend-action-btn is-primary"
                  onClick={queueSelectedBit}
                  title={`Queue this bit to be added ${placementLabel}`}
                  type="button"
                >
                  <Plus size={13} /> Add {placementLabel}
                </button>
                <button
                  aria-label="Clear word selection"
                  className="extend-action-btn is-icon"
                  onClick={() => setSelection(null)}
                  type="button"
                >
                  <X size={13} />
                </button>
              </div>
            </div>
          )}

          {additions.length > 0 && (
            <div className="extend-queued-strip" aria-label="Queued bits to add">
              <span className="extend-queued-label">Queued:</span>
              <div className="extend-queued-chips">
                {additions.map((item) => (
                  <span className="extend-queued-chip" key={item.id}>
                    <button
                      className="extend-queued-jump"
                      onClick={() => centerOnTime(item.start)}
                      title={`Jump to ${formatTime(item.start)}`}
                      type="button"
                    >
                      <em>{item.placement === "before" ? "Before" : "After"}</em>
                      <span>{formatTime(item.start)}–{formatTime(item.end)}</span>
                      <small>“{snippetForWords(words, item.start, item.end)}”</small>
                    </button>
                    <button
                      aria-label={`Remove queued bit ${formatTime(item.start)}`}
                      className="extend-queued-remove"
                      disabled={applying}
                      onClick={() => removeAddition(item.id)}
                      type="button"
                    >
                      <X size={11} />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}
        </section>

        {applyError && <p className="extend-error" role="alert">{applyError}</p>}

        <footer>
          <div className="extend-footer-summary">
            {pendingAdditions.length > 0 ? (
              <strong>
                Adding {pendingAdditions.length} {pendingAdditions.length === 1 ? "bit" : "bits"} (+{totalAddedSeconds.toFixed(1)}s)
              </strong>
            ) : (
              <span className="extend-footer-hint">Drag across words to pick a bit to add {placementLabel}</span>
            )}
            <label className="extend-autoframe-toggle">
              <input
                checked={autoFrame}
                disabled={applying}
                onChange={(event) => setAutoFrame(event.target.checked)}
                type="checkbox"
              />
              <span>Auto-frame added bits</span>
            </label>
          </div>
          <div className="extend-footer-actions">
            <button className="secondary-button" disabled={applying} onClick={onClose} type="button">Cancel</button>
            <button className="primary-button" disabled={!canApply} onClick={apply} type="button">
              {applying ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />}
              {applying ? "Framing added bits…" : autoFrame ? "Apply + auto-frame" : "Apply changes"}
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}
