from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app


def test_profile_insights_learn_from_current_human_decisions(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "analytics.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-insights','C:/insights.mp4','insights.mp4','.mp4',1000,'insights-hash',120000,1920,1080)"""
        )
        rows = [
            ("clip-approved", 86, 92, 80, 90, 76, 88),
            ("clip-rejected", 58, 45, 62, 48, 64, 71),
            ("clip-pending", 70, 70, 70, 70, 70, 70),
        ]
        for index, row in enumerate(rows):
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json
                ) VALUES (?, 'source-insights', 'profile-comedy', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'test', '[]')""",
                (
                    row[0], index * 30000, (index + 1) * 30000, index * 30000, (index + 1) * 30000,
                    row[0], "A test clip with enough context.", *row[1:],
                ),
            )

        approved = client.post("/api/candidates/clip-approved/status", json={"status": "approved", "time_spent_ms": 12000})
        rejected = client.post(
            "/api/candidates/clip-rejected/status",
            json={"status": "rejected", "rejection_reason": "Weak opening", "time_spent_ms": 8000},
        )
        assert approved.status_code == 200
        assert rejected.status_code == 200

        response = client.get("/api/profiles/profile-comedy/insights")
        assert response.status_code == 200
        insights = response.json()
        assert insights["counts"] == {"total": 3, "pending": 1, "decided": 2, "approved": 1, "rejected": 1, "exported": 0}
        assert insights["approval_rate"] == 50.0
        assert insights["average_review_seconds"] == 10.0
        assert insights["evidence_level"] == "early"
        assert insights["rejection_reasons"] == [{"reason": "Weak opening", "count": 1}]
        hook = next(item for item in insights["component_signals"] if item["component"] == "hook")
        assert hook == {"component": "hook", "approved_average": 92.0, "rejected_average": 45.0, "delta": 47.0}
        assert insights["automatic_changes_applied"] is False
        assert any("Review 3 more clips" in item for item in insights["recommendations"])
        assert insights["ranking_weight_proposal"]["eligible"] is False
        assert insights["ranking_weight_proposal"]["minimum_decisions"] == 10
        assert "Review 8 more clips" in insights["ranking_weight_proposal"]["reason"]


def test_ranking_learning_proposal_is_conservative_explicit_and_stale_guarded(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "ranking-learning.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-ranking','C:/ranking.mp4','ranking.mp4','.mp4',1000,'ranking-hash',600000,1920,1080)"""
        )
        for index in range(10):
            kept = index < 5
            status = "approved" if kept else "rejected"
            hook = 92 if kept else 40
            clarity = 82 if kept else 68
            payoff = 88 if kept else 48
            context = 72 if kept else 70
            relevance = 86 if kept else 58
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json,status
                ) VALUES (?, 'source-ranking', 'profile-comedy', ?, ?, ?, ?, ?,
                    'Complete test clip',80,?,?,?,?,?,'test','[]',?)""",
                (
                    f"ranking-{index}", index * 30000, (index + 1) * 30000,
                    index * 30000, (index + 1) * 30000, f"Ranking clip {index}",
                    hook, clarity, payoff, context, relevance, status,
                ),
            )

        before = client.get("/api/bootstrap").json()["profiles"][0]["config"]
        insights = client.get("/api/profiles/profile-comedy/insights")
        assert insights.status_code == 200
        proposal = insights.json()["ranking_weight_proposal"]
        assert proposal["eligible"] is True
        assert len(proposal["proposal_id"]) == 24
        assert proposal["decided"] == 10
        assert proposal["approved"] == 5
        assert proposal["rejected"] == 5
        assert round(sum(proposal["suggested_weights"].values()), 4) == 1
        assert max(abs(item["change"]) for item in proposal["changes"]) <= .03
        assert proposal["suggested_weights"]["hook"] > proposal["current_weights"]["hook"]
        assert proposal["suggested_weights"]["context"] < proposal["current_weights"]["context"]

        applied = client.post(
            "/api/profiles/profile-comedy/learning-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert applied.status_code == 200
        payload = applied.json()
        assert payload["applied"] is True
        assert payload["profile"]["config"]["ranking"]["weights"] == proposal["suggested_weights"]
        assert payload["profile"]["config"]["ranking"]["instructions"] == before["ranking"]["instructions"]
        assert payload["profile"]["config"]["preferred_duration"] == before["preferred_duration"]
        assert payload["profile"]["config"]["caption_theme"] == before["caption_theme"]
        assert "Existing clips were not rescored or changed" in payload["message"]

        stale = client.post(
            "/api/profiles/profile-comedy/learning-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert stale.status_code == 400
        assert "stale" in stale.json()["detail"]


def test_profile_insights_reject_unknown_profile(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "analytics-missing.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        response = client.get("/api/profiles/not-a-profile/insights")
        assert response.status_code == 400
        assert response.json()["detail"] == "profile not found"


def test_performance_snapshots_are_validated_append_only_and_summarized(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "performance.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-performance','C:/performance.mp4','performance.mp4','.mp4',1000,'performance-hash',60000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json,status
            ) VALUES ('clip-performance','source-performance','profile-comedy',0,30000,0,30000,
                'Published joke','A complete published joke.',82,85,80,88,75,82,'test','[]','exported')"""
        )
        db.execute(
            """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json,completed_at)
            VALUES ('export-performance','clip-performance',1,'completed',0,'C:/output.mp4','{}',CURRENT_TIMESTAMP)"""
        )

        first = client.post(
            "/api/candidates/clip-performance/performance",
            json={"platform": "TikTok", "views": 1000, "likes": 100, "comments": 10, "average_watch_percent": 72.5},
        )
        second = client.post(
            "/api/candidates/clip-performance/performance",
            json={"platform": "tiktok", "views": 1500, "likes": 180, "comments": 20, "average_watch_percent": 78},
        )
        assert first.status_code == 200
        assert first.json()["platform"] == "TikTok"
        assert first.json()["metrics"]["views"] == 1000
        assert second.status_code == 200
        assert first.json()["id"] != second.json()["id"]
        assert len(db.query_all("SELECT * FROM future_analytics WHERE candidate_id='clip-performance'")) == 8

        insights = client.get("/api/profiles/profile-comedy/insights").json()
        assert insights["performance_summary"]["tracked_clips"] == 1
        assert insights["performance_summary"]["observations"] == 2
        assert insights["performance_summary"]["latest_total_views"] == 1500
        assert insights["performance_summary"]["average_engagement_rate"] == 13.33
        assert insights["performance_summary"]["average_watch_percent"] == 78.0
        assert insights["performance_summary"]["top_performer"]["candidate_id"] == "clip-performance"
        assert len(insights["performance_entries"]) == 2
        assert insights["automatic_changes_applied"] is False


