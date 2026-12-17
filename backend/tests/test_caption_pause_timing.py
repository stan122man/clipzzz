from dataclasses import replace
from pathlib import Path

import pytest

from backend.app.config import AppConfig
from backend.app.services import caption_quality as quality
from backend.app.services.media import CancelledError
from backend.app.services.transcription import TranscriptResult, TranscriptSegment, TranscriptWord


def transcript():
    data = [(12960, 14280, 'product.'), (14780, 15180, 'To'),
            (18380, 18760, 'taste,'), (18900, 19040, 'it'),
            (19040, 19240, 'was'), (19240, 19440, 'salty.')]
    words = [TranscriptWord(i, a, b, text, text.lower(), .99) for i, (a, b, text) in enumerate(data)]
    return TranscriptResult('faster-whisper', 'test', 'en', 'product. To taste, it was salty.',
                            [TranscriptSegment(0, 12960, 19440, 'product. To taste, it was salty.')], words, {})


def test_alignment_window_includes_speech_after_wrong_early_word():
    segments = quality.alignment_segments(transcript().words)
    assert len(segments) == 1
    assert 'To taste,' in segments[0]['text']
    assert segments[0]['start'] < 14.78 and segments[0]['end'] > 19


def test_long_alignment_stays_bounded_and_preserves_text():
    words = [TranscriptWord(i, i*600, i*600+300, 'hello.' if i%40 == 39 else 'hello', 'hello') for i in range(500)]
    segments = quality.alignment_segments(words)
    assert all(s['end'] - s['start'] <= 30.5 for s in segments)
    assert ' '.join(s['text'] for s in segments) == ' '.join(w.text for w in words)


def test_detector_flags_stranded_word_not_a_genuine_spoken_word_before_pause():
    words = transcript().words
    assert quality.stranded_pause_words(words, [(12.9, 14.624), (18.624, 20)]) == [1]
    assert quality.stranded_pause_words(words, [(12.9, 15.3), (18.624, 20)]) == []
    assert quality.stranded_pause_words(words, [(12.9, 20)]) == []


@pytest.fixture
def repair_context(tmp_path, monkeypatch):
    result = transcript()
    config = AppConfig(tmp_path, tmp_path/'test.db', tmp_path/'cache', tmp_path/'out', tmp_path/'dist')
    monkeypatch.setattr(quality, 'speech_regions', lambda *a: [(12.9, 14.624), (18.624, 20)])
    calls = []
    def align(value, audio, config, cancelled, **kwargs):
        calls.append(kwargs)
        words = list(value.words)
        words[1] = replace(words[1], start_ms=18420, end_ms=18520)
        words[2] = replace(words[2], start_ms=18580, end_ms=18921)
        return replace(value, words=words, metadata={'alignment': {'unaligned_ordinals': []}})
    monkeypatch.setattr(quality, 'align_result', align)
    return result, config, calls


def test_audio_repair_moves_only_stranded_word_and_overlapping_neighbor(repair_context):
    result, config, calls = repair_context
    fixed = quality.repair_pause_timings(result, Path('audio.wav'), config, lambda: False)
    assert fixed.words[1].start_ms == 18420
    assert fixed.words[2].start_ms == 18580
    assert fixed.words[2].end_ms == result.words[3].start_ms
    assert fixed.words[0] == result.words[0] and fixed.words[3:] == result.words[3:]
    assert [w.text for w in fixed.words] == [w.text for w in result.words]
    assert [w.ordinal for w in fixed.words] == [w.ordinal for w in result.words]
    assert fixed.metadata['pause_timing']['repaired_words'] == 2
    assert calls[0]['cpu_only'] is True and calls[0]['minimum_score'] == .65
    assert any('To taste,' in s['text'] for s in calls[0]['segments'])
    assert result.words[1].start_ms == 14780  # immutable input


def test_no_runtime_keeps_original_and_reports_unavailable(repair_context, monkeypatch):
    result, config, _ = repair_context
    monkeypatch.setattr(quality, 'align_result', lambda *a, **kw: (_ for _ in ()).throw(OSError('missing runtime')))
    fixed = quality.repair_pause_timings(result, Path('audio.wav'), config, lambda: False)
    assert fixed.words == result.words
    assert fixed.metadata['pause_timing']['checked'] is False


def test_cancellation_is_not_swallowed(repair_context, monkeypatch):
    result, config, _ = repair_context
    monkeypatch.setattr(quality, 'speech_regions', lambda *a: (_ for _ in ()).throw(CancelledError('cancelled')))
    with pytest.raises(CancelledError):
        quality.repair_pause_timings(result, Path('audio.wav'), config, lambda: True)


def test_uncertain_alignment_never_moves_word(repair_context, monkeypatch):
    result, config, _ = repair_context
    def align(*a, **kw):
        words = list(result.words)
        words[1] = replace(words[1], start_ms=18420, end_ms=18520)
        return replace(result, words=words, metadata={'alignment': {'unaligned_ordinals': [1]}})
    monkeypatch.setattr(quality, 'align_result', align)
    fixed = quality.repair_pause_timings(result, Path('audio.wav'), config, lambda: False)
    assert fixed.words == result.words


def test_no_gap_does_not_load_audio_or_alignment(repair_context, monkeypatch):
    result, config, _ = repair_context
    result = replace(result, words=result.words[2:])
    def forbidden(*args): raise AssertionError('unnecessary audio work')
    monkeypatch.setattr(quality, 'speech_regions', forbidden)
    assert quality.repair_pause_timings(result, Path('audio.wav'), config, lambda: False) is result


def test_aligned_pause_word_does_not_export_during_preceding_silence():
    from backend.app.services.exports import build_ass_document
    from backend.app.services.timelines import DEFAULT_CAPTION_STYLE
    result = transcript()
    fixed = list(result.words)
    fixed[1] = replace(fixed[1], start_ms=18421, end_ms=18542)
    fixed[2] = replace(fixed[2], start_ms=18582, end_ms=18900)
    timeline = {'clip_start': 1734.28, 'clip_end': 1755., 'cuts': [], 'captions': {
        'words': [{'id': str(w.ordinal), 'text': w.text, 'originalText': w.text,
                   'start': 1734.28 + w.start_ms / 1000, 'end': 1734.28 + w.end_ms / 1000,
                   'lineBreakAfter': False} for w in fixed],
        'style': {**DEFAULT_CAPTION_STYLE, 'fontSize': 66, 'maxWordsPerCard': 3}}}
    document = build_ass_document(timeline)
    events = [line for line in document.splitlines() if line.startswith('Dialogue:') and '}To' in line]
    assert events
    assert events[0].startswith('Dialogue: 0,0:00:18.42,')
    assert all(float(line.split(',')[1].split(':')[-1]) >= 18.42 for line in events)


def test_stretched_early_word_with_brief_noise_is_verified_not_skipped():
    words = [TranscriptWord(0,7020,8161,'With','with',.99), TranscriptWord(1,10270,11794,'the','the',.99)]
    assert quality.stranded_pause_words(words, [(7.68,7.936),(11.328,16.64)]) == [0]
    assert quality.stranded_pause_words(words, [(7.,8.2),(11.328,16.64)]) == []
