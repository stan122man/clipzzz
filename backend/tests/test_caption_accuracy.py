"""Wording, spelling and timing accuracy: see docs/CAPTION_ACCURACY_2026-10-04.md."""
from __future__ import annotations

import sys
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.config import AppConfig
from backend.app.db import Database
from backend.app.services import caption_quality as quality
from backend.app.services.caption_polish import merge_captions
from backend.app.services.reference_subtitles import apply_reference, clean_cue, parse_srt, reference_match
from backend.app.services.spelling_variants import british_spelling
from backend.app.services.transcription import (
    FasterWhisperAdapter, STYLE_ANCHOR, TranscriptResult, TranscriptSegment, TranscriptWord, TranscriptionError,
    TranscriptionService, _normalize, caption_style_prompt, recognition_chunks, respell_known_names, style_drift,
)


def words(*items):
    """(text, start_ms, end_ms) -> TranscriptWord list."""
    return [TranscriptWord(i, a, b, text, _normalize(text), .9) for i, (text, a, b) in enumerate(items)]


def spaced(text, step=400, length=300, first=0):
    return words(*[(token, first + i * step, first + i * step + length) for i, token in enumerate(text.split())])


# --- recognition recipe -------------------------------------------------

def test_every_page_gets_a_written_style_prompt_even_without_names():
    prompt, terms = caption_style_prompt()
    assert prompt == STYLE_ANCHOR and terms == 0
    prompt, terms = caption_style_prompt(["Casey Taylor", "casey taylor"], ["pod", "the boys"], british=True)
    assert terms == 3
    assert prompt.startswith("Casey Taylor, pod, the boys. ") and prompt.endswith(STYLE_ANCHOR)
    assert "colour" in prompt  # A British page shows Whisper British spelling.
    long, _ = caption_style_prompt([f"Name Number{i}" for i in range(200)])
    assert len(long) < 700 and long.endswith(STYLE_ANCHOR)  # The anchor is what Whisper keeps.


def test_drift_is_unpunctuated_lowercase_speech_only():
    good = SimpleNamespace(start=0, end=10, text=" That's a star, baby. He's a star.")
    bad = SimpleNamespace(start=10, end=20, text=" i remember seeing steve for the first time")
    short = SimpleNamespace(start=20, end=30, text=" yeah okay")
    assert style_drift([good]) == 0
    assert style_drift([good, bad]) == .5
    assert style_drift([short]) == 0  # Too short to judge.


def test_long_audio_is_split_inside_pauses_never_inside_speech():
    speech = [(0, 100), (100.5, 230), (236, 300), (301, 480), (480.4, 700)]
    chunks = recognition_chunks(speech, 700)
    assert chunks[0][0] == 0 and chunks[-1][1] == 700
    assert all(a_end == b_start for (_, a_end), (b_start, _) in zip(chunks, chunks[1:]))
    assert chunks[0][1] == 233  # Middle of the long pause nearest four minutes.
    assert all(not any(a < cut < b for a, b in speech) for _, cut in chunks[:-1])
    assert recognition_chunks(speech, 290) == [(0., 290)]


