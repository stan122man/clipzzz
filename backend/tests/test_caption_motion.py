from backend.app.services.caption_motion import (
    caption_fade_opacity, caption_frame_start, caption_pop_scale, caption_slide_offset,
)
from backend.app.services.exports import build_ass_document, caption_frame_rate
from backend.tests.test_export_command import timeline
import pytest


def _dialogues(doc):
    return [line for line in doc.splitlines() if line.startswith("Dialogue:")]


def test_linear_frame_steps_match_opus_reference_and_preview():
    # Opus reference (25 fps, 720 wide): 20 -> 13 -> 6.5 -> 0 px on consecutive frames.
    assert [round(caption_slide_offset(1 + ms / 1000, 1, 120, 25, 720), 2) for ms in (0, 40, 80, 120)] == [20.16, 13.44, 6.72, 0]
    # A word starting between frames begins on the next frame with its full step.
    assert caption_frame_start(1.01, 25) == pytest.approx(1.04)
    assert caption_slide_offset(1.04, 1.01, 120, 25, 1080) == pytest.approx(30.24)
    assert [round(caption_pop_scale(1 + ms / 1000, 1, 120, 1.1, 25), 4) for ms in (0, 40, 80, 120, 500)] == [1.1, 1.0667, 1.0333, 1, 1]
    # The first fade frame is a step, never blank.
    assert [caption_fade_opacity(1 + ms / 1000, 1, 120, 25) for ms in (0, 40, 80, 120)] == pytest.approx([.25, .5, .75, 1])
    assert caption_fade_opacity(1, 1, 0, 25) == 1


def test_caption_frames_follow_the_rate_libass_actually_draws():
    t = timeline()
    t["output"] = dict(width=1080, height=1920, fps=30)
    assert caption_frame_rate(t) == 30
    assert caption_frame_rate(t, 25) == 25  # 25 -> 30 keeps the source cadence.
    assert caption_frame_rate(t, 60) == 30  # Every other drawn frame is dropped.


def test_camera_boundary_does_not_restart_spoken_word_animation():
    t = timeline()
    t["captions"]["style"].update(animation="pop", animationDurationMs=120, animationIntensity=1.1)
    t["output"] = dict(width=1080, height=1920, fps=25)
    t["camera_scenes"] = [dict(id="a", start=12, end=12.06, crop=t["crop"]), dict(id="b", start=12.06, end=20, crop=t["crop"])]
    doc = build_ass_document(t)
    at_boundary = [line for line in _dialogues(doc) if line.split(",")[1] == "0:00:00.06"]
    assert at_boundary and not any(r"\fscx110.000" in line for line in at_boundary)
    # 0.06 is drawn by the 0.08 frame: two steps in, not a restarted pop.
    assert any(r"\fscx103.333" in line for line in at_boundary)


def test_short_fade_finishes_inside_its_word_without_a_blank_first_frame():
    t = timeline()
    t["captions"]["style"].update(animation="fade", animationDurationMs=500)
    t["output"] = dict(width=1080, height=1920, fps=25)
    t["captions"]["words"][0]["end"] = 12.08
    doc = build_ass_document(t)
    onset = [line for line in _dialogues(doc) if "Jamie" in line and r"\alpha&HFF&}Jamie" not in line]
    # 80 ms word -> 40 ms fade -> half opacity on its first frame, then solid.
    assert r"\alpha&H80&}Jamie" in onset[0]
    assert r"\alpha&H00&}Jamie" in onset[1]
    assert r"\t(" not in doc and r"\move" not in doc


