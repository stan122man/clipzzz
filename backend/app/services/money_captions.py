"""Display contiguous currency fragments as one caption, never infer a value."""
import re
from typing import Any, Mapping, Sequence

_PREFIX = re.compile(r"[£$€¥](?:[0-9]{1,3}(?:,[0-9]{3})*)?")
_SUFFIX = re.compile(r"(?:,[0-9]{3}|\.[0-9]{2})[.!?,:;]?")
_NUMBER = re.compile(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?[!?,:;]?")


def group_money_captions(words: Sequence[Mapping[str, Any]], cuts: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    result = []
    index = 0
    while index < len(words):
        first = words[index]
        merged = dict(first)
        text = str(first['text']).strip()
        index += 1
        # Never join separate bids, speakers, speech gaps or removed footage.
        while index < len(words) and _PREFIX.fullmatch(text):
            following = words[index]
            tail = str(following['text']).strip()
            gap = float(following['start']) - float(merged['end'])
            if not 0 <= gap <= .15 or float(following['end']) <= float(merged['end']): break
            if merged.get('speaker') != following.get('speaker'): break
            if any(float(c['start']) < float(following['end']) and float(c['end']) > float(first['start']) for c in cuts): break
            if merged.get('lineBreakAfter'): break
            if text in '£$€¥' and _NUMBER.fullmatch(tail):
                combined = text + tail
            elif _SUFFIX.fullmatch(tail):
                original = str(first.get('originalText', first['text'])).strip()
                # A human already typed the full amount over the first token.
                # Consume only its exact redundant suffix; preserve their value.
                if merged['text'] == first['text'] and text.count(',') > original.count(',') and _PREFIX.fullmatch(original):
                    if text != original + tail.rstrip('.!?,:;'): break
                    combined = text
                else: combined = text + tail
            else: break
            merged = {**merged, 'text': combined, 'end': following['end'], 'lineBreakAfter': following.get('lineBreakAfter', False)}
            text = combined
            index += 1
        result.append(merged)
    return result