def _long_wav(path: Path, seconds: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(1); wav.setframerate(16000)
        wav.writeframes(b"\x80" * 16000 * seconds)


def test_long_episode_restates_the_style_and_relistens_to_a_degraded_stretch(tmp_path, monkeypatch):
    audio = tmp_path / "episode.wav"
    _long_wav(audio, 500)
    calls = []

    class Model:
        def __init__(self, *args, **kwargs): pass
        def transcribe(self, piece, **kwargs):
            seconds = len(piece) / 16000
            calls.append((round(seconds), kwargs["initial_prompt"], kwargs["condition_on_previous_text"]))
            drifted = len(calls) == 2  # The second four-minute chunk comes back degraded.
            text = " and then he said it was the first time ever" if drifted else " Then he said it. Good."
            word = SimpleNamespace(word=" said", start=1., end=1.5, probability=.9)
            return iter([SimpleNamespace(start=0., end=seconds, text=text, words=[word])]), SimpleNamespace(duration=seconds, language="en", language_probability=1.)

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    monkeypatch.setitem(sys.modules, "faster_whisper.audio", SimpleNamespace(decode_audio=lambda path, sampling_rate: [0.] * (16000 * 500)))
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", SimpleNamespace(
        VadOptions=lambda **kwargs: None,
        get_speech_timestamps=lambda samples, options: [{"start": 0, "end": 239 * 16000}, {"start": 241 * 16000, "end": 500 * 16000}]))
    progress = []
    result = FasterWhisperAdapter("test", "cpu").transcribe(Path("episode.mp4"), audio, initial_prompt="Karin Cooper. " + STYLE_ANCHOR, progress=progress.append)
    # Chunk one (240 s), chunk two (260 s) drifted, so it is reheard in pieces.
    assert [seconds for seconds, _, _ in calls][:2] == [240, 260] and len(calls) > 2
    assert all(conditioned for _, _, conditioned in calls)
    # Clean dialogue carries across the seam; the reheard pieces get the bare style.
    assert calls[1][1] == "Karin Cooper. " + STYLE_ANCHOR + " Then he said it. Good."
    assert all(prompt == "Karin Cooper. " + STYLE_ANCHOR for _, prompt, _ in calls[2:])
    assert result.metadata["recognition_chunks"] == 2 and result.metadata["drift_retries"] == 1
    assert result.metadata["style_drift"] == 0
    assert [word.start_ms for word in result.words][:2] == [1000, 241000]  # Chunk times are episode times.
    assert progress[-1] == 1.0 and progress == sorted(progress)


def test_a_recited_prompt_is_reheard_and_never_reaches_captions(monkeypatch):
    from backend.app.services.transcription import ECHO_RETRY_ANCHOR, prompt_echo
    prompt = "Karin Cooper. " + STYLE_ANCHOR
    def segment(text):
        tokens = text.split()
        return SimpleNamespace(start=0., end=float(len(tokens)), text=" " + text,
                               words=[SimpleNamespace(word=" " + token, start=float(i), end=i + .9, probability=.9) for i, token in enumerate(tokens)])
    # People do say "I don't think so"; six prompt words in a row they do not.
    assert prompt_echo([segment("Yeah. No, I don't think so, mate.")], prompt) == []
    assert len(prompt_echo([segment("Hello. No, I don't think so. Wait, what did he say? Bye.")], prompt)) == 10
    calls = []
    heard = ["Wait, what did he say? Okay, well, that's the thing. Is he dead?",
             "Right, so here is what happened. Is he dead? I don't know."]

    class Model:
        def __init__(self, *args, **kwargs): pass
        def transcribe(self, audio, **kwargs):
            calls.append(kwargs["initial_prompt"])
            return iter([segment(heard[len(calls) - 1])]), SimpleNamespace(duration=20, language="en", language_probability=1.)

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    result = FasterWhisperAdapter("test", "cpu").transcribe(Path("clip.mp4"), Path("clip.wav"), initial_prompt=prompt)
    assert calls == [prompt, ECHO_RETRY_ANCHOR]                       # Reheard with different words in front.
    assert [w.text for w in result.words] == ["Is", "he", "dead?", "I", "don't", "know."]   # Recited words removed.
    assert result.metadata["prompt_echo_retries"] == 1


# --- timing ----------------------------------------------------------------

@pytest.fixture
def config(tmp_path):
    return AppConfig(tmp_path, tmp_path / "test.db", tmp_path / "cache", tmp_path / "out", tmp_path / "dist")


def _aligned(monkeypatch, items, speech=()):
    captured = {}
    def run(audio, language, segments, config, cancelled, cpu_only):
        captured.update(segments=segments, cpu_only=cpu_only)
        return [dict(word=word, **({"start": start, "end": end, "score": score} if start is not None else {})) for word, start, end, score in items]
    monkeypatch.setattr(quality, "_run_alignment", run)
    monkeypatch.setattr(quality, "speech_regions", lambda *args: list(speech))
    return captured


