"""Offline dictionary translation.

Local mode is intentionally a dictionary engine, not a hidden neural model:
it resolves whole entries and inflected forms, then builds a word-by-word
gloss for sentences.  DeepSeek mode is used when a fluent sentence matters.
"""

from __future__ import annotations

import re
import time
import unicodedata

from .dictionaries import DictionaryRepository
from .errors import DictionaryUnavailableError, TranslationInputError
from .languages import detect_language, is_cjk_language, language_label
from .models import Entry, Segment, TranslationHit, TranslationResult
from .textnorm import normalize_key

MAX_LOCAL_CHARS = 20000

_PUNCT_MAP = {",": "，", "、": "，", ".": "。", "?": "？", "!": "！", ":": "：", ";": "；"}
_PUNCT_CHARS = set(".,!?;:'\"()[]{}<>，。！？；：、…—–-・「」『』（）【】《》〈〉“”‘’")
_SPACE_LANGS = {"en", "fr", "de", "es", "pt", "it", "ru", "ar", "th", "vi", "id", "ko"}
_JA_PARTICLES = {
    "は", "が", "を", "に", "で", "と", "も", "の", "へ", "から", "まで", "より", "や", "か", "ね", "よ",
    "です", "だ", "である", "ではありません", "じゃありません", "ではない", "でした", "ます", "ました", "ません",
    "ませんでした", "ない", "なかった", "たい", "て", "ている", "ています", "てください", "ないでください",
    "でしょう", "ましょう",
}
_WORD_RE = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*", re.UNICODE)
_JA_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff々〆ヵヶ]")

_IRREGULAR = {
    "し": "する", "する": "する", "した": "する", "して": "する", "します": "する", "しました": "する", "しない": "する",
    "しません": "する", "しませんでした": "する", "すれば": "する", "しよう": "する", "できる": "できる",
    "来た": "来る", "来て": "来る", "来ます": "来る", "来ました": "来る", "来ない": "来る",
    "来られる": "来る", "来よう": "来る", "行った": "行く", "行って": "行く", "行っ": "行く",
    "いった": "行く", "いって": "行く", "おっしゃる": "おっしゃる", "くださる": "くださる",
    "なさる": "なさる", "いらっしゃる": "いらっしゃる",
}

_GODAN_U = {"う": "わ", "く": "か", "ぐ": "が", "す": "さ", "つ": "た", "ぬ": "な", "ぶ": "ば", "む": "ま", "る": "ら"}
_GODAN_I = {"う": "い", "く": "き", "ぐ": "ぎ", "す": "し", "つ": "ち", "ぬ": "に", "ぶ": "び", "む": "み", "る": "り"}
_GODAN_E = {"う": "え", "く": "け", "ぐ": "げ", "す": "せ", "つ": "て", "ぬ": "ね", "ぶ": "べ", "む": "め", "る": "れ"}
_GODAN_O = {"う": "お", "く": "こ", "ぐ": "ご", "す": "そ", "つ": "と", "ぬ": "の", "ぶ": "ぼ", "む": "も", "る": "ろ"}
_I_TO_U = {value: key for key, value in _GODAN_I.items()}
_E_TO_U = {value: key for key, value in _GODAN_E.items()}
_O_TO_U = {value: key for key, value in _GODAN_O.items()}

# suffix, class, add_ru (whether a preceding stem can take る)
_JA_SUFFIXES: list[tuple[str, str, bool]] = [
    ("ませんでした", "i", True), ("ないでください", "a", True), ("なかった", "a", True),
    ("ましょう", "o", True), ("ません", "i", True), ("ました", "i", True),
    ("ましたか", "i", True), ("ますか", "i", True), ("ます", "i", True),
    ("てください", "te", False), ("なくて", "a", True), ("ない", "a", True),
    ("れば", "e", True), ("られる", "a", True), ("れる", "a", True),
    ("よう", "o", True), ("ず", "a", True), ("ば", "e", True),
    ("って", "te", False), ("った", "te", False), ("んで", "te", False), ("んだ", "te", False),
    ("いて", "te", False), ("いた", "te", False), ("いで", "te", False), ("いだ", "te", False),
    ("して", "te", False), ("した", "te", False), ("て", "te", True), ("た", "te", True),
    ("で", "te", True), ("だ", "te", True),
]


