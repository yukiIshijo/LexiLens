from __future__ import annotations

import json

import pytest


class _FakeNeural:
    def __init__(self, text="神经译文") -> None:
        self.text = text
        self.calls: list[tuple[str, str]] = []

    def supports(self, source: str) -> bool:
        return source in {"en", "ja"}

    def translate(self, text: str, source_lang: str = "auto"):
        from lexilens.models import TranslationResult

        self.calls.append((text, source_lang))
        return TranslationResult(
            text=self.text, mode="neural", source_lang="en", source_display="英语",
            source_text=text, model="fake-neural", notes=["fake neural"],
        )


def test_split_sentences_keeps_paragraphs_and_punctuation():
    from lexilens.neural_engine import split_sentences

    parts = split_sentences("Hello world. How are you?\n\n彼女は学生です。元気です！")
    assert parts == ["Hello world.", "How are you?", "\n", "\n", "彼女は学生です。", "元気です！"]
    assert split_sentences("  ") == []
    assert split_sentences("One sentence without stop") == ["One sentence without stop"]


def test_neural_cleanup_normalizes_chinese_punctuation_and_spacing():
    from lexilens.neural_engine import _clean_translation

    assert _clean_translation("你好 , 世界 !") == "你好，世界！"
    assert _clean_translation("不好意思,车站在哪里?") == "不好意思，车站在哪里？"
    # Numbers and English commas are left untouched.
    assert _clean_translation("价格是 3,000 元, 谢谢") == "价格是 3,000 元，谢谢"
    assert _clean_translation("Hello, world.") == "Hello, world."


def test_direct_japanese_model_is_preferred_with_pivot_fallback():
    from lexilens.neural_engine import LocalNeuralTranslator

    translator = LocalNeuralTranslator()
    if not translator.supports("ja"):
        pytest.skip("bundled OPUS-MT CTranslate2 models have not been built yet")
    direct = translator.translate("彼女は毎日日本語を勉強しています。", "ja")
    assert "她" in direct.text and "日语" in direct.text
    assert "ja-zh" in direct.model or "ja-zh-ct2" in direct.model
    # A direct-model artefact ("谢谢你,Thank。") is detected and the two-stage
    # pivot takes over for that sentence.
    fallback = translator.translate("ありがとうございます。", "ja")
    assert fallback.text == "谢谢"
    assert "ja-en" in fallback.model and "en-zh" in fallback.model


def test_japanese_pipeline_falls_back_when_direct_model_missing(monkeypatch):
    from lexilens.neural_engine import LocalNeuralTranslator

    translator = LocalNeuralTranslator()
    original_available = translator.available

    def fake_available(pair: str) -> bool:
        if pair == "ja-zh":
            return False
        return original_available(pair)

    monkeypatch.setattr(translator, "available", fake_available)
    if not translator.supports("ja"):
        pytest.skip("bundled ja-en/en-zh models are not available")
    result = translator.translate("こんにちは", "ja")
    assert result.mode == "neural"
    assert result.text
    assert "ja-en" in result.model and "en-zh" in result.model


def test_smart_mode_uses_neural_without_key(service, monkeypatch):
    fake = _FakeNeural("你好，世界。")
    service.neural = fake
    monkeypatch.setattr(service.config, "has_api_key", lambda: False)
    result = service.translate("Hello, world.", "smart", "en")
    assert result.mode == "neural"
    assert result.text == "你好，世界。"
    assert fake.calls == [("Hello, world.", "en")]


