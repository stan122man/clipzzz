from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.domain import validate_timeline
from backend.app.services.caption_motion import caption_motion_encoded
from backend.app.services.exports import (
    ExportError,
    ExportService,
    build_ass_document,
    build_export_command,
    build_video_filter,
    verify_source_for_export,
    _wrap_overlay_text,
)
from backend.app.services.fonts import FontService
from backend.app.services.templates import TemplateService, validate_template_config
from backend.app.services.timelines import TimelineService
from backend.app.services.operations import StudioOperations


def timeline():
    return {
        "clip_start": 12.0,
        "clip_end": 20.0,
        "layout": "center",
        "crop": {"x": 0.5, "y": 0.5, "zoom": 1.1},
        "crop_keyframes": [
            {"id": "a", "time": 12.0, "x": 0.3, "y": 0.5, "zoom": 1.1},
            {"id": "b", "time": 18.0, "x": 0.7, "y": 0.4, "zoom": 1.1},
        ],
        "volume": 0.9,
        "captions": {
            "words": [
                {"id": "w1", "text": "Jamie", "originalText": "chain", "start": 12.0, "end": 12.5, "lineBreakAfter": False},
                {"id": "w2", "text": "Winter", "originalText": "Winter", "start": 12.5, "end": 13.0, "lineBreakAfter": True},
            ],
            "style": {
                "fontFamily": "Arial Black",
                "fontSize": 54,
                "color": "#ffffff",
                "highlightColor": "#b8ff3d",
                "outlineColor": "#101319",
                "verticalPosition": 72,
                "uppercase": False,
            },
        },
        "keep_pauses": True,
    }


def test_ass_times_are_relative_to_nonzero_clip_start():
    document = build_ass_document(timeline())
    assert "Dialogue: 0,0:00:00.00,0:00:00.50" in document
    assert "Dialogue: 0,0:00:00.50,0:00:01.00" in document
    assert "Dialogue: 0,0:00:01.00,0:00:01.15" in document
    neutral_tail = next(line for line in document.splitlines() if line.startswith("Dialogue: 0,0:00:01.00,0:00:01.15"))
    assert r"\1c&H003DFFB8&" not in neutral_tail
    assert "0:00:12.00" not in document
    assert r"{\1c&H003DFFB8&\alpha&H00&}Jamie" in document
    assert r"{\1c&H00FFFFFF&\alpha&H00&}Winter" in document
    assert r"{\kf" not in document
    assert "WrapStyle: 0" in document


@pytest.mark.parametrize("card_size", [1, 3])
@pytest.mark.parametrize("animation", ["none", "highlight", "fade"])
def test_caption_micro_gaps_do_not_flash_blank_or_reveal_next_word_early(card_size, animation):
    value = timeline()
    value["captions"]["style"].update(maxWordsPerCard=card_size, animation=animation)
    value["captions"]["words"] = [
        {"id": "a", "text": "Not", "originalText": "Not", "start": 12., "end": 12.2},
        {"id": "b", "text": "flickering", "originalText": "flickering", "start": 12.42, "end": 12.8},
        {"id": "c", "text": "Later", "originalText": "Later", "start": 14., "end": 14.3},
    ]
    original = json.dumps(value, sort_keys=True)
    lines = [line for line in build_ass_document(value).splitlines() if line.startswith("Dialogue:")]
    # The first card stays up across the micro-gap (a fade splits it per frame).
    first = [line for line in lines if line.split(",")[1] < "0:00:00.42"]
    assert first[0].split(",")[1] == "0:00:00.00" and max(line.split(",")[2] for line in first) == "0:00:00.42"
    for line in first:
        if card_size == 3:
            assert r"\alpha&HFF&}flickering" in line
        else:
            assert "flickering" not in line
    assert any(line.startswith("Dialogue: 0,0:00:00.42,") for line in lines)
    assert any(line.startswith("Dialogue: 0,0:00:00.80,0:00:00.95") for line in lines)
    assert not any(line.startswith("Dialogue: 0,0:00:00.20,") for line in lines)
    assert json.dumps(value, sort_keys=True) == original


def test_line_break_keeps_following_word_in_the_same_caption_card():
    value = timeline()
    value["captions"]["words"] = [
        {"id": "w1", "text": "First", "originalText": "First", "start": 12.0, "end": 12.3, "lineBreakAfter": True},
        {"id": "w2", "text": "second", "originalText": "second", "start": 12.3, "end": 12.6, "lineBreakAfter": False},
        {"id": "w3", "text": "third", "originalText": "third", "start": 12.6, "end": 12.9, "lineBreakAfter": False},
    ]
    document = build_ass_document(value)
    dialogue_lines = [line for line in document.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogue_lines) == 4
    assert "First" in dialogue_lines[0] and r"\alpha&HFF&}second" in dialogue_lines[0]
    assert r"First\N" in dialogue_lines[1]
    assert "second" in dialogue_lines[1] and r"\alpha&HFF&}third" in dialogue_lines[1]
    assert "second" in dialogue_lines[-1] and "third" in dialogue_lines[-1]


def test_captions_reveal_on_speech_and_clear_during_a_long_silence():
    value = timeline()
    value["clip_start"] = 0.0
    value["clip_end"] = 10.0
    value["captions"]["words"] = [
        {"id": "w1", "text": "Wait", "originalText": "Wait", "start": 1.0, "end": 1.4, "lineBreakAfter": False},
        {"id": "w2", "text": "for", "originalText": "for", "start": 1.5, "end": 1.8, "lineBreakAfter": False},
        {"id": "w3", "text": "it", "originalText": "it", "start": 4.5, "end": 4.8, "lineBreakAfter": False},
    ]

    dialogue_lines = [line for line in build_ass_document(value).splitlines() if line.startswith("Dialogue:")]
    assert "Wait" in dialogue_lines[0] and r"\alpha&HFF&}for" in dialogue_lines[0]
    assert any("0:00:01.50,0:00:01.80" in line and "Wait" in line and "for" in line for line in dialogue_lines)
    assert any("0:00:01.80,0:00:01.95" in line and "Wait" in line and "for" in line for line in dialogue_lines)
    assert not any("0:00:01.95,0:00:04.50" in line for line in dialogue_lines)
    # A long silence never shifts an audio-aligned start.
    assert any("0:00:04.50,0:00:04.80" in line and "it" in line and "Wait" not in line for line in dialogue_lines)


def test_caption_position_changes_per_camera_scene_in_export(monkeypatch):
    monkeypatch.setattr("backend.app.services.exports.caption_font_ass_scale", lambda *args, **kwargs: 1.0)
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 13.0, "crop": {"x": .3, "y": .5, "zoom": 1}, "caption_position": 30},
        {"id": "two", "start": 13.0, "end": 20.0, "crop": {"x": .7, "y": .5, "zoom": 1}, "caption_position": 76},
    ]
    value["captions"]["words"] = [
        {"id": "early", "text": "Early", "originalText": "Early", "start": 12.2, "end": 12.95, "lineBreakAfter": False},
        {"id": "late", "text": "Late", "originalText": "Late", "start": 13.3, "end": 13.6, "lineBreakAfter": False},
    ]

    dialogue_lines = [line for line in build_ass_document(validate_timeline(value)).splitlines() if line.startswith("Dialogue:")]
    early = next(line for line in dialogue_lines if "Early" in line)
    late = next(line for line in dialogue_lines if "Late" in line)

    # ASS event MarginV overrides the global style for each camera chunk. The
    # short reading tail follows the scene position; the next speech card is fresh.
    assert ",Clipzzz,,0,0,1344,," in early
    assert ",Clipzzz,,0,0,461,," in late
    assert "Early" not in late and "Late" in late
    held_after_boundary = next(
        line for line in dialogue_lines
        if line.startswith("Dialogue: 0,0:00:01.00,") and "Early" in line and "Late" not in line
    )
    assert ",Clipzzz,,0,0,461,," in held_after_boundary


def test_template_caption_animation_and_card_size_are_rendered():
    value = timeline()
    value["captions"]["style"].update({
        "animation": "pop",
        "animationDurationMs": 140,
        "animationIntensity": 1.12,
        "maxWordsPerCard": 1,
    })
    document = build_ass_document(value)
    dialogue_lines = [line for line in document.splitlines() if line.startswith("Dialogue:")]
    # One word per card; each pop is baked as equal 30fps steps from 112%, then rests.
    assert all(not ("Jamie" in line and "Winter" in line) for line in dialogue_lines)
    jamie = [line for line in dialogue_lines if "Jamie" in line]
    assert [line.split("fscx")[1].split("\\")[0] for line in jamie[:5]] == ["112.000", "109.143", "106.286", "103.429", "100.571"]
    assert r"\fscx" not in jamie[5] and r"\t(" not in document


