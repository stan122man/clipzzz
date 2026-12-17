import { useEffect, useMemo, useRef, useState } from "react";
import { ImagePlus, LoaderCircle, Send, Sparkles } from "lucide-react";
import { api } from "../api";
import { clipTimeToSourceTime, sourceTimeToClipTime, visibleSourceSegments } from "../lib/timeline";
import type { CandidateDetail, EditTimeline } from "../types";
import "./EditorImageMaker.css";

export interface GeneratedClipImage {
  id: string; asset: string; url: string; title: string; clip_time: number; duration: number;
}
export interface ImageMakerTurn {
  id: string; candidate_id: string; message: string; status: "queued" | "running" | "complete" | "error" | "cancelled";
  progress: string; response: string; error?: string; images: GeneratedClipImage[]; word_count: number;
  video_reference_count?: number;
  timing: ReturnType<typeof imageTiming>; created_at: string;
}
export function imageTiming(t: EditTimeline) {
  return {clip_start:t.clip_start,clip_end:t.clip_end,cuts:t.cuts ?? [],scene_order:t.scene_order ?? [],
    scenes:(t.camera_scenes ?? []).map(s=>({id:s.id,start:s.start,end:s.end}))};
}

/** One still cannot straddle a removed/reordered source span. No other edit changes. */
export function addGeneratedImage(timeline: EditTimeline, image: GeneratedClipImage, clipTime: number): EditTimeline {
  const start = clipTimeToSourceTime(timeline,clipTime);
  const segment = visibleSourceSegments(timeline).find(s=>clipTime>=s.clipStart && clipTime<s.clipEnd-.001);
  if (!segment || segment.sourceEnd-start < .2) throw new Error("Move the playhead slightly earlier—there is no room for an image here.");
  const overlay = {id:`ai-${crypto.randomUUID()}`,asset:image.asset,start,end:Math.min(segment.sourceEnd,start+image.duration),
    placement:"fullscreen" as const,asset_start:0};
  return {...timeline,overlays:[...(timeline.overlays ?? []),overlay]};
}

