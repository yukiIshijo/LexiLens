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


_STUB = {
    "Hello": "你好",
    "Thank you": "谢谢你",
    "Good morning": "早上好",
    "Good evening": "晚上好",
}


class _StubNeural:
    """Deterministic stand-in for the bundled OPUS-MT sentence translator."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def supports(self, source: str) -> bool:
        return source in {"en", "ja"}

    def available_sources(self) -> list[str]:
        return ["en", "ja"]

    def translate(self, text: str, source_lang: str = "auto"):
        from lexilens.models import TranslationResult

        self.calls.append(text)
        japanese = any("\u3040" <= ch <= "\u30ff" for ch in text) or source_lang == "ja"
        lang = "ja" if japanese else "en"
        return TranslationResult(
            text=_STUB.get(text, "神经译文：" + text),
            mode="neural",
            source_lang=lang,
            source_display="日语" if lang == "ja" else "英语",
            source_text=text,
            model="stub-opus-mt",
            notes=["stub neural sentence translation"],
        )


def _make_live_window():
    from lexilens.config import ConfigStore
    from lexilens.ocr_window import OcrWindow
    from lexilens.service import TranslationService

    config = ConfigStore()
    config.set("ocr_mode", "neural")
    service = TranslationService(config)
    service.neural = _StubNeural()
    return OcrWindow(service)


def _show_window(app, window) -> None:
    window.resize(1320, 850)
    window.show()
    _spin(app, 0.2)


def _close_window(app, window) -> None:
    for session in list(window._live_sessions):
        window._end_live_session(session, restore_focus=False)
    window.close()
    _spin(app, 0.2)


def test_live_region_retranslates_only_when_text_changes(qapp, app_home, tmp_path):
    from PySide6.QtCore import QPoint

    images = [
        _make_live_sample(tmp_path / "live_hello.png", "Hello"),
        _make_live_sample(tmp_path / "live_thanks.png", "Thank you"),
        _make_live_sample(tmp_path / "live_morning.png", "Good morning"),
    ]
    screen = qapp.primaryScreen()
    window = _make_live_window()
    _show_window(qapp, window)
    current = {"a": images[0]}
    window._capture_live_region = lambda region: current[region["tag"]]
    session = None
    try:
        session = window._add_live_session(images[0], _live_metadata(screen, [30, 30, 520, 96], "a"))
        window._live_timer.stop()
        panel = session.panel
        assert session.active and session.frame is not None and panel is not None
        assert session.frame.index == 0
        assert session.last_hash
        # OCR main window visible; all pages live in the one OCR app.
        assert window.isVisible() and not window.isMinimized()
        assert window.ocr_edit.isReadOnly()
        assert window.page_tabs.count() == 1
        assert window.page_tabs.tabText(0) == "页面 0"
        for control in (
            panel.pin_button, panel.pause_button, panel.refresh_button,
            panel.copy_button, panel.stop_button,
        ):
            assert control.text() == ""
            assert control.toolTip() != ""
            assert control.accessibleName() != ""
            assert not control.icon().isNull()

        assert _wait_until(qapp, lambda: session.last_result is not None and not session.busy)
        _spin(qapp, 0.1)
        assert session.last_text == "Hello"
        assert session.last_result.text == "你好"
        assert "Hello" in panel.index_badge.toolTip()
        assert "你好" in panel.result_browser.toPlainText()
        first_id = session.history_id
        assert len(window.history.items()) == 1
        assert window.history.items()[0].translated_text == "你好"
        assert Path(window.history.items()[0].capture_path).exists()
        assert window.ocr_edit.toPlainText() == "Hello"
        assert window._current_result is not None and window._current_result.text == "你好"
        assert "页面 0" in window.ocr_badge.text()

        session.tick()
        assert not session.busy
        assert session.last_result.text == "你好"

        # A visual change is only considered after two stable polls.
        current["a"] = images[1]
        session.tick()
        assert not session.busy
        assert session.last_text == "Hello"
        assert session.candidate_hash
        assert "等待文字稳定" in session.status_text
        assert panel.state == "changed"
        session.tick()
        assert session.busy
        assert _wait_until(qapp, lambda: (not session.busy) and session.last_text == "Thank you")
        _spin(qapp, 0.1)
        assert session.last_result.text == "谢谢你"
        assert "Thank you" in panel.index_badge.toolTip()
        assert "谢谢你" in panel.result_browser.toPlainText()
        assert session.history_id == first_id
        assert len(window.history.items()) == 1
        assert window.history.items()[0].source_text == "Thank you"
        assert window.history.items()[0].translated_text == "谢谢你"
        assert window.ocr_edit.toPlainText() == "Thank you"

        # Pause is delivered to the active page only.
        panel.pause_button.click()
        assert session.paused
        current["a"] = images[2]
        session.tick()
        assert not session.busy and session.last_text == "Thank you"
        assert panel.state == "paused"
        assert "继续" in panel.pause_button.toolTip()
        assert not panel.pause_button.icon().isNull()

        panel.pause_button.click()
        assert not session.paused
        window._live_timer.stop()
        session.tick()
        assert not session.busy
        session.tick()
        assert session.busy
        assert _wait_until(qapp, lambda: (not session.busy) and session.last_text == "Good morning")
        _spin(qapp, 0.1)
        assert session.last_result.text == "早上好"
        assert "Good morning" in panel.index_badge.toolTip()
        assert "早上好" in panel.result_browser.toPlainText()
        assert window.history.items()[0].translated_text == "早上好"
        assert window.ocr_edit.toPlainText() == "Good morning"

        # A subtitle the user dragged is not pulled back by auto-placement.
        panel.move(panel.pos() + QPoint(31, 19))
        panel.user_moved = True
        moved = panel.pos()
        window._place_live_panel(session)
        assert panel.pos() == moved

        panel.pin_button.click()
        assert panel.pinned and panel.pin_button.isChecked()
        assert "取消固定" in panel.pin_button.toolTip()
        pinned_at = panel.pos()
        panel.move(pinned_at + QPoint(12, 8))
        after_manual = panel.pos()
        window._place_live_panel(session)
        assert panel.pos() == after_manual
        panel.pin_button.click()
        assert not panel.pinned and not panel.pin_button.isChecked()
        assert "固定字幕位置" in panel.pin_button.toolTip()

        window._end_live_session(session)
        _spin(qapp, 0.25)
        session = None
        assert window._live_sessions == []
        assert not window._live_timer.isActive()
        assert window.isVisible() and not window.isMinimized()
        assert not window.ocr_edit.isReadOnly()
        assert window.ocr_edit.toPlainText() == "Good morning"
        assert window._current_result is not None and window._current_result.text == "早上好"
        assert window.translation_stack.currentIndex() == 2
        assert window.history.items()[0].translated_text == "早上好"
        assert "全部实时页面已停止" in window.ocr_status.text()
        assert not panel.isVisible()
        assert window.page_tabs.count() == 0
    finally:
        if session is not None and session.active:
            window._end_live_session(session, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)


def test_multiple_pages_keep_individual_subtitles_and_share_page_numbers(qapp, app_home, tmp_path):
    images = {
        "hello": _make_live_sample(tmp_path / "multi_hello.png", "Hello"),
        "thanks": _make_live_sample(tmp_path / "multi_thanks.png", "Thank you"),
        "evening": _make_live_sample(tmp_path / "multi_evening.png", "Good evening"),
    }
    screen = qapp.primaryScreen()
    window = _make_live_window()
    _show_window(qapp, window)
    current = {"a": images["hello"], "b": images["evening"]}
    window._capture_live_region = lambda region: current[region["tag"]]
    meta_a = _live_metadata(screen, [30, 30, 520, 96], "a")
    meta_b = _live_metadata(screen, [650, 300, 520, 96], "b")
    first = second = None
    try:
        first = window._add_live_session(images["hello"], meta_a)
        second = window._add_live_session(images["evening"], meta_b)
        window._live_timer.stop()
        panel1, panel2 = first.panel, second.panel
        assert len(window._live_sessions) == 2
        # Both on-screen subtitles remain visible and independent, as before.
        assert panel1 is not None and panel2 is not None and panel1 is not panel2
        assert panel1.isVisible() and panel2.isVisible()
        assert panel1.index_badge.text() == "0" and panel2.index_badge.text() == "1"
        assert panel1._page_numbers == [0] and panel2._page_numbers == [1]
        # One OCR app has two pages; active page is first, and only it drives
        # the main preview while both subtitles stay on screen.
        assert window.page_tabs.count() == 2
        assert window.page_tabs.tabText(0) == "页面 0"
        assert window.page_tabs.tabText(1) == "页面 1"
        assert first.sequence == 0 and second.sequence == 1
        assert first.frame.index == 0 and second.frame.index == 1
        assert window._active_live_session() is first
        assert window.action_live.text() == "添加页面"
        assert window.action_multi.text() == "添加多框"
        assert window.action_multi.isEnabled() and window.action_live.isEnabled()
        assert not window.action_capture.isEnabled()
        assert window.isVisible() and not window.isMinimized()
        # Subtitle windows avoid overlapping each other as well as the region.
        assert not panel1.frameGeometry().intersects(panel2.frameGeometry())

        assert _wait_until(
            qapp,
            lambda: all(s.last_result is not None and not s.busy for s in (first, second)),
            60,
        )
        _spin(qapp, 0.1)
        assert first.last_result.text == "你好"
        assert second.last_result.text == "晚上好"
        assert "你好" in panel1.result_browser.toPlainText()
        assert "晚上好" in panel2.result_browser.toPlainText()
        assert len(window.history.items()) == 2
        assert len({first.history_id, second.history_id}) == 2

        # Switching main page tabs changes which page drives the main
        # preview; each subtitle keeps showing its own translation.
        window.page_tabs.setCurrentIndex(1)
        _spin(qapp, 0.15)
        assert window._active_live_session() is second
        assert window.ocr_edit.toPlainText() == "Good evening"
        assert window._current_result is not None and window._current_result.text == "晚上好"
        assert panel2.index_badge.text() == "1"
        assert panel1.isVisible() and panel2.isVisible()
        window.page_tabs.setCurrentIndex(0)
        _spin(qapp, 0.15)
        assert window._active_live_session() is first
        assert window.ocr_edit.toPlainText() == "Hello"
        assert window._current_result is not None and window._current_result.text == "你好"
        assert "晚上好" in panel2.result_browser.toPlainText()

        # Only region A changes: region B keeps its text, translation and
        # history row untouched, and its on-screen subtitle does not update.
        second_before = next(item for item in window.history.items() if item.id == second.history_id)
        current["a"] = images["thanks"]
        first.tick()
        assert not first.busy and not second.busy
        first.tick()
        assert first.busy and not second.busy
        assert _wait_until(qapp, lambda: first.last_text == "Thank you" and not first.busy)
        _spin(qapp, 0.1)
        assert first.last_result.text == "谢谢你"
        assert second.last_text == "Good evening"
        assert second.last_result.text == "晚上好"
        assert "谢谢你" in panel1.result_browser.toPlainText()
        assert "晚上好" in panel2.result_browser.toPlainText()
        assert len(window.history.items()) == 2
        first_history = next(item for item in window.history.items() if item.id == first.history_id)
        second_after = next(item for item in window.history.items() if item.id == second.history_id)
        assert first_history.translated_text == "谢谢你"
        assert second_after.translated_text == "晚上好"
        assert second_after.id == second_before.id
        assert second_after.source_text == second_before.source_text

        # A subtitle's own pause button controls that page only.
        panel2.pause_button.click()
        assert second.paused and not first.paused
        assert panel2.state == "paused"
        panel2.pause_button.click()
        assert not second.paused

        # Closing page 0 via its own subtitle stop icon leaves page 1's
        # subtitle open and renumbers that remaining page everywhere (from
        # page 1 to page 0) in the main tab, subtitle badge and frame.
        panel1.stop_button.click()
        _spin(qapp, 0.25)
        first = None
        assert len(window._live_sessions) == 1
        assert second.active and second.frame is not None and second.panel is panel2
        assert second.sequence == 0 and second.frame.index == 0
        assert window.page_tabs.count() == 1 and window.page_tabs.tabText(0) == "页面 0"
        assert panel2.isVisible() and panel2.index_badge.text() == "0"
        assert not panel1.isVisible()
        assert "晚上好" in panel2.result_browser.toPlainText()
        assert window._active_live_session() is second
        assert window.ocr_edit.toPlainText() == "Good evening"
        assert window._current_result is not None and window._current_result.text == "晚上好"
        assert "停止页面 0" in panel2.stop_button.toolTip()
        assert window.action_multi.isEnabled() and window.action_live.isEnabled()

        panel2.pause_button.click()
        assert second.paused
        panel2.stop_button.click()
        _spin(qapp, 0.25)
        second = None
        assert window._live_sessions == []
        assert not window._live_timer.isActive()
        assert not window.ocr_edit.isReadOnly()
        assert window.page_tabs.count() == 0
        assert not panel2.isVisible()
        assert not window.ocr_badge.text().startswith("页面")
        assert window.action_live.text() == "实时选区翻译"
        assert window.action_multi.text() == "多框翻译"
    finally:
        for session in list(window._live_sessions):
            window._end_live_session(session, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)


def test_region_frame_is_hollow_and_supports_move_resize_cancel(qapp):
    from PySide6.QtCore import QPoint, QRect, Qt

    from lexilens.region_frame import MIN_REGION_HEIGHT, MIN_REGION_WIDTH, RegionFrame

    frame = RegionFrame(QRect(200, 200, 320, 90), QRect(0, 0, 1920, 1080), 1)
    try:
        assert frame.visual.testAttribute(Qt.WA_TranslucentBackground)
        assert frame.handles["cancel"].testAttribute(Qt.WA_TranslucentBackground)
        visual_mask = frame.visual.mask()
        assert not visual_mask.isEmpty()
        assert not visual_mask.contains(QPoint(20 + 160, 20 + 45))
        # Badge is painted on the top-left corner of the border, not inset.
        assert visual_mask.contains(QPoint(20, 20))
        assert visual_mask.contains(QPoint(12, 12))
        assert set(frame.handles) == {"move", "nw", "ne", "sw", "se", "cancel"}
        assert all(handle.width() <= 42 and handle.height() <= 28 for handle in frame.handles.values())
        assert frame.visual.geometry() == QRect(180, 180, 360, 130)
        # Cancel button sits outside the frame (top-right, outside the border).
        region_rect = QRect(200, 200, 320, 90)
        cancel_rect = frame.handles["cancel"].geometry()
        assert not cancel_rect.intersects(region_rect)
        assert cancel_rect.left() > region_rect.right()
        assert cancel_rect.bottom() < region_rect.top()
        # Border paint is genuinely semi-transparent, interior stays transparent.
        rendered = frame.visual.grab().toImage()
        border_alpha = rendered.pixelColor(20 + 40, 20).alpha()
        assert 0 < border_alpha < 255
        assert rendered.pixelColor(20 + 160, 20 + 45).alpha() == 0

        frame.begin_edit("move", QPoint(300, 200))
        frame.drag_to(QPoint(360, 240))
        frame.end_edit()
        assert frame.region == QRect(260, 240, 320, 90)

        frame.begin_edit("se", QPoint(580, 330))
        frame.drag_to(QPoint(630, 360))
        frame.end_edit()
        assert frame.region == QRect(260, 240, 370, 120)

        frame.begin_edit("nw", QPoint(260, 240))
        frame.drag_to(QPoint(2000, 2000))
        frame.end_edit()
        assert frame.region.size().width() == MIN_REGION_WIDTH
        assert frame.region.size().height() == MIN_REGION_HEIGHT
        assert frame.region.topLeft() + QPoint(MIN_REGION_WIDTH, MIN_REGION_HEIGHT) == QPoint(630, 360)

        frame.begin_edit("move", QPoint(550, 330))
        frame.drag_to(QPoint(-500, -500))
        frame.end_edit()
        assert frame.region == QRect(0, 0, MIN_REGION_WIDTH, MIN_REGION_HEIGHT)

        cancelled = []
        frame.cancelRequested.connect(lambda: cancelled.append(True))
        frame.request_cancel()
        assert cancelled == [True]

        # Frame colour is freely selectable (no pastel/coral restriction).
        frame.set_color("#12AB34")
        frame.set_index(7)
        assert frame.color.name() == "#12ab34"
        assert frame.visual.index == 7
    finally:
        frame.close()


def test_changing_frame_region_retranslates_and_cancel_stops_page(qapp, app_home, tmp_path):
    from PySide6.QtCore import QPoint, QRect

    images = {
        "hello": _make_live_sample(tmp_path / "frame_hello.png", "Hello"),
        "thanks": _make_live_sample(tmp_path / "frame_thanks.png", "Thank you"),
        "evening": _make_live_sample(tmp_path / "frame_evening.png", "Good evening"),
    }
    screen = qapp.primaryScreen()
    window = _make_live_window()
    _show_window(qapp, window)
    current = {"image": images["hello"]}
    window._capture_live_region = lambda region: current["image"]
    session = None
    try:
        session = window._add_live_session(images["hello"], _live_metadata(screen, [30, 30, 520, 96], "a"))
        window._live_timer.stop()
        frame = session.frame
        panel = session.panel
        assert frame is not None and frame.region == QRect(30, 30, 520, 96)
        assert _wait_until(qapp, lambda: session.last_result is not None and not session.busy)
        original_history_id = session.history_id
        assert session.last_result.text == "你好"

        current["image"] = images["thanks"]
        frame.begin_edit("se", QPoint(550, 126))
        frame.drag_to(QPoint(610, 146))
        frame.end_edit()
        assert session.region["rect"] == [30, 30, 580, 116]
        assert _wait_until(
            qapp,
            lambda: session.last_text == "Thank you" and session.last_result is not None
            and session.last_result.text == "谢谢你" and not session.busy,
        )
        _spin(qapp, 0.1)
        assert len(window._live_sessions) == 1
        assert session.history_id == original_history_id
        assert window.history.items()[0].translated_text == "谢谢你"
        assert "谢谢你" in panel.result_browser.toPlainText()

        current["image"] = images["evening"]
        frame.begin_edit("move", QPoint(100, 50))
        frame.drag_to(QPoint(160, 90))
        frame.end_edit()
        assert session.region["rect"] == [90, 70, 580, 116]
        assert _wait_until(
            qapp,
            lambda: session.last_text == "Good evening" and session.last_result is not None
            and session.last_result.text == "晚上好" and not session.busy,
        )
        _spin(qapp, 0.1)
        assert len(window._live_sessions) == 1
        assert window.history.items()[0].translated_text == "晚上好"
        assert "早上好" not in panel.result_browser.toPlainText()
        assert session.sequence == 0 and frame.index == 0

        frame.request_cancel()
        _spin(qapp, 0.3)
        session = None
        assert window._live_sessions == []
        assert not window._live_timer.isActive()
        assert not window.ocr_edit.isReadOnly()
        assert window.isVisible() and not window.isMinimized()
        assert window.ocr_badge.text() == "实时字幕已停止"
        assert window.page_tabs.count() == 0
        assert not panel.isVisible()
    finally:
        for live in list(window._live_sessions):
            window._end_live_session(live, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)


def test_subtitle_background_color_opacity_and_frame_color_apply_live(qapp, app_home, monkeypatch, tmp_path):
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import QColorDialog

    window = _make_live_window()
    _show_window(qapp, window)
    session = None
    try:
        image = _make_live_sample(tmp_path / "appearance.png", "Hello")
        window._capture_live_region = lambda region: image
        session = window._add_live_session(image, _live_metadata(qapp.primaryScreen(), [30, 30, 520, 96], "a"))
        window._live_timer.stop()
        panel = session.panel
        frame = session.frame
        assert panel is not None and frame is not None
        assert _wait_until(qapp, lambda: session.last_result is not None and not session.busy)
        _spin(qapp, 0.1)

        # Defaults: dark background, 96% opacity, coral frame.
        assert panel._bg_color.name() == "#0c2228"
        assert panel._bg_opacity == 96
        assert frame.color.name() == "#f08a6c"

        monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *args, **kwargs: QColor("#336699")))
        window._choose_subtitle_color()
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_bg_color") == "#336699"
        assert panel._bg_color.name() == "#336699"
        assert "rgba(51, 102, 153, 245)" in panel.card.styleSheet()
        assert panel._fg_color.name() == "#fff8ec"

        window.subtitle_opacity_slider.setValue(55)
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_bg_opacity") == 55
        assert window.subtitle_opacity_value.text() == "55%"
        assert panel._bg_opacity == 55
        assert "rgba(51, 102, 153, 140)" in panel.card.styleSheet()
        saved = window.config.path.read_text(encoding="utf-8")
        assert '"subtitle_bg_color": "#336699"' in saved
        assert '"subtitle_bg_opacity": 55' in saved

        # A light background automatically switches text/icons to dark ink.
        monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *args, **kwargs: QColor("#FFF2CC")))
        window._choose_subtitle_color()
        _spin(qapp, 0.1)
        assert panel._fg_color.name() == "#102d34"
        assert panel._bg_color.name() == "#fff2cc"

        # Frame colour is applied live to every active page's frame.
        monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *args, **kwargs: QColor("#12AB34")))
        window._choose_frame_color()
        _spin(qapp, 0.1)
        assert window.config.get("frame_color") == "#12ab34"
        assert frame.color.name() == "#12ab34"
        assert window.frame_color_swatch.toolTip() == "#12AB34"

        # Font size, colour and family apply live to the current subtitle and
        # are inherited by pages created afterwards.
        window.subtitle_font_size_spin.setValue(32)
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_size") == 32
        assert panel._font_size == 32
        assert "font-size: 32px;" in panel.result_browser.styleSheet()
        monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *args, **kwargs: QColor("#FFD166")))
        window._choose_subtitle_font_color()
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_color") == "#ffd166"
        assert panel._font_color.name() == "#ffd166"
        assert panel._text_color.name() == "#ffd166"
        window._on_subtitle_font_family_changed(QFont("Microsoft YaHei UI"))
        _spin(qapp, 0.05)
        assert window.config.get("subtitle_font_family") == "Microsoft YaHei UI"
        assert panel._font_family == "Microsoft YaHei UI"
        assert "'Microsoft YaHei UI', 'Segoe UI'" in panel.result_browser.styleSheet()

        # A page created after the choice inherits the same colours.
        window._capture_live_region = lambda region: image
        second = window._add_live_session(image, _live_metadata(qapp.primaryScreen(), [600, 300, 520, 96], "b"))
        window._live_timer.stop()
        assert second.frame.color.name() == "#12ab34"
        assert second.panel is not None and second.panel is not panel
        assert second.panel._bg_color.name() == "#fff2cc"
        assert second.panel._bg_opacity == 55
        assert second.panel._font_size == 32
        assert second.panel._font_color.name() == "#ffd166"
        assert second.panel._font_family == "Microsoft YaHei UI"
        assert second.panel.index_badge.text() == "1"
        assert _wait_until(qapp, lambda: second.last_result is not None and not second.busy, 30)
        window._end_live_session(second, restore_focus=False)
        _spin(qapp, 0.2)
    finally:
        if session is not None and session.active:
            window._end_live_session(session, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)


def test_layered_subtitle_is_hidden_only_during_overlapping_capture(
    qapp, app_home, monkeypatch, tmp_path
):
    """Opacity needs a layered window, so avoid OCR feedback by brief hiding."""
    import lexilens.ocr_window as ocr_module

    image = _make_live_sample(tmp_path / "overlap.png", "Hello")
    window = _make_live_window()
    _show_window(qapp, window)
    session = None
    try:
        window._capture_live_region = lambda region: image
        session = window._add_live_session(image, _live_metadata(qapp.primaryScreen(), [30, 30, 520, 96], "a"))
        window._live_timer.stop()
        panel = session.panel
        assert _wait_until(qapp, lambda: session.last_result is not None and not session.busy)
        _spin(qapp, 0.1)
        assert panel is not None and panel.isVisible()
        panel.user_moved = True  # keep the test's deliberate placement
        observed: list[bool] = []

        def fake_grab(region):
            observed.append(panel.isVisible())
            return image

        monkeypatch.setattr(ocr_module, "grab_live_region", fake_grab)
        # Restore the real window capture method (it was stubbed on the
        # instance only to feed deterministic frames to the initial session).
        del window._capture_live_region

        # Overlap the active region: the subtitle must be hidden for the grab
        # and restored immediately afterwards.
        panel.move(40, 35)
        window._capture_live_region(session.region)
        assert observed == [False]
        assert panel.isVisible()

        # Away from the region: no hiding, so no flicker.
        panel.user_moved = True
        panel.move(10, 600)
        window._capture_live_region(session.region)
        assert observed == [False, True]
        assert panel.isVisible()
    finally:
        if session is not None and session.active:
            window._end_live_session(session, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)


def test_capture_protection_toggle_persists_and_applies_to_existing_and_new_frames(
    qapp, app_home, tmp_path
):
    image = _make_live_sample(tmp_path / "privacy_toggle.png", "Hello")
    window = _make_live_window()
    _show_window(qapp, window)
    session = second = None
    try:
        action = window.action_capture_protection
        assert action.isCheckable() and action.isChecked()
        assert window.config.get("capture_protection") is True
        window._capture_live_region = lambda region: image
        session = window._add_live_session(
            image, _live_metadata(qapp.primaryScreen(), [30, 30, 520, 96], "a")
        )
        window._live_timer.stop()
        assert _wait_until(qapp, lambda: session.last_result is not None and not session.busy)
        assert session.frame is not None and session.frame.capture_protection is True

        # Turning protection off removes capture exclusion from the main
        # window and existing frames, and persists the choice.
        action.trigger()
        _spin(qapp, 0.15)
        assert not action.isChecked()
        assert window.config.get("capture_protection") is False
        assert session.frame.capture_protection is False
        assert '"capture_protection": false' in window.config.path.read_text(encoding="utf-8")

        # Pages created while protection is off inherit the disabled state.
        second = window._add_live_session(
            image, _live_metadata(qapp.primaryScreen(), [600, 300, 520, 96], "b")
        )
        window._live_timer.stop()
        assert second.frame is not None and second.frame.capture_protection is False
        assert _wait_until(qapp, lambda: second.last_result is not None and not second.busy)

        # Turning it back on applies to every existing frame again.
        action.trigger()
        _spin(qapp, 0.15)
        assert action.isChecked()
        assert window.config.get("capture_protection") is True
        assert session.frame.capture_protection is True
        assert second.frame.capture_protection is True

        # A config reload (for example after editing while focus was elsewhere)
        # is reflected in the menu action and applied to live frames.
        window.config.set("capture_protection", False)
        window._refresh_external_state()
        assert not action.isChecked()
        assert session.frame.capture_protection is False
        assert second.frame.capture_protection is False
    finally:
        for live in list(window._live_sessions):
            window._end_live_session(live, restore_focus=False)
        window.close()
        _spin(qapp, 0.2)