@pytest.mark.parametrize("fps", [None, 24.0])
def test_reordered_caption_holds_cannot_reappear_before_they_are_spoken(fps):
    value = timeline()
    value.update(clip_start=10.0, clip_end=18.0)
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id":str(i), "start":10+i*2, "end":12+i*2, "crop":value["crop"]}
        for i in range(4)
    ]
    value["scene_order"] = ["0", "3", "1", "2"]
    value["captions"]["style"]["maxWordsPerCard"] = 1
    value["captions"]["style"]["uppercase"] = False
    value["captions"]["words"] = [
        {"id":text,"text":text,"start":start,"end":end,"lineBreakAfter":False}
        for text,start,end in [("Opening",10.1,10.5),("yep",13.8,14.0),("prison",14.8,15.1),("kinda",15.5,15.8),("Australian",16.2,16.7)]
    ]
    def seconds(value):
        h,m,s = map(float,value.split(":"))
        return h*3600+m*60+s
    events = []
    for line in build_ass_document(value,source_fps=fps).splitlines():
        if line.startswith("Dialogue:"):
            fields = line.split(",",9)
            events.append((seconds(fields[1]),seconds(fields[2]),fields[9]))
    for time in {event[0] for event in events}:
        assert sum(start <= time < end for start,end,_ in events) <= 1
    assert all(text not in event[2] for event in events if event[0] < 4 for text in ("yep","prison","kinda"))
    assert any(start <= 2.5 < end and "Australian" in text for start,end,text in events)
    assert any("prison" in text for _,_,text in events)  # Fixed, not deleted.


def test_slow_one_word_fade_is_preserved_in_export():
    value = timeline()
    value["captions"]["style"].update({
        "animation": "fade",
        "animationDurationMs": 900,
        "maxWordsPerCard": 1,
    })
    document = build_ass_document(value)
    dialogue_lines = [line for line in document.splitlines() if line.startswith("Dialogue:")]
    # A requested slow fade is capped to half the word's interval, leaving time fully readable.
    for word, onset, solid in (("Jamie", "0:00:00.00", "0:00:00.25"), ("Winter", "0:00:00.50", "0:00:00.75")):
        steps = [line for line in dialogue_lines if word in line]
        assert steps[0].split(",")[1] == onset and r"\alpha&HF" not in steps[0]  # Visible first frame.
        solid_line = next(line for line in steps if r"\alpha&H00&" in line)
        assert solid_line.split(",")[1] == solid
    assert all(not ("Jamie" in line and "Winter" in line) for line in dialogue_lines)


def test_caption_cards_never_overlap_and_render_twice_at_a_card_change():
    value = timeline()
    value["captions"]["style"]["maxWordsPerCard"] = 6
    value["captions"]["words"] = [
        {
            "id": f"w{index}", "text": f"word{index}", "originalText": f"word{index}",
            "start": 12 + index * 0.2, "end": 12 + (index + 1) * 0.2,
            "lineBreakAfter": False,
        }
        for index in range(12)
    ]
    dialogue_lines = [line for line in build_ass_document(value).splitlines() if line.startswith("Dialogue:")]

    def seconds(value: str) -> float:
        hours, minutes, seconds = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    spans = [(seconds(parts[1]), seconds(parts[2])) for line in dialogue_lines if (parts := line.split(",", 3))]
    assert len(spans) == 13
    assert all(current[1] <= following[0] for current, following in zip(spans, spans[1:]))


def test_opus_style_font_decoration_shadow_and_caption_visibility_are_rendered():
    value = validate_timeline(timeline())
    value["captions"]["style"].update({
        "fontWeight": 400,
        "italic": True,
        "underline": True,
        "shadowEnabled": True,
        "shadowColor": "#112233",
        "shadowX": 3,
        "shadowY": -2,
        "shadowBlur": 5,
    })
    document = build_ass_document(value)
    style_line = next(line for line in document.splitlines() if line.startswith("Style: Clipzzz"))
    assert ",0,-1,-1,0,100,100" in style_line
    assert r"\4c&H00332211&\xshad3\yshad-2\blur5" in document

    value["captions"]["style"]["enabled"] = False
    hidden_document = build_ass_document(value)
    assert "Dialogue:" not in hidden_document


def test_caption_design_units_scale_to_source_and_landscape_outputs_like_preview(monkeypatch):
    # Isolate canvas scaling from the machine's installed font metrics.
    monkeypatch.setattr("backend.app.services.exports.caption_font_ass_scale", lambda *args, **kwargs: 1.0)
    value = validate_timeline(timeline())
    value["output"] = {"format": "source", "width": 720, "height": 1280, "fps": 30}
    value["captions"]["style"].update({
        "fontSize": 54,
        "outlineWidth": 6,
        "shadowX": 3,
        "shadowY": 3,
        "shadowBlur": 6,
    })
    document = build_ass_document(value)
    style_line = next(line for line in document.splitlines() if line.startswith("Style: Clipzzz"))
    # 720x1280 is exactly two thirds of the editor's 1080x1920 design canvas.
    assert "Style: Clipzzz,Arial Black,36," in style_line
    assert ",100,100,-0.54,0,1,2,2,2,43,43," in style_line
    assert r"\xshad2\yshad2\blur4" in document

    value["output"] = {"format": "landscape_16_9", "width": 1920, "height": 1080, "fps": 30}
    landscape = build_ass_document(value)
    landscape_style = next(line for line in landscape.splitlines() if line.startswith("Style: Clipzzz"))
    assert "Style: Clipzzz,Arial Black,30," in landscape_style
    assert ",1,5.333," in landscape_style
    assert ",115,115," in landscape_style


def test_text_font_fallback_is_shared_with_the_browser_preview():
    value = timeline()
    value["tag"] = "MATCH ME"
    value["text_style"] = {
        "fontFamily": "Montserrat", "fontSize": 64, "fontWeight": 900,
        "italic": False, "underline": False, "color": "#ffffff",
        "backgroundColor": "#000000", "backgroundEnabled": False,
        "borderRadius": 0, "width": 75, "align": "center",
    }
    rendered = build_video_filter(validate_timeline(value), Path("C:/cache/captions.ass"))
    assert "fontfile='C\\:/Windows/Fonts/arialbd.ttf'" in rendered


def test_opus_style_text_overlay_font_colour_background_and_position_are_exported():
    value = timeline()
    value.update({
        "tag": "TREE PLAN",
        "tag_start": 14,
        "tag_end": 18,
        "tag_position": {"x": 12, "y": 18},
        "text_style": {
            "fontFamily": "Impact", "fontSize": 72, "fontWeight": 900,
            "italic": False, "underline": False, "color": "#44AAFF",
            "backgroundColor": "#112233", "backgroundEnabled": True,
            "borderRadius": 10, "width": 75, "align": "center",
        },
    })
    rendered = build_video_filter(validate_timeline(value), Path("C:/cache/captions.ass"))
    assert "fontfile='C\\:/Windows/Fonts/impact.ttf'" in rendered
    assert "fontcolor=0x44AAFF:fontsize=72" in rendered
    assert "boxw=810:text_align=center" in rendered
    assert "x=129:y=345" in rendered
    assert "box=1:boxcolor=0x112233@0.8:boxborderw=10|20|10|20" in rendered
    assert "enable='between(t,2.000,6.000)'" in rendered


def test_multiple_text_layers_export_with_independent_timing_style_and_underline():
    value = timeline()
    value["text_overlays"] = [
        {
            "id": "first", "text": "FIRST: HOOK", "start": 12.0, "end": 14.0, "x": 10, "y": 20,
            "style": {"fontFamily": "Impact", "fontSize": 72, "fontWeight": 900, "italic": False,
                      "underline": True, "color": "#44AAFF", "backgroundColor": "#000000",
                      "backgroundEnabled": False, "borderRadius": 10, "width": 75, "align": "center"},
        },
        {
            "id": "second", "text": "PAYOFF", "start": 18.0, "end": 20.0, "x": 15, "y": 70,
            "style": {"fontFamily": "Arial", "fontSize": 54, "fontWeight": 400, "italic": False,
                      "underline": False, "color": "#FFFFFF", "backgroundColor": "#112233",
                      "backgroundEnabled": True, "borderRadius": 4, "width": 60, "align": "left"},
        },
    ]
    rendered = build_video_filter(validate_timeline(value), Path("C:/cache/captions.ass"))
    assert "text='FIRST\\: HOOK'" in rendered
    assert "enable='between(t,0.000,2.000)'" in rendered
    assert "drawbox=" in rendered
    assert "text='PAYOFF'" in rendered
    assert "enable='between(t,6.000,8.000)'" in rendered
    assert "boxcolor=0x112233@0.8:boxborderw=6|11|6|11" in rendered


