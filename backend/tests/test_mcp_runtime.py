from __future__ import annotations

import json

import pytest

from backend.app import mcp_server
from backend.app.mcp_server import analyze_source, backup_clip_template, backup_library, check_duplicate_source, check_monitor, compare_candidate_versions, compare_clip_templates, confirm_candidate_crop_suggestion, confirm_candidate_dead_air_suggestion, confirm_candidate_hook_suggestion, confirm_candidate_reaction_tail_suggestion, confirm_candidate_reprocessing, confirm_candidate_setup_suggestion, create_batch_job, create_monitor, create_proxy, explain_candidate_review, get_clip_template_usage, get_clip_template_verification, get_export_status, get_source_details, identify_speakers, list_clip_template_versions, list_clip_templates, list_exports, list_library_backups, list_monitors, list_new_sources, list_review_queue, list_template_backups, open_export_folder, open_library_backup_folder, open_template_backup_folder, preview_candidate_crop_suggestion, preview_candidate_dead_air_suggestion, preview_candidate_hook_suggestion, preview_candidate_reaction_tail_suggestion, preview_candidate_reprocessing, preview_candidate_setup_suggestion, queue_draft_export, resolve_api_root, restore_clip_template_backup, search_library, search_monitored_channels, transcribe_source, verify_clip_template_render, verify_library_backup


def test_mcp_discovers_random_launcher_port(tmp_path, monkeypatch):
    monkeypatch.delenv("STANLEY_API_URL", raising=False)
    monkeypatch.setenv("STANLEY_RUNTIME_DIR", str(tmp_path))
    (tmp_path / "runtime.json").write_text(json.dumps({"port": 59821}), encoding="utf-8")
    assert resolve_api_root() == "http://127.0.0.1:59821/api"


def test_mcp_finds_this_installs_server_not_another_stanley_app(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.delenv("STANLEY_API_URL", raising=False)
    monkeypatch.delenv("STANLEY_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    here = Path(mcp_server.__file__).resolve().parents[2]
    # The separate manual app writes its own runtime.json in the old folder.
    (tmp_path / "Clipzzz" / "desktop").mkdir(parents=True)
    (tmp_path / "Clipzzz" / "desktop" / "runtime.json").write_text(json.dumps({"port": 65324, "root": "C:\\Other\\other-app"}), encoding="utf-8")
    assert resolve_api_root() == "http://127.0.0.1:8765/api"
    # start.ps1 records this install under Clipzzz\source-desktop.
    (tmp_path / "Clipzzz" / "source-desktop").mkdir(parents=True)
    (tmp_path / "Clipzzz" / "source-desktop" / "runtime.json").write_text(json.dumps({"port": 58263, "root": str(here)}), encoding="utf-8")
    assert resolve_api_root() == "http://127.0.0.1:58263/api"
    # An older launcher of this same install in the old folder is still found.
    (tmp_path / "Clipzzz" / "source-desktop" / "runtime.json").unlink()
    (tmp_path / "Clipzzz" / "desktop" / "runtime.json").write_text(json.dumps({"port": 52963, "root": str(here)}), encoding="utf-8")
    assert resolve_api_root() == "http://127.0.0.1:52963/api"


def test_explicit_mcp_api_url_takes_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("STANLEY_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("STANLEY_API_URL", "http://127.0.0.1:8878/api/")
    assert resolve_api_root() == "http://127.0.0.1:8878/api"


def test_transcript_windows_advance_across_silent_sections(monkeypatch):
    monkeypatch.setattr(mcp_server, "_source_details", lambda _source_id: {
        "duration": 3600,
        "transcript": {
            "segments": [{"start": 0, "end": 10, "text": "Opening line", "speaker": "SPEAKER_00"}],
        },
    })
    first = mcp_server.get_transcript("source-full", start_s=0, end_s=900)
    silent = mcp_server.get_transcript("source-full", start_s=900, end_s=1800)

    assert first["next_start_s"] == 900
    assert silent["segment_count"] == 0
    assert silent["next_start_s"] == 1800
    assert silent["has_more"] is True


def test_mcp_discovery_tools_use_the_shared_loopback_api(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})

    search_library("Jamie roast", "profile-comedy", "new", 25)
    list_new_sources("2026-07-01T00:00:00Z", 10)
    get_source_details("source with spaces")
    check_duplicate_source("C:\\Media\\episode.mp4")

    assert calls[0][0] == "GET"
    assert calls[0][1].startswith("/library/search?")
    assert "q=Jamie+roast" in calls[0][1]
    assert "profile_id=profile-comedy" in calls[0][1]
    assert calls[1][1].startswith("/sources/new?")
    assert calls[2] == ("GET", "/sources/source%20with%20spaces", None)
    assert calls[3] == ("POST", "/sources/check-duplicate", {"path": "C:\\Media\\episode.mp4"})


def test_mcp_speaker_identification_requires_confirmation_and_encodes_scope(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})
    try:
        identify_speakers("source one", 3)
        assert False, "confirmation should be required"
    except RuntimeError as exc:
        assert "Explicit user confirmation" in str(exc)
    identify_speakers("source one", 3, user_confirmed=True)
    assert calls == [("POST", "/sources/source%20one/speakers/identify", {"expected_speakers": 3})]


def test_mcp_crop_suggestion_separates_read_only_analysis_from_confirmed_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})

    preview_candidate_crop_suggestion("clip with spaces", "profile-stories")
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_crop_suggestion("plan-crop")
    confirm_candidate_crop_suggestion("plan-crop", user_confirmed=True)

    assert calls == [
        ("POST", "/candidates/clip%20with%20spaces/crop-suggestion/preview", {"profile_id": "profile-stories"}),
        ("POST", "/agent/plans/plan-crop/confirm", None),
    ]