def test_every_word_moves_to_the_audio_including_low_scoring_ones(config, monkeypatch):
    result = TranscriptResult("faster-whisper", "m", "en", "", [], words(("So,", 1000, 1300), ("then...", 1300, 1600), ("go", 1600, 1900)), {})
    captured = _aligned(monkeypatch, [("So", 1.25, 1.5, .9), ("then", 1.55, 1.8, .12), ("go", 2.4, 2.6, .8)])
    retimed, scores = quality.retime_result(result, Path("audio.wav"), config, lambda: False)
    assert [(w.start_ms, w.end_ms) for w in retimed.words] == [(1250, 1500), (1550, 1800), (2400, 2600)]
    assert [w.text for w in retimed.words] == ["So,", "then...", "go"]  # Wording never changes.
    assert scores == {0: .9, 1: .12, 2: .8}
    # Punctuation is not sent to the aligner (it soaks up silence), and the
    # window leaves room after Whisper's early word ends.
    assert captured["segments"] == [{"start": .7, "end": 2.7, "text": "So then go"}]
    assert retimed.metadata["alignment"]["unaligned_words"] == 0 and retimed.metadata["alignment"]["low_score_words"] == 1


def test_unplaceable_and_crossed_words_share_the_time_between_neighbours(config, monkeypatch):
    result = TranscriptResult("faster-whisper", "m", "en", "", [], words(("one", 0, 200), ("...", 200, 300), ("two", 300, 500), ("three", 500, 700), ("four", 700, 900)), {})
    # "two" is placed after "three" with a weak score: spoken order wins.
    _aligned(monkeypatch, [("one", .3, .5, .9), ("two", 2.0, 2.1, .2), ("three", 1.0, 1.3, .9), ("four", 1.3, 1.6, .9)])
    retimed, scores = quality.retime_result(result, Path("audio.wav"), config, lambda: False)
    starts = [w.start_ms for w in retimed.words]
    assert starts == sorted(starts)
    assert (retimed.words[0].start_ms, retimed.words[3].start_ms, retimed.words[4].start_ms) == (300, 1000, 1300)
    assert 500 <= retimed.words[1].start_ms < retimed.words[2].start_ms < 1000  # Estimated inside the gap.
    assert retimed.metadata["alignment"]["unaligned_ordinals"] == [1, 2] and 2 not in scores


def test_words_stretched_over_silence_snap_to_their_speech_and_never_overlap(config, monkeypatch):
    result = TranscriptResult("faster-whisper", "m", "en", "", [], words(("I", 1000, 1200), ("know", 1200, 1500), ("this", 1500, 1800)), {})
    _aligned(monkeypatch, [("I", 1.0, 2.1, .8), ("know", 2.1, 3.6, .8), ("this", 2.5, 2.8, .8)], speech=[(1.8, 2.45), (2.5, 2.9)])
    retimed, _ = quality.retime_result(result, Path("audio.wav"), config, lambda: False)
    assert retimed.words[0].start_ms == 1800  # Started 0.8 s inside silence.
    assert retimed.words[1].end_ms == 2500    # A window's last word cannot run past the next word.
    assert all(a.end_ms <= b.start_ms for a, b in zip(retimed.words, retimed.words[1:]))


def test_rapid_words_are_held_just_long_enough_to_read(config, monkeypatch):
    result = TranscriptResult("faster-whisper", "m", "en", "", [], words(("no", 900, 1000), ("I", 1000, 1100), ("do", 1100, 1200), ("not", 1200, 1300)), {})
    # "I" starts 20 ms after "no"; "do" 30 ms after "I": both would flash for one frame.
    _aligned(monkeypatch, [("no", 1.0, 1.02, .9), ("I", 1.02, 1.05, .9), ("do", 1.05, 1.4, .9), ("not", 1.6, 1.9, .9)])
    retimed, _ = quality.retime_result(result, Path("audio.wav"), config, lambda: False)
    starts = [w.start_ms for w in retimed.words]
    assert starts[1] - starts[0] >= 30 and starts[2] - starts[1] >= 70   # Held within each word's own span...
    assert starts[2] <= 1050 + 100 and starts[3] == 1600                 # ...never more than 100 ms late, and nothing else moves.


def test_retime_refuses_when_nothing_can_be_placed(config, monkeypatch):
    result = TranscriptResult("faster-whisper", "m", "en", "", [], words(("one", 0, 200)), {})
    _aligned(monkeypatch, [("one", None, None, None)])
    with pytest.raises(TranscriptionError, match="could not place"):
        quality.retime_result(result, Path("audio.wav"), config, lambda: False)


# --- official subtitles ------------------------------------------------------