def test_auto_censor_masks_captions_and_mutes_only_the_matching_output_time():
    value = timeline()
    value["censor_ranges"] = [{"id": "censor-jamie", "start": 12.0, "end": 12.5, "source": "system"}]
    validated = validate_timeline(value)
    document = build_ass_document(validated)
    assert "*****" in document
    assert "Jamie" not in document

    rendered = build_video_filter(validated, Path("C:/cache/captions.ass"))
    assert "[vout]" in rendered
    command = build_export_command("ffmpeg", Path(__file__), Path("out.mp4"), Path("C:/cache/captions.ass"), validated, encoder="libx264")
    filter_complex = command[command.index("-filter_complex") + 1]
    assert "volume=0:enable='between(t,0.000,0.500)'" in filter_complex


def test_speaker_colours_use_stable_per_speaker_caption_overrides():
    value = timeline()
    value["captions"]["style"]["speakerColors"] = True
    value["captions"]["words"][0]["speaker"] = "SPEAKER_00"
    value["captions"]["words"][1]["speaker"] = "SPEAKER_01"
    document = build_ass_document(validate_timeline(value))
    # Each speaker receives a stable ASS primary-colour override while the
    # current-word highlight still wins during its active interval.
    assert r"\1c&H00" in document
    speaker_overrides = set(re.findall(r"\\1c(&H00[0-9A-F]{6}&)", document))
    assert len(speaker_overrides) >= 2


def test_auto_emoji_text_layers_use_the_installed_windows_emoji_font():
    value = timeline()
    value["text_overlays"] = [{
        "id": "emoji-auto-fire", "text": "🔥", "start": 12, "end": 13, "x": 72, "y": 20,
        "style": {"fontFamily": "Segoe UI Emoji", "fontSize": 96, "fontWeight": 400, "italic": False,
                  "underline": False, "color": "#ffffff", "backgroundColor": "#000000",
                  "backgroundEnabled": False, "borderRadius": 0, "width": 18, "align": "center"},
    }]
    rendered = build_video_filter(validate_timeline(value), Path("C:/cache/captions.ass"))
    assert "fontfile='C\\:/Windows/Fonts/seguiemj.ttf'" in rendered


def test_free_media_overlay_exports_at_its_canvas_size_and_position():
    value = timeline()
    value["overlays"] = [{
        "id": "tree", "asset": "C:/cache/tree.png", "start": 13, "end": 15,
        "placement": "free", "asset_start": 0, "x": 20, "y": 25, "width": 40,
    }]
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert "[1:v]scale=432:-2[ov0]" in rendered
    assert "overlay=216:480:enable='between(t,1.000,3.000)'" in rendered


@pytest.mark.parametrize("extension", ["png", "mp4"])
def test_split_broll_pieces_keep_geometry_and_movie_offset(extension):
    value = timeline()
    value["overlays"] = [
        {"id": "left", "asset": f"C:/cache/cow.{extension}", "start": 13, "end": 15,
         "placement": "free", "asset_start": 3, "x": -20, "y": 25, "width": 140, "height": 30},
        {"id": "right", "asset": f"C:/cache/cow.{extension}", "start": 15, "end": 18,
         "placement": "free", "asset_start": 5, "x": -20, "y": 25, "width": 140, "height": 30},
    ]
    valid = validate_timeline(value, 30)
    assert [o["asset_start"] for o in valid["overlays"]] == [3, 5]
    rendered = build_video_filter(valid, Path("C:/cache/captions.ass"))
    assert "between(t,1.000,3.000)" in rendered
    assert "between(t,3.000,6.000)" in rendered
    assert rendered.count("scale=1512:576,setsar=1") == 2
    assert rendered.count("overlay=-216:480:") == 2
    if extension == "mp4":
        assert "trim=3.000:5.000" in rendered
        assert "trim=5.000:8.000" in rendered


def test_export_command_is_argv_and_has_keyframe_interpolation():
    value = timeline()
    ass = Path("C:/Clipzzz/cache/captions.ass")
    output = Path("C:/Clipzzz/output/clip.partial.mp4")
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), output, ass, value)
    assert command[0] == "ffmpeg"
    assert command[command.index("-ss") + 1] == "12.000"
    assert command[command.index("-t") + 1] == "8.000"
    assert command.index("-t") < command.index("-i")  # Input-bound duration must not pad a compressed cut timeline.
    assert command[command.index("-c:v") + 1] == "h264_nvenc"
    assert command[command.index("-preset") + 1] == "p7"
    assert command[command.index("-tune") + 1] == "hq"
    assert command[command.index("-multipass") + 1] == "fullres"
    assert command[command.index("-profile:v") + 1] == "high"
    assert command[command.index("-ac") + 1] == "2"
    assert command[command.index("-b:a") + 1] == "320k"
    assert command[-1] == str(output)
    video_filter = command[command.index("-filter_complex") + 1]
    assert "if\\(lt" not in video_filter  # functions stay valid; only commas are escaped
    assert "if(lte(t" in video_filter
    assert "if(gte(t" in video_filter
    assert r"\," in video_filter
    assert "[vout]" in video_filter


def test_export_command_mixes_uploaded_music_without_changing_source_timing(tmp_path):
    music = tmp_path / "theme.mp3"
    music.write_bytes(b"fixture")
    value = timeline()
    value["music"] = {"asset": str(music), "name": "theme.mp3", "start": 13, "end": 19, "asset_start": 2, "volume": .2, "fade_in": .5, "fade_out": 1}
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)
    rendered = command[command.index("-filter_complex") + 1]
    assert str(music) in command
    music_input = command.index(str(music))
    assert command[music_input - 3:music_input + 1] == ["-stream_loop", "-1", "-i", str(music)]
    assert "atrim=start=2.000:end=8.000" in rendered
    assert "afade=t=in:st=0:d=0.500,afade=t=out:st=5.000:d=1.000" in rendered
    assert "volume=0.200000" in rendered and "adelay=1000:all=1[atrack0]" in rendered
    assert "amix=inputs=2:duration=first" in rendered
    assert command[command.index("-map") + 1] == "[vout]"
    assert "[aout]" in command


def test_export_command_smoothly_ducks_music_only_while_captioned_speech_is_active(tmp_path):
    music = tmp_path / "theme.wav"
    music.write_bytes(b"fixture")
    value = timeline()
    value["music"] = {
        "asset": str(music), "name": music.name, "start": 12, "end": 20,
        "asset_start": 0, "volume": .2, "ducking": .65,
    }
    command = build_export_command(
        "ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value,
    )
    rendered = command[command.index("-filter_complex") + 1]
    assert "[abase]asplit=2[abaseout][duckbase0]" in rendered
    assert "between(t,0.000,1.180)" in rendered
    assert "[musicraw0][duckside0]sidechaincompress=threshold=0.025:ratio=12:attack=80:release=300:mix=0.650[atrack0]" in rendered
    assert "[abaseout][atrack0]amix=inputs=2:duration=first" in rendered


def test_export_command_mixes_music_and_generated_voiceover_as_separate_inputs(tmp_path):
    music = tmp_path / "theme.mp3"
    voice = tmp_path / "hook.wav"
    music.write_bytes(b"music")
    voice.write_bytes(b"voice")
    value = timeline()
    value["music"] = {"asset": str(music), "name": music.name, "start": 12, "end": 20, "asset_start": 0, "volume": .15}
    value["voiceover"] = {"asset": str(voice), "name": voice.name, "start": 12, "end": 15, "asset_start": 0, "volume": 1}
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)
    rendered = command[command.index("-filter_complex") + 1]
    assert "[1:a:0]" in rendered and "[2:a:0]" in rendered
    assert "[abase][atrack0][atrack1]amix=inputs=3:duration=first" in rendered
    music_input = command.index(str(music))
    voice_input = command.index(str(voice))
    assert command[music_input - 3:music_input + 1] == ["-stream_loop", "-1", "-i", str(music)]
    assert command[voice_input - 1:voice_input + 1] == ["-i", str(voice)]


