"""Check rendered RGB, not just the hex strings written to ASS."""
from collections import Counter
import shutil
import subprocess

import pytest

from backend.app.services.exports import build_ass_document, build_video_filter
from backend.tests.test_export_command import timeline


def test_generated_captions_opt_out_of_legacy_colour_mangling():
    assert "YCbCr Matrix: None\n" in build_ass_document(timeline())


@pytest.mark.parametrize("matrix", ["bt709", "smpte170m"])
@pytest.mark.parametrize("animation", ["none", "highlight"])
@pytest.mark.parametrize("colour", ["#FF4FA3", "#B8FF3D", "#77D9FF"])
def test_encoded_subtitle_colour_matches_editor_rgb(tmp_path, matrix, animation, colour):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg unavailable")
    value = timeline()
    value.update(clip_start=0, clip_end=.2, layout="center", crop_keyframes=[])
    value["output"] = dict(format="source", width=640, height=360, fps=30)
    value["captions"]["style"].update(
        fontFamily="Arial Black", fontSize=450, color=colour,
        highlightColor=colour, animation=animation, outlineWidth=0,
        shadowEnabled=False, verticalPosition=70,
    )
    value["captions"]["words"] = [dict(id="a", text="PINK", start=0, end=.2)]
    ass = tmp_path / "colour.ass"
    ass.write_text(build_ass_document(value), encoding="utf-8-sig")
    graph = tmp_path / "colour.filter"
    graph.write_text(build_video_filter(value, ass).replace(
        "[0:v]", f"[0:v]setparams=colorspace={matrix}:range=limited,"
    ), encoding="utf-8")
    video = tmp_path / "colour.mp4"
    subprocess.run([
        ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
        "color=black:s=640x360:r=30:d=0.2", "-filter_complex_script", str(graph),
        "-map", "[vout]", "-an", "-c:v", "libx264", "-crf", "19",
        "-pix_fmt", "yuv420p", str(video),
    ], check=True, capture_output=True)
    raw = subprocess.check_output([
        ffmpeg, "-v", "error", "-i", str(video), "-frames:v", "1",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    # Large glyph interiors avoid antialiasing/chroma-subsampled edges.
    counts = Counter(zip(raw[0::3], raw[1::3], raw[2::3]))
    measured, count = max(
        ((rgb, count) for rgb, count in counts.items() if max(rgb) > 100 and max(rgb)-min(rgb) > 30),
        key=lambda item: item[1],
    )
    expected = tuple(int(colour[i:i+2], 16) for i in (1, 3, 5))
    assert count > 200
    # Allow ordinary H.264/YUV rounding, not a matrix-induced shade change.
    assert max(abs(a-b) for a, b in zip(measured, expected)) <= 4, (measured, expected)