def test_mcp_dead_air_suggestion_separates_read_only_analysis_from_confirmed_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})

    preview_candidate_dead_air_suggestion("clip with spaces", "profile-stories")
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_dead_air_suggestion("plan-silence")
    confirm_candidate_dead_air_suggestion("plan-silence", user_confirmed=True)

    assert calls == [
        ("POST", "/candidates/clip%20with%20spaces/dead-air-suggestion/preview", {"profile_id": "profile-stories"}),
        ("POST", "/agent/plans/plan-silence/confirm", None),
    ]


def test_mcp_reaction_tail_suggestion_separates_read_only_analysis_from_confirmed_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})

    preview_candidate_reaction_tail_suggestion("clip with spaces", "profile-stories")
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_reaction_tail_suggestion("plan-reaction")
    confirm_candidate_reaction_tail_suggestion("plan-reaction", user_confirmed=True)

    assert calls == [
        ("POST", "/candidates/clip%20with%20spaces/reaction-tail-suggestion/preview", {"profile_id": "profile-stories"}),
        ("POST", "/agent/plans/plan-reaction/confirm", None),
    ]


def test_mcp_setup_suggestion_separates_read_only_analysis_from_confirmed_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})

    preview_candidate_setup_suggestion("clip with spaces", "profile-stories")
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_setup_suggestion("plan-setup")
    confirm_candidate_setup_suggestion("plan-setup", user_confirmed=True)

    assert calls == [
        ("POST", "/candidates/clip%20with%20spaces/setup-suggestion/preview", {"profile_id": "profile-stories"}),
        ("POST", "/agent/plans/plan-setup/confirm", None),
    ]


def test_mcp_hook_suggestion_separates_read_only_analysis_from_confirmed_revision(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})
    preview_candidate_hook_suggestion("clip with spaces", "profile-stories")
    with pytest.raises(RuntimeError, match="Explicit user confirmation"):
        confirm_candidate_hook_suggestion("plan-hook")
    confirm_candidate_hook_suggestion("plan-hook", user_confirmed=True)
    assert calls == [
        ("POST", "/candidates/clip%20with%20spaces/hook-suggestion/preview", {"profile_id": "profile-stories"}),
        ("POST", "/agent/plans/plan-hook/confirm", None),
    ]


def test_mcp_processing_tools_use_distinct_bounded_targets(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})
    create_proxy("source one")
    transcribe_source("source one", "profile-stories")
    analyze_source("source one", "profile-stories")
    assert calls == [
        ("POST", "/sources/source%20one/proxy", None),
        ("POST", "/sources/source%20one/transcribe", {"profile_id": "profile-stories"}),
        ("POST", "/sources/source%20one/analyze", {"profile_id": "profile-stories"}),
    ]


def test_mcp_batch_carries_an_explicit_processing_target(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})
    create_batch_job(["one", "two"], "profile-stories", "Transcript batch", "transcript")
    assert calls == [("POST", "/batches", {
        "source_ids": ["one", "two"], "profile_id": "profile-stories", "name": "Transcript batch", "target_stage": "transcript",
    })]
    with pytest.raises(RuntimeError, match="target_stage"):
        create_batch_job(["one"], "profile-comedy", target_stage="publish")


