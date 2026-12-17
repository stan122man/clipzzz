from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from backend.app.services.caption_sync import merge_word_timings, prepare_timing_sync
from backend.app.services.transcription import TranscriptResult, TranscriptWord


def sample():
    words = [dict(id=str(i), text=text, originalText="original", start=10+i, end=10.5+i, speaker="test", lineBreakAfter=True) for i,text in enumerate(["Karin", "hello", "money"])]
    return dict(clip_start=10, clip_end=14, captions=dict(words=words, scriptWords=deepcopy(words)+[dict(id="hidden",text="hidden",start=13,end=13.1)]), cuts=[dict(start=13,end=14)], camera_scenes=[dict(id="cam",slow_zoom=dict(enabled=True))])


def test_timing_merge_preserves_exact_wording_ids_hidden_words_and_other_edits():
    t = sample(); before = deepcopy(t)
    aligned = TranscriptResult("test","test","en","",[],[TranscriptWord(i,100+i*1000,650+i*1000,w["text"],w["text"].lower()) for i,w in enumerate(t["captions"]["words"])],{"alignment":{"unaligned_ordinals":[2]}})
    result, changes, issues = merge_word_timings(t,t["captions"]["words"],aligned,10)
    assert t == before
    # The word the aligner could only estimate is still moved, and flagged.
    assert len(changes) == 3 and len(issues) == 1 and "estimated" in issues[0]["reasons"][0]
    assert result["captions"]["words"][0]["start"] == 10.1
    for a,b in zip(t["captions"]["words"],result["captions"]["words"]):
        assert {k:v for k,v in a.items() if k not in {"start","end"}} == {k:v for k,v in b.items() if k not in {"start","end"}}
    assert result["captions"]["scriptWords"][-1] == t["captions"]["scriptWords"][-1]
    assert result["cuts"] == t["cuts"] and result["camera_scenes"] == t["camera_scenes"]


def test_large_or_unmatched_changes_are_never_applied():
    t=sample()
    aligned=TranscriptResult("test","test","en","",[],[TranscriptWord(0,8000,8500,"Karin","karin"),TranscriptWord(1,1000,1500,"wrong","wrong"),TranscriptWord(2,2000,2500,"money","money")],{})
    result,changes,issues=merge_word_timings(t,t["captions"]["words"],aligned,10)
    assert result == t and not changes and len(issues)==2


def test_sync_uses_saved_words_cpu_alignment_not_recognition(monkeypatch):
    called = {}
    def align(source,audio,config,cancelled,**kwargs):
        called.update(kwargs)
        assert [w.text for w in source.words] == ["Karin","hello","money"]
        return replace(source,words=[replace(w,start_ms=w.start_ms+100,end_ms=w.end_ms+100) for w in source.words]), {}
    monkeypatch.setattr("backend.app.services.caption_sync.retime_result",align)
    result=prepare_timing_sync(sample(),Path("audio.wav"),8,SimpleNamespace(),lambda:False,lambda *args:None)
    assert called == dict(cpu_only=True)
    assert result["timing_only"] and not result["changes"] and len(result["timing_changes"])==3
