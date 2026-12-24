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


def _box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_merge_ocr_lines_joins_fragments_on_same_visual_row():
    from lexilens.ocr_engine import OcrLine, merge_ocr_lines

    # RapidOCR can return several boxes on one visual row with a few pixels of
    # y jitter.  They used to be emitted as separate newline-terminated lines
    # in the wrong order ("how are you?\nHello,").
    merged = merge_ocr_lines([
        OcrLine("how are you?", 0.84, _box(300, 101, 520, 170)),
        OcrLine("Hello,", 0.96, _box(24, 100, 120, 168)),
    ])
    assert [line.text for line in merged] == ["Hello, how are you?"]
    assert merged[0].score == pytest.approx(0.883, abs=0.01)
    assert merged[0].box == [[24, 100], [520, 100], [520, 170], [24, 170]]


def test_merge_ocr_lines_cjk_same_row_has_no_extra_spaces():
    from lexilens.ocr_engine import OcrLine, merge_ocr_lines

    merged = merge_ocr_lines([
        OcrLine("彼女は毎日", 0.95, _box(20, 40, 180, 80)),
        OcrLine("日本語を勉強しています。", 0.95, _box(190, 41, 460, 82)),
    ])
    assert [line.text for line in merged] == ["彼女は毎日日本語を勉強しています。"]


def test_merge_ocr_lines_reflows_soft_wrapped_sentences_only():
    from lexilens.ocr_engine import OcrLine, merge_ocr_lines

    merged = merge_ocr_lines([
        OcrLine("This is a complete sentence that", 0.9, _box(20, 20, 420, 55)),
        OcrLine("wraps onto the next line.", 0.9, _box(20, 65, 320, 100)),
        OcrLine("Another sentence starts here.", 0.9, _box(20, 150, 360, 185)),
    ])
    assert [line.text for line in merged] == [
        "This is a complete sentence that wraps onto the next line.",
        "Another sentence starts here.",
    ]
    # Sentence-ending punctuation keeps an intentional line break.
    two_sentences = merge_ocr_lines([
        OcrLine("I love programming.", 0.9, _box(20, 20, 260, 55)),
        OcrLine("Hello, how are you?", 0.9, _box(20, 65, 300, 100)),
    ])
    assert [line.text for line in two_sentences] == ["I love programming.", "Hello, how are you?"]


def test_merge_ocr_lines_keeps_lists_paragraph_gaps_and_cjk_wraps():
    from lexilens.ocr_engine import OcrLine, merge_ocr_lines

    merged = merge_ocr_lines([
        OcrLine("First wrapped line", 0.9, _box(20, 20, 300, 54)),
        OcrLine("continues here.", 0.9, _box(20, 62, 250, 96)),
        OcrLine("A new paragraph far below", 0.9, _box(20, 190, 360, 224)),
        OcrLine("- bullet item one", 0.9, _box(20, 240, 260, 274)),
        OcrLine("1. numbered item", 0.9, _box(20, 286, 260, 320)),
        OcrLine("2. next item", 0.9, _box(20, 332, 260, 366)),
    ])
    assert [line.text for line in merged] == [
        "First wrapped line continues here.",
        "A new paragraph far below",
        "- bullet item one",
        "1. numbered item",
        "2. next item",
    ]

    cjk = merge_ocr_lines([
        OcrLine("彼女は毎日日本語を", 0.95, _box(20, 20, 260, 56)),
        OcrLine("勉強しています。", 0.95, _box(20, 66, 220, 102)),
    ])
    assert [line.text for line in cjk] == ["彼女は毎日日本語を勉強しています。"]