def test_mcp_monitor_tools_preserve_metadata_only_contract(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"ok": True})
    create_monitor("Official", "https://example.com/feed.xml", "public_feed", "profile-comedy")
    list_monitors("profile-comedy")
    check_monitor("monitor one")
    search_monitored_channels("Jamie", profile_id="profile-comedy", limit=20)

    assert calls[0][0:2] == ("POST", "/monitors")
    assert calls[0][2]["permission_basis"] == "public_feed"
    assert calls[1][1] == "/monitors?profile_id=profile-comedy"
    assert calls[2] == ("POST", "/monitors/monitor%20one/check", None)
    assert calls[3][1].startswith("/discovered-items?")
    assert "q=Jamie" in calls[3][1]


def test_mcp_lists_templates_through_the_shared_read_only_api(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or [])
    list_clip_templates("profile-comedy")
    list_clip_templates("profile-comedy", include_archived=True)
    assert calls == [
        ("GET", "/templates?profile_id=profile-comedy", None),
        ("GET", "/templates?profile_id=profile-comedy&include_archived=true", None),
    ]


def test_mcp_compares_saved_templates_read_only(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"read_only": True})
    result = compare_clip_templates("comic/one", "stories two")
    assert result["read_only"] is True
    assert calls == [("GET", "/templates/comic%2Fone/compare/stories%20two", None)]


def test_mcp_reads_template_usage_with_encoded_page_and_filter(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"read_only": True})
    result = get_clip_template_usage("comic/page", "template one")
    assert result["read_only"] is True
    assert calls == [("GET", "/profiles/comic%2Fpage/template-usage?template_id=template+one", None)]


def test_mcp_lists_immutable_template_versions_read_only(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or [])
    list_clip_template_versions("template/one")
    assert calls == [("GET", "/templates/template%2Fone/revisions", None)]


def test_mcp_verifies_template_through_managed_synthetic_render(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"verified": True})
    assert verify_clip_template_render("template/one")["verified"] is True
    assert calls == [("POST", "/templates/template%2Fone/verify-render", None)]


def test_mcp_reads_current_template_verification_without_rendering(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"verified": False, "read_only": True})
    result = get_clip_template_verification("template/one")
    assert result == {"verified": False, "read_only": True}
    assert calls == [("GET", "/templates/template%2Fone/verification", None)]


def test_mcp_template_backup_tools_use_managed_api_and_encoded_names(monkeypatch):
    calls = []
    monkeypatch.setattr("backend.app.mcp_server._request", lambda method, path, body=None: calls.append((method, path, body)) or {})
    list_template_backups()
    backup_clip_template("template/one")
    restore_clip_template_backup("Comic Pop.stanley-template.json", "profile-stories", make_default=False, user_confirmed=True)
    open_template_backup_folder()
    assert calls == [
        ("GET", "/template-backups", None),
        ("POST", "/templates/template%2Fone/backup", None),
        ("POST", "/template-backups/Comic%20Pop.stanley-template.json/restore", {"target_profile_id": "profile-stories", "make_default": False}),
        ("POST", "/template-backups/open-folder", None),
    ]


def test_mcp_library_backup_tools_never_expose_a_live_restore_action(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {})
    backup_library()
    list_library_backups()
    verify_library_backup("Clipzzz July.stanley-library.sqlite")
    open_library_backup_folder()
    assert calls == [
        ("POST", "/library-backups", None),
        ("GET", "/library-backups", None),
        ("GET", "/library-backups/Clipzzz%20July.stanley-library.sqlite/verify", None),
        ("POST", "/library-backups/open-folder", None),
    ]
    assert not hasattr(mcp_server, "restore_library_backup")


def test_mcp_candidate_reprocessing_uses_reviewed_agent_plan(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"requires_confirmation": True})
    preview_candidate_reprocessing(["source-one", "source-two"], "profile-stories")
    confirm_candidate_reprocessing("plan one", user_confirmed=True)
    assert calls == [
        ("POST", "/agent/command", {
            "text": "Reprocess the selected sources into candidate suggestions using this page profile",
            "source_ids": ["source-one", "source-two"],
            "profile_id": "profile-stories",
            "use_ollama": False,
        }),
        ("POST", "/agent/plans/plan%20one/confirm", None),
    ]


def test_mcp_draft_export_inherits_template_quality_unless_overridden(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {})
    queue_draft_export("clip one")
    queue_draft_export("clip one", 23)
    assert calls == [
        ("POST", "/agent/candidates/clip%20one/draft-export", None),
        ("POST", "/agent/candidates/clip%20one/draft-export?quality=23", None),
    ]