def test_export_command_mixes_and_ducks_multiple_music_segments_independently(tmp_path):
    intro = tmp_path / "intro.wav"
    ending = tmp_path / "ending.wav"
    intro.write_bytes(b"intro")
    ending.write_bytes(b"ending")
    value = timeline()
    value["music"] = {"asset": str(intro), "name": intro.name, "start": 12, "end": 16, "asset_start": 0, "volume": .2, "ducking": .65}
    value["music_tracks"] = [{"id": "ending", "asset": str(ending), "name": ending.name, "start": 16, "end": 20, "asset_start": 1, "volume": .3, "ducking": .35}]
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)
    rendered = command[command.index("-filter_complex") + 1]
    assert command[command.index(str(intro)) - 3:command.index(str(intro)) + 1] == ["-stream_loop", "-1", "-i", str(intro)]
    assert command[command.index(str(ending)) - 3:command.index(str(ending)) + 1] == ["-stream_loop", "-1", "-i", str(ending)]
    assert "[abase]asplit=3[abaseout][duckbase0][duckbase1]" in rendered
    assert "[musicraw0][duckside0]sidechaincompress" in rendered
    assert "mix=0.650[atrack0]" in rendered
    assert "[musicraw1][duckside1]sidechaincompress" in rendered
    assert "mix=0.350[atrack1]" in rendered
    assert "atrim=start=1.000:end=5.000" in rendered
    assert "amix=inputs=3:duration=first" in rendered


def test_export_command_mixes_multiple_auto_sound_effects_at_their_own_times(tmp_path):
    pop = tmp_path / "pop.wav"
    impact = tmp_path / "impact.wav"
    pop.write_bytes(b"pop")
    impact.write_bytes(b"impact")
    value = timeline()
    value["sound_effects"] = [
        {"id": "pop", "asset": str(pop), "name": pop.name, "start": 12.5, "end": 12.78, "asset_start": 0, "volume": .5, "style": "pop"},
        {"id": "impact", "asset": str(impact), "name": impact.name, "start": 18, "end": 18.48, "asset_start": 0, "volume": .7, "style": "impact"},
    ]
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)
    rendered = command[command.index("-filter_complex") + 1]
    assert str(pop) in command and str(impact) in command
    assert "volume=0.500000,adelay=500:all=1[atrack0]" in rendered
    assert "volume=0.700000,adelay=6000:all=1[atrack1]" in rendered
    assert "amix=inputs=3:duration=first" in rendered


def test_speech_enhancement_uses_a_real_denoise_filter_and_complex_audio_map(tmp_path):
    value = timeline()
    value["speech_enhance"] = True
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), tmp_path / "out.mp4", tmp_path / "captions.ass", value)
    rendered = command[command.index("-filter_complex") + 1]
    assert "[0:a:0]afftdn=nf=-25,volume=0.900000[aout]" in rendered
    assert "[aout]" in command
    assert "-af" not in command


