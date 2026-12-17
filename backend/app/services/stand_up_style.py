"""Shared Stand-up Comedy starter: one performer, portrait Fill, stage tracking."""
from __future__ import annotations

import json
from uuid import uuid4

PROFILE_ID = "show-stand-up-comedy"
TEMPLATE_ID = "template-stand-up-comedy-stage-follow"
TEMPLATE_NAME = "Stand-up Comedy — Stage Follow 9:16"
STYLE_RUBRIC = """STAND-UP COMEDY — SINGLE PERFORMER
One comedian on stage, across all performers and specials. Default to 9:16 Fill
(center crop), not splits, stacked views or blurred Fit. Preserve the performer's
face, microphone and meaningful hand/body gestures; avoid an unnecessarily tight
face-only zoom. No movie layer, background music, reaction inserts or title banner
unless the user asks.

Tracking is a priority: use face-first auto detection with body fallback and
responsive, eased camera movement. Follow the SAME comedian as they walk; do not
switch to audience faces, laughter, stage screens or another face on a poster.
For moving shots, use portrait_track_subject seeded on the comedian, apply usable
scene-local keyframes and check the updated proof. Keep the crop still when the
performer stands still. Hold the last good framing through brief occlusion; if
tracking loses the performer, flag attention rather than claiming success.
Reacquire the comedian after a genuine source camera cut. Copy exact detected
scene boundaries; never add cuts for steps, gestures or laughter. No invented
speaker changes or mandatory diarization for a clearly single-performer clip.

Keep a complete joke: engaging setup, escalation, punchline, short laughter or
facial reaction tail. Do not automatically delete comedic pauses or reveal a
punchline subtitle early. Length follows the joke, not a forced target. Crowd-work
needs the audible question/response that makes the comedian's payoff understandable
but the picture remains on the comedian where the source permits. Respect real
source audience cutaways; do not pretend the comedian is visible in those shots.

Bold white Arial Black subtitles, yellow spoken-word highlight, black outline,
one to three words per card, lower in the frame without hiding the face. No
unrelated show names/vocabulary. Respect later human template/framing edits.
"""
PROFILE_CONFIG = {
    "schema_version": 1,
    "known_names": [], "vocabulary": [],
    "preferred_duration": {"min_seconds": 20, "target_seconds": 60, "max_seconds": 180},
    "ranking": {"instructions": "Choose complete stand-up jokes from any comedian: engaging setup, escalation, punchline and a short laughter/reaction tail. Preserve deliberate pauses and required crowd-work context. Never cut a joke solely to meet a duration target.",
                "weights": {"hook": .25, "clarity": .15, "payoff": .30, "context": .20, "relevance": .10}},
    "caption_theme": {"id": "stand-up-stage-yellow", "font": "Arial Black", "font_size": 64,
        "primary_color": "#FFFFFF", "highlight_color": "#FFE14A", "outline_color": "#000000",
        "outline_width": 5, "vertical_position": .76, "max_words_per_card": 3, "uppercase": False},
    "default_layout": {"mode": "center_crop", "x": .5, "y": .5, "zoom": 1.0},
    "tracking": {"focus": "auto", "movement_speed": "responsive", "single_subject": True},
    "timing": {"setup_padding_ms": 200, "ending_padding_ms": 1200, "preserve_reaction": True},
    "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
    "style_rubric": STYLE_RUBRIC,
    "known_faces": [], "known_voices": [], "performance_history": [],
}
TEMPLATE_CONFIG = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {"font_family": "Arial Black", "font_size": 64, "primary_color": "#FFFFFF",
        "highlight_color": "#FFE14A", "outline_color": "#000000", "outline_width": 5,
        "vertical_position": 76, "uppercase": False, "max_words_per_card": 3,
        "animation": "highlight", "animation_duration_ms": 120, "animation_intensity": 1.05},
    "layout": {"mode": "center", "x": .5, "y": .5, "zoom": 1.0},
    "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
}


def ensure_stand_up_show(db) -> None:
    """Seed once atomically; never reset an existing user's style or default."""
    with db.transaction() as connection:
        if connection.execute("SELECT id FROM page_profiles WHERE id=?", (PROFILE_ID,)).fetchone():
            return
        connection.execute("INSERT INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)",
                           (PROFILE_ID, "stand-up-comedy", "Stand-up Comedy", json.dumps(PROFILE_CONFIG)))
        payload = json.dumps(TEMPLATE_CONFIG)
        connection.execute("INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
                           (TEMPLATE_ID, PROFILE_ID, "stand-up-stage-follow-9x16", TEMPLATE_NAME, payload))
        connection.execute("INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason) VALUES (?,?,?,?,?,?,?)",
                           (uuid4().hex, TEMPLATE_ID, 1, TEMPLATE_NAME, payload, "system", "Created single-performer stand-up style"))
        connection.execute("UPDATE page_profiles SET default_template_id=? WHERE id=?", (TEMPLATE_ID, PROFILE_ID))
