"""Translation facade shared by the translator app and the OCR app."""

from __future__ import annotations

import time

from .config import ConfigStore
from .deepseek import DEFAULT_BASE_URL, DEFAULT_MODEL, DeepSeekClient
from .dictionaries import DictionaryRepository
from .errors import (
    DeepSeekError,
    DictionaryUnavailableError,
    NeuralTranslationError,
    NeuralUnavailableError,
    TranslationInputError,
)
from .languages import detect_language, language_label
from .local_engine import LocalDictionaryTranslator
from .models import TranslationResult
from .neural_engine import LocalNeuralTranslator


class TranslationService:
    """The single translation API used by both desktop programs.

    The OCR companion calls ``translate()`` exactly like the translator UI,
    so dictionary selection, custom dictionaries, DPAPI-stored credentials and
    DeepSeek settings are always shared.
    """

    def __init__(self, config: ConfigStore | None = None, repository: DictionaryRepository | None = None) -> None:
        self.config = config or ConfigStore()
        self.repo = repository or DictionaryRepository(self.config)
        self.local = LocalDictionaryTranslator(self.repo)
        self.neural = LocalNeuralTranslator()

    def deepseek_client(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
    ) -> DeepSeekClient:
        return DeepSeekClient(
            api_key=self.config.api_key() if api_key is None else api_key,
            base_url=str(self.config.get("deepseek_base_url") or DEFAULT_BASE_URL) if base_url is None else base_url,
            model=str(self.config.get("deepseek_model") or DEFAULT_MODEL) if model is None else model,
            timeout=timeout,
        )

    def translate(self, text: str, mode: str | None = None, source_lang: str | None = None) -> TranslationResult:
        selected_mode = (mode or str(self.config.get("translate_mode") or "smart")).lower()
        selected_source = (source_lang or str(self.config.get("source_lang") or "auto")).lower()
        if not str(text or "").strip():
            raise TranslationInputError("请输入要翻译的文字。")
        if selected_mode in {"local", "dictionary"}:
            return self.local.translate(text, selected_source)
        if selected_mode == "neural":
            return self._local_neural_result(text, selected_source)
        if selected_mode == "smart":
            return self._translate_smart(text, selected_source)
        if selected_mode == "deepseek":
            return self._translate_deepseek(text, selected_source)
        raise TranslationInputError(
            "不支持的翻译模式，请选择「智能翻译」「本地神经」「本地词典」或「DeepSeek」。"
        )

    def _translate_deepseek(self, text: str, selected_source: str) -> TranslationResult:
        client = self.deepseek_client()
        try:
            response = client.translate(text, selected_source)
        finally:
            client.close()
        source_code = detect_language(text) if selected_source == "auto" else selected_source
        return TranslationResult(
            text=response.text,
            mode="deepseek",
            source_lang=source_code,
            source_display=language_label(source_code),
            model=response.model,
            elapsed_ms=response.elapsed_ms,
            source_text=str(text).strip(),
            notes=[f"由 DeepSeek（{response.model}）翻译并润色。"],
        )

    def _translate_smart(self, text: str, selected_source: str) -> TranslationResult:
        """Best available engine: DeepSeek if configured, otherwise local NMT.

        If an online DeepSeek request fails, local neural translation is used as
        a safety net and the note records the fallback; explicit ``deepseek``
        mode never silently falls back.
        """
        deepseek_error: DeepSeekError | None = None
        if self.config.has_api_key():
            try:
                return self._translate_deepseek(text, selected_source)
            except DeepSeekError as exc:
                deepseek_error = exc
        try:
            result = self._local_neural_result(text, selected_source)
            if deepseek_error is not None:
                result.notes = ["DeepSeek 暂不可用，已回退本地神经翻译。"] + list(result.notes)
            return result
        except (NeuralUnavailableError, NeuralTranslationError) as neural_error:
            if deepseek_error is not None:
                raise deepseek_error
            # Languages without a neural pair (or a missing model) can still
            # use installed dictionaries in smart mode.
            try:
                result = self.local.translate(text, selected_source)
            except DictionaryUnavailableError:
                raise neural_error
            result.notes = list(result.notes) + ["本地神经模型不可用或不支持该语言，已使用本地词典。"]
            return result

    def _local_neural_result(self, text: str, selected_source: str) -> TranslationResult:
        source_code = detect_language(text) if selected_source in ("", "auto", None) else selected_source
        if source_code != "zh" and not self.neural.supports(source_code):
            raise NeuralUnavailableError(
                f"本地神经翻译当前支持英语/日语 → 中文；暂不支持“{language_label(source_code)} → 中文”。"
            )
        return self.neural.translate(text, selected_source)

    def test_deepseek(self, api_key: str, base_url: str, model: str) -> tuple[str, int]:
        client = DeepSeekClient(api_key=api_key, base_url=base_url, model=model, timeout=30.0)
        try:
            response = client.test_connection()
            return response.text, response.elapsed_ms
        finally:
            client.close()