def test_performance_requires_completed_final_export_and_valid_metrics(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "performance-guard.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-guard','C:/guard.mp4','guard.mp4','.mp4',1000,'guard-hash',60000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json,status
            ) VALUES ('clip-guard','source-guard','profile-comedy',0,30000,0,30000,
                'Not exported','A clip.',70,70,70,70,70,70,'test','[]','approved')"""
        )
        response = client.post("/api/candidates/clip-guard/performance", json={"platform": "TikTok", "views": 10})
        assert response.status_code == 400
        assert "after a final export completes" in response.json()["detail"]

        db.execute("UPDATE clip_candidates SET status='exported' WHERE id='clip-guard'")
        db.execute(
            """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json,completed_at)
            VALUES ('export-guard','clip-guard',1,'completed',0,'C:/guard-output.mp4','{}',CURRENT_TIMESTAMP)"""
        )
        empty = client.post("/api/candidates/clip-guard/performance", json={"platform": "TikTok"})
        assert empty.status_code == 400
        assert "at least one" in empty.json()["detail"]
        unsupported = client.post("/api/candidates/clip-guard/performance", json={"platform": "Unknown Network", "views": 10})
        assert unsupported.status_code == 400
        assert "platform must be one of" in unsupported.json()["detail"]


def test_performance_ranking_proposal_is_quality_only_bounded_explicit_and_stale_guarded(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "performance-ranking.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-performance-ranking','C:/performance-ranking.mp4','performance-ranking.mp4','.mp4',1000,'performance-ranking-hash',600000,1920,1080)"""
        )
        for index in range(5):
            candidate_id = f"performance-ranking-{index}"
            start_ms = index * 60000
            hook = 40 + index * 13
            context = 92 - index * 13
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json,status
                ) VALUES (?,'source-performance-ranking','profile-comedy',?,?,?,?,?,
                    'A complete exported clip.',75,?,70,70,?,70,'test','[]','exported')""",
                (candidate_id, start_ms, start_ms + 40000, start_ms, start_ms + 40000, f"Published result {index}", hook, context),
            )
            db.execute(
                """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json,completed_at)
                VALUES (?,?,1,'completed',0,?,'{}',CURRENT_TIMESTAMP)""",
                (f"export-performance-ranking-{index}", candidate_id, f"C:/result-{index}.mp4"),
            )
            recorded = client.post(
                f"/api/candidates/{candidate_id}/performance",
                json={
                    "platform": "TikTok", "views": 1000,
                    "likes": 20 + index * 15, "comments": 5 + index * 3,
                    "average_watch_percent": 30 + index * 15,
                },
            )
            assert recorded.status_code == 200

        before_profile = client.get("/api/bootstrap").json()["profiles"][0]["config"]
        before_candidates = db.query_all("SELECT id,status,overall_score FROM clip_candidates ORDER BY id")
        before_exports = db.query_all("SELECT id,status,output_path FROM exports ORDER BY id")
        proposal = client.get("/api/profiles/profile-comedy/insights").json()["performance_ranking_proposal"]
        assert proposal["eligible"] is True and len(proposal["proposal_id"]) == 24
        assert proposal["tracked_clips"] == 5 and proposal["minimum_tracked_clips"] == 5
        assert proposal["uses_raw_views_alone"] is False
        assert proposal["quality_signals"] == ["average_watch_percent", "engagement_rate"]
        assert round(sum(proposal["suggested_weights"].values()), 4) == 1
        assert max(abs(item["change"]) for item in proposal["changes"]) <= .02
        assert proposal["suggested_weights"]["hook"] > proposal["current_weights"]["hook"]
        assert proposal["suggested_weights"]["context"] < proposal["current_weights"]["context"]

        applied = client.post(
            "/api/profiles/profile-comedy/performance-ranking-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert applied.status_code == 200
        payload = applied.json(); assert payload["applied"] is True
        assert payload["profile"]["config"]["ranking"]["weights"] == proposal["suggested_weights"]
        assert payload["profile"]["config"]["ranking"]["instructions"] == before_profile["ranking"]["instructions"]
        assert payload["profile"]["config"]["timing"] == before_profile["timing"]
        assert payload["profile"]["config"]["preferred_duration"] == before_profile["preferred_duration"]
        assert db.query_all("SELECT id,status,overall_score FROM clip_candidates ORDER BY id") == before_candidates
        assert db.query_all("SELECT id,status,output_path FROM exports ORDER BY id") == before_exports

        stale = client.post(
            "/api/profiles/profile-comedy/performance-ranking-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert stale.status_code == 400 and "stale" in stale.json()["detail"]


def test_raw_views_without_watch_or_engagement_do_not_train_performance_ranking(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "views-only-ranking.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        db = client.app.state.operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-views-only','C:/views-only.mp4','views-only.mp4','.mp4',1000,'views-only-hash',600000,1920,1080)"""
        )
        for index in range(5):
            candidate_id = f"views-only-{index}"
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json,status
                ) VALUES (?,'source-views-only','profile-comedy',0,30000,0,30000,?,
                    'Views only.',70,70,70,70,70,70,'test','[]','exported')""",
                (candidate_id, f"Views only {index}"),
            )
            db.execute(
                """INSERT INTO exports(id,candidate_id,timeline_revision,status,is_draft,output_path,settings_json,completed_at)
                VALUES (?,?,1,'completed',0,?,'{}',CURRENT_TIMESTAMP)""",
                (f"export-views-only-{index}", candidate_id, f"C:/views-only-{index}.mp4"),
            )
            assert client.post(
                f"/api/candidates/{candidate_id}/performance", json={"platform": "TikTok", "views": 1000 + index * 1000},
            ).status_code == 200
        proposal = client.get("/api/profiles/profile-comedy/insights").json()["performance_ranking_proposal"]
        assert proposal["eligible"] is False and proposal["tracked_clips"] == 0
        assert proposal["uses_raw_views_alone"] is False
        assert "average-watched or engagement" in proposal["reason"]


def test_correction_learning_reads_revisions_without_mutating_timelines(tmp_path):
    config = AppConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "correction-learning.sqlite",
        cache_dir=tmp_path / "cache",
        output_dir=tmp_path / "outputs",
        frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations
        db = operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-correction','C:/correction.mp4','correction.mp4','.mp4',1000,'correction-hash',60000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json
            ) VALUES ('clip-correction','source-correction','profile-comedy',0,30000,0,30000,
                'Correction clip','A correction learning clip.',75,75,75,75,75,75,'test','[]')"""
        )
        db.execute(
            "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-correction','source-correction','fixture','Chain Winter')"
        )
        db.execute(
            """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text)
            VALUES ('word-correction','transcript-correction',0,1000,1500,'Chain Winter','chain winter')"""
        )
        baseline, revision = operations.timeline_service.get_or_create("clip-correction")
        changed = json.loads(json.dumps(baseline))
        changed["clip_start"] = 1.5
        changed["clip_end"] = 32
        changed["layout"] = "background"
        changed["crop"] = {"x": .68, "y": .44, "zoom": 1.2}
        changed["cuts"] = [{"id": "cut-one", "start": 10, "end": 11}]
        changed["captions"]["style"]["fontFamily"] = "Impact"
        changed["captions"]["words"][0]["text"] = "Jamie Winter"
        changed["captions"]["words"][0]["lineBreakAfter"] = True
        operations.timeline_service.save("clip-correction", changed, "human_ui", revision, "Manual correction")
        timeline_id = db.query_one("SELECT id FROM edit_timelines WHERE candidate_id='clip-correction'")["id"]
        before_timeline = db.query_one("SELECT * FROM edit_timelines WHERE id=?", (timeline_id,))
        before_revision_count = db.query_one("SELECT COUNT(*) AS count FROM timeline_revisions WHERE timeline_id=?", (timeline_id,))["count"]

        response = client.get("/api/profiles/profile-comedy/insights")
        assert response.status_code == 200
        summary = response.json()["correction_summary"]
        assert summary["timeline_count"] == 1
        assert summary["edited_clips"] == 1
        assert summary["human_revisions"] == 1
        assert summary["trim_adjusted_clips"] == 1
        assert summary["average_start_shift_seconds"] == 1.5
        assert summary["average_end_shift_seconds"] == 2.0
        assert summary["average_duration_change_seconds"] == .5
        assert summary["crop_adjusted_clips"] == 1
        assert summary["layout_changed_clips"] == 1
        assert summary["caption_style_changed_clips"] == 1
        assert summary["manual_cuts"] == 1
        assert summary["caption_corrections"] == 1
        assert summary["line_break_changes"] == 1
        assert summary["recurring_caption_corrections"] == [{"original": "Chain Winter", "corrected": "Jamie Winter", "count": 1}]
        assert summary["automatic_changes_applied"] is False

        assert db.query_one("SELECT * FROM edit_timelines WHERE id=?", (timeline_id,)) == before_timeline
        assert db.query_one("SELECT COUNT(*) AS count FROM timeline_revisions WHERE timeline_id=?", (timeline_id,))["count"] == before_revision_count


