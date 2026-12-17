import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowRight, BookmarkPlus, Bot, Captions, Check, ChevronDown, CircleDashed, Clock3, FolderOpen, Layers3, LoaderCircle, MessageSquareMore, Mic, RefreshCcw, ScanFace, Scissors, Send, ShieldCheck, SlidersHorizontal, Sparkles, Square, Volume2, X } from "lucide-react";
import { api } from "../api";
import type { AgentResponse, AgentRuntimeStatus, CandidateSummary, ClipTemplate, ExportJob, Profile, Source } from "../types";

interface AgentMessage {
  id: string;
  role: "user" | "agent";
  text: string;
  response?: AgentResponse;
}

interface AgentPanelProps {
  open: boolean;
  ollamaAvailable: boolean;
  ollamaModel?: string;
  onClose: () => void;
  onCommand: (command: string, useOllama: boolean, sourceIds: string[], profileId: string, candidateId?: string, templateId?: string) => Promise<AgentResponse>;
  onConfirmPlan?: (planId: string) => Promise<AgentResponse>;
  sources?: Source[];
  profiles?: Profile[];
  templates?: ClipTemplate[];
  activeProfileId?: string;
  activeCandidateId?: string;
  loadDraft?: (profileId: string) => Promise<{ profileId: string; text: string; updatedAt?: string }>;
  saveDraft?: (profileId: string, text: string) => Promise<{ profileId: string; text: string; remembered: boolean }>;
  loadTemplatePreference?: (profileId: string) => Promise<{ profileId: string; templateId?: string; updatedAt?: string }>;
  saveTemplatePreference?: (profileId: string, templateId: string) => Promise<{ profileId: string; templateId: string; remembered: boolean }>;
}

const TEMPLATE_CHANGE_LABELS: Record<string, string> = {
  caption_style: "Captions and animation",
  screen_format: "Screen format",
  video_layout: "Video layout",
  export_defaults: "Export defaults",
};

const TEMPLATE_PRESERVE_LABELS: Record<string, string> = {
  trim: "trim",
  caption_text: "caption corrections",
  line_breaks: "line breaks",
  crop_keyframes: "crop keyframes",
  cuts: "cuts",
  volume: "volume",
  pause_choices: "pause choices",
};

function adjustmentTime(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds - minutes * 60;
  return `${minutes}:${remainder.toFixed(1).padStart(4, "0")}`;
}

function reviewDecisionLabel(decision: "reviewing" | "approved" | "rejected"): string {
  return decision === "approved" ? "Approved" : decision === "rejected" ? "Rejected" : "Returned to review";
}

function reviewTime(milliseconds?: number): string | undefined {
  if (milliseconds === undefined) return undefined;
  const seconds = Math.round(milliseconds / 1000);
  return seconds < 60 ? `${seconds}s review` : `${Math.floor(seconds / 60)}m ${seconds % 60}s review`;
}

function exportedStyleLabel(item: ExportJob): string | undefined {
  const formats: Record<string, string> = { portrait_9_16: "9:16", portrait_4_5: "4:5", square_1_1: "1:1", landscape_16_9: "16:9" };
  const details = [item.renderStyle?.fontFamily, item.renderStyle?.animation ? (item.renderStyle.animation === "none" ? "Static captions" : `Word ${item.renderStyle.animation}`) : undefined, item.renderStyle?.format ? formats[item.renderStyle.format] ?? item.renderStyle.format : undefined, item.renderStyle?.quality ? `CRF ${item.renderStyle.quality}` : undefined].filter(Boolean);
  return [item.templateName ?? (details.length ? "Saved render style" : undefined), ...details].filter(Boolean).join(" · ") || undefined;
}