SRT = """1
00:00:01,000 --> 00:00:04,000
<i>- [laughs] I went to a restaurant
called La Pomme d'Amour.</i>

2
00:00:04,200 --> 00:00:07,000
JEREMY: This man is properly paralytic.
♪ La la la ♪

3
00:00:09,000 --> 00:00:11,000
- Well, it was... slightly amusing.
"""


def test_cues_keep_only_spoken_words():
    cues = parse_srt(SRT)
    assert [cue[2] for cue in cues] == ["I went to a restaurant called La Pomme d'Amour.", "This man is properly paralytic.", "Well, it was... slightly amusing."]
    assert cues[0][:2] == (1., 4.) and clean_cue("{\\an8}(SIGHS)\n♪ song ♪") == ""


def test_reference_fixes_misheard_words_spelling_and_punctuation_but_not_timing():
    heard = spaced("I went to a restaurant called a Pomme d'Amour this man is properly polite Slightly amusing", first=1000)
    heard[14] = replace(heard[14], start_ms=9200, end_ms=9600)   # "Slightly" after a pause
    heard[15] = replace(heard[15], start_ms=9700, end_ms=10200)
    fixed, stats, offered = apply_reference(heard, parse_srt(SRT))
    text = " ".join(word.text for word in fixed)
    assert "called La Pomme d'Amour. This man is properly paralytic." in text
    # "Well, it was..." was never recognised: it is only OFFERED, at the seam.
    assert [fixed[i].text for i in sorted(offered)] == ["Well,", "it", "was..."]
    assert text.endswith("paralytic. Well, it was... slightly amusing.")
    kept = [word for word in fixed if word.ordinal not in offered]
    assert [(w.start_ms, w.end_ms) for w in kept] == [(w.start_ms, w.end_ms) for w in heard]
    assert stats["replaced"] == 2 and stats["inserted"] == 3 and stats["respelled"] >= 3
    assert reference_match(heard, parse_srt(SRT)) > .7


def test_reference_keeps_what_only_the_recogniser_heard_and_the_pages_own_spellings():
    heard = spaced("um I went to a restaurant called Lah Pomme d'Amour", first=600)
    fixed, _, _ = apply_reference(heard, parse_srt(SRT), protected={"lah"})
    assert [word.text for word in fixed][:2] == ["um", "I"]      # Subtitles drop fillers; captions keep them.
    assert "Lah" in [word.text for word in fixed]                # A saved page spelling is never overridden.
    # A different edit / language / badly synced track changes nothing.
    other = spaced("completely different words spoken at this moment in the episode", first=1000)
    assert [w.text for w in apply_reference(other, parse_srt(SRT))[0]] == [w.text for w in other]
    assert reference_match(other, parse_srt(SRT)) < .3


def test_a_skipped_subtitle_word_does_not_lowercase_a_sentence_start():
    cues = parse_srt("1\n00:00:01,000 --> 00:00:03,000\nYes, it was an amusing story.\n")
    heard = spaced("ends here. It was an amusing story", first=200)
    heard = heard[:2] + [replace(w, start_ms=1000 + i * 300, end_ms=1250 + i * 300) for i, w in enumerate(heard[2:])]
    fixed, _, offered = apply_reference(heard, cues)
    assert [w.text for w in fixed if w.ordinal not in offered][2] == "It"


# --- names and spelling --------------------------------------------------------

def test_saved_names_are_respelled_only_when_clearly_names():
    result = TranscriptResult("faster-whisper", "m", "en", "", [], spaced("Murder is bad. And then Carin said Carin's tractor broke. Carin, come here Wynter."), {})
    fixed = respell_known_names(result, ["Karin Cooper", "Jamie Winter", "Northport", "harvest"])
    assert " ".join(w.text for w in fixed.words) == "Murder is bad. And then Karin said Karin's tractor broke. Karin, come here Winter."
    assert fixed.metadata["known_names_respelled"] == 4
    assert respell_known_names(result, ["Jordan Field"]) is result


def test_british_spelling_converts_only_unambiguous_families():
    assert [british_spelling(w) for w in ["humor,", "COLOR", "Apologized.", "plowing", "center", "traveling", "analyze", "gray"]] == \
        ["humour,", "COLOUR", "Apologised.", "ploughing", "centre", "travelling", "analyse", "grey"]
    same = ["size", "resized", "prize", "Belize", "meter", "program", "tire", "humorous", "honorary", "laboratory", "enter", "litter"]
    assert [british_spelling(w) for w in same] == same