def test_pop_keeps_neighbours_on_their_own_layer():
    t = timeline()
    t["captions"]["style"].update(animation="pop", animationDurationMs=120, animationIntensity=1.1)
    t["output"] = dict(width=1080, height=1920, fps=25)
    doc = build_ass_document(t)
    during = [line for line in _dialogues(doc) if line.split(",")[1] == "0:00:00.50"]
    layers = sorted(int(line.split(",")[0].split()[-1]) for line in during)
    assert layers == [0, 1, 2]
    base, popped, fills = (next(line for line in during if line.startswith(f"Dialogue: {n},")) for n in (0, 1, 2))
    # Steady Jamie stays unscaled on layer 0; only Winter scales, alone, on layer 1.
    assert r"\alpha&H00&}Jamie" in base and r"\alpha&HFF&}Winter" in base and r"\fscx" not in base
    assert r"\alpha&HFF&}Jamie" in popped and r"\fscx110.000\fscy110.000}Winter" in popped
    # Its box drops by half its growth (style MarginV - 0.1 * size / 2), so it scales about its centre.
    style = next(line for line in doc.splitlines() if line.startswith("Style: Clipzzz,")).split(",")
    assert base.split(",")[7] == "0"
    assert int(popped.split(",")[7]) == round(int(style[21]) - .1 * float(style[2]) / 2)
    assert r"\bord0\shad0\blur0}Jamie" in fills


@pytest.mark.parametrize("animation", ["none", "highlight", "pop", "fade", "slide_left"])
def test_real_caption_frames_reserve_layout_but_do_not_show_future_words(tmp_path, animation):
    import shutil
    import subprocess
    import pytest
    from backend.app.services.exports import build_video_filter
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    t=timeline()
    t.update(clip_start=0,clip_end=2,crop_keyframes=[],layout="center")
    t["output"]=dict(format="source",width=320,height=180,fps=30)
    t["captions"]["style"].update(fontFamily="Arial",fontSize=250,animation=animation,color="#ffffff",highlightColor="#ffffff",shadowEnabled=False,outlineWidth=0,maxWordsPerCard=2)
    t["captions"]["words"]=[dict(id="a",text="FIRST",start=.2,end=1),dict(id="b",text="SECOND",start=1,end=1.5)]
    ass=tmp_path/"test.ass"; ass.write_text(build_ass_document(t),encoding="utf-8-sig")
    graph=tmp_path/"test.filter"; graph.write_text(build_video_filter(t,ass,source_fps=30))
    raw=subprocess.check_output(["ffmpeg","-v","error","-f","lavfi","-i","color=black:s=320x180:r=30:d=2","-filter_complex_script",str(graph),"-map","[vout]","-an","-pix_fmt","gray","-f","rawvideo","-"])
    size=320*180
    frame=lambda n: raw[n*size:(n+1)*size]
    assert max(frame(5))==0  # Before first spoken word.
    if animation == "fade":
        # Actual libass pixels: visible on its first frame, then brighter each frame.
        assert 0 < sum(frame(6)) < sum(frame(7)) < sum(frame(8)) < sum(frame(10))
    if animation == "slide_left":
        centre=lambda n: sum(i%320 for i,v in enumerate(frame(n)) if v>100)/sum(v>100 for v in frame(n))
        steps=[centre(n)-centre(n+1) for n in (6,7,8)]
        # Near-equal linear steps (about 3 px at 320 wide), not a jump then a crawl.
        assert all(1.5 < step < 4.5 for step in steps) and max(steps)-min(steps) < 1.5
        assert centre(10)==centre(12)
    first,second=frame(15),frame(36)
    xs=[i%320 for i,v in enumerate(first) if v>100]
    assert xs and max(xs)<160  # Future SECOND must be invisible.
    # FIRST does not jump when SECOND is revealed.
    for y in range(180):
        assert first[y*320:y*320+max(xs)+2] == second[y*320:y*320+max(xs)+2]
    assert any(v>100 for i,v in enumerate(second) if i%320>160)
    assert max(frame(55))==0  # Silence stays blank.