def test_smart_mode_prefers_deepseek_when_key_is_configured(service, monkeypatch):
    from lexilens.models import TranslationResult

    fake = _FakeNeural("不应使用")
    service.neural = fake
    monkeypatch.setattr(service.config, "has_api_key", lambda: True)

    def fake_deepseek(text, selected_source):
        return TranslationResult(
            text="DeepSeek 译文", mode="deepseek", source_lang="en", source_display="英语",
            source_text=text, model="deepseek-chat", notes=["deepseek"],
        )

    monkeypatch.setattr(service, "_translate_deepseek", fake_deepseek)
    result = service.translate("Hello, world.", "smart", "en")
    assert result.mode == "deepseek" and result.text == "DeepSeek 译文"
    assert fake.calls == []

    # Explicit neural mode ignores the configured key.
    result = service.translate("Hello, world.", "neural", "en")
    assert result.mode == "neural" and fake.calls == [("Hello, world.", "en")]


def test_smart_mode_falls_back_to_neural_when_deepseek_fails(service, monkeypatch):
    from lexilens.errors import DeepSeekError
    from lexilens.models import TranslationResult

    fake = _FakeNeural("本地回退译文")
    service.neural = fake
    monkeypatch.setattr(service.config, "has_api_key", lambda: True)

    def broken_deepseek(text, selected_source):
        raise DeepSeekError("网络不可用")

    monkeypatch.setattr(service, "_translate_deepseek", broken_deepseek)
    result = service.translate("Hello, world.", "smart", "en")
    assert result.mode == "neural" and result.text == "本地回退译文"
    assert any("DeepSeek" in note and "回退" in note for note in result.notes)


def test_smart_mode_falls_back_to_dictionary_for_unsupported_language(service, monkeypatch):
    from lexilens.local_engine import LocalDictionaryTranslator
    from lexilens.models import Entry

    # French has no bundled neural pair; smart mode can still fall back to a
    # user dictionary when one is installed for that language.
    service.repo.create_dictionary(
        "测试法语词典", "fr", "法语", [Entry(source="bonjour", translation="你好")]
    )
    service.local = LocalDictionaryTranslator(service.repo)
    result = service.translate("bonjour", "smart", "fr")
    assert result.mode == "local"
    assert result.text == "你好"


def test_explicit_neural_reports_unsupported_language(service, monkeypatch):
    from lexilens.errors import NeuralUnavailableError

    service.neural = _FakeNeural()
    with pytest.raises(NeuralUnavailableError):
        service.translate("bonjour", "neural", "fr")


def test_legacy_local_config_is_migrated_to_smart(tmp_path):
    from lexilens.config import ConfigStore

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"translate_mode": "local", "ocr_mode": "local"}), encoding="utf-8")
    config = ConfigStore(path)
    assert config.get("translate_mode") == "smart"
    assert config.get("ocr_mode") == "smart"
    assert config.get("subtitle_bg_color") == "#0C2228"
    assert config.get("subtitle_bg_opacity") == 96
    assert config.get("frame_color") == "#F08A6C"
    assert config.get("capture_protection") is True
    assert config.get("subtitle_font_size") == 26
    assert config.get("subtitle_font_color") == ""
    assert config.get("subtitle_font_family") == ""


def test_real_opus_models_translate_english_and_japanese_sentences():
    from lexilens.neural_engine import LocalNeuralTranslator

    translator = LocalNeuralTranslator()
    if not translator.supports("en") or not translator.supports("ja"):
        pytest.skip("bundled OPUS-MT CTranslate2 models have not been built yet")
    english = translator.translate("She studies Japanese every day.", "en")
    japanese = translator.translate("彼女は毎日日本語を勉強しています。", "ja")
    assert english.mode == "neural" and japanese.mode == "neural"
    for result in (english, japanese):
        assert "她" in result.text
        assert ("学" in result.text or "學" in result.text)
        assert ("日语" in result.text or "日語" in result.text or "日文" in result.text)
        assert "nmt" not in result.model.lower() or "opus" in result.model.lower()


def test_neural_engine_rejects_empty_input():
    from lexilens.errors import TranslationInputError
    from lexilens.neural_engine import LocalNeuralTranslator

    with pytest.raises(TranslationInputError):
        LocalNeuralTranslator().translate("   ", "en")