# --- the whole listen ------------------------------------------------------------

@pytest.fixture
def service(tmp_path, config):
    db = Database(config.database_path)
    db.migrate()
    source = tmp_path / "episode.mkv"
    source.write_bytes(b"fixture")
    db.execute("INSERT INTO sources(id,original_path,filename,extension,size_bytes,sha256,duration_ms,width,height) VALUES ('src-test',?,'episode.mkv','.mkv',7,'test',60000,1920,1080)", (str(source),))
    profile = __import__("json").loads(db.query_one("SELECT config_json FROM page_profiles WHERE id='profile-comedy'")["config_json"])
    profile.update(known_names=["Karin Cooper"], vocabulary=[], spelling="british")
    db.execute("UPDATE page_profiles SET config_json=? WHERE id='profile-comedy'", (__import__("json").dumps(profile),))
    return TranscriptionService(db, config)


def _heard(text, engine="faster-whisper"):
    items = spaced(text, first=1000)
    return TranscriptResult(engine, "m", "en", text, [TranscriptSegment(0, 1000, items[-1].end_ms, text)], items, {})


def test_import_respells_references_and_retimes_then_drops_unconfirmed_subtitle_words(service, monkeypatch):
    seen = {}
    class Adapter:
        def transcribe(self, source_path, audio_path, initial_prompt=None, quality=False, language=None, progress=None, cancelled=None):
            seen["prompt"] = initial_prompt
            return _heard("And Carin has no humor at all")
    monkeypatch.setattr(service, "_adapter", lambda path: Adapter())
    cues = [(1., 6., "And Karin, frankly, has no sense of humour at all.")]
    monkeypatch.setattr("backend.app.services.reference_subtitles.reference_cues", lambda *args, **kwargs: (cues, {"available": True, "track": "eng", "match": .9}))

    def retime(result, audio, config, cancelled, **kwargs):
        # The aligner finds "frankly," in the audio but not "sense of".
        scores = {w.ordinal: (.1 if w.text in {"sense", "of"} else .8) for w in result.words}
        return replace(result, words=[replace(w, start_ms=w.start_ms + 250, end_ms=w.end_ms + 250) for w in result.words],
                       metadata={**result.metadata, "alignment": {"unaligned_ordinals": []}}), scores
    monkeypatch.setattr(quality, "_alignment_python", lambda: Path(__file__))
    monkeypatch.setattr(quality, "retime_result", retime)
    result = service.recognize_source("src-test", Path("audio.wav"), "profile-comedy")
    assert seen["prompt"].startswith("Karin Cooper. The colour")
    assert [w.text for w in result.words] == ["And", "Karin,", "frankly,", "has", "no", "humour", "at", "all."]
    assert [w.ordinal for w in result.words] == list(range(8))
    assert result.words[0].start_ms == 1250                      # Every word was retimed.
    assert result.segments[0].text == result.text == "And Karin, frankly, has no humour at all."
    assert result.metadata["reference_subtitles"]["unconfirmed_dropped"] == 2
    assert result.metadata["style_prompt_used"] is True


def test_import_without_the_alignment_runtime_still_completes_and_offers_nothing_unheard(service, monkeypatch):
    class Adapter:
        def transcribe(self, source_path, audio_path, initial_prompt=None):
            return _heard("And Carin has no humor at all")
    monkeypatch.setattr(service, "_adapter", lambda path: Adapter())
    monkeypatch.setattr("backend.app.services.reference_subtitles.reference_cues",
                        lambda *args, **kwargs: ([(1., 6., "And Karin, frankly, has no humour at all.")], {"available": True}))
    def unavailable(*args, **kwargs):
        raise TranscriptionError("Polish subtitles needs the local alignment runtime.")
    monkeypatch.setattr(quality, "_alignment_python", lambda: Path(__file__))
    monkeypatch.setattr(quality, "retime_result", unavailable)
    monkeypatch.setattr(quality, "repair_pause_timings", lambda result, *args: replace(result, metadata={**result.metadata, "pause_timing": {"checked": True}}))
    result = service.recognize_source("src-test", Path("audio.wav"), "profile-comedy")
    assert [w.text for w in result.words] == ["And", "Karin,", "has", "no", "humour", "at", "all."]   # No unverified "frankly,".
    assert result.words[0].start_ms == 1000 and "alignment_skipped" in result.metadata and result.metadata["pause_timing"]["checked"]
    with pytest.raises(TranscriptionError):   # A clip polish must not claim success without real timing.
        service.recognize_source("src-test", Path("audio.wav"), "profile-comedy", quality=True)


