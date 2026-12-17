"""General podcasts: two complementary portrait panels and face-led tracking."""
from __future__ import annotations

import json
from uuid import uuid4

PROFILE_ID = "show-podcast-clips"
TEMPLATE_ID = "template-podcast-clips-split-track"
TEMPLATE_NAME = "Podcast Clips — Split & Track 9:16"
STYLE_RUBRIC = """GENERAL PODCAST CLIPS — SPLIT & TRACK
Use this category for any podcast, not one named show. Do not assume guest names,
voices or vocabulary from another saved show.

Default to 1080x1920 portrait with a 50/50 upper/lower split. When the source shows
two participants, put one useful, independently framed participant in each panel:
speaker and listener/reaction. Do not duplicate the same face in both panels.
Keep panel identities stable through a conversation, faces clear, and enough room
for microphones and meaningful gestures. If a shot contains only one useful view,
use Fill for that shot rather than inventing a second camera or duplicating it.
Return to Split when the footage supports two useful views. Respect later human edits.

Camera tracking is a priority: use the saved face focus and smooth movement defaults,
inspect source faces, seed tracking on the intended participant, and apply usable
scene-local keyframes. Check both panels after every source shot change. Track the
primary panel using the available subject tracker; reframe the secondary panel with
its independent crop. Do not claim independent moving tracking on the secondary
panel if the current tracker did not supply it. Hold stable views when people sit
still; avoid chasing hands, posters, screens or briefly visible background faces.
Use exact source-cut boundaries, never approximate them from transcript words.
Review updated framing and flag any lost or poorly framed person honestly.

Select self-contained stories, surprising insights, disagreements or funny exchanges.
Keep the context needed for the payoff, complete final words and a brief reaction.
No aggressive removal of deliberate pauses. No added music, movie footage or large
title banners unless requested. Length follows the moment rather than padding.

Bold white Arial Black captions with a cyan spoken-word highlight and black outline,
three words per card, positioned near the centre seam without covering faces.
Use subtle pop captions; reveal words only at their speech times. Keep each
podcast's names correct without borrowing another show's spelling dictionary.
"""

PROFILE_CONFIG = {
    "speaker_chunks": True,
    "schema_version": 1, "known_names": [], "vocabulary": [],
    "preferred_duration": {"min_seconds": 20, "target_seconds": 60, "max_seconds": 180},
    "ranking": {"instructions": "Choose self-contained podcast stories, insights, disagreements and funny exchanges. Keep required setup, complete payoff and natural reactions; never pad or cut off words to meet a fixed duration.",
                "weights": {"hook": .25, "clarity": .20, "payoff": .25, "context": .20, "relevance": .10}},
    "caption_theme": {"id": "podcast-cyan", "font": "Arial Black", "font_size": 64,
        "primary_color": "#FFFFFF", "highlight_color": "#59E1FF", "outline_color": "#000000",
        "outline_width": 5, "vertical_position": .50, "max_words_per_card": 3, "uppercase": False},
    "default_layout": {"mode": "split_50_50", "x": .25, "y": .5, "zoom": 1.0},
    "tracking": {"focus": "face", "movement_speed": "smooth", "single_subject": False},
    "timing": {"setup_padding_ms": 250, "ending_padding_ms": 1000, "preserve_reaction": True},
    "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
    "style_rubric": STYLE_RUBRIC, "known_faces": [], "known_voices": [], "performance_history": [],
}
TEMPLATE_CONFIG = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {"font_family": "Arial Black", "font_size": 64, "primary_color": "#FFFFFF",
        "highlight_color": "#59E1FF", "outline_color": "#000000", "outline_width": 5,
        "vertical_position": 50, "uppercase": False, "max_words_per_card": 3,
        "animation": "pop", "animation_duration_ms": 120, "animation_intensity": 1.05},
    "layout": {"mode": "split_50_50", "x": .25, "y": .5, "zoom": 1.0},
    "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
}


def ensure_podcast_show(db) -> None:
    """Create once atomically, preserving all subsequent human choices."""
    with db.transaction() as connection:
        if connection.execute("SELECT id FROM page_profiles WHERE id=?", (PROFILE_ID,)).fetchone():
            return
        connection.execute("INSERT INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)",
                           (PROFILE_ID, "podcast-clips", "Podcast Clips", json.dumps(PROFILE_CONFIG)))
        payload = json.dumps(TEMPLATE_CONFIG)
        connection.execute("INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
                           (TEMPLATE_ID, PROFILE_ID, "podcast-split-track-9x16", TEMPLATE_NAME, payload))
        connection.execute("INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason) VALUES (?,?,?,?,?,?,?)",
                           (uuid4().hex, TEMPLATE_ID, 1, TEMPLATE_NAME, payload, "system", "Created general podcast split and tracking style"))
        connection.execute("UPDATE page_profiles SET default_template_id=? WHERE id=?", (TEMPLATE_ID, PROFILE_ID))