def test_mcp_version_comparison_is_a_read_only_candidate_request(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"read_only": True})
    result = compare_candidate_versions("clip one", 2, 4)
    assert result["read_only"] is True
    assert calls == [("GET", "/candidates/clip%20one/versions/compare?from_revision=2&to_revision=4", None)]


def test_mcp_review_explanation_is_read_only_and_encodes_candidate(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or {"read_only": True})
    result = explain_candidate_review("clip one")
    assert result["read_only"] is True
    assert calls == [("GET", "/candidates/clip%20one/review-history", None)]


def test_mcp_review_queue_resumes_unfinished_work_and_preserves_scope(monkeypatch):
    calls = []
    responses = {
        "/candidates?status=reviewing&profile_id=profile-stories&source_id=source+one": [{"id": "reviewing"}],
        "/candidates?status=new&profile_id=profile-stories&source_id=source+one": [{"id": "new"}],
    }
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or responses[path])
    result = list_review_queue("profile-stories", "source one")
    assert [item["id"] for item in result] == ["reviewing", "new"]
    assert calls == [
        ("GET", "/candidates?status=reviewing&profile_id=profile-stories&source_id=source+one", None),
        ("GET", "/candidates?status=new&profile_id=profile-stories&source_id=source+one", None),
    ]


def test_mcp_review_queue_can_scope_by_effective_template(monkeypatch):
    calls = []
    responses = {
        "/candidates?status=reviewing&profile_id=profile-stories&template_id=template+gold": [{"id": "reviewing-gold"}],
        "/candidates?status=new&profile_id=profile-stories&template_id=template+gold": [{"id": "new-gold"}],
    }
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or responses[path])
    result = list_review_queue("profile-stories", None, "template gold")
    assert [item["id"] for item in result] == ["reviewing-gold", "new-gold"]
    assert calls == [
        ("GET", "/candidates?status=reviewing&profile_id=profile-stories&template_id=template+gold", None),
        ("GET", "/candidates?status=new&profile_id=profile-stories&template_id=template+gold", None),
    ]


def test_mcp_export_status_and_folder_tools_use_validated_api_routes(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server, "_request", lambda method, path, body=None: calls.append((method, path, body)) or [])
    list_exports("profile-stories", "clip one", 25)
    get_export_status("export one")
    open_export_folder("export one")
    open_export_folder()
    assert calls == [
        ("GET", "/exports?limit=25&profile_id=profile-stories&candidate_id=clip+one", None),
        ("GET", "/exports/export%20one", None),
        ("POST", "/exports/export%20one/open-folder", None),
        ("POST", "/outputs/open-folder", None),
    ]


def test_codex_clip_tools_use_bounded_agent_routes(monkeypatch):
    calls = []

    def request(method, path, body=None, timeout=120):
        calls.append((method, path, body))
        if path == "/candidates/clip%20one":
            return {"id": "clip one", "timeline": {"revision": 2, "crop_keyframes": []}}
        if path.endswith("camera-tracking/analyse"):
            return {
                "usable": True,
                "keyframes": [{"time": 1.0, "x": 0.5, "y": 0.5, "zoom": 1.2}],
                "scenes": [{"id": "scene-1", "start": 1.0, "end": 4.0, "recommended_layout": "center"}],
                "recommended_layout": "center",
            }
        return {"ok": True}

    monkeypatch.setattr(mcp_server, "_request", request)
    mcp_server.create_clip(
        "source one", "profile-stories", 10.25, 71.5, "template-studio-team-split-50-50"
    )
    mcp_server.update_clip_timeline(
        "clip one", {"start": 10.25, "end": 71.5}, expected_revision=2, reason="Tighten hook"
    )
    tracking = mcp_server.suggest_camera_tracking("clip one", "face", "smooth")

    assert tracking["usable"] is True
    assert tracking["scenes"][0]["id"] == "scene-1"
    assert tracking["recommended_layout"] == "center"
    assert calls == [
        (
            "POST",
            "/sources/source%20one/candidates",
            {
                "profile_id": "profile-stories",
                "start": 10.25,
                "end": 71.5,
                "agent": True,
                "template_id": "template-studio-team-split-50-50",
            },
        ),
        (
            "PUT",
            "/agent/candidates/clip%20one/timeline",
            {"timeline": {"start": 10.25, "end": 71.5}, "reason": "Tighten hook", "merge": True, "expected_revision": 2},
        ),
        ("GET", "/candidates/clip%20one", None),
        (
            "POST",
            "/candidates/clip%20one/camera-tracking/analyse",
            {"timeline": {"revision": 2, "crop_keyframes": []}, "focus": "face", "movement_speed": "smooth"},
        ),
    ]
