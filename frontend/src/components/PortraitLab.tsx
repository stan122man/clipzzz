import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, Clapperboard, Clock3, Eye, Focus, Layers2, LoaderCircle, Pause, Play, RotateCcw, Scan, Settings2, Sparkles, TriangleAlert } from "lucide-react";
import "./PortraitLab.css";

type Crop = { x: number; y: number; zoom: number };
type Scene = { proof_times?: number[]; id: string; start: number; end: number; crop: Crop; secondary_crop?: Crop; fit_crop?: Crop; layout?: string; keyframes?: unknown[]; signature: string; review: string; note: string; excerpt: string };
type Source = { id: string; filename: string };
type Clip = { id: string; title: string; source_id: string; start_ms: number; end_ms: number };
type Detail = { candidate_id: string; title: string; source_name: string; profile_id: string; profile_name?: string; revision: number; clip_start: number; clip_end: number; layout: string; media_url: string; preferences: string; scenes: Scene[] };
type Job = { id: string; candidate_id: string; kind: string; status: string; stage: string; error?: string; result: { revision?: number; preview_url?: string; attention?: number; checked?: number; summary?: string } };
const API = (import.meta.env.VITE_API_ROOT as string | undefined)?.replace(/\/$/, "") ?? "/api";
export async function portraitRequest<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  const response = await fetch(`${API}/portrait${path}`, body === undefined ? undefined : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || "The portrait lab could not complete that action."); }
  return response.json();
}
const clock = (time: number) => `${Math.floor(time / 60)}:${String(Math.floor(time % 60)).padStart(2, "0")}`;
const layoutName = (layout: string) => ({ center: "Fill", background: "Fit", split_50_50: "Split", show_stack: "Show stack" }[layout] ?? layout);

