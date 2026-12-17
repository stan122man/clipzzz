"""Starter shows come only from the welcome screen or the user’s episode folders."""

from __future__ import annotations

import json
import re
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

DEMO_PROFILE_IDS = ("profile-comedy", "profile-stories")

FOLDER_SHOW_PROFILE_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "known_names": [],
    "vocabulary": [],
    "preferred_duration": {"min_seconds": 20, "target_seconds": 55, "max_seconds": 120},
    "ranking": {
        "instructions": "Select complete, self-contained moments with a strong opening, clear development and a finished payoff.",
        "weights": {"hook": 0.25, "clarity": 0.2, "payoff": 0.25, "context": 0.1, "relevance": 0.2},
    },
    "caption_theme": {
        "id": "stanley-folder-default",
        "font": "Arial Black",
        "font_size": 64,
        "primary_color": "#FFFFFF",
        "highlight_color": "#B8FF3D",
        "outline_color": "#000000",
        "outline_width": 6,
        "vertical_position": 0.72,
        "max_words_per_card": 3,
    },
    "default_layout": {"mode": "center_crop", "x": 0.5, "y": 0.5, "zoom": 1.0},
    "timing": {"setup_padding_ms": 500, "ending_padding_ms": 900, "preserve_reaction": True},
    "export": {"folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4", "quality_crf": 19},
    "style_rubric": "Use the saved brand template and select a complete moment with a cold-open hook and a clean ending.",
    "known_faces": [],
    "known_voices": [],
    "performance_history": [],
}

FOLDER_SHOW_TEMPLATE_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
    "captions": {
        "font_family": "Arial Black",
        "font_size": 64,
        "primary_color": "#FFFFFF",
        "highlight_color": "#B8FF3D",
        "outline_color": "#000000",
        "outline_width": 6,
        "vertical_position": 72,
        "uppercase": False,
        "max_words_per_card": 3,
        "animation": "highlight",
        "animation_duration_ms": 160,
        "animation_intensity": 1.05,
    },
    "layout": {"mode": "center", "x": 0.5, "y": 0.5, "zoom": 1.0},
    "export": {"quality_crf": 19, "folder_template": "{profile}/{source}", "filename_template": "{candidate}.mp4"},
}

def _profile_is_unused(db: Any, profile_id: str) -> bool:
    for table, column in (
        ("clip_candidates", "profile_id"),
        ("discovery_monitors", "profile_id"),
    ):
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {table} WHERE {column} = ?", (profile_id,))
        if row and int(row["n"]) > 0:
            return False
    return True


def retire_demo_profiles(db: Any) -> None:
    """Remove the two built-in demo pages, unless someone already made clips with them."""
    for profile_id in DEMO_PROFILE_IDS:
        if not db.query_one("SELECT id FROM page_profiles WHERE id = ?", (profile_id,)):
            continue
        if not _profile_is_unused(db, profile_id):
            continue
        db.execute(
            "DELETE FROM clip_template_revisions WHERE template_id IN (SELECT id FROM clip_templates WHERE profile_id = ?)",
            (profile_id,),
        )
        db.execute("DELETE FROM clip_templates WHERE profile_id = ?", (profile_id,))
        db.execute("DELETE FROM spelling_dictionary WHERE profile_id = ?", (profile_id,))
        db.execute("DELETE FROM page_profiles WHERE id = ?", (profile_id,))


def _folder_show_key(value: str) -> str:
    cleaned = value.casefold().replace("'", "").replace("’", "")
    ignored = {"clip", "clips", "video", "videos", "show"}
    return " ".join(token for token in re.findall(r"[a-z0-9]+", cleaned) if token not in ignored)


def _folder_show_slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-") or "show"