def deinflect_candidates(word: str) -> list[str]:
    """Generate plausible dictionary forms for a Japanese inflected word."""
    candidates: list[str] = []

    def add(value: str) -> None:
        if value and value != word and value not in candidates:
            candidates.append(value)

    if word in _IRREGULAR:
        add(_IRREGULAR[word])
        return candidates
    for suffix, kind, add_ru in _JA_SUFFIXES:
        if not word.endswith(suffix) or len(word) <= len(suffix) + (1 if suffix != "て" and suffix != "た" else 0):
            continue
        stem = word[: -len(suffix)]
        if not stem:
            continue
        if kind == "i":
            last = stem[-1]
            if last in _I_TO_U:
                add(stem[:-1] + _I_TO_U[last])
            if add_ru:
                add(stem + "る")
        elif kind == "a":
            last = stem[-1]
            if last in _I_TO_U:
                add(stem[:-1] + _I_TO_U[last])
            if add_ru:
                add(stem + "る")
        elif kind == "e":
            last = stem[-1]
            if last in _E_TO_U:
                add(stem[:-1] + _E_TO_U[last])
            if add_ru:
                add(stem + "る")
        elif kind == "o":
            last = stem[-1]
            if last in _O_TO_U:
                add(stem[:-1] + _O_TO_U[last])
            if add_ru:
                add(stem + "る")
        elif kind == "te":
            if suffix in {"って", "った"}:
                add(stem + "う")
                add(stem + "つ")
                add(stem + "る")
            elif suffix in {"んで", "んだ"}:
                add(stem + "ぬ")
                add(stem + "ぶ")
                add(stem + "む")
            elif suffix in {"いて", "いた"}:
                add(stem + "く")
            elif suffix in {"いで", "いだ"}:
                add(stem + "ぐ")
            elif suffix in {"して", "した"}:
                add(stem + "す")
            elif add_ru:
                add(stem + "る")
        # First matching suffix family is normally enough, but continuing
        # catches words such as 行った -> 行く only via the irregular table.
        if candidates:
            break
    if word in {"行った", "行って"}:
        add("行く")
    return candidates


def _punct_translation(text: str) -> str:
    return _PUNCT_MAP.get(text, text)


def _is_punct(text: str) -> bool:
    return bool(text) and all(ch in _PUNCT_CHARS for ch in text)


