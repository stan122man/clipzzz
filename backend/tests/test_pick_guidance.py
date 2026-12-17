"""The picker learns from what the page exported and what the user rejected."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.main import create_app
from backend.app.services.pick_guidance import exported_lengths, page_pick_guidance

PROFILE = "show-farm"


def _library(db: Database, exported: int = 10) -> None:
    db.execute("INSERT OR IGNORE INTO page_profiles(id,slug,name,config_json) VALUES (?,?,?,?)", (PROFILE, PROFILE, "Farm", "{}"))
    db.execute(
        """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height,status)
        VALUES ('src-ep','C:/ep.mkv','ep.mkv','.mkv',1,'hash-ep',3000000,1920,1080,'ready')""")
    db.execute("INSERT INTO transcripts(id,source_id,engine,model,text) VALUES ('tr-ep','src-ep','faster-whisper','m','x')")
    # One word per second across the first 40 minutes: "w0 w1 w2 ..."
    db.executemany(
        "INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text) VALUES (?,?,?,?,?,?,?)",
        [(f"w{index}", "tr-ep", index, index * 1000, index * 1000 + 600, f"w{index}", f"w{index}") for index in range(2400)])
    for index in range(exported):
        start, length = 100 + index * 200, 60 + index * 10        # 60, 70 ... 150 s
        # The first six were AI picks the user pulled 40 s earlier before exporting.
        original_start = start + 40 if index < 6 else start
        db.execute(
            """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
            transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,
            warnings_json,status,updated_at)
            VALUES (?,?,?,?,?,?,?,?, '', 50,50,50,50,50,50,'','[]','exported',?)""",
            (f"clip-{index}", "src-ep", PROFILE, start * 1000, (start + length) * 1000, original_start * 1000,
             (start + length) * 1000, f"Exported {index}", f"2026-11-0{index % 9 + 1} 10:00:00"))
    # A draft that was never exported must not count as what the page posts.
    db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES ('clip-draft','src-ep',?,0,10000,0,10000,'Draft','',50,50,50,50,50,50,'','[]','new')""", (PROFILE,))


def test_guidance_reports_real_lengths_corrections_examples_and_rejections(tmp_path):
    db = Database(tmp_path / "guide.sqlite")
    db.migrate()
    _library(db)
    db.execute(
        """INSERT INTO moments(id,source_id,profile_id,start_ms,end_ms,title,kind,score,hook,why,evidence_json,run_id,status,status_reason)
        VALUES ('mom-no','src-ep',?,2200000,2260000,'The gate bit','funny',70,'','','{}','run','rejected','not funny')""", (PROFILE,))

    assert exported_lengths(db, PROFILE) == {
        "count": 10, "low": 80, "median": 105, "high": 130,
        "started_earlier": {"count": 6, "median": 40}, "ended_later": None,
    }
    text = page_pick_guidance(db, PROFILE)
    assert "What this page actually posts (10 exported clips): most run 80-130 seconds (median 105)." in text
    assert "starting it earlier (6 clips, median 40 s more setup)" in text
    # Examples quote how real exported clips open and end.
    assert '- "Exported 8" (140 s). Opens: "w1700 w1701 w1702' in text
    assert 'Ends: "…' in text and "w1839" in text
    assert text.count('- "Exported') == 8 and "Draft" not in text
    assert '- "The gate bit" — not funny' in text


def test_a_page_with_little_history_gets_no_invented_pattern(tmp_path):
    db = Database(tmp_path / "guide.sqlite")
    db.migrate()
    _library(db, exported=3)
    assert exported_lengths(db, PROFILE) is None
    text = page_pick_guidance(db, PROFILE)
    assert "What this page actually posts" not in text
    assert text.count('- "Exported') == 3  # the few real examples are still shown
    assert page_pick_guidance(db, "show-empty") == ""


def test_the_ai_editor_names_its_clips_and_cannot_bring_back_a_rejected_moment(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        _library(ops.db, exported=0)
        ops.db.execute(
            """INSERT INTO moments(id,source_id,profile_id,start_ms,end_ms,title,kind,score,hook,why,evidence_json,run_id,status)
            VALUES ('mom-no','src-ep',?,500000,560000,'The gate bit','funny',70,'','','{}','run','rejected')""", (PROFILE,))
        url = "/api/sources/src-ep/candidates"

        named = client.post(url, json={"profile_id": PROFILE, "start": 100, "end": 160, "agent": True,
                                       "title": "Karin versus the gate", "why": "Escalates to a clean punchline."})
        assert named.status_code == 200, named.text
        row = ops.db.query_one("SELECT title, rationale FROM clip_candidates WHERE id=?", (named.json()["id"],))
        assert row == {"title": "Karin versus the gate", "rationale": "Escalates to a clean punchline."}

        refused = client.post(url, json={"profile_id": PROFILE, "start": 505, "end": 565, "agent": True})
        assert refused.status_code == 400 and "The gate bit" in refused.json()["detail"]
        # The person can still clip that stretch by hand, and unnamed clips keep the default title.
        by_hand = client.post(url, json={"profile_id": PROFILE, "start": 505, "end": 565})
        assert by_hand.status_code == 200 and by_hand.json()["title"]


@pytest.mark.parametrize("history,expected", [(10, "80-130 seconds for this page"), (0, "45-150 seconds")])
def test_prompts_use_the_pages_own_length_range(tmp_path, history, expected):
    from backend.app.services.codex_agent import _typical_length

    db = Database(tmp_path / "guide.sqlite")
    db.migrate()
    _library(db, exported=history)
    assert _typical_length(db, PROFILE) == expected
