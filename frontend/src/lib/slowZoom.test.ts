import { describe, expect, it } from "vitest";
import { createDefaultTimeline, splitCameraScene, trimMusicToClip } from "./timeline";
import { setSceneSlowZoom, slowZoomAtTime, slowZoomTarget, slowZoomPanels } from "./slowZoom";

const sample = () => ({ ...createDefaultTimeline(10, 30, []), camera_scenes: [
  { id: "a", start: 10, end: 20, crop: { x: .3, y: .4, zoom: 1.1 }, motion_enabled: true, keyframes: [{ id: "k", time: 15, x: .7, y: .4, zoom: 1.1 }] },
  { id: "b", start: 20, end: 30, crop: { x: .8, y: .5, zoom: 1 } },
] });
describe("chunk slow zoom", () => {
  it("keeps trimmed music valid and continues from the same song point", () => {
    const music = {asset:"song.wav", name:"Song", start:8,end:35,asset_start:30,volume:.2};
    const timeline = {...sample(), music, cuts:[{id:"cut",start:8.5,end:9}]};
    expect(trimMusicToClip(timeline).music).toEqual({...music,start:10,end:30,asset_start:31.5});
    expect(timeline.music).toEqual(music);
  });
  it("projects a moving source target through the tracked crop, including split panels", () => {
    const base = {...sample(), layout:"show_stack" as const};
    const t = setSceneSlowZoom(base,"a",{enabled:true,amount:1.4,target:"primary"});
    t.camera_scenes![0].tracking_target = {source_width:1920,source_height:1080,keyframes:[{time:10,x:.6,y:.25},{time:20,x:.8,y:.4}]};
    const p = slowZoomAtTime(t,15);
    expect(p.x).toBeGreaterThan(.1); expect(p.x).toBeLessThan(1);
    // The speaker box is 1460 px tall, as in the export (1920 less the even 460 px top frame).
    expect(p.y).toBeCloseTo(.3175,4);
    const whole = setSceneSlowZoom(t,"a",{target:"all"});
    expect(slowZoomAtTime(whole,15).y).toBeCloseTo(.24+p.y*.76);
    const fixed = setSceneSlowZoom(t,"a",{follow_tracking:false,x:.2,y:.3});
    expect(slowZoomAtTime(fixed,15)).toEqual({scale:1.2,x:.2,y:.3});
    expect(slowZoomAtTime(t,20).scale).toBe(1);
  });
  it("preserves legacy zooms and picks a safe panel after layout changes", () => {
    const scene = sample().camera_scenes[0];
    expect(slowZoomTarget(scene, "show_stack")).toBe("primary");
    expect(slowZoomTarget({ ...scene, slow_zoom: { enabled: true, amount: 1.2, x: .5, y: .5 } }, "show_stack")).toBe("all");
    const zoom = { enabled: true, amount: 1.2, x: .5, y: .5, target: "quaternary" as const };
    expect(slowZoomTarget({ ...scene, slow_zoom: zoom }, "four")).toBe("quaternary");
    expect(slowZoomTarget({ ...scene, slow_zoom: zoom }, "show_stack")).toBe("primary");
    expect(slowZoomTarget({ ...scene, slow_zoom: zoom }, "center")).toBe("all");
    expect(slowZoomPanels("show_stack").find(p=>p.target === "primary")).toMatchObject({ top: 24, height: 76 });
  });
  it("eases from identity, resets at the next chunk and preserves tracking", () => {
    const original = sample();
    const t = setSceneSlowZoom(original, "a", { enabled: true, amount: 1.4, x: .25, y: .3 });
    expect(slowZoomAtTime(t, 10).scale).toBe(1);
    expect(slowZoomAtTime(t, 15)).toEqual({ scale: 1.2, x: .25, y: .3 });
    expect(slowZoomAtTime(t, 19.99).scale).toBeCloseTo(1.4, 4);
    expect(slowZoomAtTime(t, 20).scale).toBe(1);
    expect(t.camera_scenes![0]).toMatchObject(original.camera_scenes[0]);
    expect(t.camera_scenes![1]).toEqual(original.camera_scenes[1]);
    expect(original.camera_scenes[0]).not.toHaveProperty("slow_zoom");
  });
  it("uses visible time across deleted sections and reordered scenes", () => {
    const t = setSceneSlowZoom({ ...sample(), cuts: [{ id: "cut", start: 12, end: 16 }], scene_order: ["b", "a"] }, "a", { enabled: true, amount: 1.4 });
    expect(slowZoomAtTime(t, 17).scale).toBeCloseTo(1.2);
    expect(slowZoomAtTime(t, 21).scale).toBe(1);
  });
  it("keeps the target when toggled off, and splitting retains independent controls", () => {
    const on = setSceneSlowZoom(sample(), "a", { enabled: true, x: .2, amount: 1.5 });
    const off = setSceneSlowZoom(on, "a", { enabled: false });
    expect(slowZoomAtTime(off, 19).scale).toBe(1);
    expect(off.camera_scenes![0].slow_zoom).toMatchObject({ x: .2, amount: 1.5 });
    const split = splitCameraScene(on, 15);
    const second = split.camera_scenes![1];
    const changed = setSceneSlowZoom(split, second.id, { enabled: false });
    expect(changed.camera_scenes![0].slow_zoom!.enabled).toBe(true);
    expect(changed.camera_scenes![1].slow_zoom!.enabled).toBe(false);
  });
});