def test_dense_camera_path_uses_balanced_conditions_instead_of_an_ffmpeg_depth_chain():
    value = timeline()
    value["clip_start"] = 0.0
    value["clip_end"] = 30.0
    value["crop_keyframes"] = [
        {
            "id": f"frame-{index}",
            "time": index * .3,
            "x": .5 + ((index % 17) - 8) * .01,
            "y": .5 + ((index % 13) - 6) * .008,
            "zoom": 1.1,
        }
        for index in range(100)
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    # The exact 99 linear segments are retained for both axes, but the first
    # branch now divides them roughly in half instead of nesting all 99 deep.
    assert rendered.count("if(lt(t") == 196
    assert "if(lt(t\\,14.700)" in rendered
    assert "if(gte(t\\,29.700)" in rendered
    assert len(rendered) < 30000


def test_background_filter_remains_1080x1920():
    value = timeline()
    value["layout"] = "background"
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert rendered.startswith("[0:v]split[vbg][vfg];")
    assert rendered.count("[0:v]") == 1
    assert "scale=1274:2266" in rendered
    assert "scale=1016:1440:force_original_aspect_ratio=decrease" in rendered
    assert "overlay=(W-w)*0.500000:(H-h)*0.500000:shortest=1" in rendered
    assert "colorchannelmixer=rr=.42:gg=.42:bb=.42,eq=saturation=.85" in rendered
    assert "boxblur" in rendered


def test_background_fit_exports_its_direct_canvas_position_and_size():
    value = timeline()
    value["layout"] = "background"
    value["fit_crop"] = {"x": .2, "y": .8, "zoom": 1.5}

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "scale=1522:2160:force_original_aspect_ratio=decrease" in rendered
    assert "overlay=(W-w)*0.200000:(H-h)*0.800000:shortest=1" in rendered


def test_top_bottom_filter_ends_with_the_source_instead_of_its_infinite_colour_background():
    value = timeline()
    value["layout"] = "top_bottom"
    value["output"] = {"format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 30}
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert "gradients=s=1080x1350:r=30.000000000:c0=0x141a22:c1=0x090c11" in rendered
    assert "scale=1080:784:force_original_aspect_ratio=increase,crop=1080:784" in rendered
    assert "[bg][fg]overlay=0:0:shortest=1,setsar=1" in rendered


def test_split_50_50_filter_builds_two_exact_equal_crops_with_a_centre_divider():
    value = timeline()
    value["layout"] = "split_50_50"
    value["crop_keyframes"] = []
    value["crop"] = {"x": 0.14, "y": 0.5, "zoom": 1.0}

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert rendered.startswith("[0:v]split[vupper][vlower];")
    assert rendered.count("crop=1080:960") == 2
    assert "(in_w-out_w)*(0.140000)" in rendered
    assert "(in_w-out_w)*(1-(0.140000))" in rendered
    assert "[upper][lower]vstack=2" in rendered
    assert "drawbox=x=0:y=958:w=1080:h=4" in rendered


@pytest.mark.parametrize(("layout", "lane_count"), [("three", 3), ("four", 4)])
def test_grid_layout_filter_builds_every_camera_lane(layout, lane_count):
    value = timeline()
    value["layout"] = layout
    value["crop_keyframes"] = []

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert f"[0:v]split={lane_count}" in rendered
    assert rendered.count("force_original_aspect_ratio=increase") == lane_count
    assert ("vstack=3" in rendered) is (layout == "three")
    assert (rendered.count("hstack=2") == 2) is (layout == "four")


def test_scene_based_four_layout_exports_all_independent_crops():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [{
        "id": "four", "start": 12.0, "end": 20.0, "layout": "four",
        "crop": {"x": .1, "y": .2, "zoom": 1.0},
        "secondary_crop": {"x": .3, "y": .4, "zoom": 1.1},
        "extra_crops": [
            {"x": .6, "y": .7, "zoom": 1.2},
            {"x": .9, "y": .8, "zoom": 1.3},
        ],
    }]

    rendered = build_video_filter(validate_timeline(value), Path("C:/cache/captions.ass"))

    assert "split=4[scenegridin0_0][scenegridin0_1][scenegridin0_2][scenegridin0_3]" in rendered
    for x in ("0.100000", "0.300000", "0.600000", "0.900000"):
        assert f"(in_w-out_w)*({x})" in rendered
    assert rendered.count("hstack=2") == 2
    assert "[scenegridtop0][scenegridbottom0]vstack=2" in rendered


def test_camera_scenes_render_as_hard_independent_edits_then_concat():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 15.0, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {
            "id": "two", "start": 15.0, "end": 20.0, "crop": {"x": .8, "y": .4, "zoom": 1.4},
            "keyframes": [
                {"id": "two-a", "time": 15.0, "x": .8, "y": .4, "zoom": 1.4},
                {"id": "two-b", "time": 19.0, "x": .65, "y": .45, "zoom": 1.4},
            ],
        },
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "[0:v]split=2[sceneinput0][sceneinput1]" in rendered
    assert "trim=start=0.000:end=3.000" in rendered
    assert "trim=start=3.000:end=8.000" in rendered
    assert "(in_w-out_w)*(0.200000)" in rendered
    assert r"if(lte(t\,0.000)" in rendered
    assert "concat=n=2:v=1:a=0[vcomp]" in rendered


def test_millisecond_rounded_boundaries_snap_to_the_true_frame():
    """A 30fps frame at 10.0667s is STORED as 10.067 - fractionally past the
    frame. The boundary must still land on frame 302, not drift to 303 and
    leave one frame of the previous chunk's framing on screen."""

    value = timeline()
    value["clip_start"], value["clip_end"] = 0.0, 60.0
    value["crop_keyframes"] = []
    value["cuts"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 0.0, "end": 10.067, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 10.067, "end": 60.0, "crop": {"x": .8, "y": .5, "zoom": 1.0}},
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"), source_fps=30.0)

    assert "trim=start_frame=0:end_frame=302" in rendered
    assert "trim=start_frame=302:end_frame=1800" in rendered


def test_filter_script_keeps_huge_scene_graphs_off_the_command_line(tmp_path):
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": f"s{i}", "start": 12.0 + i * 0.05, "end": 12.0 + (i + 1) * 0.05, "crop": {"x": .5, "y": .5, "zoom": 1.0}}
        for i in range(160)
    ]
    script = tmp_path / "graph.filter"
    command = build_export_command(
        "ffmpeg", Path("C:/media/source.mp4"), tmp_path / "out.mp4", Path("C:/cache/captions.ass"),
        value, "libx264", 19, filter_script=script,
    )
    assert "-filter_complex_script" in command
    assert "-filter_complex" not in command
    assert script.is_file() and "concat" in script.read_text(encoding="utf-8")
    # the command itself stays far under the Windows argument limit
    assert len(" ".join(command)) < 4000


def test_cut_ending_on_a_frame_boundary_keeps_that_frame():
    """A head-trim cut ending exactly where the next scene starts must not
    swallow the scene's first frame - that shifted every later boundary."""

    value = timeline()
    value["clip_start"], value["clip_end"] = 0.0, 30.0
    value["crop_keyframes"] = []
    value["cuts"] = [{"id": "cut-head", "start": 1.0, "end": 2.0}]  # ends on-grid
    value["camera_scenes"] = [
        {"id": "one", "start": 0.0, "end": 15.0, "crop": {"x": .3, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 15.0, "end": 30.0, "crop": {"x": .7, "y": .5, "zoom": 1.0}},
    ]
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"), source_fps=25.0)
    # dropped frames are 25..49 (one second exactly); the select upper bound is
    # half a frame past frame 49, NOT past frame 50
    assert r"between(t\,0.980000\,1.980000)" in rendered, rendered[:200]


def test_mid_frame_clip_start_does_not_steal_a_frame_at_chunk_boundaries():
    """Frame-alignment regression: clip_start half-way between frames made
    every trim bound land exactly on a frame timestamp, pulling one old-shot
    frame into each chunk. Bounds must carry the sub-frame remainder."""

    value = timeline()
    value["clip_start"], value["clip_end"] = 10.02, 20.02  # x25 = 250.5: mid-frame
    value["crop_keyframes"] = []
    value["cuts"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 10.02, "end": 12.08, "crop": {"x": .3, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 12.08, "end": 20.02, "crop": {"x": .7, "y": .5, "zoom": 1.0}},
    ]
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"), source_fps=25.0)
    # Source frame 302 minus first decoded frame 251 = kept index 51.
    # Frame indices do not depend on the decoder's sub-frame timestamp offset.
    assert "trim=start_frame=0:end_frame=51" in rendered
    assert "trim=start_frame=51:end_frame=250" in rendered


def test_export_keeps_source_cadence_when_rate_conversion_is_not_clean():
    value = timeline()  # template says 30 fps
    command_25 = build_export_command("ffmpeg", Path("C:/s.mkv"), Path("C:/o.mp4"), Path("C:/c.ass"), value, source_fps=25.0)
    assert command_25[command_25.index("-r") + 1] == "25"  # 25->30 would judder
    command_60 = build_export_command("ffmpeg", Path("C:/s.mkv"), Path("C:/o.mp4"), Path("C:/c.ass"), value, source_fps=60.0)
    assert command_60[command_60.index("-r") + 1] == "30"  # clean halving keeps 30
    command_default = build_export_command("ffmpeg", Path("C:/s.mkv"), Path("C:/o.mp4"), Path("C:/c.ass"), value)
    assert command_default[command_default.index("-r") + 1] == "30"


def test_post_gap_caption_starts_use_saved_speech_times_even_after_cuts():
    value = timeline()
    value["clip_start"], value["clip_end"] = 0.0, 30.0
    value["crop_keyframes"] = []
    value["cuts"] = [{"id": "cut-a", "start": 3.6, "end": 12.4}]
    value["captions"]["words"] = [
        {"id": "w1", "text": "hello", "originalText": "hello", "start": 1.0, "end": 1.4, "lineBreakAfter": False},
        # 1.6s audible silence: leave it blank, without changing speech timing.
        {"id": "w2", "text": "there", "originalText": "there", "start": 3.0, "end": 3.5, "lineBreakAfter": False},
        # 9.0s source gap but almost all of it is cut out -> audible gap tiny, no delay
        {"id": "w3", "text": "mate", "originalText": "mate", "start": 12.5, "end": 13.0, "lineBreakAfter": False},
    ]
    document = build_ass_document(value)
    lines = [line for line in document.splitlines() if line.startswith("Dialogue")]
    # w2 appears exactly on the saved speech timestamp.
    assert any(line.startswith("Dialogue: 0,0:00:03.00") for line in lines), lines[:6]
    # w3 keeps its true start: the pause was cut out, so no delay. Output time
    # is 12.5 - 8.8 = 3.7.
    assert any(line.startswith("Dialogue: 0,0:00:03.70") for line in lines), lines[-6:]


def test_frame_exact_cuts_keep_chunk_boundaries_on_the_true_source_frame():
    """Regression for the boundary camera jolt at a fractional source frame.

    Cuts with fractional durations (0.43s at 25fps = 10.75 frames) used to
    shift every later chunk boundary off its source frame, so a chunk's first
    frames rendered the neighbouring shot with the wrong crop.
    """

    value = timeline()
    value["clip_start"], value["clip_end"] = 0.0, 60.0
    value["crop_keyframes"] = []
    value["cuts"] = [
        {"id": "cut-a", "start": 0.0, "end": 0.43},
        {"id": "cut-b", "start": 5.44, "end": 5.9},
        {"id": "cut-c", "start": 21.31, "end": 23.87},
    ]
    value["camera_scenes"] = [
        {"id": "one", "start": 0.0, "end": 27.31, "crop": {"x": .626, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 27.31, "end": 60.0, "crop": {"x": .385, "y": .5, "zoom": 1.0}},
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"), source_fps=25.0)

    # Select bounds are half-open; scene trims address kept frames directly.
    for match in re.finditer(r"between\(t\\,([-\d.]+)\\,([\d.]+)\)", rendered):
        for bound in match.groups():
            assert abs((float(bound) + 0.02) * 25 - round((float(bound) + 0.02) * 25)) < 1e-6, bound
    # The chunk boundary maps to an exact whole number of kept frames:
    # 683 source frames before 27.31s minus 11+12+64 dropped = 596 frames.
    assert "trim=start_frame=0:end_frame=596" in rendered
    assert "trim=start_frame=596:end_frame=" in rendered


def test_motion_disabled_scene_exports_with_a_still_camera():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {
            "id": "two", "start": 12.0, "end": 20.0, "crop": {"x": .8, "y": .4, "zoom": 1.4},
            "motion_enabled": False,
            "keyframes": [
                {"id": "two-a", "time": 12.0, "x": .8, "y": .4, "zoom": 1.4},
                {"id": "two-b", "time": 19.0, "x": .2, "y": .45, "zoom": 1.4},
            ],
        },
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    # The keyframed pan is muted: the crop expression is the static position.
    assert "(in_w-out_w)*(0.800000)" in rendered
    assert r"if(lte(t\," not in rendered


def test_camera_scene_transitions_render_without_shortening_or_desyncing_the_clip():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 15.0, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 15.0, "end": 20.0, "crop": {"x": .8, "y": .5, "zoom": 1.0}},
    ]
    value["transition"] = {"enabled": True, "style": "cross_fade", "duration": .3}

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "[sceneraw0]tpad=stop_mode=clone:stop_duration=0.300,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[sceneout0]" in rendered
    assert "[sceneout0][sceneout1]xfade=transition=fade:duration=0.300:offset=3.000[vcomp]" in rendered
    assert "concat=n=2:v=1:a=0[vcomp]" not in rendered


def test_cross_zoom_uses_ffmpegs_real_zoom_transition():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 16.0, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 16.0, "end": 20.0, "crop": {"x": .8, "y": .5, "zoom": 1.0}},
    ]
    value["transition"] = {"enabled": True, "style": "cross_zoom", "duration": .25}
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert "xfade=transition=zoomin:duration=0.250:offset=4.000[vcomp]" in rendered


