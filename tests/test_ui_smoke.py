from __future__ import annotations

import time
from pathlib import Path

import pytest


def _spin(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def _wait_until(app, predicate, timeout=45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.03)
    return bool(predicate())


def test_translator_window_workflow(qapp, app_home, tmp_path):
    from lexilens.translator_window import PAGE_DICTIONARIES, TranslatorWindow

    window = TranslatorWindow()
    window.resize(1250, 820)
    window.show()
    _spin(qapp, 0.15)
    try:
        window.source_edit.setPlainText("I love programming.")
        window.source_combo.setCurrentIndex(window.source_combo.findData("auto"))
        window.mode_switch.set_value("dictionary")
        window._on_mode_changed("dictionary")
        window._translate_clicked()
        assert _wait_until(qapp, lambda: window._current_result is not None, 20)
        _spin(qapp, 0.1)
        assert window._current_result is not None
        assert "编程" in window._current_result.text
        assert window.result_stack.currentIndex() == 2
        assert window.copy_btn.isEnabled()
        assert window.history.items()[0].source_text == "I love programming."

        window.source_edit.setPlainText("ありません")
        window.source_combo.setCurrentIndex(window.source_combo.findData("ja"))
        window._translate_clicked()
        assert _wait_until(
            qapp,
            lambda: window._current_result is not None
            and window._current_result.source_lang == "ja",
            20,
        )
        assert window._current_result.source_lang == "ja"

        window._go_to_page(PAGE_DICTIONARIES)
        _spin(qapp, 0.3)
        assert window.stat_dicts_value.text() == "2"
        window.lookup_edit.setText("love")
        window._lookup_timer.stop()
        window._run_lookup()
        _spin(qapp, 0.1)
        assert window.lookup_count.text().startswith("找到")

        # Add a custom dictionary, then refresh through the same entry point
        # the import/new-dictionary dialogs use.
        window.repo.create_dictionary(
            "测试韩语词典", "ko", "韩语",
            entries=[], description="smoke test",
        )
        window._refresh_after_dictionary_change()
        _spin(qapp, 0.15)
        assert window.stat_dicts_value.text() == "3"
        assert window.source_combo.findData("ko") >= 0
        assert len(window.findChildren(object, "Card")) >= 3
    finally:
        window.close()
        _spin(qapp, 0.1)


def test_deepseek_mode_without_key_shows_actionable_error(qapp, app_home):
    from lexilens.translator_window import TranslatorWindow

    window = TranslatorWindow()
    window.show()
    _spin(qapp, 0.1)
    try:
        window.source_edit.setPlainText("Hello")
        window.mode_switch.set_value("deepseek")
        window._on_mode_changed("deepseek")
        assert window.key_banner.isVisible()
        window._translate_clicked()
        assert window.result_stack.currentIndex() == 3
        assert "API Key" in window.error_message.text()
        assert window.error_settings_btn.isVisible()
        assert window.copy_btn.isEnabled() is False
        assert window.history.items() == []
    finally:
        window.close()
        _spin(qapp, 0.1)


def test_dictionary_dialog_edits_entries(qapp, repository):
    from PySide6.QtWidgets import QDialog

    from lexilens.models import Entry
    from lexilens.ui.dictionary_dialogs import DictionaryDialog

    created = repository.create_dictionary("测试词典", "ko", "韩语", [Entry(source="안녕", translation="你好")])
    dialog = DictionaryDialog(repository, created)
    dialog.show()
    _spin(qapp, 0.1)
    try:
        assert dialog.table.rowCount() == 1
        dialog.search.setText("안녕")
        _spin(qapp, 0.05)
        assert dialog.table.rowCount() == 1
        dialog.name_edit.setText("测试词典（已改）")
        dialog._save()
        assert dialog.result() == QDialog.Accepted
        assert repository.get(created.id).name == "测试词典（已改）"
    finally:
        dialog.close()
        _spin(qapp, 0.05)


def test_ocr_window_load_image_and_translate(qapp, app_home, ocr_samples):
    from lexilens.ocr_window import OcrWindow
    from lexilens.models import TranslationResult

    window = OcrWindow()
    class _StubNeural:
        def supports(self, source):
            return source in {"en", "ja"}

        def translate(self, text, source_lang="auto"):
            if "彼女" in text or "私" in text:
                translated = "我正在学习日语。"
            elif "こんにちは" in text:
                translated = "你好"
            else:
                translated = "测试译文"
            return TranslationResult(
                text=translated, mode="neural", source_lang="ja", source_display="日语",
                source_text=text, model="stub-neural", notes=["stub neural"],
            )

    window.service.neural = _StubNeural()
    window.resize(1320, 850)
    window.show()
    _spin(qapp, 0.2)
    try:
        assert window.load_image_file(str(ocr_samples["ja"])) is True
        assert _wait_until(qapp, lambda: bool(window.ocr_edit.toPlainText().strip()) or window._current_result is not None, 45)
        assert _wait_until(qapp, lambda: not (window._ocr_busy or window._translate_busy), 45)
        _spin(qapp, 0.2)
        assert "私は学生です" in window.ocr_edit.toPlainText()
        assert window._current_result is not None
        assert "正在学习" in window._current_result.text
        assert window.translation_stack.currentIndex() == 2
        assert window.history.items()[0].origin == "ocr"
        assert window.history.items()[0].translated_text == window._current_result.text
        assert Path(window.history.items()[0].capture_path).exists()
        # Recent lookups live in a dialog opened from the View menu; the
        # restored 1.4.0 sidebar only drops that block (and open-translator).
        from PySide6.QtWidgets import QListWidget

        assert window._sidebar is not None
        assert window._sidebar.findChildren(QListWidget) == []
        assert window._sidebar.findChild(QListWidget) is None
        window.action_recent.trigger()
        _spin(qapp, 0.1)
        dialog = window.recent_dialog
        assert dialog is not None and dialog.isVisible()
        assert dialog.list_widget.count() == 1
        dialog.list_widget.itemClicked.emit(dialog.list_widget.item(0))
        _spin(qapp, 0.1)
        assert not dialog.isVisible()
        assert window.ocr_edit.toPlainText() == window.history.items()[0].source_text

        # Editing OCR text and translating again updates the same history record.
        window.ocr_edit.setPlainText("こんにちは")
        old_id = window._current_history_id
        window._translate_current()
        assert _wait_until(
            qapp,
            lambda: window._current_result is not None and window._current_result.text == "你好",
            20,
        )
        _spin(qapp, 0.1)
        assert window._current_result.text == "你好"
        assert window._current_history_id == old_id
        assert window.history.items()[0].translated_text == "你好"
        assert len(window.history.items()) == 1
    finally:
        window.close()
        _spin(qapp, 0.2)


def test_live_panel_position_prefers_non_overlapping_side():
    from PySide6.QtCore import QPoint, QRect, QSize

    from lexilens.live_panel import choose_panel_position

    available = QRect(0, 0, 1920, 1080)
    panel = QSize(452, 334)
    region = QRect(300, 200, 500, 120)
    right = choose_panel_position(region, available, panel, gap=14)
    assert right == QPoint(814, 200)
    assert not QRect(right, panel).intersects(region)
    # A second subtitle avoids both the region and the first subtitle.
    second = choose_panel_position(
        region, available, panel, gap=14, occupied=[QRect(right, panel)]
    )
    assert not QRect(second, panel).intersects(region)
    assert not QRect(second, panel).intersects(QRect(right, panel))

    region = QRect(1200, 200, 500, 120)
    left = choose_panel_position(region, available, panel, gap=14)
    assert left == QPoint(734, 200)
    assert not QRect(left, panel).intersects(region)

    region = QRect(200, 100, 600, 150)
    below = choose_panel_position(region, QRect(0, 0, 1000, 800), panel, gap=14)
    assert below == QPoint(200, 264)
    assert not QRect(below, panel).intersects(region)

    region = QRect(900, 880, 500, 100)
    above = choose_panel_position(region, QRect(0, 0, 1600, 1080), panel, gap=14)
    assert not QRect(above, panel).intersects(region)


def _make_live_sample(path, text: str):
    from PIL import Image, ImageDraw, ImageFont

    font_path = None
    for name in ("segoeui.ttf", "arial.ttf"):
        candidate = Path("C:/Windows/Fonts") / name
        if candidate.exists():
            font_path = str(candidate)
            break
    if font_path is None:
        pytest.skip("No Windows font available for live-region test")
    image = Image.new("RGB", (520, 96), "white")
    draw = ImageDraw.Draw(image)
    draw.text((22, 24), text, font=ImageFont.truetype(font_path, 30), fill=(24, 34, 42))
    image.save(path)
    return image


def _live_metadata(screen, rect, tag):
    geometry = screen.geometry()
    return {
        "rect": list(rect),
        "screen": screen.name() or "display",
        "dpr": 1.0,
        "screen_geometry": [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
        "local_rect": list(rect),
        "tag": tag,
    }
