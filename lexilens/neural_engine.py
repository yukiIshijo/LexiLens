"""Offline sentence-level translation using bundled OPUS-MT CTranslate2 models.

Unlike the dictionary engine (which is useful for looking up words and seeing
each segment), this engine translates a whole sentence into fluent Chinese.
Only CPU inference is used.  Models are loaded lazily, so startup stays fast.

Pipelines:
  * English -> Chinese: ``opus-mt-en-zh``.
  * Japanese -> Chinese: direct ``ja-zh`` OPUS-MT conversion.  If that model
    is missing, or a direct output looks degenerate (stray Latin words /
    repeated phrases on a short input), the older two-stage
    ``ja-en`` -> ``en-zh`` pipeline is used as a fallback.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter
from pathlib import Path

from .errors import NeuralTranslationError, NeuralUnavailableError, TranslationInputError
from .languages import detect_language, language_label
from .models import TranslationResult
from .paths import resources_dir

MAX_NEURAL_CHARS = 20000
PAIR_MODELS = {
    "en-zh": ("Helsinki-NLP/opus-mt-en-zh", "英语→中文 · OPUS-MT（本地神经）"),
    "ja-zh": ("guxiangzhuier/opus-mt-ja-zh-ct2-int8", "日语→中文 · OPUS-MT 直译（本地神经）"),
    "ja-en": ("Helsinki-NLP/opus-mt-ja-en", "日语→英语 · OPUS-MT（本地神经）"),
}
# Preferred pipelines per source language; each pipeline is a tuple of model
# pairs applied in order.
PRIMARY_PIPELINES: dict[str, tuple[str, ...]] = {
    "en": ("en-zh",),
    "ja": ("ja-zh",),
}
# Fallback pipelines tried when the preferred pipeline is unavailable or its
# output is obviously broken.  Japanese keeps the previous two-stage route.
FALLBACK_PIPELINES: dict[str, tuple[tuple[str, ...], ...]] = {
    "ja": (("ja-en", "en-zh"),),
}
# Backwards-compatible alias for code/tests that only need the primary map.
SOURCE_PIPELINES = PRIMARY_PIPELINES

_SENTENCE_BREAK = re.compile(
    r"[。！？!?；;]+[」』”’）)\]]*|\.(?=\s|$)",
    re.UNICODE,
)
_CJK_GAP = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([，。！？；：、,.!?;:])")
_SENTENCE_END = re.compile(r"[。！？!?；;.…][」』”’）)\]]*$")
_CJK_CLASS = r"\u3400-\u9fff\u3040-\u30ff"
_LATIN_WORD = re.compile(r"[A-Za-z]{3,}")
_HALFWIDTH_TO_FULLWIDTH = {
    ",": "，",
    "?": "？",
    "!": "！",
    ";": "；",
    ":": "：",
}


def mt_models_root() -> Path:
    override = os.environ.get("LEXILENS_MT_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return resources_dir() / "mt"


def _normalize_cjk_punctuation(text: str) -> str:
    """Use Chinese punctuation when it sits next to Chinese/Japanese text."""
    for half, full in _HALFWIDTH_TO_FULLWIDTH.items():
        text = re.sub(rf"(?<=[{_CJK_CLASS}]){re.escape(half)}", full, text)
        text = re.sub(rf"{re.escape(half)}\s*(?=[{_CJK_CLASS}])", full, text)
    # A single full stop after a Chinese character becomes the Chinese stop.
    text = re.sub(r"(?<=[\u3400-\u9fff])\.(?=\s|$)", "。", text)
    text = re.sub(r"\s+([，。！？；：、])", r"\1", text)
    text = re.sub(r"([，。！？；：、])\s+", r"\1", text)
    return text


def _clean_translation(text: str) -> str:
    text = str(text or "").replace("▁", " ").strip()
    text = re.sub(r"\s+", " ", text)
    text = _CJK_GAP.sub("", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = _normalize_cjk_punctuation(text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    return text.strip()


def _looks_degenerate(source: str, translated: str) -> bool:
    """Detect the typical failure modes of small direct ja->zh conversions.

    * A pure-Japanese source whose translation suddenly contains an English
      word (for example ``ありがとうございます`` -> ``谢谢你,Thank。``).
    * A short output that repeats the same CJK two-character chunk three or
      more times (for example ``...帮助...帮助...帮助``).
    """
    text = str(translated or "").strip()
    if not text:
        return True
    source = str(source or "")
    if not re.search(r"[A-Za-z]", source) and _LATIN_WORD.search(text):
        return True
    if len(source) <= 60 and len(text) <= 80:
        cjk = re.sub(r"[^\u3400-\u9fff]", "", text)
        if len(cjk) >= 8:
            counts = Counter(cjk[index:index + 2] for index in range(len(cjk) - 1))
            if counts and max(counts.values()) >= 3:
                return True
    return False


def split_sentences(text: str) -> list[str]:
    """Split paragraphs into sentences while keeping every original newline."""
    segments: list[str] = []
    for line_index, line in enumerate(str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")):
        if line_index:
            segments.append("\n")
        if not line.strip():
            continue
        start = 0
        for match in _SENTENCE_BREAK.finditer(line):
            end = match.end()
            part = line[start:end].strip()
            if part:
                segments.append(part)
            start = end
        rest = line[start:].strip()
        if rest:
            segments.append(rest)
    return segments


class LocalNeuralTranslator:
    """Lazy, thread-safe wrapper around CTranslate2 + SentencePiece."""

    def __init__(self, model_root: Path | str | None = None) -> None:
        self.model_root = Path(model_root) if model_root is not None else mt_models_root()
        self._engines: dict[str, tuple[object, object, object]] = {}
        self._lock = threading.RLock()
        self._cache: dict[tuple[str, str], str] = {}

    # --------------------------------------------------------------- catalog

    def model_dir(self, pair: str) -> Path:
        return self.model_root / pair

    def available(self, pair: str) -> bool:
        folder = self.model_dir(pair)
        return all((folder / name).exists() for name in ("model.bin", "source.spm", "target.spm"))

    def _pipelines(self, source_lang: str) -> list[tuple[str, ...]]:
        pipelines: list[tuple[str, ...]] = []
        primary = PRIMARY_PIPELINES.get(source_lang)
        if primary and all(self.available(pair) for pair in primary):
            pipelines.append(tuple(primary))
        for fallback in FALLBACK_PIPELINES.get(source_lang, ()):
            if all(self.available(pair) for pair in fallback):
                pipelines.append(tuple(fallback))
        return pipelines

    def available_sources(self) -> list[str]:
        return [source for source in PRIMARY_PIPELINES if self.supports(source)]

    def supports(self, source_lang: str) -> bool:
        return bool(self._pipelines(source_lang))

    # ---------------------------------------------------------------- loading

    def _load_engine(self, pair: str):
        with self._lock:
            engine = self._engines.get(pair)
            if engine is not None:
                return engine
            if not self.available(pair):
                raise NeuralUnavailableError(
                    "本地神经翻译模型未安装。请重新安装完整便携版，或在翻译引擎中选择 DeepSeek。"
                )
            try:
                import ctranslate2
                import sentencepiece as spm

                folder = self.model_dir(pair)
                source_sp = spm.SentencePieceProcessor(model_file=str(folder / "source.spm"))
                target_sp = spm.SentencePieceProcessor(model_file=str(folder / "target.spm"))
                translator = ctranslate2.Translator(
                    str(folder),
                    device="cpu",
                    compute_type="auto",
                    inter_threads=1,
                    intra_threads=max(2, min(8, os.cpu_count() or 4)),
                )
            except Exception as exc:  # noqa: BLE001 - convert to a user-facing error
                raise NeuralUnavailableError(f"加载本地神经翻译模型失败：{exc}") from exc
            engine = (translator, source_sp, target_sp)
            self._engines[pair] = engine
            return engine

    def warm_up(self, pair: str) -> bool:
        """Load a model ahead of the first live request; never raises."""
        try:
            self._load_engine(pair)
            return True
        except Exception:  # noqa: BLE001
            return False

    # -------------------------------------------------------------- translate

    def translate(self, text: str, source_lang: str = "auto") -> TranslationResult:
        started = time.perf_counter()
        original = str(text or "").strip()
        if not original:
            raise TranslationInputError("请输入要翻译的文字。")
        if len(original) > MAX_NEURAL_CHARS:
            raise TranslationInputError(f"本地神经翻译单次最多 {MAX_NEURAL_CHARS:,} 个字符，请分段翻译。")
        source = detect_language(original) if source_lang in ("", "auto", None) else str(source_lang).lower()
        if source == "zh":
            return TranslationResult(
                text=original, mode="neural", source_lang="zh", source_display="中文",
                source_text=original, notes=["输入已经是中文，无需翻译。"],
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                model="本地神经翻译",
            )
        pipelines = self._pipelines(source)
        if not pipelines:
            raise NeuralUnavailableError(
                f"本地神经翻译当前支持英语/日语 → 中文；暂不支持“{language_label(source)} → 中文”。"
                "可改用 DeepSeek，或在翻译器中选择「本地词典」。"
            )
        # Load eagerly so a missing model is reported before any translation.
        loaded_pairs: set[str] = set()
        for pipeline in pipelines:
            for pair in pipeline:
                if pair not in loaded_pairs:
                    self._load_engine(pair)
                    loaded_pairs.add(pair)

        segments = split_sentences(original)
        if not segments:
            segments = [original]
        translated_lines: list[str] = []
        slots: list[int] = []
        texts: list[str] = []
        for segment in segments:
            if segment == "\n":
                translated_lines.append("\n")
                continue
            if not segment.strip():
                continue
            slots.append(len(translated_lines))
            texts.append(segment)
            translated_lines.append("")

        primary = pipelines[0]
        try:
            outputs = self._translate_pipeline(primary, texts)
            used_pairs = list(primary)
            if texts and len(pipelines) > 1:
                fallback = pipelines[1]
                retry_indices = [
                    index for index, (source_part, output) in enumerate(zip(texts, outputs))
                    if _looks_degenerate(source_part, output)
                ]
                if retry_indices:
                    retried = self._translate_pipeline(
                        fallback, [texts[index] for index in retry_indices]
                    )
                    for index, value in zip(retry_indices, retried):
                        if str(value or "").strip():
                            outputs[index] = value
                            for pair in fallback:
                                if pair not in used_pairs:
                                    used_pairs.append(pair)
        except NeuralUnavailableError:
            raise
        except NeuralTranslationError:
            raise
        except Exception as exc:  # noqa: BLE001 - CTranslate2 errors vary by version
            raise NeuralTranslationError(f"本地神经翻译失败：{exc}") from exc

        for slot, value in zip(slots, outputs):
            translated_lines[slot] = value
        output = ""
        for part in translated_lines:
            if part == "\n":
                output = output.rstrip() + "\n"
            else:
                if output and not output.endswith("\n"):
                    output += ""
                output += part
        output = output.strip()
        if not output:
            raise NeuralTranslationError("本地神经翻译没有返回结果。")
        model_name = " + ".join(PAIR_MODELS[pair][0] for pair in used_pairs)
        if source == "ja":
            if "ja-zh" in used_pairs:
                note = "由本地 OPUS-MT 神经模型（日语→中文直译）整句翻译，未上传原文。"
            else:
                note = "由本地 OPUS-MT 两阶段神经模型（日语→英语→中文）整句翻译，未上传原文。"
        else:
            note = "由本地 OPUS-MT 神经模型整句翻译，未上传原文。"
        return TranslationResult(
            text=output,
            mode="neural",
            source_lang=source,
            source_display=language_label(source),
            source_text=original,
            notes=[note],
            model=model_name,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    def _translate_pipeline(self, pipeline: tuple[str, ...], texts: list[str]) -> list[str]:
        current = list(texts)
        for pair in pipeline:
            current = self._translate_pair_batch(pair, current)
        return current

    def _translate_pair_batch(self, pair: str, sentences: list[str]) -> list[str]:
        engine = self._load_engine(pair)
        return self._translate_with_engine(engine, pair, sentences)

    def _translate_with_engine(self, engine, pair: str, sentences: list[str]) -> list[str]:
        translator, source_sp, target_sp = engine
        results: list[str] = [""] * len(sentences)
        pending: list[tuple[int, tuple[str, str], str, list[str]]] = []
        with self._lock:
            for index, raw in enumerate(sentences):
                sentence = str(raw or "")
                if not sentence.strip():
                    results[index] = sentence
                    continue
                # Short subtitle fragments ("Good evening", "Hello") often lack
                # a sentence terminator.  Marian can then emit repeated tokens;
                # adding the appropriate terminator stabilises short inputs.
                if not _SENTENCE_END.search(sentence):
                    sentence = sentence.rstrip() + ("。" if pair.startswith(("ja-", "zh-")) else ".")
                cache_key = (pair, sentence)
                cached = self._cache.get(cache_key)
                if cached is not None:
                    results[index] = cached
                    continue
                try:
                    source_tokens = source_sp.encode(sentence, out_type=str)
                except Exception as exc:  # noqa: BLE001
                    raise NeuralTranslationError(f"源文本分词失败：{exc}") from exc
                if not source_tokens:
                    results[index] = sentence
                    continue
                # OPUS-MT/Marian expects an explicit source EOS; without it
                # CTranslate2 can repeat tokens indefinitely on longer sentences.
                pending.append((index, cache_key, sentence, list(source_tokens) + ["</s>"]))
        if not pending:
            return results
        token_batches = [item[3] for item in pending]
        max_tokens = max(len(tokens) for tokens in token_batches)
        max_length = max(32, min(384, max_tokens * 3 + 16))
        with self._lock:
            try:
                batched = translator.translate_batch(
                    token_batches,
                    beam_size=4,
                    max_decoding_length=max_length,
                    length_penalty=0.6,
                    repetition_penalty=1.05,
                )
            except Exception as exc:  # noqa: BLE001
                raise NeuralTranslationError(f"神经模型推理失败：{exc}") from exc
            for (index, cache_key, sentence, _tokens), item in zip(pending, batched):
                try:
                    decoded = target_sp.decode_pieces(list(item.hypotheses[0]))
                except Exception as exc:  # noqa: BLE001
                    raise NeuralTranslationError(f"神经模型解码失败：{exc}") from exc
                result = _clean_translation(decoded)
                results[index] = result or sentence
                if result and len(self._cache) < 512:
                    self._cache[cache_key] = result
        return results

    def _translate_sentence(self, engine, pair: str, sentence: str) -> str:
        """Translate one sentence with an already loaded engine (kept for callers/tests)."""
        return self._translate_with_engine(engine, pair, [sentence])[0]

    def close(self) -> None:
        with self._lock:
            for translator, _, _ in self._engines.values():
                try:
                    translator.unload_model()
                except Exception:  # noqa: BLE001
                    pass
            self._engines.clear()