def test_legacy_tracker_keyframes_use_editor_scene_boundaries_for_transitions():
    value = timeline()
    value["crop_keyframes"] = [
        {"id": "left", "time": 12.0, "x": .2, "y": .5, "zoom": 1.1},
        {"id": "right", "time": 18.0, "x": .8, "y": .5, "zoom": 1.1},
    ]
    value["transition"] = {"enabled": True, "style": "cross_fade", "duration": .3}

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "split=2[sceneinput0][sceneinput1]" in rendered
    assert "trim=start=0.000:end=6.000" in rendered
    assert "trim=start=6.000:end=8.000" in rendered
    assert "xfade=transition=fade:duration=0.300:offset=6.000[vcomp]" in rendered


def test_scene_based_50_50_export_uses_an_independent_lower_crop():
    value = timeline()
    value["layout"] = "split_50_50"
    value["crop_keyframes"] = []
    value["camera_scenes"] = [{
        "id": "one", "start": 12.0, "end": 20.0,
        "crop": {"x": .12, "y": .5, "zoom": 1.0},
        "secondary_crop": {"x": .68, "y": .4, "zoom": 1.3},
    }]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "crop=1080:960:(in_w-out_w)*(0.120000)" in rendered
    assert "crop=1080:960:(in_w-out_w)*(0.680000)" in rendered
    assert "scale=1404:1248" in rendered


def test_camera_scenes_can_switch_layout_without_changing_neighbouring_scenes():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {
            "id": "fit", "start": 12.0, "end": 15.0, "layout": "background",
            "crop": {"x": .5, "y": .5, "zoom": 1.0},
            "fit_crop": {"x": .2, "y": .8, "zoom": 1.5},
        },
        {
            "id": "split", "start": 15.0, "end": 20.0, "layout": "split_50_50",
            "crop": {"x": .2, "y": .5, "zoom": 1.0},
            "secondary_crop": {"x": .8, "y": .5, "zoom": 1.0},
        },
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))

    assert "[scenefgin0]scale=1522:2160:force_original_aspect_ratio=decrease" in rendered
    assert "[scenebg0][scenefg0]overlay=(W-w)*0.200000:(H-h)*0.800000:shortest=1,setsar=1[sceneout0]" in rendered
    assert "crop=1080:960:(in_w-out_w)*(0.200000)" in rendered
    assert "crop=1080:960:(in_w-out_w)*(0.800000)" in rendered


def test_reordered_scenes_keep_video_audio_and_captions_in_the_same_order():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 15.0, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 15.0, "end": 20.0, "crop": {"x": .8, "y": .5, "zoom": 1.0}},
    ]
    value["scene_order"] = ["two", "one"]
    value["captions"]["words"] = [
        {"id": "early", "text": "Early", "originalText": "Early", "start": 12.2, "end": 12.5, "lineBreakAfter": False},
        {"id": "late", "text": "Late", "originalText": "Late", "start": 15.2, "end": 15.5, "lineBreakAfter": False},
    ]

    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert "[sceneinput0]trim=start=3.000:end=8.000" in rendered
    assert "[sceneinput1]trim=start=0.000:end=3.000" in rendered

    command = build_export_command("ffmpeg", Path("C:/in.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"), value)
    filters = command[command.index("-filter_complex") + 1]
    assert "atrim=start=3.000:end=8.000" in filters
    assert "atrim=start=0.000:end=3.000" in filters
    assert "[asequence0][asequence1]concat=n=2:v=0:a=1" in filters

    document = build_ass_document(value)
    late_line = next(line for line in document.splitlines() if "Late" in line)
    early_line = next(line for line in document.splitlines() if "Early" in line)
    assert document.index(late_line) < document.index(early_line)
    assert "Dialogue: 0,0:00:00.20" in late_line
    assert "Dialogue: 0,0:00:05.20" in early_line
    assert "concat=n=2:v=1:a=0[vcomp]" in rendered
    assert rendered.count("setsar=1") == 2


def test_source_order_scene_list_keeps_audio_continuous():
    value = timeline()
    value["crop_keyframes"] = []
    value["camera_scenes"] = [
        {"id": "one", "start": 12.0, "end": 15.0, "crop": {"x": .2, "y": .5, "zoom": 1.0}},
        {"id": "two", "start": 15.0, "end": 20.0, "crop": {"x": .8, "y": .5, "zoom": 1.0}},
    ]
    value["scene_order"] = ["one", "two"]

    command = build_export_command("ffmpeg", Path("C:/in.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"), value)
    filters = command[command.index("-filter_complex") + 1]

    assert "asequence" not in filters
    assert "atrim=" not in filters


def test_square_template_changes_ass_canvas_filter_and_frame_rate():
    value = timeline()
    value["output"] = {"format": "square_1_1", "width": 1080, "height": 1080, "fps": 25}
    document = build_ass_document(value)
    assert "PlayResX: 1080" in document
    assert "PlayResY: 1080" in document
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert "crop=1080:1080" in rendered
    command = build_export_command("ffmpeg", Path("C:/Media/source.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"), value)
    assert command[command.index("-r") + 1] == "25"


@pytest.mark.parametrize(
    ("output_format", "width", "height"),
    [
        ("portrait_9_16", 1080, 1920),
        ("portrait_4_5", 1080, 1350),
        ("square_1_1", 1080, 1080),
        ("landscape_16_9", 1920, 1080),
    ],
)
def test_every_template_format_reaches_ass_filter_and_export(output_format, width, height):
    value = timeline()
    value["output"] = {"format": output_format, "width": width, "height": height, "fps": 30}
    document = build_ass_document(value)
    assert f"PlayResX: {width}" in document
    assert f"PlayResY: {height}" in document
    rendered = build_video_filter(value, Path("C:/cache/captions.ass"))
    assert f"crop={width}:{height}" in rendered
    command = build_export_command("ffmpeg", Path("C:/in.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"), value)
    assert command[command.index("-r") + 1] == "30"


@pytest.mark.parametrize(
    ("template_id", "font", "animation", "animation_fragment"),
    [
        ("template-comic-clean-pop", "Arial Black", "pop", r"\fscx110.000\fscy110.000}Jamie"),
        ("template-stories-gold-fade", "Georgia", "fade", r"\alpha&HD3&}Jamie"),
    ],
)
def test_seeded_page_templates_flow_through_timeline_and_render_contract(tmp_path, template_id, font, animation, animation_fragment):
    db = Database(tmp_path / f"{template_id}.sqlite")
    db.migrate()
    template = TemplateService(db).get(template_id)
    base = validate_timeline(timeline(), source_duration=60)
    projected = TimelineService(db)._timeline_with_template(base, template)
    rendered_timeline = validate_timeline(projected, source_duration=60)

    assert rendered_timeline["template_id"] == template_id
    assert rendered_timeline["captions"]["style"]["fontFamily"] == font
    assert rendered_timeline["captions"]["style"]["animation"] == animation
    assert rendered_timeline["output"] == {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30}
    assert rendered_timeline["export"]["quality"] == 19

    document = build_ass_document(rendered_timeline)
    assert f"Style: Clipzzz,{font}," in document
    assert animation_fragment in document
    assert caption_motion_encoded(document, animation)
    video_filter = build_video_filter(rendered_timeline, Path("C:/cache/captions.ass"))
    assert "crop=1080:1920" in video_filter
    command = build_export_command(
        "ffmpeg", Path("C:/in.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"),
        rendered_timeline, quality=rendered_timeline["export"]["quality"],
    )
    assert command[command.index("-cq") + 1] == "19"


def test_ass_uses_custom_fonts_legacy_family_instead_of_falling_back(tmp_path):
    from backend.tests.test_fonts import fake_typographic_font

    fonts_dir = tmp_path / "custom-fonts"
    FontService(fonts_dir).import_bytes("stanley.ttf", fake_typographic_font())
    value = timeline()
    value["captions"]["style"]["fontFamily"] = "Clipzzz PT"

    document = build_ass_document(value, fonts_dir)

    assert "Style: Clipzzz,Clipzzz Extra Bold," in document