export function EditorImageMaker({candidate,timeline,currentTime,onTimeline}: {
  candidate:CandidateDetail; timeline:EditTimeline; currentTime:number; onTimeline:(t:EditTimeline)=>void;
}) {
  const [turns,setTurns]=useState<ImageMakerTurn[]>([]);
  const [input,setInput]=useState(()=>{ try { return sessionStorage.getItem(`stanley.image-draft.${candidate.id}`) ?? ""; } catch { return ""; } });
  const [aspect,setAspect]=useState("9:16");
  const [includeVideo,setIncludeVideo]=useState(true);
  const [loading,setLoading]=useState(true);
  const [sending,setSending]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [refresh,setRefresh]=useState(0);
  const mounted=useRef(true);
  const retry=useRef<{id:string;message:string} | undefined>(undefined);
  const active=turns.find(t=>t.status==="running"||t.status==="queued");
  const currentTimingJson = useMemo(() => JSON.stringify(imageTiming(timeline)), [timeline]);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(()=>{ try { sessionStorage.setItem(`stanley.image-draft.${candidate.id}`,input); } catch { /* ignore storage quota/security errors */ } },[candidate.id,input]);
  useEffect(()=>{
    let alive=true; let timer:ReturnType<typeof setTimeout>;
    const load=async()=>{
      try {
        const rows=await api.imageMakerHistory(candidate.id);
        if (!alive) return;
        setTurns(rows);setLoading(false);
        if(rows.some(t=>t.status==="running"||t.status==="queued")) timer=setTimeout(load,3000);
      } catch(reason) {
        if(alive){setLoading(false);setError(reason instanceof Error?reason.message:"Could not load image chat.");}
      }
    };
    void load(); return()=>{alive=false;clearTimeout(timer);};
  },[candidate.id,refresh]);
  async function send() {
    const message=input.trim(); if(!message||sending||active||loading) return;
    setSending(true);setError("");setNotice("");
    if(retry.current?.message!==message) retry.current={id:crypto.randomUUID().replaceAll("-",""),message};
    try {
      await api.imageMakerSend(candidate.id,{request_id:retry.current.id,message,timeline,aspect,include_video:includeVideo,source_time:currentTime});
      if(!mounted.current)return;
      retry.current=undefined;setInput("");setRefresh(n=>n+1);
    } catch(reason){if(mounted.current){setError(reason instanceof Error?reason.message:"Could not send image request.");setRefresh(n=>n+1);}}
    finally{if(mounted.current)setSending(false);}
  }
  async function stop() {
    if(!active)return;
    try {await api.imageMakerStop(candidate.id,active.id);if(mounted.current)setRefresh(n=>n+1);}
    catch(reason){if(mounted.current)setError(reason instanceof Error?reason.message:"Could not stop image request.");}
  }
  function add(image:GeneratedClipImage,at:number){
    try {onTimeline(addGeneratedImage(timeline,image,at));setNotice(`Added “${image.title}” at ${at.toFixed(1)}s. Adjust it in B-Roll or the timeline.`);setError("");}
    catch(reason){setError(reason instanceof Error?reason.message:"Could not add image.");}
  }
  return <section className="image-maker" aria-label="AI Image Maker chat" onKeyDown={e=>e.stopPropagation()}>
    <div className="image-maker-context"><span><Sparkles size={15}/> Astra · full clip context</span><strong>{candidate.title}</strong>
      <small>The current transcript, including unsaved word edits, is sent with each request. Up to 5 generated images per request.</small>
      <label className="image-maker-reference-toggle"><input type="checkbox" checked={includeVideo} onChange={e=>setIncludeVideo(e.target.checked)}/> Use people and scenes from this clip</label>
      <small>{includeVideo ? "Sends up to 5 video screenshots, including the playhead, to Astra and the image generator—not the full video. Pause on the person you want, then describe them (for example, the man on the left)." : "Video screenshots are off. Only the transcript and previous generated images are shared."}</small>
      <small>Uses your Codex image-generation allowance. Images stay in Media; nothing is added to the clip until you choose.</small></div>
    <div className="image-maker-conversation" aria-label="Image conversation">
      {loading && <p role="status">Loading image chat…</p>}
      {!loading&&!turns.length&&<div className="image-maker-empty"><ImagePlus size={26}/><h3>Pictures that belong in your story</h3><p>Describe an image, or let Astra find the visual moments in this clip.</p>
        <button type="button" onClick={()=>setInput("Make me 5 images that fit the key moments of this clip. Suggest where each should appear.")}>5 images for key moments</button>
        <button type="button" onClick={()=>setInput("Create one cinematic image to strengthen the opening hook of this clip.")}>An image for the hook</button></div>}
      {turns.map(turn=>{
        const timingMatches=JSON.stringify(turn.timing)===currentTimingJson;
        return <article className="image-maker-turn" key={turn.id}>
          <p className="image-maker-user">{turn.message}</p>
          {!!turn.video_reference_count&&<small>{turn.video_reference_count} video screenshot{turn.video_reference_count===1?"":"s"} selected for this request</small>}
          {turn.response&&<p className="image-maker-reply">{turn.response}</p>}
          {(turn.status==="queued"||turn.status==="running")&&<p className="image-maker-progress" role="status"><LoaderCircle size={14}/>{turn.progress}</p>}
          {turn.error&&<p className="image-maker-error">{turn.error}</p>}
          {turn.status==="cancelled"&&<p>Stopped. Completed images are kept.</p>}
          {turn.images.length>0&&!timingMatches&&<p className="image-maker-warning">Your cuts or scene order changed. Suggested timings are from the earlier edit—use Add at playhead instead.</p>}
          <div className="image-maker-gallery">{turn.images.map(image=><figure key={image.id}>
            <a href={image.url} target="_blank" rel="noreferrer" title="Open full image"><img src={image.url} alt={image.title} loading="lazy"/></a>
            <figcaption><strong>{image.title}</strong><small>Suggested: {image.clip_time.toFixed(1)}s · {image.duration.toFixed(1)}s still</small>
              <button type="button" disabled={!timingMatches} onClick={()=>add(image,image.clip_time)}>Add at suggested moment</button>
              <button type="button" onClick={()=>add(image,sourceTimeToClipTime(timeline,currentTime))}>Add at playhead</button>
            </figcaption></figure>)}</div>
        </article>;
      })}
    </div>
    {notice&&<p className="image-maker-notice" role="status">{notice}</p>}
    {error&&<p className="image-maker-error" role="alert">{error} <button type="button" onClick={()=>{setError("");setRefresh(n=>n+1);}}>Refresh chat</button></p>}
    <form className="image-maker-compose" onSubmit={e=>{e.preventDefault();void send();}}>
      <textarea aria-label="Message AI Image Maker" value={input} onChange={e=>setInput(e.target.value)} maxLength={6000} placeholder="Describe an image, ask for 5 key moments, or refine a previous image…" rows={3}/>
      <div><label>Image shape <select aria-label="Image shape" value={aspect} onChange={e=>setAspect(e.target.value)}><option>9:16</option><option>16:9</option><option>1:1</option></select></label>
        {active?<button type="button" onClick={()=>void stop()}>Stop generation</button>:<button type="submit" disabled={!input.trim()||sending||loading}><Send size={14}/>{sending?"Sending…":"Send"}</button>}</div>
      <small>You can keep editing or close this panel while images generate.</small>
    </form>
  </section>;
}
