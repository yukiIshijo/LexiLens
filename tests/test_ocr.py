from __future__ import annotations

import pytest

from lexilens.ocr_engine import OcrRecognizer


def test_english_ocr(ocr_samples):
    result = OcrRecognizer("en").recognize(ocr_samples["en"])
    assert "I love programming" in result.text
    assert "Hello" in result.text and "how are you" in result.text.lower()
    assert result.line_count >= 2
    assert result.mean_score > 0.8
    assert result.engine.startswith("RapidOCR")


def test_japanese_ocr(ocr_samples):
    result = OcrRecognizer("ja").recognize(ocr_samples["ja"])
    assert "私は学生です" in result.text
    assert "日本語を勉強しています" in result.text
    assert "ありがとう" in result.text
    assert result.line_count >= 3
    assert result.mean_score > 0.8


def test_tiny_image_is_rejected():
    from PIL import Image

    with pytest.raises(Exception):
        OcrRecognizer("auto").recognize(Image.new("RGB", (4, 4), "white"))
