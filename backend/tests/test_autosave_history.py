"""Old intermediate autosaves are removed; everything a person could want back is kept."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app

PROFILE = "profile-comedy"


def _app(tmp_path):
    return create_app(AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                                output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist"))


def _clip(ops, history: list[tuple[str, str, int]], *, exported_revision: int | None = None) -> None:
    """A clip whose saved versions are (author, reason, age in days), oldest first."""
    ops.db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
        VALUES ('src-0','C:/e.mp4','e.mp4','.mp4',1,'hash',3600000,1920,1080)""")
    ops.db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES ('clip-a','src-0',?,0,30000,0,30000,'A clip','words',50,50,50,50,50,50,'','[]','new')""", (PROFILE,))
    ops.db.execute("INSERT INTO edit_timelines(id,candidate_id,current_revision,data_json) VALUES ('timeline-a','clip-a',?,?)",
                   (len(history), json.dumps({"version": len(history)})))
    for revision, (author, reason, age_days) in enumerate(history, 1):
        ops.db.execute(
            """INSERT INTO timeline_revisions(id,timeline_id,revision,data_json,author,reason,created_at)
            VALUES (?,?,?,?,?,?,datetime('now', ?))""",
            (f"rev-{revision}", "timeline-a", revision, json.dumps({"version": revision}), author, reason, f"-{age_days} day"))
    if exported_revision:
        ops.db.execute(
            """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json)
            VALUES ('export-1','clip-a',?,'completed',0,'C:/out.mp4','{}')""", (exported_revision,))


def _kept(ops) -> list[int]:
    return [row["revision"] for row in ops.db.query_all("SELECT revision FROM timeline_revisions ORDER BY revision")]


AUTOSAVE = ("human_ui", "Autosave")


def test_only_intermediate_steps_of_old_editing_runs_are_removed(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        ops = client.app.state.operations
        _clip(ops, [
            ("system", "Initial candidate timeline", 90),   # 1  first version: kept
            (*AUTOSAVE, 80),                                # 2  step of an old run: removed
            (*AUTOSAVE, 80),                                # 3  exported from: kept
            (*AUTOSAVE, 80),                                # 4  step: removed
            (*AUTOSAVE, 80),                                # 5  last of the run, state before the AI edit: kept
            ("agent", "Visual framing: framing only", 79),  # 6  AI-made: kept
            (*AUTOSAVE, 70),                                # 7  step: removed
            (*AUTOSAVE, 70),                                # 8  last before a named save: kept
            ("human_ui", "Restored version 3", 69),         # 9  named save: kept
            (*AUTOSAVE, 60),                                # 10 end of an old session (next save is weeks later): kept
            (*AUTOSAVE, 5),                                 # 11 recent: kept
            (*AUTOSAVE, 5),                                 # 12 recent: kept
            (*AUTOSAVE, 1),                                 # 13 current: kept
        ], exported_revision=3)

        result = ops.timeline_service.prune_autosaves(30)

        assert _kept(ops) == [1, 3, 5, 6, 8, 9, 10, 11, 12, 13]
        assert result["removed"] == 3 and result["bytes"] > 0
        # Running it again finds nothing more, and history still works.
        assert ops.timeline_service.prune_autosaves(30) == {"removed": 0, "bytes": 0}
        assert [version["revision"] for version in ops.timeline_service.list_revisions("clip-a")] == [13, 12, 11, 10, 9, 8, 6, 5, 3, 1]
        assert ops.db.query_one("SELECT current_revision FROM edit_timelines")["current_revision"] == 13


def test_the_end_of_every_editing_session_survives_later_tidies(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        ops = client.app.state.operations
        _clip(ops, [("system", "Initial candidate timeline", 90), (*AUTOSAVE, 80), (*AUTOSAVE, 80), (*AUTOSAVE, 80),
                    (*AUTOSAVE, 2)])
        ops.timeline_service.prune_autosaves(30)
        assert _kept(ops) == [1, 4, 5]          # 4 is how the clip was left at the end of that session
        # Weeks later the recent save is old too, and more editing has happened.
        ops.db.execute("UPDATE timeline_revisions SET created_at=datetime('now','-40 day') WHERE revision=5")
        for revision in (6, 7):
            ops.db.execute(
                """INSERT INTO timeline_revisions(id,timeline_id,revision,data_json,author,reason)
                VALUES (?,?,?,?,'human_ui','Autosave')""", (f"rev-{revision}", "timeline-a", revision, "{}"))
        ops.db.execute("UPDATE edit_timelines SET current_revision=7")
        ops.timeline_service.prune_autosaves(30)
        # Each of 4 and 5 ended its own session (the next save came days
        # later), so both stay however many times the tidy runs.
        assert _kept(ops) == [1, 4, 5, 6, 7]


def test_keeping_everything_is_one_setting_and_stopping_is_prompt(tmp_path):
    with TestClient(_app(tmp_path)) as client:
        ops = client.app.state.operations
        _clip(ops, [("system", "Initial candidate timeline", 90), *[(*AUTOSAVE, 80)] * 6, (*AUTOSAVE, 1)])
        assert ops.timeline_service.prune_autosaves(0) == {"removed": 0, "bytes": 0}
        assert ops.timeline_service.prune_autosaves(30, should_stop=lambda: True)["removed"] == 0
        assert len(_kept(ops)) == 8
        assert ops.timeline_service.prune_autosaves(30, batch=2)["removed"] == 5
        assert _kept(ops) == [1, 7, 8]
