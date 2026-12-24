from __future__ import annotations

import pytest

from lexilens.errors import DictionaryUnavailableError, TranslationInputError
from lexilens.service import TranslationService


def test_bundled_dictionaries_are_loaded(repository):
    dictionaries = repository.all_dictionaries()
    ids = {item.id for item in dictionaries}
    assert {"builtin.en-zh", "builtin.ja-zh"} <= ids
    english = repository.get("builtin.en-zh")
    japanese = repository.get("builtin.ja-zh")
    assert english.count > 30000
    assert japanese.count > 12000
    assert english.builtin and japanese.builtin
    assert english.forms  # inflected forms are indexed
    assert repository.lookup_key("en", "hello")[0].gloss == "你好"


def test_exact_english_lookup(service):
    result = service.translate("Hello!", "local", "auto")
    assert result.text == "你好"
    assert result.exact is True
    assert result.source_lang == "en"
    assert result.hits and result.hits[0].entry.source == "hello"
    assert "精确命中" in result.notes[0]


def test_english_phrase_and_inflection(service):
    phrase = service.translate("look forward to", "local", "en")
    assert phrase.text == "期望"
    assert phrase.exact

    sentence = service.translate("She went to school.", "local", "en")
    assert sentence.exact is False
    assert "学校" in sentence.text and "她" in sentence.text
    went = next(segment for segment in sentence.segments if segment.source == "went")
    assert went.matched and went.base == "go" and went.translation == "去"


def test_japanese_exact_and_auto_detection(service):
    result = service.translate("こんにちは", "local", "auto")
    assert result.text == "你好"
    assert result.source_lang == "ja"
    assert result.exact

    phrase = service.translate("ありがとうございます", "local", "ja")
    assert phrase.text == "非常感谢"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("行きました", "去"),
        ("食べました", "吃"),
        ("食べています", "正在吃"),
        ("勉強しています", "正在学习"),
    ],
)
def test_japanese_deinflection_and_progressive(service, source, expected):
    result = service.translate(source, "local", "ja")
    assert result.text == expected
    assert result.untranslated == 0


def test_japanese_sentence_is_honest_word_gloss(service):
    result = service.translate("彼女は毎日日本語を勉強しています。", "local", "ja")
    assert "正在学习" in result.text
    assert "每天" in result.text and "日语" in result.text
    assert result.untranslated == 0
    assert any("逐词直译" in note for note in result.notes)
    assert any("DeepSeek" in note for note in result.notes)
    merged = [segment for segment in result.segments if segment.source == "勉強しています"]
    assert merged and merged[0].base == "勉強する"


def test_unknown_words_are_kept_and_counted(service):
    result = service.translate("Hello zxqvbn", "local", "en")
    assert "你好" in result.text and "zxqvbn" in result.text
    assert result.untranslated == 1
    assert any("未在已启用" in note for note in result.notes)


def test_chinese_input_is_returned_unchanged(service):
    result = service.translate("这已经是中文。", "local", "auto")
    assert result.text == "这已经是中文。"
    assert result.source_lang == "zh"
    assert "无需翻译" in result.notes[0]


def test_empty_input_and_missing_dictionary(service):
    with pytest.raises(TranslationInputError):
        service.translate("   ", "local", "auto")
    with pytest.raises(DictionaryUnavailableError):
        service.translate("bonjour", "local", "fr")
    with pytest.raises(TranslationInputError):
        service.translate("hello", "unknown-mode", "en")


def test_disabling_builtin_removes_it_from_local_translation(service, repository):
    repository.set_enabled("builtin.en-zh", False)
    with pytest.raises(DictionaryUnavailableError):
        service.translate("hello", "local", "en")
    assert service.translate("こんにちは", "local", "ja").text == "你好"
    repository.set_enabled("builtin.en-zh", True)
    assert service.translate("hello", "local", "en").text == "你好"
    assert isinstance(service, TranslationService)