@pytest.mark.parametrize("height,expected", [(1920, 84.612), (960, 42.306)])
def test_custom_caption_size_matches_css_without_enlarging_outline(tmp_path, height, expected):
    from backend.tests.test_fonts import fake_metric_font
    FontService(tmp_path).import_bytes("metrics.ttf", fake_metric_font())
    value = timeline()
    value["captions"]["style"].update(fontFamily="Clipzzz PT", fontSize=66, outlineWidth=10, verticalPosition=57)
    value["output"] = {"format": "source", "width": 1080, "height": height, "fps": 30}
    doc = build_ass_document(value, tmp_path)
    fields = next(line for line in doc.splitlines() if line.startswith("Style:")).split(",")
    assert float(fields[2]) == expected
    assert float(fields[13]) == -.015 * 66 * height / 1920  # CSS letter spacing
    assert float(fields[16]) == 5  # stroke is independent of font metrics
    assert value["captions"]["style"]["fontSize"] == 66  # never alter saved edits


def test_overlay_wrap_preserves_explicit_lines_and_breaks_long_words():
    # Portable fallback deliberately uses a deterministic 6.5px advance.
    font = Path("missing-font.ttf")
    assert _wrap_overlay_text("one two\n\nthree", font, 10, 46) == ["one two", "", "three"]
    assert _wrap_overlay_text("abcdefghij", font, 10, 26) == ["abcd", "efgh", "ij"]
    assert _wrap_overlay_text("one two three", font, 10, 46) == ["one two", "three"]


@pytest.mark.skipif(not Path("C:/Windows/Fonts/ariblk.ttf").exists(), reason="Windows preview face")
def test_stories_headline_wraps_like_the_editor_instead_of_clipping():
    text = "The Stories Cast Were Sweating During the Avalanche Scene"
    value = timeline()
    value["text_overlays"] = [{"id": "headline", "text": text, "start": 12, "end": 20,
                              "x": 6.46, "y": 10.75,
                              "style": {"fontFamily": "Arial Black", "fontSize": 52, "width": 90}}]
    rendered = build_video_filter(validate_timeline(value), Path("captions.ass"))
    assert "text='The Stories Cast Were Sweating'" in rendered
    assert "text='During the Avalanche Scene'" in rendered
    assert f"text='{text}'" not in rendered
    assert ":y_align=baseline" in rendered


