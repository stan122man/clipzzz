"""The clip list is rebuilt on every status poll, so it must stay cheap.

The faster overlap grouping and already-used matching must give exactly the
answers of the simple versions they replaced, and remembered answers must
follow the library when it changes.
"""
from __future__ import annotations

import random
import re

from fastapi.testclient import TestClient

from backend.app.config import AppConfig
from backend.app.main import create_app
from backend.app.services.operations import StudioOperations

PROFILE = "profile-comedy"


def _simple_overlap_groups(candidates):
    """The original all-pairs version, kept here as the reference."""
    assigned = set()
    for index, primary in enumerate(candidates):
        if index in assigned:
            continue
        group = [index]
        assigned.add(index)
        primary_duration = max(0.001, float(primary["end"]) - float(primary["start"]))
        for other_index in range(index + 1, len(candidates)):
            if other_index in assigned:
                continue
            other = candidates[other_index]
            if other["source_id"] != primary["source_id"] or other.get("profile_id") != primary.get("profile_id"):
                continue
            overlap = max(0.0, min(float(primary["end"]), float(other["end"])) - max(float(primary["start"]), float(other["start"])))
            other_duration = max(0.001, float(other["end"]) - float(other["start"]))
            if overlap / min(primary_duration, other_duration) >= 0.5:
                group.append(other_index)
                assigned.add(other_index)
        for member_index in group:
            candidates[member_index]["overlap_group_id"] = str(primary["id"])
            candidates[member_index]["overlap_group_size"] = len(group)
            candidates[member_index]["overlap_primary"] = member_index == index
    return candidates


def test_overlap_groups_match_the_all_pairs_version():
    rng = random.Random(7)
    for _round in range(20):
        clips = []
        for index in range(rng.randint(1, 120)):
            start = rng.uniform(0, 600)
            clips.append({"id": f"clip-{index}", "source_id": f"src-{rng.randint(0, 4)}",
                          "profile_id": rng.choice(["a", "b", None]), "start": start, "end": start + rng.uniform(5, 120)})
        expected = _simple_overlap_groups([dict(item) for item in clips])
        assert StudioOperations._annotate_overlap_groups([dict(item) for item in clips]) == expected


def _simple_shingles(value, size=4):
    tokens = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", str(value).lower())
    return set() if len(tokens) < 12 else {tuple(tokens[index:index + size]) for index in range(len(tokens) - size + 1)}


def _simple_matches(candidate, references):
    """The original intersect-with-every-reference version, as the reference."""
    mine = _simple_shingles(candidate.get("transcript_excerpt") or "")
    found = []
    for reference in references:
        if not mine or reference["id"] == candidate.get("id") or reference["source_id"] == candidate.get("source_id"):
            continue
        theirs = _simple_shingles(reference.get("transcript_excerpt") or "")
        if not theirs:
            continue
        shared = len(mine & theirs)
        similarity = shared / min(len(mine), len(theirs))
        if shared >= 6 and similarity >= 0.72:
            found.append((reference["id"], round(similarity * 100)))
    return sorted(found, key=lambda item: (-item[1],))


def _insert_clip(db, clip_id, source_id, excerpt, status="new", start=0):
    db.execute(
        """INSERT INTO clip_candidates(id,source_id,profile_id,start_ms,end_ms,original_start_ms,original_end_ms,title,
        transcript_excerpt,overall_score,hook_score,clarity_score,payoff_score,context_score,relevance_score,rationale,warnings_json,status)
        VALUES (?,?,?,?,?,?,?,?,?,50,50,50,50,50,50,'','[]',?)""",
        (clip_id, source_id, PROFILE, start, start + 30000, start, start + 30000, f"Title {clip_id}", excerpt, status))


def test_already_used_matches_equal_the_simple_version_and_follow_library_changes(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    rng = random.Random(11)
    words = [f"w{index}" for index in range(400)]
    passages = [" ".join(rng.choice(words) for _ in range(60)) for _ in range(12)]
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        for index in range(3):
            ops.db.execute(
                """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (f"src-{index}", f"C:/e{index}.mp4", f"e{index}.mp4", ".mp4", 1, f"hash-{index}", 3_600_000, 1920, 1080))
        for index in range(60):
            passage = passages[rng.randrange(len(passages))].split()
            # Most clips reuse a passage, lightly edited, on some other episode.
            for _edit in range(rng.randint(0, 6)):
                passage[rng.randrange(len(passage))] = rng.choice(words)
            _insert_clip(ops.db, f"clip-{index:02d}", f"src-{index % 3}", " ".join(passage),
                         status=rng.choice(["new", "new", "exported", "approved"]), start=index * 40000)

        def check():
            listed = {item["id"]: item for item in ops.list_candidates()}
            references = ops._prior_use_reference_rows({PROFILE})
            rows = {row["id"]: row for row in ops.db.query_all("SELECT * FROM clip_candidates")}
            with_matches = 0
            for clip_id, item in listed.items():
                expected = _simple_matches(rows[clip_id], references)
                assert item["prior_use_count"] == len(expected), clip_id
                got = [(match["candidate_id"], match["similarity"]) for match in item["prior_use_matches"]]
                assert sorted(got) == sorted(expected[:3]) or len(expected) > 3
                assert {score for _id, score in got} <= {score for _id, score in expected}
                with_matches += bool(expected)
            return with_matches

        assert check() > 5          # the fixture really exercises matching
        assert check() > 5          # and the remembered answers are the same on the next poll

        # A clip becomes exported: it is now something other clips can match.
        ops.db.execute("UPDATE clip_candidates SET status='exported' WHERE status='new'")
        after_export = check()
        # A used clip's words change: old matches against it must not linger.
        ops.db.execute("UPDATE clip_candidates SET transcript_excerpt=? WHERE id='clip-00'", (" ".join(words[:40]),))
        check()
        assert after_export >= 5


def test_a_cards_template_follows_its_timeline_after_each_save(tmp_path):
    config = AppConfig(data_dir=tmp_path, database_path=tmp_path / "api.sqlite", cache_dir=tmp_path / "cache",
                       output_dir=tmp_path / "outputs", frontend_dist=tmp_path / "dist")
    with TestClient(create_app(config)) as client:
        ops = client.app.state.operations
        ops.db.execute(
            """INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height)
            VALUES ('src-0','C:/e.mp4','e.mp4','.mp4',1,'hash',3600000,1920,1080)""")
        _insert_clip(ops.db, "clip-a", "src-0", "words")
        _insert_clip(ops.db, "clip-b", "src-0", "words", start=100000)
        template = lambda clip_id: next(item for item in ops.list_candidates() if item["id"] == clip_id)["template_id"]

        assert template("clip-a") is None                      # no timeline yet
        timeline, revision = ops.timeline_service.get_or_create("clip-a")
        first = template("clip-a")
        ops.timeline_service.save("clip-a", {**timeline, "template_id": "template-stories-gold-fade"}, "human_ui", revision, "Switch template")
        assert template("clip-a") == "template-stories-gold-fade" != first
        assert template("clip-a") == "template-stories-gold-fade"  # remembered answer
        # Asking again runs no further timeline scan: only changed timelines are read.
        scans = []
        original = ops.db.query_all
        ops.db.query_all = lambda sql, params=(): scans.append(sql) or original(sql, params) if "json_extract(t.data_json" in sql else original(sql, params)
        ops.list_candidates()
        assert scans == []
        ops.timeline_service.get_or_create("clip-b")
        ops.list_candidates()
        assert len(scans) == 1                                  # just the one new timeline
        ops.db.query_all = original