def test_repeated_human_caption_fixes_offer_future_dictionary_change_only_after_confirmation(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "caption-dictionary-learning.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; db = operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-caption-learning','C:/caption-learning.mp4','caption-learning.mp4','.mp4',1000,'caption-learning-hash',180000,1920,1080)"""
        )
        db.execute(
            "INSERT INTO transcripts(id,source_id,engine,text) VALUES ('transcript-caption-learning','source-caption-learning','fixture','Chain Winter Chain Winter')"
        )
        for index, start_ms in enumerate((10000, 90000)):
            db.execute(
                """INSERT INTO transcript_words(id,transcript_id,ordinal,start_ms,end_ms,text,normalized_text)
                VALUES (?,?,?, ?,?,'Chain Winter','chain winter')""",
                (f"caption-word-{index}", "transcript-caption-learning", index, start_ms, start_ms + 500),
            )
            candidate_id = f"caption-learning-{index}"
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json
                ) VALUES (?,'source-caption-learning','profile-comedy',?,?,?,?,?,
                    'Chain Winter says something.',75,75,75,75,75,75,'test','[]')""",
                (candidate_id, start_ms - 1000, start_ms + 10000, start_ms - 1000, start_ms + 10000, f"Caption learning {index}"),
            )
            baseline, revision = operations.timeline_service.get_or_create(candidate_id)
            changed = json.loads(json.dumps(baseline))
            target = next(word for word in changed["captions"]["words"] if word["id"] == f"caption-word-{index}")
            target["text"] = "Jamie Winter"
            operations.timeline_service.save(candidate_id, changed, "human_ui", revision, "Correct caption spelling")

        dictionary_before = db.query_all(
            "SELECT incorrect,replacement,use_count FROM spelling_dictionary WHERE profile_id='profile-comedy' ORDER BY id"
        )
        timeline_before = db.query_all("SELECT id,data_json,current_revision FROM edit_timelines ORDER BY id")
        proposal = client.get("/api/profiles/profile-comedy/insights").json()["caption_dictionary_proposal"]
        assert proposal["eligible"] is True and len(proposal["proposal_id"]) == 24
        assert proposal["minimum_corrected_clips"] == 2
        assert proposal["observed_clip_count"] == 2
        assert proposal["original"] == "Chain Winter" and proposal["corrected"] == "Jamie Winter"
        assert proposal["future_transcriptions_only"] is True and proposal["existing_clips_changed"] is False
        assert db.query_all(
            "SELECT incorrect,replacement,use_count FROM spelling_dictionary WHERE profile_id='profile-comedy' ORDER BY id"
        ) == dictionary_before

        applied = client.post(
            "/api/profiles/profile-comedy/caption-dictionary-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert applied.status_code == 200
        payload = applied.json(); assert payload["applied"] is True
        assert payload["entry"]["incorrect"] == "chain winter" and payload["entry"]["replacement"] == "Jamie Winter"
        assert "future transcriptions" in payload["message"]
        assert db.query_all("SELECT id,data_json,current_revision FROM edit_timelines ORDER BY id") == timeline_before

        stale = client.post(
            "/api/profiles/profile-comedy/caption-dictionary-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert stale.status_code == 400
        assert "already saved" in stale.json()["detail"] or "stale" in stale.json()["detail"]


def test_agent_caption_changes_do_not_become_dictionary_learning(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "agent-caption-learning.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; db = operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-agent-caption','C:/agent-caption.mp4','agent-caption.mp4','.mp4',1000,'agent-caption-hash',60000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json
            ) VALUES ('agent-caption','source-agent-caption','profile-comedy',0,30000,0,30000,
                'Agent caption','Chain Winter.',75,75,75,75,75,75,'test','[]')"""
        )
        baseline, revision = operations.timeline_service.get_or_create("agent-caption")
        baseline["captions"]["words"] = [{
            "id": "agent-word", "text": "Chain Winter", "originalText": "Chain Winter",
            "start": 1, "end": 1.5, "lineBreakAfter": False,
        }]
        seeded, revision = operations.timeline_service.save("agent-caption", baseline, "system", revision, "Fixture word")
        changed = json.loads(json.dumps(seeded)); changed["captions"]["words"][0]["text"] = "Jamie Winter"
        operations.timeline_service.save("agent-caption", changed, "agent", revision, "Agent caption edit")
        insights = client.get("/api/profiles/profile-comedy/insights").json()
        assert insights["correction_summary"]["caption_corrections"] == 0
        assert insights["caption_dictionary_proposal"]["eligible"] is False
        assert insights["caption_dictionary_proposal"]["human_correction_count"] == 0