def test_agent_customized_template_reaches_timeline_ass_filter_and_export_contract(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "agent-template-render.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    operations = StudioOperations(config)
    preview = operations.interpret_agent_command(
        "Customize the selected template: Impact font, fade captions, 4:5 format, wide with background layout, 24 fps, export quality 21",
        False, [], "profile-comedy", template_id="template-comic-clean-pop",
    )
    operations.confirm_agent_plan(preview["plan_id"])
    template = operations.template_service.get("template-comic-clean-pop")
    base = validate_timeline(timeline(), source_duration=60)
    projected = operations.timeline_service._timeline_with_template(base, template)
    rendered = validate_timeline(projected, source_duration=60)

    assert rendered["captions"]["style"]["fontFamily"] == "Impact"
    assert rendered["captions"]["style"]["animation"] == "fade"
    assert rendered["output"] == {"format": "portrait_4_5", "width": 1080, "height": 1350, "fps": 24}
    assert rendered["layout"] == "background"
    assert rendered["export"]["quality"] == 21
    document = build_ass_document(rendered)
    assert "PlayResX: 1080" in document and "PlayResY: 1350" in document
    assert "Style: Clipzzz,Impact," in document
    assert caption_motion_encoded(document, "fade") and r"\t(" not in document
    video_filter = build_video_filter(rendered, Path("C:/cache/captions.ass"))
    assert video_filter.startswith("[0:v]split[vbg][vfg];")
    assert "scale=1274:1592" in video_filter
    assert "scale=1016:1012:force_original_aspect_ratio=decrease" in video_filter
    command = build_export_command(
        "ffmpeg", Path("C:/in.mp4"), Path("C:/out.mp4"), Path("C:/cache/captions.ass"),
        rendered, quality=rendered["export"]["quality"],
    )
    assert command[command.index("-r") + 1] == "24"
    assert command[command.index("-cq") + 1] == "21"


@pytest.mark.parametrize("template_id", ["template-comic-clean-pop", "template-stories-gold-fade"])
def test_clip_style_capture_round_trips_the_complete_template_render_contract(tmp_path, template_id):
    db = Database(tmp_path / f"capture-{template_id}.sqlite")
    db.migrate()
    templates = TemplateService(db)
    timeline_service = TimelineService(db)
    template = templates.get(template_id)
    source = timeline()
    source["clip_start"] = 5
    source["clip_end"] = 25
    source["captions"]["words"].append({
        "id": "content-only", "text": "Not reusable", "originalText": "Not reusable",
        "start": 14, "end": 15, "lineBreakAfter": True,
    })
    source["cuts"] = [{"id": "cut-content", "start": 16, "end": 17}]
    projected = validate_timeline(timeline_service._timeline_with_template(validate_timeline(source, 60), template), 60)
    captured = templates.config_from_timeline(projected)

    assert captured == validate_template_config(template["config"])
    serialized = json.dumps(captured)
    assert "clip_start" not in serialized
    assert "Not reusable" not in serialized
    assert "cut-content" not in serialized


def test_export_source_verification_detects_same_size_same_mtime_replacement(tmp_path):
    source_path = tmp_path / "source.mp4"
    source_path.write_bytes(b"original")
    imported_stat = source_path.stat()
    source = {
        "original_path": str(source_path),
        "size_bytes": imported_stat.st_size,
        "sha256": hashlib.sha256(b"original").hexdigest(),
        "metadata_json": json.dumps(
            {"source_safety": {"after": {"modified_ns": imported_stat.st_mtime_ns}}}
        ),
    }
    verified_path, _fingerprint = verify_source_for_export(source)
    assert verified_path == source_path

    source_path.write_bytes(b"replaced")
    os.utime(source_path, ns=(imported_stat.st_atime_ns, imported_stat.st_mtime_ns))
    with pytest.raises(ExportError, match="SHA-256 differs"):
        verify_source_for_export(source)


def test_cuts_compress_captions_filters_and_audio():
    value = timeline()
    value["cuts"] = [{"id": "cut-1", "start": 13.0, "end": 15.0}]
    value["captions"]["words"].append(
        {"id": "w3", "text": "removed", "originalText": "removed", "start": 13.5, "end": 14.0, "lineBreakAfter": False}
    )
    value["captions"]["words"].append(
        {"id": "w4", "text": "after", "originalText": "after", "start": 16.0, "end": 16.5, "lineBreakAfter": False}
    )

    document = build_ass_document(value)
    # The word inside the removed range disappears entirely.
    assert "removed" not in document
    # A word after the cut shifts two seconds earlier (16.0 -> rel 4.0 -> out
    # 2.0). The remaining pause does not introduce a guessed display delay.
    assert "Dialogue: 0,0:00:02.00" in document

    video_filter = build_video_filter(value, Path("captions.ass"))
    assert r"select=not(between(t\,1.000\,3.000))" in video_filter
    assert "setpts=N/FRAME_RATE/TB" in video_filter
    # The 18.0s keyframe lands at compressed 4.0s (rel 6.0 minus the 2.0 cut).
    assert "4.000" in video_filter

    command = build_export_command("ffmpeg", Path("in.mp4"), Path("out.mp4"), Path("captions.ass"), value)
    filter_complex = command[command.index("-filter_complex") + 1]
    assert "[0:a:0]atrim=start=0.000:end=1.000,asetpts=PTS-STARTPTS[akeep0]" in filter_complex
    assert "[0:a:0]atrim=start=3.000:end=8.000,asetpts=PTS-STARTPTS[akeep1]" in filter_complex
    assert "[akeep0][akeep1]concat=n=2:v=0:a=1,volume=0.900000[aout]" in filter_complex
    assert "[aout]" in command and "-af" not in command


def test_real_cut_render_compresses_video_and_audio_to_the_same_duration(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is unavailable")
    ffprobe = str(Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe"))
    source = tmp_path / "source.mp4"
    generated = subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-shortest", "-c:v", "mpeg4", "-q:v", "10", "-c:a", "aac", str(source),
    ], capture_output=True, text=True, check=False)
    assert generated.returncode == 0, generated.stderr
    intro = tmp_path / "intro.wav"
    ending = tmp_path / "ending.wav"
    for frequency, path in ((220, intro), (880, ending)):
        generated_music = subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
            f"sine=frequency={frequency}:sample_rate=48000:duration=1", str(path),
        ], capture_output=True, text=True, check=False)
        assert generated_music.returncode == 0, generated_music.stderr

    value = timeline()
    value.update({"clip_start": 0.0, "clip_end": 4.0, "cuts": [{"id": "cut", "start": 1.0, "end": 1.5}]})
    value["captions"]["words"] = []
    value["crop_keyframes"] = []
    value["music"] = {"asset": str(intro), "name": "Intro", "start": 0, "end": 1.5, "asset_start": 0, "volume": .15, "fade_out": .2}
    value["music_tracks"] = [{"id": "ending", "asset": str(ending), "name": "Ending", "start": 1.5, "end": 4, "asset_start": 0, "volume": .12, "fade_in": .2}]
    ass = tmp_path / "captions.ass"
    ass.write_text(build_ass_document(value), encoding="utf-8")
    output = tmp_path / "cut.mp4"
    rendered = subprocess.run(
        build_export_command(ffmpeg, source, output, ass, value, encoder="libx264", quality=35),
        capture_output=True, text=True, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    probed = subprocess.run([
        ffprobe, "-v", "error", "-show_entries", "stream=codec_type,duration,channels", "-of", "json", str(output),
    ], capture_output=True, text=True, check=False)
    assert probed.returncode == 0, probed.stderr
    durations = {stream["codec_type"]: float(stream["duration"]) for stream in json.loads(probed.stdout)["streams"]}
    assert durations["video"] == pytest.approx(3.5, abs=.08)
    assert durations["audio"] == pytest.approx(3.5, abs=.08)
    assert abs(durations["video"] - durations["audio"]) < .05
    audio_stream = next(stream for stream in json.loads(probed.stdout)["streams"] if stream["codec_type"] == "audio")
    assert audio_stream["channels"] == 2


def test_cut_validation_rules():
    from backend.app.domain import ValidationError, validate_timeline

    value = timeline()
    value["cuts"] = [{"start": 13.0, "end": 15.0}, {"start": 14.5, "end": 16.0}]
    with pytest.raises(ValidationError, match="overlap"):
        validate_timeline(value, source_duration=60)

    value["cuts"] = [{"start": 11.0, "end": 13.0}]
    with pytest.raises(ValidationError, match="inside the clip"):
        validate_timeline(value, source_duration=60)

    value["cuts"] = [{"start": 12.1, "end": 19.9}]
    with pytest.raises(ValidationError, match="leave at least"):
        validate_timeline(value, source_duration=60)

    value["cuts"] = [{"start": 13.0, "end": 15.0}]
    validated = validate_timeline(value, source_duration=60)
    assert validated["cuts"] == [{"id": "cut-13.000", "start": 13.0, "end": 15.0}]


def test_export_path_uses_timeline_patterns_and_stays_inside_output_root(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "db.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    db = Database(config.database_path)
    db.migrate()
    service = ExportService(db, config)
    candidate = {"id": "clip-42", "title": "Best joke: ever?"}
    source = {"filename": "Podcast Episode.mp4", "original_path": str(tmp_path / "source.mp4")}
    profile = {"slug": "comedy"}

    output = service.reserve_output_path(candidate, source, profile, {
        "folderTemplate": "ready/{profile}/{source}",
        "filenameTemplate": "{candidate}-{candidate_id}.mp4",
    })
    assert output.relative_to(config.output_dir).as_posix() == "ready/comedy/Podcast Episode/Best joke ever-clip-42.mp4"

    with pytest.raises(ExportError, match="unsafe path segment"):
        service.reserve_output_path(candidate, source, profile, {"folderTemplate": "../outside", "filenameTemplate": "{candidate}.mp4"})


def test_export_record_reserves_path_from_the_saved_timeline(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "record.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    db = Database(config.database_path)
    db.migrate()
    source_path = tmp_path / "Interview.mp4"
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('source-path',?,'Interview.mp4','.mp4',1,'path-hash',60000,1920,1080)""",
        (str(source_path),),
    )
    db.execute(
        """INSERT INTO clip_candidates(
        id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,transcript_excerpt,
        overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,status)
        VALUES ('clip-path','source-path','profile-comedy',12000,20000,12000,20000,
        'The punchline','words',80,80,80,80,80,80,'rules','approved')"""
    )
    saved_timeline = timeline()
    saved_timeline["export"] = {
        "quality": 18,
        "folderTemplate": "final/{profile}/{source}",
        "filenameTemplate": "{candidate}-{candidate_id}.mp4",
    }
    db.execute(
        "INSERT INTO edit_timelines(id,candidate_id,current_revision,data_json) VALUES ('timeline-path','clip-path',1,?)",
        (json.dumps(saved_timeline),),
    )

    record, _job_id = ExportService(db, config).create_export_record("clip-path", "human_ui", False, {})
    output = Path(record["output_path"])
    assert output.relative_to(config.output_dir).as_posix() == "final/comedy/Interview/The punchline-clip-path.mp4"
    assert json.loads(record["settings_json"])["quality"] == 18


def test_manual_caption_insertions_and_corrections_reach_burned_subtitles():
    value = timeline()
    value["captions"]["words"][0]["text"] = "Jordan"
    value["captions"]["words"].append({"id": "manual-test", "text": "missingphrase", "originalText": "missingphrase", "start": 13., "end": 13.6, "lineBreakAfter": False})
    value["captions"]["scriptWords"] = value["captions"]["words"]
    document = build_ass_document(validate_timeline(value, source_duration=30.))
    assert "Jordan" in document
    assert "missingphrase" in document
    assert "Jamie" not in document


@pytest.mark.skipif(shutil.which("ffmpeg") is None or not Path("C:/Windows/Fonts/ariblk.ttf").exists(), reason="needs FFmpeg and the Windows preview face")
def test_headline_with_an_apostrophe_or_percent_sign_still_exports(tmp_path):
    from backend.app.services.exports import _drawtext_escape

    text = "Sam's 100% Double"
    value = timeline()
    value["text_overlays"] = [{"id": "headline", "text": text, "start": 12, "end": 20, "x": 6.46, "y": 10.75,
                              "style": {"fontFamily": "Arial Black", "fontSize": 52, "width": 90}}]
    rendered = build_video_filter(validate_timeline(value), Path("captions.ass"))
    # Written as \' the apostrophe ended the quoted text early, and FFmpeg then
    # read the next ",0.000," of the timing as a filter name: export failed.
    assert f"text='{_drawtext_escape(text)}'" in rendered and "Sam\\'s" not in rendered

    def frame(name: str, line: str):
        graph = ("color=c=black:s=640x160:d=1[base];[base]drawtext=fontfile='C\\:/Windows/Fonts/ariblk.ttf':"
                 f"text='{_drawtext_escape(line)}':fontcolor=white:fontsize=40:x=10:y=50:enable='between(t,0.000,5.000)'[v]")
        output = tmp_path / name
        run = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", str(output)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert run.returncode == 0 and "Stray" not in run.stderr, run.stderr[-400:]
        return output.read_bytes()

    drawn = frame("marks.png", "It's 100% true: AC\\DC")
    # Each mark really reaches the picture: dropping any one changes the frame.
    for without in ("Its 100% true: AC\\DC", "It's 100 true: AC\\DC", "It's 100% true AC\\DC", "It's 100% true: ACDC"):
        assert frame("plain.png", without) != drawn


@pytest.mark.parametrize(
    ("output_format", "width", "height"),
    [
        ("portrait_9_16", 720, 1280),
        ("portrait_4_5", 720, 900),
        ("square_1_1", 720, 720),
        ("landscape_16_9", 1280, 720),
        ("portrait_9_16", 2160, 3840),
        ("landscape_16_9", 3840, 2160),
    ],
)
def test_720p_and_4k_resolution_tiers_export_and_scale_captions(output_format, width, height):
    value = timeline()
    value["output"] = {"format": output_format, "width": width, "height": height, "fps": 30}
    value["layout"] = "three"
    rendered = validate_timeline(value, source_duration=60)
    document = build_ass_document(rendered)
    assert f"PlayResX: {width}" in document and f"PlayResY: {height}" in document
    video_filter = build_video_filter(rendered, Path("C:/cache/captions.ass"))
    assert f"w={width}" in video_filter
    if height == 1280:
        # 426 + 426 + 428 = 1280 (all even heights summing to exact output height)
        assert "crop=720:426:" in video_filter and "crop=720:428:" in video_filter