export function PortraitLab() {
  const [sources, setSources] = useState<Source[]>([]);
  const [sourceId, setSourceId] = useState("");
  const [clips, setClips] = useState<Clip[]>([]);
  const [isolated, setIsolated] = useState(false);
  const [activeId, setActiveId] = useState("");
  const [detail, setDetail] = useState<Detail>();
  const [sceneId, setSceneId] = useState("");
  const [sample, setSample] = useState(.5);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [paused, setPaused] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [safeAreas, setSafeAreas] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [queueOpen, setQueueOpen] = useState(false);
  const [preferencesOpen, setPreferencesOpen] = useState(false);
  const [preferences, setPreferences] = useState("");
  const [reuseOpen, setReuseOpen] = useState(false);
  const [reuseIds, setReuseIds] = useState<string[]>([]);
  const [selectedClips, setSelectedClips] = useState<string[]>([]);
  const [lane, setLane] = useState<"crop" | "secondary_crop">("crop");
  const [crop, setCrop] = useState<Crop>({ x: .5, y: .5, zoom: 1 });
  const [proofError, setProofError] = useState(false);
  const [loadedProofs, setLoadedProofs] = useState<Record<string,string>>({});
  const [preview, setPreview] = useState<Job>();
  const activeIdRef = useRef(activeId);
  activeIdRef.current = activeId;
  const previousJobs = useRef("");
  const selected = detail?.scenes.find(s => s.id === sceneId) ?? detail?.scenes[0];
  const sceneIndex = detail?.scenes.findIndex(s => s.id === selected?.id) ?? 0;
  const currentLayout = selected?.layout ?? detail?.layout ?? "center";
  const activeJobs = jobs.filter(j => ["running", "queued"].includes(j.status));
  const thisBusy = activeJobs.some(j => j.candidate_id === activeId);
  const timestamp = selected ? selected.proof_times?.[sample === .06 ? 0 : sample === .94 ? 2 : 1] ?? selected.start + (selected.end - selected.start) * sample : 0;
  const checked = detail?.scenes.filter(s => s.review === "checked").length ?? 0;
  const flagged = detail?.scenes.filter(s => s.review === "attention").length ?? 0;

  useEffect(() => { let live = true; portraitRequest<{ clips: Clip[]; sources: Source[]; isolated: boolean }>("/library").then(data => {
    if (live) { setClips(data.clips); setSources(data.sources); setIsolated(data.isolated); const requested = new URLSearchParams(window.location.search).get("candidate"); const initial = data.clips.find(c => c.id === requested) ?? data.clips[0]; setActiveId(initial?.id ?? ""); setSourceId(initial?.source_id ?? ""); }
  }).catch(e => { if (live) setError(String(e.message)); }); return () => { live = false; }; }, []);

  const reload = useCallback(async () => {
    if (!activeId) return;
    const data = await portraitRequest<Detail>(`/clips/${encodeURIComponent(activeId)}`);
    if (activeIdRef.current !== activeId) return;
    setDetail(data);
    setSceneId(id => data.scenes.some(s => s.id === id) ? id : data.scenes[0]?.id ?? "");
  }, [activeId]);
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  useEffect(() => { setDetail(undefined); setPreview(undefined); setError(""); let live = true;
    if (activeId) portraitRequest<Detail>(`/clips/${encodeURIComponent(activeId)}`).then(data => { if (live) { setDetail(data); setSceneId(data.scenes[0]?.id ?? ""); setPreferences(data.preferences); } }).catch(e => live && setError(e.message));
    return () => { live = false; };
  }, [activeId]);
  useEffect(() => { setCrop(selected?.[currentLayout === "background" ? "fit_crop" : lane] ?? { x: .5, y: .5, zoom: 1 }); setProofError(false); }, [selected?.id, selected?.signature, lane, currentLayout]);
  useEffect(() => {
    let stopped = false; let timer = 0;
    const poll = async () => {
      try {
        const data = await portraitRequest<{ jobs: Job[]; paused: boolean }>("/jobs");
        if (stopped) return;
        setJobs(data.jobs); setPaused(data.paused);
        const marker = JSON.stringify(data.jobs.map(j => [j.id, j.status, j.result?.revision]));
        if (previousJobs.current && previousJobs.current !== marker) await reloadRef.current();
        previousJobs.current = marker;
      } catch (e) { if (!stopped) setError((e as Error).message); }
      finally { if (!stopped) timer = window.setTimeout(poll, document.hidden ? 15000 : 2500); }
    };
    void poll(); return () => { stopped = true; window.clearTimeout(timer); };
  }, []);
  const action = async (work: () => Promise<unknown>) => {
    setBusy(true); setError(""); setNotice("");
    try { await work(); await reload(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const apply = (framing: object, ids = selected ? [selected.id] : []) => action(async () => {
    await portraitRequest(`/clips/${encodeURIComponent(activeId)}/framing`, { scene_ids: ids, framing, revision: detail?.revision });
    setNotice("Framing saved. Clip timing, words and audio are unchanged."); setReuseOpen(false);
  });
  const queue = (kind: "direct" | "preview" | "proxy", ids: string[] = [], candidateIds = [activeId]) => action(async () => {
    for (const candidate_id of candidateIds) await portraitRequest("/jobs", { candidate_id, kind, scene_ids: ids });
    setQueueOpen(true); setNotice(kind === "direct" ? "Astra will inspect, adjust and re-check the selected framing." : "Added to the single-worker queue.");
  });
  const review = (status: "checked" | "attention") => action(async () => {
    await portraitRequest(`/clips/${encodeURIComponent(activeId)}/review`, { scene_id: selected?.id, status, note: status === "checked" ? "Framing checked and approved." : "Flagged this scene for a closer look.", revision: detail?.revision });
    if (detail && sceneIndex < detail.scenes.length - 1) setSceneId(detail.scenes[sceneIndex + 1].id);
  });
  const imageUrl = (scene: Scene, kind: string, time = timestamp) => `${API}/portrait/clips/${encodeURIComponent(activeId)}/frame?${new URLSearchParams({ scene_id: scene.id, kind, time: String(time), revision: String(detail?.revision) })}`;
  const lastEdit = jobs.find(j => j.candidate_id === activeId && ["direct", "manual"].includes(j.kind) && !["running", "queued"].includes(j.status));
  const readyPreview = jobs.find(j => j.candidate_id === activeId && j.kind === "preview" && j.status === "completed" && j.result.revision === detail?.revision);
  const visibleScenes = detail?.scenes.filter(s => !attentionOnly || s.review !== "checked") ?? [];

  return <div className="portrait-lab">
    <header className="pl-header"><a href="/?view=studio" className="pl-logo"><Clapperboard size={21} /> CLIPZZZ <span>ASTRA FRAMING</span></a><span className="pl-isolation"><span />{isolated ? "Isolated test library" : "Main clip library"}</span><button onClick={() => setPreferencesOpen(true)}><Settings2 size={15} /> Show direction</button><button onClick={() => setQueueOpen(!queueOpen)}><Layers2 size={16} /> Queue <b>{activeJobs.length}</b></button></header>
    <div className="pl-workspace">
      <aside className="pl-library"><div className="pl-eyebrow">YOUR CLIP LIBRARY</div><h2>Astra framing</h2><p>{clips.length} clips · originals stay read-only</p><div className="pl-library-actions"><button disabled={!selectedClips.length || busy} onClick={() => void queue("direct", [], selectedClips)}><Sparkles size={13} /> Fix selected ({selectedClips.length})</button></div><div className="pl-clip-list">{clips.filter(clip => !sourceId || clip.source_id === sourceId).map((clip, i) => <div className={`pl-clip ${clip.id === activeId ? "active" : ""}`} key={clip.id}><input aria-label={`Batch select ${clip.title}`} type="checkbox" checked={selectedClips.includes(clip.id)} onChange={e => setSelectedClips(ids => e.target.checked ? [...ids, clip.id] : ids.filter(id => id !== clip.id))} /><button onClick={() => { setActiveId(clip.id); setAttentionOnly(false); }}><small>{String(i + 1).padStart(2, "0")} · {clock(clip.start_ms / 1000)}</small><strong>{clip.title}</strong><span>{Math.round((clip.end_ms - clip.start_ms) / 1000)} seconds</span></button></div>)}</div></aside>
      <main className="pl-main">
        <div className="pl-picker"><label>Episode<select aria-label="Framing episode" value={sourceId} onChange={e => { const id = e.target.value; setSourceId(id); setSelectedClips([]); setActiveId(clips.find(c => c.source_id === id)?.id ?? ""); }}><option value="" disabled>Choose an episode</option>{sources.filter(source => clips.some(c => c.source_id === source.id)).map(source => <option key={source.id} value={source.id}>{source.filename}</option>)}</select></label><label>Clip<select aria-label="Framing clip" value={activeId} onChange={e => { setActiveId(e.target.value); setAttentionOnly(false); }}><option value="" disabled>Choose a clip</option>{clips.filter(c => c.source_id === sourceId).map(clip => <option key={clip.id} value={clip.id}>{clip.title}</option>)}</select></label></div>
        <div className="pl-heading"><div><div className="pl-eyebrow">FRAMING ONLY / TIMING LOCKED</div><h1>{detail?.title ?? "Choose a clip"}</h1><p>{detail ? `${detail.source_name} · revision ${detail.revision}` : "Choose an episode and clip to review"}</p></div><a href={`/?view=editor&candidate=${encodeURIComponent(activeId)}`} title="Open this clip in the full editor"><ArrowLeft size={15} /> Full editor</a></div>
        {error && <div role="alert" className="pl-alert"><TriangleAlert size={16} />{error}<button onClick={() => void action(reload)}>Reload</button></div>}
        {notice && <div role="status" className="pl-notice">{notice}</div>}
        <div className="pl-review-bar"><div><span className="pl-dot good" /> {checked} checked <span className="pl-dot attention" /> {flagged} flagged <span className="pl-dot" /> {(detail?.scenes.length ?? 0) - checked - flagged} unreviewed</div><label><input type="checkbox" checked={attentionOnly} onChange={e => setAttentionOnly(e.target.checked)} /> Only scenes needing review</label></div>
        {selected && <>
          <div className="pl-comparison">
            <section className="pl-source"><header><span>01 / ORIGINAL</span><small>Click the subject to centre this crop</small></header><button className="pl-source-image" disabled={busy || thisBusy || currentLayout === "background"} onClick={e => {
              const box = e.currentTarget.getBoundingClientRect();
              if (box.width <= 0 || box.height <= 0) return;
              const u = Math.max(0, Math.min(1, (e.clientX - box.left) / box.width));
              // Fill crops a 9:16 window; Split 50/50 crops two 9:8 halves.
              const panelRatio = currentLayout === "split_50_50" ? 9 / 8 : 9 / 16;
              const kept = Math.min(1, panelRatio / (box.width / box.height) / crop.zoom);
              const x = Math.max(0, Math.min(1, (u - kept / 2) / Math.max(.001, 1 - kept)));
              setCrop({ ...crop, x });
              setNotice("Subject position selected. Use Save framing to apply; Astra can track moving subjects.");
            }}><img alt="Original widescreen frame" src={imageUrl(selected, "source")} onLoad={e => { const src = e.currentTarget.getAttribute("src") ?? ""; setLoadedProofs(current => ({ ...current, source: src })); }} onError={() => setProofError(true)} /></button><blockquote>{selected.excerpt || "Visual scene — no dialogue in this shot."}</blockquote><div className="pl-time-samples">{[[.06, "Start"], [.5, "Middle"], [.94, "End"]].map(([amount, label]) => <button key={label} className={sample === amount ? "selected" : ""} onClick={() => { setSample(Number(amount)); setProofError(false); }}>{label}</button>)}<span>{timestamp.toFixed(2)}s source time</span></div><p className="pl-proof-note">Three sampled instants, not a motion check. External overlays are omitted from framing proofs.</p></section>
            <section className="pl-result"><header><span>02 / PORTRAIT</span><button aria-label="Toggle approximate safe-area guides" title="Approximate composition guides, not platform-specific specifications" onClick={() => setSafeAreas(!safeAreas)} className={safeAreas ? "selected" : ""}><Scan size={15} /></button></header><div className="pl-portrait-frame"><img alt="Current portrait framing with captions" src={imageUrl(selected, "portrait")} onLoad={e => { const src = e.currentTarget.getAttribute("src") ?? ""; setLoadedProofs(current => ({ ...current, portrait: src })); }} onError={() => setProofError(true)} />{safeAreas && <div className="pl-safe-guide"><span>Keep essentials inside</span></div>}</div><div className="pl-layout-badge">{layoutName(currentLayout)} · {selected.review}</div></section>
          </div>
          {proofError && <div className="pl-alert">A proof image could not load. Reload before judging this scene.</div>}
          <div className="pl-scene-nav"><button disabled={sceneIndex <= 0} aria-label="Previous scene" onClick={() => setSceneId(detail!.scenes[sceneIndex - 1].id)}><ChevronLeft size={17} /></button><span>Scene {sceneIndex + 1} of {detail?.scenes.length} <small>{(selected.end - selected.start).toFixed(1)}s · {selected.note}</small></span><button disabled={sceneIndex >= (detail?.scenes.length ?? 0) - 1} aria-label="Next scene" onClick={() => setSceneId(detail!.scenes[sceneIndex + 1].id)}><ChevronRight size={17} /></button></div>
          <div className="pl-scenes">{visibleScenes.map(scene => <button key={scene.id} className={`${selected.id === scene.id ? "active" : ""} ${scene.review}`} onClick={() => { setSceneId(scene.id); setLane("crop"); }}><small>{detail!.scenes.indexOf(scene) + 1} / {layoutName(scene.layout ?? detail!.layout)}</small><span>{(scene.end - scene.start).toFixed(1)}s</span><i>{scene.review === "checked" ? "✓" : scene.review === "attention" ? "!" : "·"}</i></button>)}</div>
        </>}
      </main>
      <aside className="pl-director"><div className="pl-eyebrow">YOUR PORTRAIT DIRECTOR</div><h2><Sparkles size={19} /> Astra</h2><p>See the shot. Fix the framing.<br />Check what changed.</p><button className="pl-primary" disabled={busy || thisBusy || !selected} onClick={() => void queue("direct", [selected!.id])}>{thisBusy ? <LoaderCircle className="spin" size={16} /> : <Sparkles size={16} />} Fix this scene</button><button disabled={busy || thisBusy || !detail} onClick={() => void queue("direct")}>Fix framing for whole clip</button><div className="pl-lock-note">Start/end points, words, audio and scene boundaries stay locked.</div><hr />
        <div className="pl-eyebrow">QUICK COMPOSITION</div><div className="pl-layouts">{["center", "background", "split_50_50"].map(layout => <button key={layout} className={currentLayout === layout ? "selected" : ""} disabled={busy || thisBusy || !selected} onClick={() => void apply(layout === "split_50_50" ? { layout, crop: { x: 0, y: .5, zoom: 1 }, secondary_crop: { x: 1, y: .5, zoom: 1 } } : { layout })}>{layoutName(layout)}</button>)}</div><p className="pl-help">Fill: one subject. Fit: preserve the wide action. Split: two complementary views.</p>
        {currentLayout === "split_50_50" && <label>Adjust lane<select aria-label="Camera lane" value={lane} onChange={e => setLane(e.target.value as typeof lane)}><option value="crop">Top</option><option value="secondary_crop">Bottom</option></select></label>}
        <button className="pl-text-button" onClick={() => setAdvanced(!advanced)}><Focus size={14} />{advanced ? "Hide precise framing" : "Precise framing"}</button>
        {advanced && <div className="pl-sliders">{(["x", "y", "zoom"] as const).map(key => <label key={key}>{key === "x" ? "Left / right" : key === "y" ? "Up / down" : "Zoom"}<output>{crop[key].toFixed(2)}</output><input aria-label={`Crop ${key}`} type="range" min={key === "zoom" ? 1 : 0} max={key === "zoom" ? 3 : 1} step=".01" value={crop[key]} onChange={e => setCrop({ ...crop, [key]: Number(e.target.value) })} /></label>)}</div>}
        <button disabled={busy || thisBusy || !selected} onClick={() => void apply({ [currentLayout === "background" ? "fit_crop" : lane]: crop })}>Save framing</button><button disabled={!selected || busy || thisBusy} onClick={() => { setReuseOpen(true); setReuseIds([]); }}><Layers2 size={14} /> Reuse on other shots</button><hr />
        <div className="pl-eyebrow">REVIEW & MOVE ON</div><button className="pl-check" disabled={!selected || proofError || loadedProofs.source !== imageUrl(selected, "source") || loadedProofs.portrait !== imageUrl(selected, "portrait") || busy || thisBusy} onClick={() => void review("checked")}><Check size={16} /> Looks right · next</button><button disabled={!selected || busy} onClick={() => void review("attention")}><TriangleAlert size={15} /> Needs attention</button><button disabled={!lastEdit || busy || thisBusy} onClick={() => { if (window.confirm("Restore this clip to before the latest framing pass? Any edits made after that starting version will also be undone.")) void action(() => portraitRequest(`/jobs/${encodeURIComponent(lastEdit!.id)}/restore`, { revision: detail?.revision })); }}><RotateCcw size={14} /> Restore before last pass</button><hr /><button disabled={busy || thisBusy || !detail} onClick={() => readyPreview ? setPreview(readyPreview) : void queue("preview")}><Play size={15} />{readyPreview ? "Watch current draft" : "Render motion preview"}</button><small>Draft only. Final export stays in the full editor.</small>
      </aside>
    </div>
    {queueOpen && <div className="pl-overlay"><section className="pl-dialog pl-queue"><header><h2>Production queue</h2><button onClick={() => setQueueOpen(false)}>Close</button></header><p>One visual editing task at a time. Completed scene edits survive cancellation or restart.</p><label className="pl-toggle"><input type="checkbox" checked={paused} onChange={e => void action(() => portraitRequest("/queue", { paused: e.target.checked }, "PUT"))} /> Editing priority — hold queued work <small>The current task may finish; cancel it if you need resources immediately.</small></label><button disabled={!detail || busy || thisBusy} onClick={() => void queue("proxy")}><Clock3 size={15} /> Prepare this episode’s seek-friendly preview</button>{jobs.length === 0 && <p>No work queued yet.</p>}{jobs.map(job => <article key={job.id}><div><strong>{job.kind === "direct" ? "Visual framing" : job.kind === "preview" ? "Motion preview" : job.kind === "proxy" ? "Episode preview" : "Manual correction"}</strong><span>{clips.find(c => c.id === job.candidate_id)?.title}</span><small>{job.stage}{job.result.attention ? ` · ${job.result.attention} scenes need a look` : ""}</small>{job.error && <p role="alert">{job.error}</p>}{job.result.summary && <details><summary>Astra’s notes</summary><p>{job.result.summary}</p></details>}</div>{["running", "queued"].includes(job.status) ? <button onClick={() => void action(() => portraitRequest(`/jobs/${encodeURIComponent(job.id)}/cancel`, {}))}>Cancel</button> : <span className={`pl-status ${job.status}`}>{job.status}</span>}{job.result.preview_url && <button onClick={() => setPreview(job)}>Watch revision {job.result.revision}</button>}</article>)}</section></div>}
    {preferencesOpen && <div className="pl-overlay"><section className="pl-dialog"><header><h2>{detail?.profile_name ?? "Saved show"} · visual direction</h2><button onClick={() => setPreferencesOpen(false)}>Close</button></header><p>Teach deliberately. These instructions guide future Astra framing passes; they never silently change existing clips.</p><textarea aria-label="Saved show framing preferences" value={preferences} onChange={e => setPreferences(e.target.value)} placeholder="Keep hands and machinery visible. Prefer stable Fill. Fit a wide demonstration rather than cutting away the object. Use Split only when both views matter." /><button className="pl-primary" disabled={!detail || busy} onClick={() => void action(async () => { await portraitRequest(`/preferences/${encodeURIComponent(detail!.profile_id)}`, { instructions: preferences }, "PUT"); setPreferencesOpen(false); })}>Save show direction</button></section></div>}
    {reuseOpen && detail && selected && <div className="pl-overlay"><section className="pl-dialog"><header><h2>Reuse this composition</h2><button onClick={() => setReuseOpen(false)}>Cancel</button></header><p>Choose shots with the same composition. This copies framing only—not timing or movement. Nothing is applied until you click below.</p><button disabled={busy} onClick={() => void action(async () => { const found = await portraitRequest<{ matches: { scene_id: string }[]; note: string }>(`/clips/${encodeURIComponent(activeId)}/similar?${new URLSearchParams({ scene_id: selected.id, revision: String(detail.revision) })}`); setReuseIds(found.matches.map(m => m.scene_id)); setNotice(found.note); })}>Find similar-looking shots</button><p>Suggestions are rough visual matches, not confirmed subjects. Check each selected picture.</p><div className="pl-reuse-list">{detail.scenes.filter(s => s.id !== selected.id).map(scene => <label key={scene.id}><input type="checkbox" checked={reuseIds.includes(scene.id)} onChange={e => setReuseIds(ids => e.target.checked ? [...ids, scene.id] : ids.filter(id => id !== scene.id))} /><img loading="lazy" alt={`Scene ${detail.scenes.indexOf(scene) + 1} source`} src={imageUrl(scene, "source", scene.proof_times?.[1] ?? (scene.start + scene.end) / 2)} /><span>Scene {detail.scenes.indexOf(scene) + 1}<small>{scene.excerpt.slice(0, 100)}</small></span></label>)}</div><button className="pl-primary" disabled={!reuseIds.length || busy} onClick={() => void apply({ crop: selected.crop, layout: currentLayout, ...(selected.fit_crop ? { fit_crop: selected.fit_crop } : {}), ...(selected.secondary_crop ? { secondary_crop: selected.secondary_crop } : {}) }, reuseIds)}>Apply to {reuseIds.length} chosen shots</button></section></div>}
    {preview && <div className="pl-overlay"><section className="pl-dialog pl-motion"><header><h2>Draft · revision {preview.result.revision}{preview.result.revision !== detail?.revision ? " · older version" : ""}</h2><button onClick={() => setPreview(undefined)}>Close</button></header><video controls autoPlay src={preview.result.preview_url} /><p>Check motion, scene transitions, captions and sound. This is not a final export.</p></section></div>}
  </div>;
}
