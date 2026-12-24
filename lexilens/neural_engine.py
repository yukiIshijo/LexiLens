"""Offline sentence-level translation using bundled OPUS-MT CTranslate2 models.

Unlike the dictionary engine (which is useful for looking up words and seeing
each segment), this engine translates a whole sentence into fluent Chinese.
Only CPU inference is used.  Models are loaded lazily, so startup stays fast.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from .errors import NeuralTranslationError, NeuralUnavailableError, TranslationInputError
from .languages import detect_language, language_label
from .models import TranslationResult
from .paths import resources_dir

MAX_NEURAL_CHARS = 20000
PAIR_MODELS = {
    "en-zh": ("Helsinki-NLP/opus-mt-en-zh", "英语→中文 · OPUS-MT（本地神经）"),
    "ja-en": ("Helsinki-NLP/opus-mt-ja-en", "日语→英语 · OPUS-MT（本地神经）"),
}
SOURCE_PIPELINES = {"en": ("en-zh",), "ja": ("ja-en", "en-zh")}

_SENTENCE_BREAK = re.compile(
    r"[。！？!?；;]+[」』”’）)\]]*|\.(?=\s|$)",
    re.UNICODE,
)
_CJK_GAP = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([，。！？；：、,.!?;:])")
_SENTENCE_END = re.compile(r"[。！？!?；;.…][」』”’）)\]]*$")


def mt_models_root() -> Path:
    override = os.environ.get("LEXILENS_MT_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return resources_dir() / "mt"


def _clean_translation(text: str) -> str:
    text = str(text or "").replace("▁", " ").strip()
    text = re.sub(r"\s+", " ", text)
    text = _CJK_GAP.sub("", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    return text.strip()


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

    def available_sources(self) -> list[str]:
        return [source for source in SOURCE_PIPELINES if self.supports(source)]

    def supports(self, source_lang: str) -> bool:
        pipeline = SOURCE_PIPELINES.get(source_lang)
        return bool(pipeline) and all(self.available(pair) for pair in pipeline)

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
        pipeline = SOURCE_PIPELINES.get(source)
        if not pipeline:
            raise NeuralUnavailableError(
                f"本地神经翻译当前支持英语/日语 → 中文；暂不支持“{language_label(source)} → 中文”。"
                "可改用 DeepSeek，或在翻译器中选择「本地词典」。"
            )
        # Load eagerly so a missing model is reported before any translation.
        for pair in pipeline:
            self._load_engine(pair)
        segments = split_sentences(original)
        if not segments:
            segments = [original]
        translated_lines: list[str] = []
        try:
            for segment in segments:
                if segment == "\n":
                    translated_lines.append("\n")
                    continue
                if not segment.strip():
                    continue
                translated = segment
                for pair in pipeline:
                    translated = self._translate_sentence(self._load_engine(pair), pair, translated)
                translated_lines.append(translated)
        except NeuralUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001 - CTranslate2 errors vary by version
            raise NeuralTranslationError(f"本地神经翻译失败：{exc}") from exc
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
        model_name = " + ".join(PAIR_MODELS[pair][0] for pair in pipeline)
        if source == "ja":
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

    def _translate_sentence(self, engine, pair: str, sentence: str) -> str:
        # Short subtitle fragments ("Good evening", "Hello") often lack a
        # sentence terminator.  Marian can then emit repeated tokens; adding
        # the appropriate terminator substantially stabilises short inputs.
        if sentence and not _SENTENCE_END.search(sentence):
            sentence = sentence.rstrip() + ("。" if pair == "ja-en" else ".")
        cache_key = (pair, sentence)
        with self._lock:
            cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        translator, source_sp, target_sp = engine
        try:
            source_tokens = source_sp.encode(sentence, out_type=str)
        except Exception as exc:  # noqa: BLE001
            raise NeuralTranslationError(f"源文本分词失败：{exc}") from exc
        if not source_tokens:
            return sentence
        # OPUS-MT/Marian expects an explicit source EOS; without it CTranslate2
        # can repeat tokens indefinitely on longer sentences.
        source_tokens = list(source_tokens) + ["</s>"]
        max_length = max(32, min(384, len(source_tokens) * 3 + 16))
        with self._lock:
            try:
                batched = translator.translate_batch(
                    [source_tokens],
                    beam_size=4,
                    max_decoding_length=max_length,
                    length_penalty=0.6,
                    repetition_penalty=1.05,
                )
                tokens = list(batched[0].hypotheses[0])
                decoded = target_sp.decode_pieces(tokens)
            except Exception as exc:  # noqa: BLE001
                raise NeuralTranslationError(f"神经模型推理失败：{exc}") from exc
        result = _clean_translation(decoded)
        if result and len(self._cache) < 512:
            self._cache[cache_key] = result
        return result or sentence

    def close(self) -> None:
        with self._lock:
            for translator, _, _ in self._engines.values():
                try:
                    translator.unload_model()
                except Exception:  # noqa: BLE001
                    pass
            self._engines.clear()