def test_real_pop_frames_do_not_shove_the_steady_word(tmp_path):
    import shutil
    import subprocess
    from backend.app.services.exports import build_video_filter
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg unavailable")
    W,H=640,360
    t=timeline()
    t.update(clip_start=0,clip_end=2,crop_keyframes=[],layout="center")
    t["output"]=dict(format="source",width=W,height=H,fps=30)
    t["captions"]["style"].update(fontFamily="Arial",fontSize=250,animation="pop",animationDurationMs=120,animationIntensity=1.15,color="#ffffff",highlightColor="#ffffff",shadowEnabled=False,outlineWidth=0,maxWordsPerCard=2)
    t["captions"]["words"]=[dict(id="a",text="FIRST",start=.2,end=1),dict(id="b",text="GO",start=1,end=1.5)]
    ass=tmp_path/"test.ass"; ass.write_text(build_ass_document(t),encoding="utf-8-sig")
    graph=tmp_path/"test.filter"; graph.write_text(build_video_filter(t,ass,source_fps=30))
    raw=subprocess.check_output(["ffmpeg","-v","error","-f","lavfi","-i",f"color=black:s={W}x{H}:r=30:d=2","-filter_complex_script",str(graph),"-map","[vout]","-an","-pix_fmt","gray","-f","rawvideo","-"])
    def words(n):
        pixels=raw[n*W*H:(n+1)*W*H]
        lit=[(i%W,i//W) for i,v in enumerate(pixels) if v>100]
        columns=sorted({x for x,_ in lit})
        runs=[[columns[0],columns[0]]]
        for x in columns[1:]:
            if x-runs[-1][1]>9: runs.append([x,x])  # Letter gaps are narrower than the space.
            else: runs[-1][1]=x
        boxes=[]
        for left,right in runs:
            ys=[y for x,y in lit if left<=x<=right]
            boxes.append((left,right,min(ys),max(ys)))
        return boxes
    popping, settled = words(30), words(40)  # GO's first pop frame vs at rest.
    assert len(popping)==len(settled)==2
    assert popping[0]==settled[0]  # The old export shoved FIRST sideways during the pop.
    grown, rest = popping[1], settled[1]
    assert grown[1]-grown[0] > rest[1]-rest[0] and grown[3]-grown[2] > rest[3]-rest[2]
    # GO grows about its own centre, horizontally and vertically.
    assert abs((grown[0]+grown[1])-(rest[0]+rest[1])) <= 2
    assert abs((grown[2]+grown[3])-(rest[2]+rest[3])) <= 2


def test_slide_left_templates_validation_and_scene_boundary_continuity():
    from backend.app.domain import validate_timeline
    from backend.app.services.templates import validate_template_config
    from backend.tests.test_templates import template_config
    t=timeline()
    t["captions"]["style"].update(animation="slide_left",animationDurationMs=120)
    t["output"]=dict(width=1080,height=1920,fps=25)
    t["camera_scenes"]=[dict(id="a",start=12,end=12.05,crop=t["crop"]),dict(id="b",start=12.05,end=20,crop=t["crop"],caption_position=80)]
    t["crop_keyframes"]=[]
    saved=validate_timeline(t)
    assert saved["captions"]["style"]["animation"]=="slide_left"
    assert validate_template_config(template_config("slide_left"))["captions"]["animation"]=="slide_left"
    doc=build_ass_document(saved)
    assert r"\move" not in doc
    by_start={line.split(",")[1]: line.split(",") for line in _dialogues(doc)}
    # 30, 20 px right of centre via opposite margins (wrap width unchanged)...
    assert by_start["0:00:00.00"][5:7]==["95","35"] and by_start["0:00:00.02"][5:7]==["85","45"]
    # ...and the camera seam at 0.05 carries on the same entrance (10 px), in the new position.
    resumed=by_start["0:00:00.06"]
    assert resumed[5:7]==["75","55"] and resumed[7]!=by_start["0:00:00.00"][7]
    assert by_start["0:00:00.10"][5:7]==["0","0"]