function AgentReviewResults({ clips, passageCount }: { clips: CandidateSummary[]; passageCount?: number }) {
  const seen = new Set<string>();
  const passages = clips.filter((clip) => {
    const key = clip.overlapGroupId || clip.id;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const count = passageCount ?? passages.length;
  return <div className="agent-review-results"><strong>Saved clips on this page</strong><p>{count} distinct passage{count === 1 ? "" : "s"} · {clips.length} candidate cut{clips.length === 1 ? "" : "s"}</p>{passages.slice(0, 5).map((clip) => <div key={clip.id}><span><b>{clip.title}</b><small>{clip.sourceName}{clip.templateName ? ` · ${clip.templateName}` : " · Legacy / unassigned style"}{(clip.overlapGroupSize ?? 1) > 1 ? ` · ${clip.overlapGroupSize} overlapping cuts` : ""}</small></span><i>{clip.scores.overall}</i></div>)}{passages.length > 5 && <small>+{passages.length - 5} more passages in Clips</small>}</div>;
}

export function AgentPanel({ open, ollamaAvailable, ollamaModel, onClose, onCommand, onConfirmPlan, sources = [], profiles = [], templates = [], activeProfileId = "", activeCandidateId, loadDraft, saveDraft, loadTemplatePreference, saveTemplatePreference }: AgentPanelProps) {
  const [text, setText] = useState("");
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState(activeProfileId || profiles[0]?.id || "profile-comedy");
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [useOllama, setUseOllama] = useState(false);
  const [recording, setRecording] = useState(false);
  const [voiceElapsedSeconds, setVoiceElapsedSeconds] = useState(0);
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState<string | null>(null);
  const [runtimeStatus, setRuntimeStatus] = useState<AgentRuntimeStatus | null>(null);
  const [runtimeStatusBusy, setRuntimeStatusBusy] = useState(false);
  const [runtimeStatusError, setRuntimeStatusError] = useState<string | null>(null);
  const [confirmedPlanIds, setConfirmedPlanIds] = useState<Set<string>>(() => new Set());
  const [draftProfileId, setDraftProfileId] = useState<string | null>(null);
  const [draftRestored, setDraftRestored] = useState(false);
  const [draftSaveIssue, setDraftSaveIssue] = useState<{ profileId: string; text: string } | null>(null);
  const [templateRenderReadiness, setTemplateRenderReadiness] = useState<"checking" | "verified" | "needed" | "unknown">("checking");
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const voiceTimerRef = useRef<number | null>(null);
  const voiceElapsedTimerRef = useRef<number | null>(null);
  const voiceStartedAtRef = useRef<number | null>(null);
  const discardVoiceRef = useRef(false);
  const mountedRef = useRef(true);
  const openRef = useRef(open);
  openRef.current = open;
  const selectedProfileIdRef = useRef(selectedProfileId);
  selectedProfileIdRef.current = selectedProfileId;
  const voiceSessionIdRef = useRef(0);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const latestDraftsRef = useRef<Map<string, string>>(new Map());
  const persistedDraftsRef = useRef<Map<string, string>>(new Map());
  const templateChoiceVersionRef = useRef<Map<string, number>>(new Map());

  const updateDraftText = (value: string, targetProfileId?: string) => {
    const profileKey = targetProfileId ?? selectedProfileIdRef.current;
    latestDraftsRef.current.set(profileKey, value);
    setDraftRestored(false);
    setDraftSaveIssue((current) => current?.profileId === profileKey ? null : current);
    if (profileKey === selectedProfileIdRef.current) setText(value);
  };

  const persistDraft = useCallback(async (profileId: string, value: string) => {
    if (!saveDraft) return;
    try {
      await saveDraft(profileId, value);
      persistedDraftsRef.current.set(profileId, value);
      setDraftSaveIssue((current) => current?.profileId === profileId ? null : current);
    } catch {
      // Ignore an older failed request if the person has already typed something newer.
      if (latestDraftsRef.current.get(profileId) === value) setDraftSaveIssue({ profileId, text: value });
    }
  }, [saveDraft]);

  const releaseVoiceStream = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (voiceTimerRef.current !== null) window.clearTimeout(voiceTimerRef.current);
    voiceTimerRef.current = null;
    if (voiceElapsedTimerRef.current !== null) window.clearInterval(voiceElapsedTimerRef.current);
    voiceElapsedTimerRef.current = null;
    voiceStartedAtRef.current = null;
  };

  const startVoice = async () => {
    setError(null);
    setVoiceStatus(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Microphone recording is not available in this app window.");
      return;
    }
    try {
      const sessionId = ++voiceSessionIdRef.current;
      discardVoiceRef.current = false;
      chunksRef.current = [];
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mountedRef.current || !openRef.current || voiceSessionIdRef.current !== sessionId) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      const preferredType = typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : "";
      const recorder = preferredType ? new MediaRecorder(stream, { mimeType: preferredType }) : new MediaRecorder(stream);
      recorderRef.current = recorder;
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onerror = () => {
        releaseVoiceStream();
        if (mountedRef.current) {
          setError("The microphone recording could not be captured.");
          setRecording(false);
        }
      };
      recorder.onstop = async () => {
        const shouldDiscard = discardVoiceRef.current || !mountedRef.current || !openRef.current || voiceSessionIdRef.current !== sessionId;
        const parts = chunksRef.current;
        chunksRef.current = [];
        recorderRef.current = null;
        releaseVoiceStream();
        if (mountedRef.current) {
          setRecording(false);
          setVoiceElapsedSeconds(0);
        }
        if (shouldDiscard || !parts.length) return;
        const targetProfile = selectedProfileIdRef.current;
        setVoiceBusy(true);
        setVoiceStatus("Transcribing locally…");
        try {
          const result = await api.transcribeVoice(new Blob(parts, { type: recorder.mimeType || preferredType || "audio/webm" }));
          if (!mountedRef.current || !openRef.current) return;
          updateDraftText(result.text, targetProfile);
          setVoiceStatus("Transcript ready — edit it before sending");
        } catch (caught) {
          if (mountedRef.current) {
            setVoiceStatus(null);
            setError(caught instanceof Error ? caught.message : "The voice command could not be transcribed.");
          }
        } finally {
          if (mountedRef.current) setVoiceBusy(false);
        }
      };
      recorder.start();
      setRecording(true);
      setVoiceElapsedSeconds(0);
      voiceStartedAtRef.current = Date.now();
      voiceElapsedTimerRef.current = window.setInterval(() => {
        if (voiceStartedAtRef.current !== null) {
          setVoiceElapsedSeconds(Math.min(60, Math.floor((Date.now() - voiceStartedAtRef.current) / 1000)));
        }
      }, 250);
      setVoiceStatus("Listening — press stop when finished");
      voiceTimerRef.current = window.setTimeout(() => {
        if (recorder.state !== "inactive") recorder.stop();
      }, 60_000);
    } catch (caught) {
      releaseVoiceStream();
      setRecording(false);
      setVoiceElapsedSeconds(0);
      setError(caught instanceof Error ? `Microphone access failed: ${caught.message}` : "Microphone access was not granted.");
    }
  };

  const stopVoice = () => {
    if (recorderRef.current?.state !== "inactive") recorderRef.current?.stop();
  };

  const discardVoice = () => {
    discardVoiceRef.current = true;
    setVoiceStatus("Recording discarded — nothing was transcribed or sent");
    if (recorderRef.current?.state !== "inactive") recorderRef.current?.stop();
    else {
      releaseVoiceStream();
      setRecording(false);
      setVoiceElapsedSeconds(0);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const command = text.trim();
    if (!command || busy) return;
    setMessages((current) => [...current, { id: crypto.randomUUID(), role: "user", text: command }]);
    updateDraftText("");
    setBusy(true);
    setError(null);
    try {
      // Voice and model input both converge on the same reviewed plan path.
      // Neither input method bypasses explicit confirmation for mutating work.
      const response = await onCommand(command, useOllama, selectedSourceIds, selectedProfileId, activeCandidateId, selectedTemplateId || undefined);
      setMessages((current) => [...current, { id: crypto.randomUUID(), role: "agent", text: response.message, response }]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The command could not be sent.");
    } finally {
      setBusy(false);
    }
  };

  const confirmPlan = async (planId: string) => {
    if (!onConfirmPlan || busy) return;
    setBusy(true); setError(null);
    try {
      const response = await onConfirmPlan(planId);
      setConfirmedPlanIds((current) => new Set(current).add(planId));
      setMessages((current) => [...current, { id: crypto.randomUUID(), role: "agent", text: response.message, response }]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The reviewed plan could not be applied.");
    } finally {
      setBusy(false);
    }
  };

  const dismissPlan = async (planId: string) => {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await api.dismissAgentPlan(planId);
      setMessages((current) => current.filter((message) => message.response?.planId !== planId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The saved plan could not be dismissed.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!open) {
      voiceSessionIdRef.current += 1;
      setSelectedSourceIds([]);
      discardVoiceRef.current = true;
      if (recorderRef.current?.state !== "inactive") recorderRef.current?.stop();
      releaseVoiceStream();
      setVoiceStatus(null);
      setVoiceElapsedSeconds(0);
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setRuntimeStatusBusy(true); setRuntimeStatusError(null);
    void api.agentStatus().then((status) => {
      if (!active) return;
      setRuntimeStatus(status);
      if (!status.ollama.available) setUseOllama(false);
    }).catch((caught) => {
      if (active) setRuntimeStatusError(caught instanceof Error ? caught.message : "Runtime status could not be refreshed.");
    }).finally(() => { if (active) setRuntimeStatusBusy(false); });
    return () => { active = false; };
  }, [open]);

  useEffect(() => {
    if (!open || !selectedProfileId) return;
    setSelectedSourceIds([]);
    let active = true;
    setMessages((current) => current.filter((message) => !message.response?.recovered));
    void api.pendingAgentPlans(selectedProfileId).then((plans) => {
      if (!active || !plans.length) return;
      setMessages((current) => {
        const visiblePlanIds = new Set(current.map((message) => message.response?.planId).filter(Boolean));
        const recovered = plans
          .filter((response) => response.planId && !visiblePlanIds.has(response.planId))
          .map((response) => ({ id: `recovered-${response.planId}`, role: "agent" as const, text: response.message, response }));
        return recovered.length ? [...current, ...recovered] : current;
      });
    }).catch((caught) => {
      if (active) setError(caught instanceof Error ? caught.message : "Saved plans could not be recovered.");
    });
    return () => { active = false; };
  }, [open, selectedProfileId]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      voiceSessionIdRef.current += 1;
      discardVoiceRef.current = true;
      if (recorderRef.current?.state !== "inactive") recorderRef.current?.stop();
      releaseVoiceStream();
    };
  }, []);

  useEffect(() => {
    if (activeProfileId) setSelectedProfileId(activeProfileId);
  }, [activeProfileId]);

  useEffect(() => {
    if (!open || !selectedProfileId || !loadDraft) return;
    const profileId = selectedProfileId;
    let active = true;
    setDraftProfileId(null);
    setDraftRestored(false);
    setText("");
    void loadDraft(profileId).then((draft) => {
      if (!active) return;
      const savedText = draft.text || "";
      latestDraftsRef.current.set(profileId, savedText);
      persistedDraftsRef.current.set(profileId, savedText);
      setText(savedText);
      setDraftProfileId(profileId);
      setDraftRestored(Boolean(savedText.trim()));
    }).catch(() => {
      if (!active) return;
      latestDraftsRef.current.set(profileId, "");
      persistedDraftsRef.current.set(profileId, "");
      setText("");
      setDraftProfileId(profileId);
    });
    return () => {
      active = false;
      const latest = latestDraftsRef.current.get(profileId);
      const persisted = persistedDraftsRef.current.get(profileId);
      if (latest !== undefined && latest !== persisted) void persistDraft(profileId, latest);
    };
  }, [loadDraft, open, persistDraft, selectedProfileId]);

  useEffect(() => {
    if (!open || !saveDraft || draftProfileId !== selectedProfileId) return;
    latestDraftsRef.current.set(selectedProfileId, text);
    if (persistedDraftsRef.current.get(selectedProfileId) === text) return;
    const profileId = selectedProfileId;
    const timer = window.setTimeout(() => {
      void persistDraft(profileId, text);
    }, 600);
    return () => window.clearTimeout(timer);
  }, [draftProfileId, open, persistDraft, saveDraft, selectedProfileId, text]);

  useEffect(() => {
    if (draftRestored && draftProfileId === selectedProfileId && persistedDraftsRef.current.get(selectedProfileId) !== text) {
      setDraftRestored(false);
    }
  }, [draftProfileId, draftRestored, selectedProfileId, text]);

  useEffect(() => {
    const available = templates.filter((template) => template.profileId === selectedProfileId);
    const defaultId = profiles.find((profile) => profile.id === selectedProfileId)?.defaultTemplateId;
    setSelectedTemplateId((current) => available.some((template) => template.id === current)
      ? current
      : available.find((template) => template.id === defaultId)?.id ?? available[0]?.id ?? "");
  }, [profiles, selectedProfileId, templates]);

  useEffect(() => {
    if (!open || !selectedProfileId || !loadTemplatePreference) return;
    const profileId = selectedProfileId;
    const choiceVersion = templateChoiceVersionRef.current.get(profileId) ?? 0;
    let active = true;
    void loadTemplatePreference(profileId).then((preference) => {
      if (!active || !preference.templateId || (templateChoiceVersionRef.current.get(profileId) ?? 0) !== choiceVersion) return;
      if (templates.some((template) => template.profileId === profileId && template.id === preference.templateId)) {
        setSelectedTemplateId(preference.templateId);
      }
    }).catch(() => undefined);
    return () => { active = false; };
  }, [loadTemplatePreference, open, selectedProfileId, templates]);

  useEffect(() => {
    let active = true;
    setTemplateRenderReadiness("checking");
    if (!open || !selectedProfileId || !selectedTemplateId) return () => { active = false; };
    const templateId = selectedTemplateId;
    void api.templateVerifications(selectedProfileId).then((items) => {
      if (active) setTemplateRenderReadiness(items.some((item) => item.templateId === templateId) ? "verified" : "needed");
    }).catch(() => { if (active) setTemplateRenderReadiness("unknown"); });
    return () => { active = false; };
  }, [open, selectedProfileId, selectedTemplateId]);

  const chooseTemplate = (templateId: string) => {
    templateChoiceVersionRef.current.set(selectedProfileId, (templateChoiceVersionRef.current.get(selectedProfileId) ?? 0) + 1);
    setSelectedTemplateId(templateId);
    if (saveTemplatePreference) void saveTemplatePreference(selectedProfileId, templateId).catch(() => undefined);
  };

  const selectedProfileTemplates = templates.filter((template) => template.profileId === selectedProfileId);
  const selectedTemplate = selectedProfileTemplates.find((template) => template.id === selectedTemplateId);
  const displayedOllamaAvailable = runtimeStatus?.ollama.available ?? ollamaAvailable;
  const displayedOllamaModel = runtimeStatus?.ollama.model ?? ollamaModel ?? "Ollama";

  const refreshRuntimeStatus = () => {
    if (runtimeStatusBusy) return;
    setRuntimeStatusBusy(true); setRuntimeStatusError(null);
    void api.agentStatus(true).then((status) => {
      setRuntimeStatus(status);
      if (!status.ollama.available) setUseOllama(false);
    }).catch((caught) => setRuntimeStatusError(caught instanceof Error ? caught.message : "Runtime status could not be refreshed.")).finally(() => setRuntimeStatusBusy(false));
  };
  const selectedProfileDefaultId = profiles.find((profile) => profile.id === selectedProfileId)?.defaultTemplateId;

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [busy, error, messages]);

  return (
    <div aria-hidden={!open} aria-label="Studio agent" aria-modal={open ? "true" : undefined} className={`agent-drawer ${open ? "open" : ""}`} role={open ? "dialog" : undefined}>
      <div className="agent-header">
        <div><span><Sparkles size={16} /></span><div><strong>Studio agent</strong><small>Direct your private editing queue</small></div></div>
        <button aria-label="Close agent" className="icon-button" onClick={onClose} type="button"><X size={17} /></button>
      </div>
      <section aria-label="Active local intelligence" className="agent-runtime-shell">
        <details className="agent-runtime-status"><summary><span className="runtime-dot active" /><span><strong>Local tools ready</strong><small>{displayedOllamaAvailable ? `AI ${displayedOllamaModel}` : "AI optional"} · {runtimeStatus ? `Voice ${runtimeStatus.transcription.model}` : "Voice local"}</small></span><ChevronDown size={13} /></summary><div className="agent-runtime-details">
          <div><span className="runtime-dot active" /><div><strong>Deterministic tools active</strong><small>Clip ranking and safe operations do not use a language model.</small></div></div>
          <div><span className={`runtime-dot ${displayedOllamaAvailable ? "ready" : "offline"}`} /><div><strong>{displayedOllamaAvailable ? `Local AI ready · ${displayedOllamaModel}` : "Local AI unavailable"}</strong><small>{displayedOllamaAvailable ? "Optional command interpretation only" : runtimeStatus?.ollama.reason || "Deterministic tools remain fully available"}</small></div></div>
          {runtimeStatus && <div><span className="runtime-dot active" /><div><strong>Voice transcription · {runtimeStatus.transcription.model}</strong><small>{runtimeStatus.transcription.engine} · {runtimeStatus.transcription.devicePreference.toUpperCase()} preferred · local only</small></div></div>}
        </div></details>
        <button aria-label="Refresh active AI status" className="icon-button subtle" disabled={runtimeStatusBusy} onClick={refreshRuntimeStatus} title="Check Ollama and local model status now" type="button">{runtimeStatusBusy ? <LoaderCircle className="spin" size={13} /> : <RefreshCcw size={13} />}</button>
        {runtimeStatusError && <small className="runtime-status-error" role="status">{runtimeStatusError}</small>}
      </section>
      <div className="agent-messages" aria-live="polite">
        {!messages.length && (
          <div className="agent-empty">
            <Bot size={30} />
            <strong>What should we work on?</strong>
            <p>Type an instruction. Large or ambiguous jobs will be shown for review before they run.</p>
            <div className="agent-starter-actions">
              <button onClick={() => setText("Show my saved clips")} type="button">Show saved clips</button>
              <button onClick={() => setText(activeCandidateId ? "Show export status for this clip" : "Show export status for this page")} type="button">Export status</button>
              {selectedTemplate && <button onClick={() => setText("How many clips use the selected template?")} type="button">Selected template usage</button>}
              {sources.length > 0 && <button onClick={() => setText("Fully analyse the selected sources and make ranked clip suggestions")} type="button">Full analysis</button>}
            </div>
            <details className="agent-more-commands">
              <summary>More commands</summary>
              <div className="agent-command-groups">
                <section><h4>Clipzzz</h4><div>
                  <button onClick={() => setText("Run a local app check for this page")} type="button">Run local app check</button>
                </div></section>
                {selectedTemplate && <section><h4>Page style</h4><div>
                  <button onClick={() => setText("Show saved clips using the selected template")} type="button">Saved clips using selected template</button>
                  <button onClick={() => setText("Apply the selected template to existing clips")} type="button">Apply selected template to page clips</button>
                  <button onClick={() => setText("Customize the selected template: Impact font, pop captions, 9:16 format, centre crop")} type="button">Customize selected template</button>
                  <button onClick={() => setText("Use the selected template as the default for future clips")} type="button">Use selected template for future clips</button>
                  <button onClick={() => setText("Test the selected template through a real synthetic render")} type="button">Test selected template render</button>
                  <button onClick={() => setText("Show the saved version history for the selected template")} type="button">Selected template history</button>
                  {selectedTemplate.id !== selectedProfileDefaultId && <button onClick={() => setText("Compare the selected template with this page's default template")} type="button">Compare selected with default</button>}
                </div></section>}
                {sources.length > 0 && <section><h4>Selected sources</h4><div>
                  <button onClick={() => setText("Create only playback proxies for the selected sources")} type="button">Proxy only</button>
                  <button onClick={() => setText("Transcribe the selected sources without making clips")} type="button">Transcript only</button>
                  <button onClick={() => setText("Reprocess the selected sources into candidate suggestions using this page profile")} type="button">Reprocess selected sources for this page</button>
                </div></section>}
                {activeCandidateId && <section><h4>Current clip</h4><div>
                  <button onClick={() => setText("Explain why this clip was selected")} type="button">Explain current clip</button>
                  <button onClick={() => setText("Show this clip's saved history")} type="button">Show saved history</button>
                  <button onClick={() => setText("Have I used this clip before?")} type="button">Used before?</button>
                  <button onClick={() => setText("What changed on this clip?")} type="button">What changed?</button>
                  <button onClick={() => setText("Check export readiness for this clip")} type="button">Check export readiness</button>
                  <button onClick={() => setText("Open the export folder for this clip")} type="button">Open export folder</button>
                  {selectedTemplate && <button onClick={() => setText("Apply the selected template to this clip")} type="button">Apply selected template to current clip</button>}
                  <button onClick={() => setText("Save this clip's style as a reusable template named \"New clip style\"")} type="button">Save current clip look as template</button>
                  <button onClick={() => setText("Give this clip more setup and keep a longer reaction")} type="button">More setup + reaction</button>
                  <button onClick={() => setText("Include the previous exchange")} type="button">Suggest previous exchange</button>
                  <button onClick={() => setText("Start on hook")} type="button">Suggest hook opening</button>
                  <button onClick={() => setText("Suggest a smooth face-aware crop for this clip")} type="button">Suggest framing</button>
                  <button onClick={() => setText("Remove dead air from this clip while preserving audible reactions")} type="button">Suggest dead-air cuts</button>
                  <button onClick={() => setText("Suggest an audible reaction ending for this clip")} type="button">Suggest reaction ending</button>
                  <button onClick={() => setText("Queue a draft export of this clip")} type="button">Draft export current clip</button>
                </div></section>}
              </div>
            </details>
          </div>
        )}
        {messages.map((message) => (
          <div className={`agent-message ${message.role}`} key={message.id}>
            <span>{message.role === "agent" ? <Sparkles size={13} /> : "You"}</span>
            <p>{message.text}</p>
            {message.response?.recovered && message.response.planId && !confirmedPlanIds.has(message.response.planId) && <div className="agent-recovered-plan"><span><Clock3 size={12} /> Saved plan · nothing has run</span><button aria-label={`Dismiss recovered plan ${message.response.recoveredRequest ?? ""}`.trim()} disabled={busy} onClick={() => void dismissPlan(message.response!.planId!)} type="button"><X size={12} /> Dismiss</button></div>}
            {message.response?.jobPreview && (
              <div className="job-preview-card">
                <strong>Interpreted job</strong>
                {message.response.jobPreview.goal && <div><span>Goal</span><b>{message.response.jobPreview.goal}</b></div>}
                {message.response.jobPreview.profile && <div><span>Profile</span><b>{message.response.jobPreview.profile}</b></div>}
                {message.response.jobPreview.expectedVideos !== undefined && <div><span>Videos</span><b>{message.response.jobPreview.expectedVideos}</b></div>}
                {message.response.jobPreview.targetStage && <div><span>Stops after</span><b>{message.response.jobPreview.targetStage === "proxy" ? "Playback proxy" : message.response.jobPreview.targetStage === "transcript" ? "Word-timed transcript" : "Ranked clip suggestions"}</b></div>}
                {message.response.jobPreview.estimatedStorage && <div><span>Storage</span><b>{message.response.jobPreview.estimatedStorage}</b></div>}
                {message.response.jobPreview.output && <div><span>Output</span><b>{message.response.jobPreview.output}</b></div>}
                {message.response.jobPreview.interpretation && <div><span>Interpreted</span><b>{message.response.jobPreview.interpretation}</b></div>}
                {message.response.jobPreview.plannerProvider && <div><span>Planner</span><b>{message.response.jobPreview.plannerProvider}</b></div>}
                {message.response.jobPreview.plannerWarnings?.map((warning) => <p key={warning}>{warning}</p>)}
                {message.response.jobPreview.ambiguity && <p>{message.response.jobPreview.ambiguity}</p>}
                {message.response.requiresConfirmation && message.response.jobPreview?.ambiguity && <div className="agent-manual-step"><CircleDashed size={13} /> Select authorised local sources below, then submit the request again.</div>}
                {message.response.requiresConfirmation && message.response.planId && !message.response.candidateReprocessing && !message.response.jobPreview?.ambiguity && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm and start batch</button>}
              </div>
            )}
            {message.response?.candidateReprocessing && (
              <div className={`agent-candidate-reprocess ${message.response.candidateReprocessing.phase}`}>
                <header><span>{message.response.candidateReprocessing.phase === "applied" ? <ShieldCheck size={14} /> : <Layers3 size={14} />}</span><div><small>{message.response.candidateReprocessing.phase === "applied" ? "Candidates reprocessed" : "Candidate reprocessing preview"}</small><strong>{message.response.candidateReprocessing.profileName}</strong><b>Future edit style · {message.response.candidateReprocessing.defaultTemplateName}</b></div></header>
                <div className="agent-reprocess-counts"><div><span>Suggested</span><strong>{message.response.candidateReprocessing.proposedCount}</strong></div><div><span>New</span><strong>{message.response.candidateReprocessing.newCount}</strong></div><div><span>Already there</span><strong>{message.response.candidateReprocessing.existingCount}</strong></div></div>
                <div className="agent-reprocess-sources">{message.response.candidateReprocessing.sources.map((source) => <div key={source.sourceId}><span>{source.filename}</span><strong>{source.newCount} new · {source.existingCount} existing</strong></div>)}</div>
                <p><ShieldCheck size={12} /> Reuses saved local transcripts. Existing candidates, edits, decisions, exports, jobs, templates and the page default stay unchanged.</p>
                {message.response.candidateReprocessing.phase === "preview" && message.response.candidateReprocessing.newCount > 0 && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm candidate reprocessing</button>}
                {message.response.candidateReprocessing.phase === "preview" && message.response.candidateReprocessing.newCount === 0 && <footer><Check size={12} /> All matching suggestions already exist · nothing changed</footer>}
                {message.response.candidateReprocessing.phase === "applied" && <footer><Check size={12} /> New suggestions are waiting in this page's Clips queue</footer>}
              </div>
            )}
            {message.response?.templateRollout && (
              <div className={`agent-template-rollout ${message.response.templateRollout.phase}`}>
                <header><span>{message.response.templateRollout.phase === "applied" ? <ShieldCheck size={14} /> : <Layers3 size={14} />}</span><div><small>{message.response.templateRollout.phase === "applied" ? (message.response.templateRollout.scope === "current_clip" ? "Template applied to clip" : "Template applied") : (message.response.templateRollout.scope === "current_clip" ? "Current clip template preview" : "Template rollout preview")}</small><strong>{message.response.templateRollout.template.name}</strong>{message.response.templateRollout.candidateTitle && <b>{message.response.templateRollout.candidateTitle}</b>}{!message.response.templateRollout.candidateTitle && message.response.templateRollout.profileName && <b>{message.response.templateRollout.profileName}</b>}</div></header>
                <div className="agent-template-counts">
                  {message.response.templateRollout.statuses.map((status) => <div key={status}><span>{status === "reviewing" ? "Reviewing" : status[0].toUpperCase() + status.slice(1)}</span><strong>{message.response!.templateRollout!.statusCounts[status] ?? 0}</strong></div>)}
                </div>
                {message.response.templateRollout.phase === "preview" ? <>
                  <div className="agent-template-impact"><span>Changes</span><p>{message.response.templateRollout.changes.map((item) => TEMPLATE_CHANGE_LABELS[item] ?? item).join(" · ")}</p></div>
                  <div className="agent-template-impact preserve"><span>Keeps</span><p>{message.response.templateRollout.preserves.map((item) => TEMPLATE_PRESERVE_LABELS[item] ?? item).join(" · ")}</p></div>
                  {message.response.templateRollout.approvedReturnToReview > 0 && <div className="agent-template-warning">These legacy-status clips will stay in the clip library after the edit.</div>}
                  {!message.response.requiresConfirmation && message.response.templateRollout.candidateCount > 0 && message.response.templateRollout.candidateCount === message.response.templateRollout.alreadyApplied && <footer><Check size={12} /> Already matches this template · no revision created</footer>}
                  {message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> {message.response.templateRollout.scope === "current_clip" ? "Confirm and apply to clip" : "Confirm and apply template"}</button>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <div className="agent-template-result"><div><span>Updated</span><strong>{message.response.templateRollout.updated ?? 0}</strong></div><div><span>Unchanged</span><strong>{message.response.templateRollout.unchanged ?? 0}</strong></div></div>}
              </div>
            )}
            {message.response?.templateDefaultChange && (
              <div className={`agent-template-default ${message.response.templateDefaultChange.phase}`}>
                <header><span><Layers3 size={14} /></span><div><small>{message.response.templateDefaultChange.phase === "applied" ? "Page default updated" : "Future clip default preview"}</small><strong>{message.response.templateDefaultChange.profileName}</strong></div></header>
                <div className="agent-template-default-compare"><div><span>Current default</span><strong>{message.response.templateDefaultChange.previousTemplate?.name ?? "None"}</strong></div><ArrowRight size={14} /><div><span>Future default</span><strong>{message.response.templateDefaultChange.template.name}</strong></div></div>
                <p><ShieldCheck size={12} /> Existing clips, timelines and exports stay unchanged.</p>
                {message.response.templateDefaultChange.phase === "preview" && message.response.templateDefaultChange.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm future clip default</button>}
                {message.response.templateDefaultChange.phase === "preview" && !message.response.templateDefaultChange.changed && <footer><Check size={12} /> Already the default · no settings changed</footer>}
                {message.response.templateDefaultChange.phase === "applied" && <footer><Check size={12} /> New clips will inherit this template</footer>}
                {message.response.planId && confirmedPlanIds.has(message.response.planId) && message.response.templateDefaultChange.phase === "preview" && <footer><Check size={12} /> Confirmed</footer>}
              </div>
            )}
            {message.response?.templateUpdate && (
              <div className={`agent-template-update ${message.response.templateUpdate.phase}`}>
                <header><span><SlidersHorizontal size={14} /></span><div><small>{message.response.templateUpdate.phase === "applied" ? "Reusable template saved" : "Template settings preview"}</small><strong>{message.response.templateUpdate.template.name}</strong><b>{message.response.templateUpdate.profileName}</b></div></header>
                {message.response.templateUpdate.changes.length ? <div className="agent-template-setting-list">{message.response.templateUpdate.changes.map((change) => <article key={change.key}><strong>{change.label}</strong><div><span>{change.before}</span><ArrowRight size={12} /><span>{change.after}</span></div></article>)}</div> : <p className="agent-template-update-empty">This template already has the requested settings.</p>}
                <p className="agent-template-update-safety"><ShieldCheck size={12} /> Existing clips, timelines and exports stay unchanged.</p>
                {message.response.templateUpdate.phase === "preview" && message.response.templateUpdate.isDefault && message.response.templateUpdate.changed && <p className="agent-template-update-effect">New clips on this page will inherit these settings after confirmation.</p>}
                {message.response.templateUpdate.phase === "preview" && !message.response.templateUpdate.isDefault && message.response.templateUpdate.changed && <p className="agent-template-update-effect">The page default stays unchanged; this saved style updates only when explicitly selected.</p>}
                {message.response.templateUpdate.phase === "preview" && message.response.templateUpdate.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm template changes</button>}
                {message.response.templateUpdate.phase === "preview" && !message.response.templateUpdate.changed && <footer><Check size={12} /> Already matches · no version created</footer>}
                {message.response.templateUpdate.phase === "applied" && <footer><Check size={12} /> Saved as template version {message.response.templateUpdate.createdRevision}</footer>}
              </div>
            )}
            {message.response?.templateCapture && (
              <div className={`agent-template-capture ${message.response.templateCapture.phase}`}>
                <header><span><BookmarkPlus size={14} /></span><div><small>{message.response.templateCapture.phase === "created" ? "Reusable template created" : "Clip look capture preview"}</small><strong>{message.response.templateCapture.name}</strong><b>{message.response.templateCapture.candidateTitle} · version {message.response.templateCapture.sourceRevision}</b></div></header>
                <div className="agent-template-capture-settings">{message.response.templateCapture.settings.map((setting) => <div key={setting.key}><span>{setting.label}</span><strong>{setting.value}</strong></div>)}</div>
                <p><ShieldCheck size={12} /> Captures presentation and export defaults only. The clip, exports and page default stay unchanged.</p>
                {message.response.templateCapture.matchedTemplate && <footer><Check size={12} /> Already saved as {message.response.templateCapture.matchedTemplate.name} · no duplicate created</footer>}
                {message.response.templateCapture.phase === "preview" && message.response.templateCapture.willCreate && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm and create template</button>}
                {message.response.templateCapture.phase === "created" && <footer><Check size={12} /> Independent template version {message.response.templateCapture.createdRevision} · available in Page Setup</footer>}
              </div>
            )}
            {message.response?.clipAdjustment && (
              <div className={`agent-clip-adjustment ${message.response.clipAdjustment.phase}`}>
                <header><span>{message.response.clipAdjustment.phase === "applied" ? <Check size={14} /> : <Clock3 size={14} />}</span><div><small>{message.response.clipAdjustment.phase === "applied" ? "Timing updated" : "Timing preview"}</small><strong>{message.response.clipAdjustment.candidateTitle}</strong>{message.response.clipAdjustment.profileName && <b>{message.response.clipAdjustment.profileName}</b>}</div></header>
                <div className="agent-timing-compare"><div><span>Before</span><strong>{message.response.clipAdjustment.before.duration.toFixed(1)}s</strong><small>{adjustmentTime(message.response.clipAdjustment.before.start)}–{adjustmentTime(message.response.clipAdjustment.before.end)}</small></div><ArrowRight size={14} /><div><span>After</span><strong>{message.response.clipAdjustment.after.duration.toFixed(1)}s</strong><small>{adjustmentTime(message.response.clipAdjustment.after.start)}–{adjustmentTime(message.response.clipAdjustment.after.end)}</small></div></div>
                <div className="agent-timing-additions">{message.response.clipAdjustment.setupAddedSeconds > 0 && <span>+{message.response.clipAdjustment.setupAddedSeconds.toFixed(1)}s setup</span>}{message.response.clipAdjustment.reactionAddedSeconds > 0 && <span>+{message.response.clipAdjustment.reactionAddedSeconds.toFixed(1)}s reaction</span>}</div>
                {message.response.clipAdjustment.sourceBoundaryLimited && <p className="agent-timing-note">Adjusted to the available source boundary.</p>}
                {message.response.clipAdjustment.returnsToReview && message.response.clipAdjustment.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.clipAdjustment.phase === "preview" ? <>
                  <p className="agent-timing-preserves">Keeps captions, line breaks, crop, cuts, volume, layout, template and export defaults.</p>
                  {message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm clip adjustment</button>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.clipAdjustment.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.cropSuggestion && (
              <div className={`agent-crop-suggestion ${message.response.cropSuggestion.phase}`}>
                <header><span>{message.response.cropSuggestion.phase === "applied" ? <Check size={14} /> : <ScanFace size={14} />}</span><div><small>{message.response.cropSuggestion.phase === "applied" ? "Framing revision saved" : "Local framing preview"}</small><strong>{message.response.cropSuggestion.candidateTitle}</strong>{message.response.cropSuggestion.profileName && <b>{message.response.cropSuggestion.profileName} · {message.response.cropSuggestion.mediaKind === "proxy" ? "proxy analysed" : "original analysed"}</b>}</div></header>
                <div className="agent-crop-stats"><div><span>Face coverage</span><strong>{Math.round(message.response.cropSuggestion.faceCoverage * 100)}%</strong></div><div><span>Keyframes</span><strong>{message.response.cropSuggestion.keyframeCount}</strong></div><div><span>Scene changes</span><strong>{message.response.cropSuggestion.sceneChanges}</strong></div></div>
                <p className="agent-crop-evidence">{message.response.cropSuggestion.faceSamples}/{message.response.cropSuggestion.sampleCount} samples contained a frontal face · {message.response.cropSuggestion.confidence ?? "low"} confidence</p>
                {message.response.cropSuggestion.sceneMarkers.length > 0 && <p className="agent-crop-evidence agent-crop-markers"><Clock3 size={12} /><span>Sampled camera cuts · {message.response.cropSuggestion.sceneMarkers.slice(0, 6).map((marker) => adjustmentTime(marker.time)).join(" · ")}{message.response.cropSuggestion.sceneMarkers.length > 6 ? ` · +${message.response.cropSuggestion.sceneMarkers.length - 6} more` : ""}</span></p>}
                {message.response.cropSuggestion.warnings.map((warning) => <p className="agent-crop-warning" key={warning}>{warning}</p>)}
                {message.response.cropSuggestion.replacesExistingKeyframes && message.response.cropSuggestion.phase === "preview" && <p className="agent-template-warning">This confirmed path will replace {message.response.cropSuggestion.existingKeyframeCount} existing crop keyframe{message.response.cropSuggestion.existingKeyframeCount === 1 ? "" : "s"}. Your other edits stay unchanged.</p>}
                {message.response.cropSuggestion.returnsToReview && message.response.cropSuggestion.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.cropSuggestion.phase === "preview" ? <>
                  <p className="agent-crop-preserves"><ShieldCheck size={12} /> Read-only analysis so far · trim, captions, base crop, cuts, audio, template and export defaults stay unchanged.</p>
                  {message.response.cropSuggestion.usable && message.response.cropSuggestion.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm suggested framing</button>}
                  {!message.response.cropSuggestion.usable && <footer><ShieldCheck size={12} /> No reliable path offered · no timeline changed</footer>}
                  {message.response.cropSuggestion.usable && !message.response.cropSuggestion.changed && <footer><Check size={12} /> Already matches · no revision created</footer>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.cropSuggestion.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.deadAirSuggestion && (
              <div className={`agent-crop-suggestion agent-dead-air ${message.response.deadAirSuggestion.phase}`}>
                <header><span>{message.response.deadAirSuggestion.phase === "applied" ? <Check size={14} /> : <Scissors size={14} />}</span><div><small>{message.response.deadAirSuggestion.phase === "applied" ? "Pause revision saved" : "Local silence preview"}</small><strong>{message.response.deadAirSuggestion.candidateTitle}</strong>{message.response.deadAirSuggestion.profileName && <b>{message.response.deadAirSuggestion.profileName} · timed words + local waveform</b>}</div></header>
                <div className="agent-crop-stats"><div><span>New cuts</span><strong>{message.response.deadAirSuggestion.newCutCount}</strong></div><div><span>Time saved</span><strong>{message.response.deadAirSuggestion.removedSeconds.toFixed(1)}s</strong></div><div><span>New length</span><strong>{message.response.deadAirSuggestion.durationAfter.toFixed(1)}s</strong></div></div>
                <p className="agent-crop-evidence">Checked {message.response.deadAirSuggestion.examinedGapCount} timed gap{message.response.deadAirSuggestion.examinedGapCount === 1 ? "" : "s"} · preserved {message.response.deadAirSuggestion.audibleGapCount} audible gap{message.response.deadAirSuggestion.audibleGapCount === 1 ? "" : "s"}</p>
                {message.response.deadAirSuggestion.warnings.map((warning) => <p className="agent-crop-warning" key={warning}>{warning}</p>)}
                {message.response.deadAirSuggestion.existingCutCount > 0 && message.response.deadAirSuggestion.phase === "preview" && <p className="agent-template-warning">Keeps {message.response.deadAirSuggestion.existingCutCount} existing cut{message.response.deadAirSuggestion.existingCutCount === 1 ? "" : "s"} and adds only the verified silent ranges.</p>}
                {message.response.deadAirSuggestion.returnsToReview && message.response.deadAirSuggestion.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.deadAirSuggestion.phase === "preview" ? <>
                  <p className="agent-crop-preserves"><ShieldCheck size={12} /> Read-only analysis so far · trim, captions, framing, existing cuts, audio, template and export defaults stay unchanged.</p>
                  {message.response.deadAirSuggestion.usable && message.response.deadAirSuggestion.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm dead-air cuts</button>}
                  {!message.response.deadAirSuggestion.usable && <footer><ShieldCheck size={12} /> No reliable cuts offered · no timeline changed</footer>}
                  {message.response.deadAirSuggestion.usable && !message.response.deadAirSuggestion.changed && <footer><Check size={12} /> No additional dead air · no revision created</footer>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.deadAirSuggestion.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.reactionTailSuggestion && (
              <div className={`agent-crop-suggestion agent-reaction-tail ${message.response.reactionTailSuggestion.phase}`}>
                <header><span>{message.response.reactionTailSuggestion.phase === "applied" ? <Check size={14} /> : <Volume2 size={14} />}</span><div><small>{message.response.reactionTailSuggestion.phase === "applied" ? "Ending revision saved" : "Audible ending preview"}</small><strong>{message.response.reactionTailSuggestion.candidateTitle}</strong>{message.response.reactionTailSuggestion.profileName && <b>{message.response.reactionTailSuggestion.profileName} · local waveform + timed speech boundary</b>}</div></header>
                <div className="agent-crop-stats"><div><span>Extend</span><strong>+{message.response.reactionTailSuggestion.extensionSeconds.toFixed(1)}s</strong></div><div><span>Audible evidence</span><strong>{message.response.reactionTailSuggestion.audibleSeconds.toFixed(1)}s</strong></div><div><span>New end</span><strong>{adjustmentTime(message.response.reactionTailSuggestion.proposedEnd)}</strong></div></div>
                <p className="agent-crop-evidence">Inspected {message.response.reactionTailSuggestion.inspectedSeconds.toFixed(1)}s after the current ending{message.response.reactionTailSuggestion.nextSpeechSeconds !== undefined ? ` · next timed speech in ${message.response.reactionTailSuggestion.nextSpeechSeconds.toFixed(1)}s` : " · no next timed word in range"}</p>
                {message.response.reactionTailSuggestion.warnings.map((warning) => <p className="agent-crop-warning" key={warning}>{warning}</p>)}
                {message.response.reactionTailSuggestion.returnsToReview && message.response.reactionTailSuggestion.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.reactionTailSuggestion.phase === "preview" ? <>
                  <p className="agent-crop-preserves"><ShieldCheck size={12} /> Read-only analysis so far · start, captions, framing, cuts, audio level, template and export defaults stay unchanged.</p>
                  {message.response.reactionTailSuggestion.usable && message.response.reactionTailSuggestion.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm reaction ending</button>}
                  {!message.response.reactionTailSuggestion.changed && <footer><Check size={12} /> No safe immediate tail found · no revision created</footer>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.reactionTailSuggestion.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.setupSuggestion && (
              <div className={`agent-crop-suggestion agent-setup-suggestion ${message.response.setupSuggestion.phase}`}>
                <header><span>{message.response.setupSuggestion.phase === "applied" ? <Check size={14} /> : <MessageSquareMore size={14} />}</span><div><small>{message.response.setupSuggestion.phase === "applied" ? "Setup revision saved" : "Previous exchange preview"}</small><strong>{message.response.setupSuggestion.candidateTitle}</strong>{message.response.setupSuggestion.profileName && <b>{message.response.setupSuggestion.profileName} · saved transcript boundary</b>}</div></header>
                <div className="agent-crop-stats"><div><span>Add setup</span><strong>+{message.response.setupSuggestion.extensionSeconds.toFixed(1)}s</strong></div><div><span>Saved words</span><strong>{message.response.setupSuggestion.addedWordCount}</strong></div><div><span>New start</span><strong>{adjustmentTime(message.response.setupSuggestion.proposedStart)}</strong></div></div>
                {message.response.setupSuggestion.excerpt && <blockquote className="agent-crop-evidence">{message.response.setupSuggestion.speaker && <strong>{message.response.setupSuggestion.speaker}: </strong>}“{message.response.setupSuggestion.excerpt}”</blockquote>}
                {message.response.setupSuggestion.warnings.map((warning) => <p className="agent-crop-warning" key={warning}>{warning}</p>)}
                {message.response.setupSuggestion.returnsToReview && message.response.setupSuggestion.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.setupSuggestion.phase === "preview" ? <>
                  <p className="agent-crop-preserves"><ShieldCheck size={12} /> Read-only analysis so far · end, caption corrections, framing, cuts, audio, template and export defaults stay unchanged.</p>
                  {message.response.setupSuggestion.usable && message.response.setupSuggestion.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm previous exchange</button>}
                  {!message.response.setupSuggestion.changed && <footer><Check size={12} /> No safe nearby segment found · no revision created</footer>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.setupSuggestion.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.hookSuggestion && (
              <div className={`agent-crop-suggestion agent-hook-suggestion ${message.response.hookSuggestion.phase}`}>
                <header><span>{message.response.hookSuggestion.phase === "applied" ? <Check size={14} /> : <Sparkles size={14} />}</span><div><small>{message.response.hookSuggestion.phase === "applied" ? "Hook revision saved" : "Transcript hook preview"}</small><strong>{message.response.hookSuggestion.candidateTitle}</strong>{message.response.hookSuggestion.profileName && <b>{message.response.hookSuggestion.profileName} · deterministic transcript cues</b>}</div></header>
                <div className="agent-crop-stats"><div><span>Trim opening</span><strong>{message.response.hookSuggestion.trimmedSeconds.toFixed(1)}s</strong></div><div><span>Remove words</span><strong>{message.response.hookSuggestion.removedWordCount}</strong></div><div><span>Cue score</span><strong>{message.response.hookSuggestion.currentHookScore} → {message.response.hookSuggestion.proposedHookScore}</strong></div></div>
                {message.response.hookSuggestion.excerpt && <blockquote className="agent-crop-evidence">{message.response.hookSuggestion.speaker && <strong>{message.response.hookSuggestion.speaker}: </strong>}“{message.response.hookSuggestion.excerpt}”</blockquote>}
                {message.response.hookSuggestion.proposedReasons.length > 0 && <p className="agent-crop-evidence">Matched cues: {message.response.hookSuggestion.proposedReasons.join(" · ")}</p>}
                {message.response.hookSuggestion.warnings.map((warning) => <p className="agent-crop-warning" key={warning}>{warning}</p>)}
                {message.response.hookSuggestion.returnsToReview && message.response.hookSuggestion.phase === "preview" && <p className="agent-template-warning">This legacy-status clip will stay in the library. Its existing export is not changed.</p>}
                {message.response.hookSuggestion.phase === "preview" ? <>
                  <p className="agent-crop-preserves"><ShieldCheck size={12} /> Read-only cue comparison so far · end, caption corrections, framing, cuts, audio, template and export defaults stay unchanged. This recognizes literal transcript patterns, not whether a joke is funny.</p>
                  {message.response.hookSuggestion.usable && message.response.hookSuggestion.changed && message.response.requiresConfirmation && message.response.planId && onConfirmPlan && !confirmedPlanIds.has(message.response.planId) && <button className="agent-confirm-plan" disabled={busy} onClick={() => void confirmPlan(message.response!.planId!)} type="button"><Check size={13} /> Confirm hook opening</button>}
                  {!message.response.hookSuggestion.changed && <footer><Check size={12} /> No clearly stronger nearby opening found · no revision created</footer>}
                  {message.response.planId && confirmedPlanIds.has(message.response.planId) && <footer><Check size={12} /> Confirmed</footer>}
                </> : <footer><ShieldCheck size={12} /> Reversible revision {message.response.hookSuggestion.revision ?? "saved"} · clip stays in library</footer>}
              </div>
            )}
            {message.response?.reviewQueue && message.response.reviewQueue.length > 0 && <AgentReviewResults clips={message.response.reviewQueue} passageCount={message.response.reviewQueuePassageCount} />}
            {message.response?.reviewQueue && message.response.reviewQueue.length === 0 && <div className="agent-readonly-note"><Check size={13} /> This page has no saved clips yet.</div>}
            {message.response?.templateUsage && <div className="agent-template-usage"><header><span><Layers3 size={14} /></span><div><small>Current template usage</small><strong>{message.response.templateUsage.profile.name}</strong><b>{message.response.templateUsage.totals.candidateCount} clip{message.response.templateUsage.totals.candidateCount === 1 ? "" : "s"} on this page</b></div></header><div>{message.response.templateUsage.templates.map((item) => <article key={item.templateId}><div><strong>{item.name}</strong><span>{item.archived ? "Archived" : item.isDefault ? "Default" : "Saved template"}</span></div><b>{item.effectiveClipCount}</b><small>{item.savedTimelineCount} saved · {item.assignedOnlyCount} assigned, not opened · {item.statusCounts.exported} exported</small></article>)}</div>{message.response.templateUsage.totals.unassignedCount > 0 && <p>{message.response.templateUsage.totals.unassignedCount} legacy clip{message.response.templateUsage.totals.unassignedCount === 1 ? " has" : "s have"} no stored template reference.</p>}<footer><ShieldCheck size={12} /> Read-only current references · no template, clip or export changed</footer></div>}
            {message.response?.templateComparison && <div className="agent-template-comparison"><header><span><Layers3 size={14} /></span><div><small>Saved template comparison</small><strong>{message.response.templateComparison.left.name}</strong><b>Compared with page default · {message.response.templateComparison.right.name}</b></div></header>{message.response.templateComparison.same ? <p>These saved templates have identical reusable settings.</p> : <div>{message.response.templateComparison.changes.map((change) => <article key={change.key}><strong>{change.label}</strong><div><span>{change.left}</span><ArrowRight size={11} /><span>{change.right}</span></div></article>)}</div>}<footer><ShieldCheck size={12} /> Read-only saved values · no template, default, clip or export changed</footer></div>}
            {message.response?.templateHistory && <div className="agent-template-history"><header><span><Clock3 size={14} /></span><div><small>Immutable template history</small><strong>{message.response.templateHistory.templateName}</strong><b>{message.response.templateHistory.profileName} · {message.response.templateHistory.count} saved version{message.response.templateHistory.count === 1 ? "" : "s"}</b></div></header><div>{message.response.templateHistory.versions.slice(0, 8).map((version) => <article className={version.isCurrent ? "current" : ""} key={version.id}><div><strong>Version {version.revision}</strong>{version.isCurrent && <span>Current</span>}</div><b>{version.actor === "human_ui" ? "Saved by you" : version.actor === "agent" ? "Agent version" : "System snapshot"} · {version.createdAt}</b><p>{version.reason}</p><small>{version.changes.join(" · ")}</small></article>)}</div>{message.response.templateHistory.count > 8 && <p>Showing the newest 8 versions. Open Page Setup for the complete restore workflow.</p>}<footer><ShieldCheck size={12} /> Read-only history · restoring remains a separate confirmed Page Setup action</footer></div>}
            {message.response?.templateVerification && <div className="agent-template-verification"><img alt={`Synthetic render verification for ${message.response.templateVerification.templateName}`} src={api.templateVerificationFrameUrl(message.response.templateVerification.templateId, message.response.templateVerification.fingerprint)} /><div><header><span><Check size={14} /></span><div><small>Real template render passed</small><strong>{message.response.templateVerification.templateName}</strong><b>{message.response.templateVerification.presentation.width}×{message.response.templateVerification.presentation.height} · {message.response.templateVerification.presentation.videoCodec.toUpperCase()} / {message.response.templateVerification.presentation.audioCodec.toUpperCase()}</b></div></header><div className="agent-template-verification-checks">{message.response.templateVerification.checks.map((check) => <span key={check.key}><Check size={10} /> {check.label}</span>)}</div><footer><ShieldCheck size={11} /> Managed synthetic media only · no personal media or project record used or changed{message.response.templateVerification.cached ? " · cached evidence reused" : ""}</footer></div></div>}
            {message.response?.candidateExplanation && <div className="agent-explanation-card"><header><div><strong>{message.response.candidateExplanation.title}</strong><small>{message.response.candidateExplanation.sourceName}</small></div><b>{message.response.candidateExplanation.overallScore}</b></header><div className="agent-score-strip">{Object.entries(message.response.candidateExplanation.scores).filter(([, value]) => value !== undefined).map(([key, value]) => <span key={key}><small>{key}</small><strong>{value}</strong></span>)}</div><p>{message.response.candidateExplanation.rationale}</p>{message.response.candidateExplanation.warnings.map((warning) => <small className="agent-explanation-warning" key={warning}>{warning}</small>)}<footer><Check size={12} /> Read-only evidence · no changes applied</footer></div>}
            {message.response?.reviewHistory && <div className={`agent-review-history ${message.response.reviewHistory.latestDecision?.decision ?? "none"}`}><header><span><ShieldCheck size={14} /></span><div><small>Legacy clip history</small><strong>{message.response.reviewHistory.candidateTitle}</strong><b>{message.response.reviewHistory.sourceName} · {message.response.reviewHistory.profileName}</b></div></header>{message.response.reviewHistory.latestDecision ? <><div className="agent-review-latest"><span>{reviewDecisionLabel(message.response.reviewHistory.latestDecision.decision)}</span><strong>{message.response.reviewHistory.latestDecision.reason ?? "No reason recorded"}</strong><small>{message.response.reviewHistory.latestDecision.actor === "human_ui" ? "Saved decision" : "Recorded agent action"}{reviewTime(message.response.reviewHistory.latestDecision.timeSpentMs) ? ` · ${reviewTime(message.response.reviewHistory.latestDecision.timeSpentMs)}` : ""} · {message.response.reviewHistory.latestDecision.createdAt}</small></div>{message.response.reviewHistory.decisions.length > 1 && <div className="agent-review-history-list">{message.response.reviewHistory.decisions.slice(1, 5).map((decision) => <div key={decision.id}><span>{reviewDecisionLabel(decision.decision)}</span><strong>{decision.reason ?? "No reason"}</strong><small>{decision.createdAt}</small></div>)}</div>}</> : <p>No legacy decision was recorded for this clip.</p>}<footer><ShieldCheck size={12} /> Read-only legacy history · current clips need no decision</footer></div>}
            {message.response?.priorUse && <div className="agent-prior-use"><header><span><Layers3 size={14} /></span><div><small>Prior-use check</small><strong>{message.response.priorUse.candidateTitle}</strong><b>{message.response.priorUse.count ? `${message.response.priorUse.count} strong cross-source match${message.response.priorUse.count === 1 ? "" : "es"}` : "No strong match found"}</b></div></header>{message.response.priorUse.matches.length ? <div>{message.response.priorUse.matches.map((match) => <article key={match.candidateId}><div><strong>{match.title}</strong><span>{match.similarity}%</span></div><small>{match.sourceName} · {match.matchBasis === "already_used" ? "Marked as already used" : match.matchBasis === "exported" ? "Exported" : "Previously selected"}</small></article>)}</div> : <p>No result is not proof that the material is unique.</p>}<footer><ShieldCheck size={12} /> Read-only transcript evidence · no automatic hiding</footer></div>}
            {message.response?.systemReadiness && <div className={`agent-system-readiness ${message.response.systemReadiness.overall}`}><header><span>{message.response.systemReadiness.overall === "ready" ? <Check size={14} /> : message.response.systemReadiness.overall === "attention" ? <CircleDashed size={14} /> : <X size={14} />}</span><div><small>Local app check</small><strong>Clipzzz local systems</strong><b>{message.response.systemReadiness.overall === "ready" ? "Required systems ready" : message.response.systemReadiness.overall === "attention" ? `Ready · ${message.response.systemReadiness.attentionCount} item${message.response.systemReadiness.attentionCount === 1 ? " needs" : "s need"} attention` : `${message.response.systemReadiness.blockedCount} blocking problem${message.response.systemReadiness.blockedCount === 1 ? "" : "s"}`}</b></div></header><details className="agent-system-readiness-details"><summary>Review {message.response.systemReadiness.checks.length} checks · {message.response.systemReadiness.blockedCount} blocked · {message.response.systemReadiness.attentionCount} attention · {message.response.systemReadiness.optionalCount} optional</summary><div className="agent-system-readiness-checks">{message.response.systemReadiness.checks.map((check) => <article className={check.status} key={check.key}><span>{check.status === "ready" ? <Check size={11} /> : check.status === "attention" ? <CircleDashed size={11} /> : check.status === "blocked" ? <X size={11} /> : <Sparkles size={11} />}</span><div><strong>{check.label}</strong><small>{check.detail}</small></div></article>)}</div></details><footer><ShieldCheck size={12} /> Read-only diagnostics · no repair, install, download, job, or project write</footer></div>}
            {message.response?.exportReadiness && <div className={`agent-export-readiness ${message.response.exportReadiness.finalReady ? "ready" : message.response.exportReadiness.draftReady ? "draft" : "blocked"}`}><header><span>{message.response.exportReadiness.finalReady ? <Check size={14} /> : message.response.exportReadiness.draftReady ? <CircleDashed size={14} /> : <X size={14} />}</span><div><small>Export preflight</small><strong>{message.response.exportReadiness.candidateTitle}</strong><b>{message.response.exportReadiness.finalReady ? "Ready for final export" : message.response.exportReadiness.draftReady ? "Preview render ready" : `${message.response.exportReadiness.blockedCount} blocking prerequisite${message.response.exportReadiness.blockedCount === 1 ? "" : "s"}`}</b></div></header><details className="agent-export-readiness-details"><summary>Review {message.response.exportReadiness.checks.length} checks · {message.response.exportReadiness.blockedCount} blocked · {message.response.exportReadiness.attentionCount} need attention</summary><div className="agent-export-readiness-checks">{message.response.exportReadiness.checks.map((check) => <article className={check.status} key={check.key}><span>{check.status === "ready" ? <Check size={11} /> : check.status === "attention" ? <CircleDashed size={11} /> : <X size={11} />}</span><div><strong>{check.label}</strong><small>{check.detail}</small></div></article>)}</div></details><footer><ShieldCheck size={12} /> Read-only preflight · no timeline, export, job, or file created</footer></div>}
            {message.response?.exportStatus && <div className="agent-export-status"><header><span><FolderOpen size={14} /></span><div><small>{message.response.exportStatus.folderOpened ? "Export folder opened" : "Export status"}</small><strong>{message.response.exportStatus.candidateId ? "Current clip" : message.response.exportStatus.profileName}</strong><b>{message.response.exportStatus.count} matching export{message.response.exportStatus.count === 1 ? "" : "s"}</b></div></header>{message.response.exportStatus.exports.length ? <div className="agent-export-list">{message.response.exportStatus.exports.map((item) => <article key={item.exportId ?? item.id}><div><strong>{item.candidateTitle ?? item.label}</strong><span>{item.isDraft ? "Draft" : "Final"} · {item.status}</span></div><b>{Math.round(item.progress)}%</b>{exportedStyleLabel(item) && <small className="agent-export-style"><Captions size={10} /> {exportedStyleLabel(item)}</small>}{item.outputPath && <small title={item.outputPath}>{item.outputPath}</small>}</article>)}</div> : <p>No exports match this page or clip yet.</p>}<footer><ShieldCheck size={12} /> {message.response.exportStatus.folderOpened ? "Opened the validated local folder · no state changed" : "Read-only status · style comes from the queued export snapshot or immutable timeline · nothing changed"}</footer></div>}
            {message.response?.versionComparison && <div className="agent-version-comparison"><header><span><Clock3 size={14} /></span><div><small>Saved version comparison</small><strong>{message.response.versionComparison.candidateTitle}</strong>{message.response.versionComparison.fromVersion && message.response.versionComparison.toVersion && <b>Version {message.response.versionComparison.fromVersion.revision} → {message.response.versionComparison.toVersion.revision}</b>}</div></header>{message.response.versionComparison.changes.length ? <div className="agent-version-changes">{message.response.versionComparison.changes.map((change) => <article key={change.kind}><strong>{change.label}</strong><div><span>{change.before}</span><ArrowRight size={12} /><span>{change.after}</span></div>{change.details.length > 0 && <p>{change.details.join(" · ")}</p>}</article>)}</div> : <p className="agent-version-empty">{message.response.versionComparison.revisionCount ? "These selected versions are identical." : "No saved timeline versions yet."}</p>}<footer><ShieldCheck size={12} /> Read-only history · no timeline, job or export changed</footer></div>}
            {message.response?.job && message.response.draftOnly && <div className="agent-job-result"><header><Check size={13} /><strong>Draft queued</strong><span>{message.response.job.status}</span></header><b>{message.response.job.label}</b><p>Open Activity to follow its progress.</p><footer>Preview render only · final export not queued</footer></div>}
          </div>
        ))}
        {busy && <div className="agent-thinking"><LoaderCircle className="spin" size={15} /> Interpreting request…</div>}
        {error && <div className="agent-error">{error}</div>}
        <div aria-hidden="true" className="agent-message-end" ref={messagesEndRef} />
      </div>
      <form className="agent-composer" onSubmit={submit}>
        {(profiles.length > 0 || selectedProfileTemplates.length > 0 || sources.length > 0) && <div className="agent-job-context">
          {profiles.length > 0 && <label><span>Page</span><select aria-label="Agent page profile" onChange={(event) => setSelectedProfileId(event.target.value)} value={selectedProfileId}>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>}
          {selectedProfileTemplates.length > 0 && <label><span>Brand template</span><select aria-label="Agent clip template" onChange={(event) => chooseTemplate(event.target.value)} value={selectedTemplateId}>{selectedProfileTemplates.map((template) => <option key={template.id} value={template.id}>{template.name}{profiles.find((profile) => profile.id === selectedProfileId)?.defaultTemplateId === template.id ? " · Default" : ""}</option>)}</select><small className="agent-template-context-copy"><span>{selectedTemplate ? `Typed and voice style requests use ${selectedTemplate.name}` : "Choose a brand template before making clips"}</span>{selectedTemplate && templateRenderReadiness !== "checking" && <span className={`agent-template-readiness ${templateRenderReadiness}`}>{templateRenderReadiness === "verified" ? <Check size={9} /> : templateRenderReadiness === "needed" ? <CircleDashed size={9} /> : <RefreshCcw size={9} />}{templateRenderReadiness === "verified" ? "Real render checked" : templateRenderReadiness === "needed" ? "Render check needed" : "Render status unavailable"}</span>}</small></label>}
          {sources.length > 0 && <details className="agent-source-picker"><summary>Sources <span>{selectedSourceIds.length ? `${selectedSourceIds.length} selected` : "Choose"}</span></summary><fieldset><legend>Authorised local sources</legend>{sources.map((source) => <label key={source.id}><input checked={selectedSourceIds.includes(source.id)} onChange={(event) => setSelectedSourceIds((current) => event.target.checked ? [...current, source.id] : current.filter((id) => id !== source.id))} type="checkbox" /><span>{source.name}</span></label>)}</fieldset></details>}
        </div>}
        <textarea aria-label="Agent command" onChange={(event) => updateDraftText(event.target.value)} onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); }
        }} placeholder="Ask Clipzzz…" rows={3} value={text} />
        <div>
          <div className="agent-composer-meta">
            {displayedOllamaAvailable ? <label className="ollama-status" title="Use the configured local model only to classify and summarize this plan."><input aria-label="Use local AI planner" checked={useOllama} onChange={(event) => setUseOllama(event.target.checked)} type="checkbox" /><Sparkles size={11} /> Local AI · {displayedOllamaModel}</label> : <span className="ollama-status" title="The configured local Ollama model is unavailable."><CircleDashed size={11} /> Deterministic planner</span>}
            {voiceStatus && <small className="voice-status" role="status">{voiceStatus}{recording ? ` · ${Math.floor(voiceElapsedSeconds / 60)}:${String(voiceElapsedSeconds % 60).padStart(2, "0")} / 1:00` : ""}</small>}
            {!voiceStatus && draftSaveIssue?.profileId === selectedProfileId && <small className="agent-draft-save-issue" role="alert">Draft not saved on this PC <button onClick={() => void persistDraft(selectedProfileId, draftSaveIssue.text)} type="button"><RefreshCcw size={10} /> Retry</button></small>}
            {!voiceStatus && draftSaveIssue?.profileId !== selectedProfileId && draftRestored && <small className="agent-draft-status" role="status">Draft restored for this page · saved on this PC</small>}
          </div>
          <div className="agent-action-buttons">
            {recording && <button aria-label="Discard voice recording" className="voice-discard-button" disabled={busy || voiceBusy} onClick={discardVoice} title="Discard this recording without transcribing or sending it" type="button"><X size={14} /></button>}
            <button aria-label={recording ? "Stop recording" : "Record voice command"} className={`voice-record-button ${recording ? "recording" : ""}`} disabled={busy || voiceBusy} onClick={recording ? stopVoice : () => void startVoice()} type="button">{voiceBusy ? <LoaderCircle className="spin" size={15} /> : recording ? <Square size={13} fill="currentColor" /> : <Mic size={15} />}</button>
            <button aria-label="Send command" disabled={!text.trim() || busy || recording || voiceBusy} type="submit"><Send size={15} /></button>
          </div>
        </div>
      </form>
      <div className="agent-boundary">Draft renders only · Final export stays in your hands</div>
    </div>
  );
}