class LocalDictionaryTranslator:
    def __init__(self, repository: DictionaryRepository) -> None:
        self.repo = repository

    # ------------------------------------------------------------- public API

    def translate(self, text: str, source_lang: str = "auto") -> TranslationResult:
        started = time.perf_counter()
        original = str(text or "").strip()
        if not original:
            raise TranslationInputError("请输入要翻译的文字。")
        if len(original) > MAX_LOCAL_CHARS:
            raise TranslationInputError(f"本地模式单次最多 {MAX_LOCAL_CHARS:,} 个字符，请分段翻译。")
        source = self._resolve_source(original, source_lang)
        if source == "zh":
            return TranslationResult(
                text=original, mode="local", source_lang="zh", source_display="中文",
                notes=["输入已经是中文，无需翻译。"], source_text=original,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
        dictionaries = self.repo.for_source(source)
        if not dictionaries:
            raise DictionaryUnavailableError(
                f"没有可用于“{language_label(source)} → 中文”的已启用词典。"
                "请到「词典」页导入或添加这类语言的词典，或改用 DeepSeek 翻译。"
            )

        whole_key = normalize_key(original)
        resolved = self.repo.indexed_lookup(source, whole_key)
        if resolved:
            entry, dictionary = resolved
            hits = self._collect_hits(source, whole_key, resolved)
            segments = [
                Segment(
                    source=original, translation=entry.gloss, kind="phrase", matched=True,
                    base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                )
            ]
            return TranslationResult(
                text=entry.gloss, mode="local", source_lang=source, source_display=language_label(source),
                segments=segments, hits=hits, exact=True, source_text=original,
                notes=[f"精确命中 {len(hits)} 部词典的词条。整句翻译可切换到 DeepSeek。"],
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )

        segments: list[Segment] = []
        lines = original.splitlines()
        for line_number, line in enumerate(lines):
            if line_number:
                segments.append(Segment(source="\n", kind="break"))
            if not line.strip():
                segments.append(Segment(source=line or " ", kind="space"))
                continue
            # Whole-line exact lookup is useful for multi-line vocabulary lists.
            line_key = normalize_key(line)
            line_resolved = self.repo.indexed_lookup(source, line_key)
            if line_resolved:
                entry, dictionary = line_resolved
                segments.append(
                    Segment(
                        source=line.strip(), translation=entry.gloss, kind="phrase", matched=True,
                        base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                    )
                )
                continue
            if source in _SPACE_LANGS or not self._contains_cjk(line):
                self._tokenize_spaced(line, source, segments)
            else:
                self._tokenize_japanese(line, source, segments)

        composed, untranslated, matched = self._compose(segments, source)
        notes: list[str] = []
        if source == "ja":
            notes.append("本地模式按词条顺序给出逐词直译；助词、活用词可能按原形释义显示。整句润色可切换到 DeepSeek。")
        else:
            notes.append("本地模式按词条顺序拼接释义，适合查词；长句建议切换到 DeepSeek 润色。")
        if untranslated:
            notes.append(f"有 {untranslated} 处未在已启用的本地词典中找到，已保留原文。")
        else:
            notes.append(f"已匹配 {matched} 个词条，全部内容均来自本地词典。")
        if not matched:
            notes.append("没有匹配到任何词条，请检查源语言选择，或添加包含这些词的词典。")
        return TranslationResult(
            text=composed, mode="local", source_lang=source, source_display=language_label(source),
            segments=segments, untranslated=untranslated, notes=notes, source_text=original,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    # -------------------------------------------------------------- internals

    def _collect_hits(
        self, source: str, key: str, first: tuple[Entry, DictionaryRepository] | tuple[Entry, object]
    ) -> list[TranslationHit]:
        hits: list[TranslationHit] = []
        seen: set[str] = set()
        entry, dictionary = first
        hits.append(TranslationHit(dictionary.id, dictionary.name, entry))
        seen.add(dictionary.id)
        for other_entry, other_dictionary in self.repo.exact_hits(source, key):
            if other_dictionary.id in seen:
                continue
            hits.append(TranslationHit(other_dictionary.id, other_dictionary.name, other_entry))
            seen.add(other_dictionary.id)
        return hits

    @staticmethod
    def _resolve_source(text: str, source_lang: str) -> str:
        source = (source_lang or "auto").lower()
        return detect_language(text) if source == "auto" else source

    @staticmethod
    def _contains_cjk(text: str) -> bool:
        return bool(re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]", text))

    def _lookup(self, source: str, key: str):
        return self.repo.lookup_key(source, key)

    def _tokenize_spaced(self, line: str, source: str, out: list[Segment]) -> None:
        normalized = unicodedata.normalize("NFKC", line)
        words = list(_WORD_RE.finditer(normalized))
        raw_text = line
        cursor = 0
        index = 0
        while index < len(words):
            match = words[index]
            if match.start() > cursor:
                self._append_gap(normalized[cursor:match.start()], out)
            # Greedily try the longest multi-word entry whose intervening text
            # is whitespace only.
            best = None
            best_end = 0
            best_source = ""
            phrase_words = [match.group(0)]
            for next_index in range(index + 1, min(len(words), index + 6)):
                between = normalized[words[next_index - 1].end():words[next_index].start()]
                if between and not between.isspace():
                    break
                phrase_words.append(words[next_index].group(0))
                candidate = " ".join(phrase_words)
                found = self._lookup(source, normalize_key(candidate))
                if found:
                    best = found
                    best_end = words[next_index].end()
                    best_source = candidate
            if best is None:
                found = self._lookup(source, normalize_key(match.group(0)))
                if found:
                    best = found
                    best_end = match.end()
                    best_source = raw_text[match.start():match.end()] if len(raw_text) == len(normalized) else match.group(0)
            if best:
                entry, dictionary = best
                out.append(
                    Segment(
                        source=best_source, translation=entry.gloss, kind="phrase" if " " in best_source else "word",
                        matched=True, base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                    )
                )
                cursor = best_end
                while index < len(words) and words[index].start() < cursor:
                    index += 1
                continue
            display = raw_text[match.start():match.end()] if len(raw_text) == len(normalized) else match.group(0)
            out.append(Segment(source=display, kind="unknown", matched=False))
            cursor = match.end()
            index += 1
        if cursor < len(normalized):
            self._append_gap(normalized[cursor:], out)

    @staticmethod
    def _append_gap(gap: str, out: list[Segment]) -> None:
        if not gap:
            return
        if gap.isspace():
            out.append(Segment(source=gap, kind="space"))
        elif _is_punct(gap.strip()):
            stripped = gap.strip()
            leading = gap[: len(gap) - len(gap.lstrip())]
            trailing = gap[len(gap.rstrip()):]
            if leading:
                out.append(Segment(source=leading, kind="space"))
            out.append(Segment(source=stripped, translation=_punct_translation(stripped), kind="punctuation"))
            if trailing:
                out.append(Segment(source=trailing, kind="space"))
        else:
            out.append(Segment(source=gap, translation=gap, kind="punctuation"))

    def _match_japanese_at(self, text: str, start: int, source: str):
        """Return (end, Segment) for the longest match at start, else None."""
        # Progressive forms (〜ています / 〜ている): keep the auxiliary meaning
        # in the gloss instead of leaving a bare "do + be" word-by-word chain.
        for suffix, progress in (
            ("ていました", "曾在"), ("でいました", "曾在"), ("ています", "正在"), ("でいます", "正在"),
            ("ていた", "曾在"), ("でいた", "曾在"), ("ている", "正在"), ("でいる", "正在"),
        ):
            for end in range(min(len(text), start + 12), start + len(suffix), -1):
                chunk = text[start:end]
                if not chunk.endswith(suffix):
                    continue
                core = chunk[: -len(suffix)] + ("て" if suffix.startswith("て") else "で")
                candidates = ([_IRREGULAR[core]] if core in _IRREGULAR else []) + deinflect_candidates(core)
                for candidate in candidates:
                    found = self._lookup(source, normalize_key(candidate))
                    if found:
                        entry, dictionary = found
                        return end, Segment(
                            source=chunk, translation=progress + entry.gloss, kind="word", matched=True,
                            base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                        )
        # Direct dictionary or inflected-form lookup (via indexed_lookup).
        max_len = min(len(text) - start, 14)
        for length in range(max_len, 0, -1):
            chunk = text[start:start + length]
            if chunk[-1].isspace() or _is_punct(chunk[-1]):
                continue
            if source == "ja" and len(chunk) == 1 and not (_JA_CHAR_RE.search(chunk) or chunk.isalpha()):
                continue
            found = self._lookup(source, normalize_key(chunk))
            if found:
                entry, dictionary = found
                kind = "particle" if entry.source in _JA_PARTICLES else ("phrase" if length > 1 else "word")
                return start + length, Segment(
                    source=chunk, translation=entry.gloss, kind=kind, matched=True,
                    base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                )
        # Deinflection: search plausible verb/adjective chunks, longest first.
        for end in range(min(len(text), start + 10), start, -1):
            chunk = text[start:end]
            if _JA_CHAR_RE.search(chunk[-1]) is None or chunk[-1].isspace() or _is_punct(chunk[-1]):
                continue
            for candidate in deinflect_candidates(chunk):
                found = self._lookup(source, normalize_key(candidate))
                if found:
                    entry, dictionary = found
                    return end, Segment(
                        source=chunk, translation=entry.gloss, kind="word", matched=True,
                        base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                    )
        # Latin words embedded in Japanese text are common (Python, Wi-Fi...).
        ascii_match = re.match(r"[A-Za-z][A-Za-z0-9'\-]*", text[start:])
        if ascii_match:
            word = ascii_match.group(0)
            found = self._lookup(source, normalize_key(word))
            if found:
                entry, dictionary = found
                return start + len(word), Segment(
                    source=word, translation=entry.gloss, kind="word", matched=True,
                    base=entry.source, dict_id=dictionary.id, dict_name=dictionary.name,
                )
        return None

    def _tokenize_japanese(self, line: str, source: str, out: list[Segment]) -> None:
        text = unicodedata.normalize("NFKC", line)
        index = 0
        unknown: list[str] = []

        def flush_unknown() -> None:
            if unknown:
                chunk = "".join(unknown)
                if chunk.strip():
                    leading = chunk[: len(chunk) - len(chunk.lstrip())]
                    trailing = chunk[len(chunk.rstrip()):]
                    core = chunk.strip()
                    if leading:
                        out.append(Segment(source=leading, kind="space"))
                    out.append(Segment(source=core, kind="unknown", matched=False))
                    if trailing:
                        out.append(Segment(source=trailing, kind="space"))
                else:
                    out.append(Segment(source=chunk, kind="space"))
                unknown.clear()

        while index < len(text):
            char = text[index]
            if char.isspace():
                flush_unknown()
                end = index + 1
                while end < len(text) and text[end].isspace():
                    end += 1
                out.append(Segment(source=text[index:end], kind="space"))
                index = end
                continue
            if _is_punct(char):
                flush_unknown()
                end = index + 1
                while end < len(text) and _is_punct(text[end]):
                    end += 1
                punct = text[index:end]
                out.append(Segment(source=punct, translation=_punct_translation(punct), kind="punctuation"))
                index = end
                continue
            match = self._match_japanese_at(text, index, source)
            if match:
                flush_unknown()
                end, segment = match
                # Noun + しています (する progressive) should read "正在 + noun
                # action", e.g. 勉強しています → 正在学习, rather than
                # 学習 + 正在做.  Merge into one progressive token.
                if (
                    segment.base == "する"
                    and segment.translation[:2] in {"正在", "曾在"}
                    and out
                    and out[-1].matched
                    and out[-1].kind not in {"particle", "unknown", "punctuation", "space"}
                ):
                    previous = out[-1]
                    progress = segment.translation[:2]
                    previous.source = previous.source + segment.source
                    previous.translation = progress + previous.translation
                    previous.base = (previous.base or previous.source) + "する"
                    previous.kind = "word"
                    index = end
                    continue
                out.append(segment)
                index = end
            else:
                unknown.append(char)
                index += 1
        flush_unknown()

    def _compose(self, segments: list[Segment], source: str) -> tuple[str, int, int]:
        spaced = source in _SPACE_LANGS
        parts: list[str] = []
        untranslated = 0
        matched = 0

        def should_space_before() -> bool:
            if not parts:
                return False
            return parts[-1][-1:] not in {" ", "\n", "\t"}

        for segment in segments:
            kind = segment.kind
            if kind == "break":
                while parts and parts[-1].endswith(" "):
                    parts[-1] = parts[-1].rstrip(" ")
                    if not parts[-1]:
                        parts.pop()
                parts.append("\n")
            elif kind == "space":
                if spaced and parts and not parts[-1].endswith(("\n", " ")):
                    parts.append(" ")
            elif kind == "punctuation":
                # Do not leave a space before closing punctuation; convert
                # sentence punctuation to full-width Chinese forms.
                while parts and parts[-1].endswith(" "):
                    parts[-1] = parts[-1].rstrip(" ")
                    if not parts[-1]:
                        parts.pop()
                value = segment.translation or segment.source
                if value in {",", ".", ";", ":", "?", "!"}:
                    value = _punct_translation(value)
                parts.append(value)
            elif kind == "unknown":
                if spaced and should_space_before():
                    parts.append(" ")
                parts.append(segment.source)
                untranslated += 1
            else:
                if spaced and should_space_before():
                    parts.append(" ")
                parts.append(segment.translation or segment.source)
                matched += 1
        text = "".join(parts).strip()
        # A simple tidy-up for the word-by-word English gloss.
        text = re.sub(r" +([,，.;；:：!?！？])", r"\1", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text, untranslated, matched