def create_folder_show(db: Any, folder: Path, display_name: str) -> tuple[str, str, str]:
    """One show (page profile) with a starter template for an episode folder.

    Returns (profile_id, slug, profile config json)."""
    base_slug = _folder_show_slug(folder.name)
    slug = base_slug
    profile_id = f"show-folder-{slug}"
    template_id = f"template-folder-{slug}-default"
    suffix = 2
    while db.query_one("SELECT id FROM page_profiles WHERE id=? OR slug=?", (profile_id, slug)):
        slug = f"{base_slug}-{suffix}"
        profile_id = f"show-folder-{slug}"
        template_id = f"template-folder-{slug}-default"
        suffix += 1

    profile_config = deepcopy(FOLDER_SHOW_PROFILE_CONFIG)
    profile_config["known_names"] = [display_name]
    profile_config["episode_library_folder"] = str(folder)
    profile_config["ranking"]["instructions"] = (
        f"Select complete, self-contained {display_name} moments with a strong opening, "
        "clear development and a finished payoff."
    )
    template_config = deepcopy(FOLDER_SHOW_TEMPLATE_CONFIG)
    template_name = f"{display_name} — Default 9:16"
    config_json = json.dumps(profile_config)
    template_json = json.dumps(template_config)
    with db.transaction() as connection:
        connection.execute(
            "INSERT INTO page_profiles(id,slug,name,config_json,default_template_id) VALUES (?,?,?,?,NULL)",
            (profile_id, slug, display_name, config_json),
        )
        connection.execute(
            "INSERT INTO clip_templates(id,profile_id,slug,name,config_json) VALUES (?,?,?,?,?)",
            (template_id, profile_id, f"{slug}-default-9x16", template_name, template_json),
        )
        connection.execute(
            "INSERT INTO clip_template_revisions(id,template_id,revision,name,config_json,actor,reason) "
            "VALUES (?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, template_id, 1, template_name, template_json, "system", "Created from episode-library folder"),
        )
        connection.execute("UPDATE page_profiles SET default_template_id=? WHERE id=?", (template_id, profile_id))
    return profile_id, slug, config_json


def ensure_episode_folder_shows(db: Any, episode_library_dir: Path | None) -> list[str]:
    """Create one durable show and starter template for every top-level library folder.

    Existing shows are matched by their human name/slug and never replaced. Removing
    a folder also never deletes a show or its clips. This scan is intentionally cheap
    enough to run with the regular frontend bootstrap refresh.
    """

    if episode_library_dir is None:
        return []
    try:
        root = Path(episode_library_dir).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return []
    if not root.is_dir():
        return []

    rows = db.query_all("SELECT id,slug,name,config_json FROM page_profiles ORDER BY created_at,id")
    profiles_by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        for value in (row.get("name"), row.get("slug")):
            key = _folder_show_key(str(value or ""))
            if key:
                profiles_by_key.setdefault(key, row)

    created: list[str] = []
    category_paths = sorted((path for path in root.iterdir() if path.is_dir()), key=lambda path: path.name.casefold())
    for folder in category_paths:
        try:
            resolved = folder.resolve(strict=True)
            if not resolved.is_relative_to(root):
                continue
        except (OSError, RuntimeError):
            continue
        key = _folder_show_key(folder.name)
        if not key:
            continue
        existing = profiles_by_key.get(key)
        if existing:
            try:
                config = json.loads(existing.get("config_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                config = {}
            folder_value = str(resolved)
            if config.get("episode_library_folder") != folder_value:
                config["episode_library_folder"] = folder_value
                db.execute(
                    "UPDATE page_profiles SET config_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (json.dumps(config), existing["id"]),
                )
                existing["config_json"] = json.dumps(config)
            continue

        display_name = " ".join(part.capitalize() for part in folder.name.split()).strip()[:100] or folder.name[:100]
        profile_id, slug, config_json = create_folder_show(db, resolved, display_name)
        created.append(profile_id)
        profiles_by_key[key] = {
            "id": profile_id,
            "slug": slug,
            "name": display_name,
            "config_json": config_json,
        }
    return created


def ensure_starter_shows(db: Any, episode_library_dir: Path | None = None) -> None:
    """A fresh install for someone else: no ready-made shows at all.

    Shows come only from the person's own setup (the first-run welcome makes the
    first one) and from folders they add to the episode library."""
    retire_demo_profiles(db)
    ensure_episode_folder_shows(db, episode_library_dir)