# --- merging a fresh listen into an edited clip -------------------------------------

def caption(identifier, text, start, end, **extra):
    return {"id": identifier, "text": text, "originalText": extra.pop("original", text), "start": start, "end": end, "lineBreakAfter": False, **extra}


def test_a_fresh_listen_pairs_words_by_sequence_so_retimed_edits_and_removals_survive():
    baseline = [caption("a", "your", 10.0, 10.2), caption("b", "address", 10.2, 10.6), caption("c", "fucking", 10.6, 11.0, speaker="S1"),
                caption("d", "all", 11.0, 11.2), caption("e", "night", 11.2, 11.6)]
    shown = [baseline[0], baseline[1], dict(baseline[2], text="f***ing"), baseline[4]]   # "all" was removed; one word censored.
    timeline = {"clip_start": 10., "clip_end": 13., "cuts": [{"start": 12., "end": 12.5}], "captions": {"style": {}, "words": shown}}
    # The new listen hears "you dressed" and puts everything ~0.4 s later.
    heard = words(("you", 10400, 10550), ("dressed", 10550, 10900), ("fucking", 11000, 11350), ("all", 11400, 11550), ("night.", 11600, 12000))
    merged, protected = merge_captions(timeline, baseline, heard)
    texts = [w["text"] for w in merged["captions"]["words"]]
    assert texts == ["you", "dressed", "f***ing", "night."]          # Censoring kept, removal kept, wording fixed.
    assert protected == 2
    by_text = {w["text"]: w for w in merged["captions"]["words"]}
    assert (by_text["f***ing"]["start"], by_text["f***ing"]["id"], by_text["f***ing"]["speaker"]) == (11.0, "c", "S1")
    assert by_text["night."]["id"] == "e" and by_text["night."]["start"] == 11.6
    assert [w["id"] for w in merged["captions"]["words"][:2]] == ["a", "b"]   # Reheard words keep their identity.
    script = {w["text"]: w for w in merged["captions"]["scriptWords"]}
    assert script["all"]["start"] == 11.4 and "all" not in texts              # Restorable, at its real time.
    assert merged["cuts"] == timeline["cuts"]


def test_a_fresh_listen_never_adds_a_word_cut_off_by_the_clip_edge_and_keeps_hand_timing():
    baseline = [caption("a", "hello", 10.0, 10.4), caption("b", "there", 10.4, 10.8)]
    shown = [baseline[0], dict(baseline[1], start=10.5, end=10.9)]            # "there" was nudged by hand.
    timeline = {"clip_start": 10., "clip_end": 11., "captions": {"style": {}, "words": shown}}
    heard = words(("yeah", 9900, 10150), ("hello", 10200, 10500), ("there", 10700, 10950), ("mate", 10960, 11200))
    merged, protected = merge_captions(timeline, baseline, heard)
    assert [(w["text"], w["start"]) for w in merged["captions"]["words"]] == [("hello", 10.2), ("there", 10.5)]
    assert protected == 1


def test_subtitle_phrases_are_confirmed_whole_and_split_numbers_are_joined():
    from backend.app.services.transcription import _unconfirmed_words, join_word_fragments
    result = TranscriptResult("faster-whisper", "m", "en", "", [], spaced("me? Well, it was... slightly amusing. Yes, it was"), {})
    # "was..." alone was found in the audio; "Well, it" were not. The second phrase is fully confirmed.
    scores = {0: .9, 1: .1, 2: .2, 3: .8, 4: .9, 5: .9, 6: .7, 7: .6, 8: .5}
    assert _unconfirmed_words(result, {1, 2, 3, 6}, scores) == {1, 2, 3}
    joined = join_word_fragments(replace(result, words=words(("48", 0, 420), (".6", 420, 1360), ("degrees.", 1360, 1800), ("10", 2000, 2200), (",000", 2200, 2600), (".Net", 2600, 2900))))
    assert [w.text for w in joined.words] == ["48.6", "degrees.", "10,000", ".Net"]