def test_correction_learning_excludes_agent_timing_from_human_preferences(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "human-only-learning.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; db = operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-human-only','C:/human-only.mp4','human-only.mp4','.mp4',1000,'human-only-hash',120000,1920,1080)"""
        )
        db.execute(
            """INSERT INTO clip_candidates(
                id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                relevance_score,rationale,warnings_json
            ) VALUES ('clip-human-only','source-human-only','profile-comedy',10000,50000,10000,50000,
                'Human-only evidence','Enough transcript context.',75,75,75,75,75,75,'test','[]')"""
        )
        baseline, revision = operations.timeline_service.get_or_create("clip-human-only")
        agent_change = json.loads(json.dumps(baseline)); agent_change["clip_start"] += 2; agent_change["clip_end"] += 3
        agent_saved, revision = operations.timeline_service.save(
            "clip-human-only", agent_change, "agent", revision, "Confirmed agent suggestion",
        )
        summary = client.get("/api/profiles/profile-comedy/insights").json()["correction_summary"]
        assert summary["edited_clips"] == 0 and summary["human_revisions"] == 0
        assert summary["trim_adjusted_clips"] == 0 and summary["average_start_shift_seconds"] is None

        human_change = json.loads(json.dumps(agent_saved)); human_change["captions"]["style"]["fontFamily"] = "Impact"
        operations.timeline_service.save("clip-human-only", human_change, "human_ui", revision, "Human caption style")
        summary = client.get("/api/profiles/profile-comedy/insights").json()["correction_summary"]
        assert summary["edited_clips"] == 1 and summary["human_revisions"] == 1
        assert summary["trim_adjusted_clips"] == 0 and summary["average_end_shift_seconds"] is None
        assert summary["caption_style_changed_clips"] == 1


