"""British spelling for British shows.

Whisper writes mostly American English ("humor", "apologize", "plow") even
for British speakers. A page can ask for British spelling; this converts only
words whose two spellings are the same word said the same way. Anything
ambiguous (meter/metre, program/programme, tire/tyre, practice/practise,
curb/kerb, check/cheque) is left exactly as recognised.
"""
from __future__ import annotations

import re

_OUR = "arm|behavi|clam|col|endeav|fav|ferv|flav|harb|hon|hum|lab|neighb|od|parl|ranc|rig|rum|sav|splend|tum|val|vap|vig"
_OUR_ENDINGS = "s|ed|ing|ful|fully|ite|ites|able|ably|less|hood|hoods|er|ers|ly|y|ies"
# -ise spelling for verbs built on -ize; never words where "size" is the stem.
_NOT_IZE_STEMS = {"ass", "caps", "downs", "res", "ups", "overs", "outs", "supers", "unders", "mids"}
_RE = "cent|theat|fib|lit|calib|somb|spect|lust|meag|sab|sepulch|macab"
_WORDS = {
    "gray": "grey", "grays": "greys", "grayer": "greyer", "grayish": "greyish",
    "plow": "plough", "plows": "ploughs", "plowed": "ploughed", "plowing": "ploughing", "plowman": "ploughman",
    "aluminum": "aluminium", "pajamas": "pyjamas", "cozy": "cosy", "cozier": "cosier", "coziest": "cosiest",
    "skeptic": "sceptic", "skeptics": "sceptics", "skeptical": "sceptical", "skepticism": "scepticism",
    "defense": "defence", "defenses": "defences", "offense": "offence", "offenses": "offences", "pretense": "pretence",
    "maneuver": "manoeuvre", "maneuvers": "manoeuvres", "maneuvered": "manoeuvred", "maneuvering": "manoeuvring",
    "mustache": "moustache", "mustaches": "moustaches", "donut": "doughnut", "donuts": "doughnuts",
    "jewelry": "jewellery", "aging": "ageing", "artifact": "artefact", "artifacts": "artefacts",
    "ax": "axe", "yogurt": "yoghurt", "yogurts": "yoghurts", "mold": "mould", "molds": "moulds", "moldy": "mouldy",
    "molt": "moult", "smolder": "smoulder", "smoldering": "smouldering", "sulfur": "sulphur",
    "anesthetic": "anaesthetic", "anesthetist": "anaesthetist", "diarrhea": "diarrhoea", "fetus": "foetus",
    "pediatric": "paediatric", "pediatrician": "paediatrician", "sizable": "sizeable", "likable": "likeable",
    "catalog": "catalogue", "catalogs": "catalogues", "analog": "analogue", "dialog": "dialogue",
    "fulfill": "fulfil", "fulfills": "fulfils", "fulfillment": "fulfilment", "skillful": "skilful", "skillfully": "skilfully",
    "willful": "wilful", "enroll": "enrol", "enrolls": "enrols", "enrollment": "enrolment",
    "installment": "instalment", "installments": "instalments", "woolen": "woollen", "marvelous": "marvellous",
    "counselor": "counsellor", "counselors": "counsellors", "traveler": "traveller", "travelers": "travellers",
    "jeweler": "jeweller", "jewelers": "jewellers", "crueler": "crueller", "cruelest": "cruellest",
}
# American single L before -ed/-ing/-er where British doubles it.
_LL = "travel|cancel|label|model|quarrel|signal|fuel|level|marvel|dial|total|equal|shovel|tunnel|channel|counsel|pedal|duel|jewel|panel|rival|spiral|swivel|towel|trowel|unravel|bevel|gravel|grovel|snivel|barrel|funnel"
_SUB = [
    (re.compile(rf"^({_OUR})or({_OUR_ENDINGS})?$"), lambda m: f"{m.group(1)}our{m.group(2) or ''}"),
    (re.compile(r"^(?P<ize>\w{3,})yz(e|es|ed|ing|er|ers)$"), lambda m: f"{m.group(1)}ys{m.group(2)}"),
    (re.compile(r"^(?P<ize>\w{3,})iz(e|es|ed|ing|er|ers|ation|ations)$"), lambda m: f"{m.group(1)}is{m.group(2)}"),
    (re.compile(rf"^({_RE})er(s)?$"), lambda m: f"{m.group(1)}re{m.group(2) or ''}"),
    (re.compile(rf"^({_RE})er(ed|ing)$"), lambda m: f"{m.group(1)}r{m.group(2)}"),
    (re.compile(rf"^({_LL})(ed|ing|er|ers)$"), lambda m: f"{m.group(1)}l{m.group(2)}"),
]
_TOKEN = re.compile(r"[A-Za-z]+")


def _british_word(word: str) -> str:
    lower = word.lower()
    converted = _WORDS.get(lower)
    if converted is None:
        for pattern, build in _SUB:
            match = pattern.match(lower)
            if not match:
                continue
            stem = match.groupdict().get("ize")
            # "Belize" and "resize" are not -ise verbs; a capitalised short
            # stem is more likely a name than the start of a sentence.
            if stem is not None and (stem in _NOT_IZE_STEMS or (word[:1].isupper() and not word.isupper() and len(stem) < 5)):
                continue
            converted = build(match)
            break
    if converted is None or converted == lower:
        return word
    if word.isupper():
        return converted.upper()
    return converted[:1].upper() + converted[1:] if word[:1].isupper() else converted


def british_spelling(text: str) -> str:
    """Respell American forms inside one caption word, keeping its punctuation."""
    return _TOKEN.sub(lambda match: _british_word(match.group(0)), text)