def test_sidecar_subtitles_are_found_for_bracketed_release_names_and_nested_subs_folders(tmp_path):
    from backend.app.services.reference_subtitles import sidecar_files

    season = tmp_path / "Field.Notes.S02.1080p.WEBRip.x265[sample.v1]"
    stem = "Field.Notes.S02E01.1080p.WEBRip.x265-Sample[sample.v1]"
    season.mkdir()
    episode = season / f"{stem}.mp4"
    episode.write_bytes(b"video")
    beside = season / f"{stem}.en.srt"
    beside.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    subs = season / "Subs" / stem
    subs.mkdir(parents=True)
    for name in ("2_English.srt", "3_Arabic.srt", "36_Chinese.srt", "4_English.vtt"):
        (subs / name).write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    # Another episode's subtitles must never be offered for this one.
    (season / "Subs" / "Field.Notes.S02E02.1080p.WEBRip.x265-Sample[sample.v1]").mkdir()
    (season / "Subs" / "Field.Notes.S02E02.1080p.WEBRip.x265-Sample[sample.v1]" / "2_English.srt").write_text("x", encoding="utf-8")

    assert sidecar_files(episode) == [beside, subs / "2_English.srt", subs / "4_English.vtt"]


def test_whisper_loops_collapse_to_one_saying_but_real_repeats_stay():
    from backend.app.services.transcription import drop_repetition_loops

    sit = [("Sit.", i * 1000, i * 1000 + 400) for i in range(9)]           # real: 1 word/s
    loop = [("and", 10000 + i * 10, 10000 + i * 10) for i in range(16)]    # zero-length garbage
    rest = [("Fine,", 12000, 12300), ("thanks.", 12350, 12800)]
    result = TranscriptResult("faster-whisper", "m", "en", "", [
        TranscriptSegment(0, 0, 8400, " ".join(t for t, _, _ in sit)),
        TranscriptSegment(1, 10000, 10090, "and " * 10),
        TranscriptSegment(2, 10100, 10160, "and " * 6),                      # nothing but loop
        TranscriptSegment(3, 12000, 12800, "Fine, thanks."),
    ], words(*sit, *loop, *rest), {})

    cleaned = drop_repetition_loops(result)

    assert [w.text for w in cleaned.words] == ["Sit."] * 9 + ["And", "Fine,", "thanks."] or \
        [w.text for w in cleaned.words] == ["Sit."] * 9 + ["and", "Fine,", "thanks."]
    assert [s.text for s in cleaned.segments] == [" ".join(["Sit."] * 9), cleaned.words[9].text, "Fine, thanks."]
    assert [s.ordinal for s in cleaned.segments] == [0, 1, 2]
    assert [w.ordinal for w in cleaned.words] == list(range(12))
    assert cleaned.metadata["repetition_loop_words_dropped"] == 15


def test_impossibly_fast_phrase_loops_collapse_and_ordinary_transcripts_are_untouched():
    from backend.app.services.transcription import drop_repetition_loops

    fast = [(token, i * 30, i * 30 + 25) for i, token in enumerate(("i don't know " * 5).split())]  # 33 words/s
    result = TranscriptResult("faster-whisper", "m", "en", "", [TranscriptSegment(0, 0, 450, "")], words(*fast), {})
    assert [w.text for w in drop_repetition_loops(result).words] == ["i", "don't", "know"]

    normal = TranscriptResult("faster-whisper", "m", "en", "", [], spaced("No, no, no, no, I said no."), {})
    assert drop_repetition_loops(normal) is normal


def test_sidecar_search_finds_nothing_when_no_subtitles_ship_with_the_episode(tmp_path):
    from backend.app.services.reference_subtitles import sidecar_files

    episode = tmp_path / "Ep 451 - A New Idea (feat. Guest) [example0001].mp4"
    episode.write_bytes(b"video")
    (tmp_path / "Ep 452 - Other [abc].en.srt").write_text("x", encoding="utf-8")

    assert sidecar_files(episode) == []