def test_human_timing_learning_proposal_is_bounded_explicit_and_stale_guarded(tmp_path):
    config = AppConfig(
        data_dir=tmp_path, database_path=tmp_path / "timing-learning.sqlite",
        cache_dir=tmp_path / "cache", output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist",
    )
    with TestClient(create_app(config)) as client:
        operations = client.app.state.operations; db = operations.db
        db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('source-timing-learning','C:/timing-learning.mp4','timing-learning.mp4','.mp4',1000,'timing-learning-hash',600000,1920,1080)"""
        )
        timeline_snapshots: dict[str, tuple[dict, int]] = {}
        for index in range(5):
            candidate_id = f"timing-learning-{index}"
            start_ms = 10000 + index * 60000; end_ms = start_ms + 40000
            db.execute(
                """INSERT INTO clip_candidates(
                    id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
                    transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,
                    relevance_score,rationale,warnings_json
                ) VALUES (?,'source-timing-learning','profile-comedy',?,?,?,?,?,
                    'Enough transcript context.',75,75,75,75,75,75,'test','[]')""",
                (candidate_id, start_ms, end_ms, start_ms, end_ms, f"Timing learning {index}"),
            )
            baseline, revision = operations.timeline_service.get_or_create(candidate_id)
            changed = json.loads(json.dumps(baseline)); changed["clip_start"] -= .6; changed["clip_end"] += .8
            operations.timeline_service.save(candidate_id, changed, "human_ui", revision, "Manual timing correction")
            row = db.query_one("SELECT data_json,current_revision FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
            timeline_snapshots[candidate_id] = (json.loads(row["data_json"]), int(row["current_revision"]))

        before_profile = client.get("/api/bootstrap").json()["profiles"][0]["config"]
        proposal = client.get("/api/profiles/profile-comedy/insights").json()["timing_preference_proposal"]
        assert proposal["eligible"] is True and len(proposal["proposal_id"]) == 24
        assert proposal["human_edited_clips"] == 5 and len(proposal["changes"]) == 2
        assert proposal["suggested_timing"] == {
            "setup_padding_ms": 1400, "ending_padding_ms": 2200, "preserve_reaction": True,
        }
        assert all(change["sample_count"] == 5 and change["direction_consistency"] == 1 for change in proposal["changes"])
        assert max(abs(change["change_ms"]) for change in proposal["changes"]) <= 1000

        applied = client.post(
            "/api/profiles/profile-comedy/timing-learning-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert applied.status_code == 200
        payload = applied.json(); assert payload["applied"] is True
        assert payload["profile"]["config"]["timing"] == proposal["suggested_timing"]
        assert payload["profile"]["config"]["ranking"] == before_profile["ranking"]
        assert payload["profile"]["config"]["preferred_duration"] == before_profile["preferred_duration"]
        for candidate_id, (data, revision) in timeline_snapshots.items():
            row = db.query_one("SELECT data_json,current_revision FROM edit_timelines WHERE candidate_id=?", (candidate_id,))
            assert json.loads(row["data_json"]) == data and int(row["current_revision"]) == revision

        stale = client.post(
            "/api/profiles/profile-comedy/timing-learning-proposal/apply",
            json={"proposal_id": proposal["proposal_id"]},
        )
        assert stale.status_code == 400 and "stale" in stale.json()["detail"]
