from __future__ import annotations

import re
import unicodedata

_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
# Characters stripped only at the edges.  The Japanese prolonged-sound mark
# "ー" is deliberately not included because it belongs to words.
_EDGE_PUNCT = " \t\r\n.,!?;:'\"“”‘’`~()[]{}<>〈〉《》「」『』【】、。，．！？…‥·•"


def normalize_key(text: str) -> str:
    value = _ZERO_WIDTH.sub("", str(text or ""))
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"\s+", " ", value).strip().casefold()
    return value.strip(_EDGE_PUNCT)


def derive_brief(translation: str, source: str = "") -> str:
    lines = [line.strip() for line in re.split(r"\n+", str(translation or "").strip()) if line.strip()]
    if not lines:
        return ""
    first = lines[0]
    first = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", first).strip()
    first = re.sub(r"^\{[^}]+\}\s*", "", first).strip()
    first = re.sub(r"^(?:[a-zA-Z]{1,5}\.\s*)+", "", first).strip()
    first = re.sub(r"^【[^】]*】\s*", "", first).strip()
    first = re.sub(r"^[（(][^）)]*[）)]\s*", "", first).strip()
    if len(first) > 60:
        first = first[:59] + "…"
    return first or source


def first_line(text: str, limit: int = 120) -> str:
    value = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return value[:limit] + ("…" if len(value) > limit else "")
