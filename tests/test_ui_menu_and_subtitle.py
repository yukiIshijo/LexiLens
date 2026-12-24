from __future__ import annotations

import time
from types import SimpleNamespace


def _spin(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def _find_action(window, *path: str):
    """Find a QAction by menu/submenu titles and action text."""
    actions = list(window.menuBar().actions())
    target = None
    for title in path[:-1]:
        target = next((a for a in actions if a.text() == title and a.menu() is not None), None)
        if target is None:
            return None
        actions = list(target.menu().actions())
    return next((a for a in actions if a.text() == path[-1]), None)


def _menu_titles(window) -> list[str]:
    return [action.text() for action in window.menuBar().actions()]


def test_translator_window_has_categorized_menus_without_toolbar(qapp, app_home):
    from PySide6.QtWidgets import QToolBar

    from lexilens.translator_window import (
        PAGE_DICTIONARIES, PAGE_HISTORY, PAGE_SETTINGS, PAGE_TRANSLATE, TranslatorWindow,
    )

    window = TranslatorWindow()
    window.resize(1250, 820)
    window.show()
    _spin(qapp, 0.15)
    try:
        assert _menu_titles(window) == ["文件", "编辑", "翻译", "词典", "记录", "视图", "设置", "帮助"]
        # Only the first row (menu bar) remains; the second-row toolbar is gone.
        assert window.findChildren(QToolBar) == []
        assert not hasattr(window, "main_toolbar")

        # Existing functions are reachable from categorized menus.
        for menu, action in (
            ("编辑", "清空原文"), ("编辑", "复制译文"), ("翻译", "开始翻译"),
            ("词典", "新建词典…"), ("词典", "导入词典…"), ("词典", "下载 CSV 模板"),
            ("记录", "清空翻译记录"), ("设置", "测试 DeepSeek 连接"), ("帮助", "关于译镜"),
            ("视图", "翻译工作台"), ("文件", "打开数据目录"),
        ):
            assert _find_action(window, menu, action) is not None
        assert _find_action(window, "翻译", "翻译模式", "本地词典") is not None

        # Mode submenu stays in sync with the segmented control and config.
        window.mode_actions["dictionary"].trigger()
        _spin(qapp, 0.05)
        assert window.mode_switch.value() == "dictionary"
        assert window.config.get("translate_mode") == "dictionary"
        assert window.mode_actions["dictionary"].isChecked()

        window.action_page_dictionaries.trigger()
        _spin(qapp, 0.05)
        assert window.stack.currentIndex() == PAGE_DICTIONARIES
        window.action_page_history.trigger()
        _spin(qapp, 0.05)
        assert window.stack.currentIndex() == PAGE_HISTORY
        window.action_page_settings.trigger()
        _spin(qapp, 0.05)
        assert window.stack.currentIndex() == PAGE_SETTINGS
        window.action_page_translate.trigger()
        _spin(qapp, 0.05)
        assert window.stack.currentIndex() == PAGE_TRANSLATE

        # Edit actions act on the same widgets as the page controls.
        window.source_edit.setPlainText("Hello")
        window.action_clear_input.trigger()
        assert window.source_edit.toPlainText() == ""
        assert window.action_copy_result.isEnabled() is False
    finally:
        window.close()
        _spin(qapp, 0.1)


def test_ocr_window_menus_sidebar_and_recent_dialog(qapp, app_home):
    from PySide6.QtWidgets import QLabel, QListWidget, QPushButton, QToolBar

    from lexilens.ocr_window import OcrWindow

    window = OcrWindow()
    window.resize(1320, 850)
    window.show()
    _spin(qapp, 0.2)
    try:
        assert _menu_titles(window) == ["文件", "实时翻译", "外观", "视图", "设置", "帮助"]
        # Only the first row (menu bar) remains; the second-row toolbar is gone.
        assert window.findChildren(QToolBar) == []
        assert not hasattr(window, "main_toolbar")

        # 1.4.0-style sidebar is restored up to "截图录屏保护"; the block
        # between it and the bottom "实时监听" footer stays removed.
        sidebar = window._sidebar
        assert sidebar is not None
        for widget in (
            window.live_btn, window.multi_btn, window.capture_btn, window.open_image_btn,
            window.lang_combo, window.auto_button, window.capture_protection_btn, window.hotkey_hint,
        ):
            assert sidebar.isAncestorOf(widget)
        assert window.live_btn.text() == "实时选区翻译"
        assert window.multi_btn.text() == "多框翻译"
        assert window.capture_btn.text() == "单次截屏"
        assert window.open_image_btn.text() == "打开图片…"
        assert window.auto_button.text() == "识别后自动翻译：开"
        assert window.capture_protection_btn.text() == "截图录屏保护：开"
        assert sidebar.findChildren(QListWidget) == []
        sidebar_texts = " ".join(label.text() for label in sidebar.findChildren(QLabel))
        assert "最近取词" not in sidebar_texts
        assert "实时监听 · 本地 OCR 离线" in sidebar_texts
        sidebar_buttons = [b.text() for b in sidebar.findChildren(QPushButton)]
        assert "打开翻译器" not in sidebar_buttons

        # Font family / size / colour moved out of the second appearance row
        # and into Settings → 字幕字体…; the dialog stays hidden until opened.
        assert not window.font_dialog.isVisible()
        assert window.font_dialog.isAncestorOf(window.subtitle_font_combo)
        assert window.font_dialog.isAncestorOf(window.subtitle_font_size_spin)
        assert window.font_dialog.isAncestorOf(window.subtitle_font_color_btn)
        assert not window.isAncestorOf(window.subtitle_font_combo)
        assert not window.isAncestorOf(window.subtitle_font_size_spin)
        assert _find_action(window, "设置", "字幕字体…") is window.action_font_dialog
        assert _find_action(window, "设置", "增大字幕字号") is window.action_font_larger
        assert _find_action(window, "设置", "减小字幕字号") is window.action_font_smaller
        assert _find_action(window, "外观", "恢复默认外观") is window.action_reset_appearance
        window.action_font_dialog.trigger()
        _spin(qapp, 0.1)
        assert window.font_dialog.isVisible()
        window.font_dialog.close()
        _spin(qapp, 0.05)

        # Engine and OCR language submenus stay in sync with config/sidebar.
        window.engine_actions["neural"].trigger()
        _spin(qapp, 0.05)
        assert window._ocr_mode() == "neural"
        assert window.config.get("ocr_mode") == "neural"
        assert window.engine_actions["neural"].isChecked()
        window.language_actions["ja"].trigger()
        _spin(qapp, 0.05)
        assert window.config.get("ocr_lang") == "ja"
        assert window.language_actions["ja"].isChecked()
        assert window.lang_combo.currentData() == "ja"
        # Changing the sidebar language combo updates the menu check mark.
        window.lang_combo.setCurrentIndex(window.lang_combo.findData("en"))
        _spin(qapp, 0.05)
        assert window.config.get("ocr_lang") == "en"
        assert window.language_actions["en"].isChecked()

        # Sidebar toggles and checkable menu actions stay in sync.
        before_auto = bool(window.config.get("ocr_auto_translate", True))
        window.action_auto_translate.trigger()
        _spin(qapp, 0.05)
        assert window.action_auto_translate.isChecked() is (not before_auto)
        assert window.auto_button.isChecked() is (not before_auto)
        assert window.config.get("ocr_auto_translate") is (not before_auto)
        window.auto_button.click()
        _spin(qapp, 0.05)
        assert window.auto_button.isChecked() is before_auto
        assert window.action_auto_translate.isChecked() is before_auto
        assert window.config.get("ocr_auto_translate") is before_auto

        before_protect = bool(window.config.get("capture_protection", True))
        window.action_capture_protection.trigger()
        _spin(qapp, 0.05)
        assert window.action_capture_protection.isChecked() is (not before_protect)
        assert window.capture_protection_btn.isChecked() is (not before_protect)
        assert window.config.get("capture_protection") is (not before_protect)
        window.capture_protection_btn.click()
        _spin(qapp, 0.05)
        assert window.capture_protection_btn.isChecked() is before_protect
        assert window.action_capture_protection.isChecked() is before_protect
        assert window.config.get("capture_protection") is before_protect

        # Recent lookups open in their own dialog from the View menu.
        item = window.history.append(
            source_text="こんにちは",
            translated_text="你好",
            source_lang="ja",
            mode="neural",
            origin="ocr",
        )
        window._refresh_history_list()
        window.action_recent.trigger()
        _spin(qapp, 0.1)
        dialog = window.recent_dialog
        assert dialog is not None and dialog.isVisible()
        assert dialog.list_widget.count() == 1
        assert dialog.list_widget.item(0).data(0x0100) == item.id  # Qt.UserRole (0x0100)
        dialog.list_widget.itemClicked.emit(dialog.list_widget.item(0))
        _spin(qapp, 0.1)
        assert not dialog.isVisible()
        assert window.ocr_edit.toPlainText() == "こんにちは"
        assert window.translation_text.toPlainText() == "你好"
        assert window._current_history_id == item.id
    finally:
        window.close()
        _spin(qapp, 0.2)


def test_subtitle_panel_resize_and_font_customization(qapp):
    from PySide6.QtCore import QPoint

    from lexilens.live_panel import (
        MIN_PANEL_HEIGHT, MIN_PANEL_WIDTH, SUBTITLE_WIDTH, LiveTranslationPanel,
    )

    panel = LiveTranslationPanel()
    panel.show()
    _spin(qapp, 0.1)
    try:
        assert panel.width() == SUBTITLE_WIDTH
        assert panel.minimumWidth() == MIN_PANEL_WIDTH and panel.minimumHeight() == MIN_PANEL_HEIGHT
        assert panel.height() >= MIN_PANEL_HEIGHT
        style = panel.result_browser.styleSheet()
        assert "font-size: 26px;" in style
        assert "'Segoe UI', 'Microsoft YaHei UI', 'Yu Gothic UI'" in style
        assert panel._text_color.name() == panel._fg_color.name()

        # Edge/corner hit zones: corners and edges resize, the top bar and
        # centre stay available for dragging / text interaction.
        assert panel._resize_zone(QPoint(panel.width() - 2, panel.height() - 2)) == "se"
        assert panel._resize_zone(QPoint(2, 2)) == "nw"
        assert panel._resize_zone(QPoint(2, panel.height() // 2)) == "w"
        assert panel._resize_zone(QPoint(panel.width() - 2, panel.height() // 2)) == "e"
        assert panel._resize_zone(QPoint(panel.width() // 2, panel.height() - 2)) == "s"
        assert panel._resize_zone(QPoint(panel.width() // 2, 14)) == ""
        assert panel._resize_zone(QPoint(panel.width() // 2, panel.height() // 2)) == ""

        # Drag the bottom-right corner to grow the subtitle.
        before = panel.geometry()
        panel._begin_resize("se", before.bottomRight())
        panel._apply_resize_drag(before.bottomRight() + QPoint(90, 70))
        panel._end_resize()
        _spin(qapp, 0.05)
        assert panel.user_resized and panel.user_moved
        assert panel.width() == before.width() + 90
        assert panel.height() == before.height() + 70
        resized = panel.size()

        # Content changes no longer shrink a manually resized subtitle.
        panel.result_browser.setPlainText("短")
        panel._resize_to_content()
        assert panel.size() == resized
        panel.result_browser.setPlainText("这是一段很长很长的译文。" * 30)
        panel._resize_to_content()
        assert panel.size() == resized

        # Shrinking is clamped to the minimum usable size.
        corner = panel.geometry().bottomRight()
        panel._begin_resize("se", corner)
        panel._apply_resize_drag(corner + QPoint(-9999, -9999))
        panel._end_resize()
        assert panel.width() == MIN_PANEL_WIDTH
        assert panel.height() == MIN_PANEL_HEIGHT

        # Font size, colour and family apply live to the result text.
        panel.set_font(size=34, color="#FFCC00", family="Microsoft YaHei UI")
        _spin(qapp, 0.05)
        style = panel.result_browser.styleSheet()
        assert panel._font_size == 34 and panel._font_color.name() == "#ffcc00"
        assert panel._font_family == "Microsoft YaHei UI"
        assert panel._text_color.name() == "#ffcc00"
        assert "font-size: 34px;" in style
        assert "color: #ffcc00;" in style
        assert "'Microsoft YaHei UI', 'Segoe UI'" in style

        # Choosing a custom text colour overrides the automatic contrast.
        panel.set_background("#FFF2CC", 96)
        _spin(qapp, 0.05)
        assert panel._fg_color.name() == "#102d34"
        assert panel._text_color.name() == "#ffcc00"

        # Empty colour restores the automatic contrast colour; empty family
        # restores the default font stack.
        panel.set_font(size=20, color="", family="")
        _spin(qapp, 0.05)
        style = panel.result_browser.styleSheet()
        assert panel._font_color is None
        assert panel._text_color.name() == "#102d34"
        assert "font-size: 20px;" in style
        assert "color: #102d34;" in style
        assert "'Segoe UI', 'Microsoft YaHei UI', 'Yu Gothic UI'" in style
    finally:
        panel.close()
        _spin(qapp, 0.05)


def test_ocr_appearance_font_controls_apply_persist_and_reset(qapp, app_home, monkeypatch):
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import QColorDialog

    from lexilens.live_panel import LiveTranslationPanel
    from lexilens.ocr_window import OcrWindow

    window = OcrWindow()
    window.resize(1320, 850)
    window.show()
    _spin(qapp, 0.2)
    panel = LiveTranslationPanel()
    panel.show()
    fake_session = SimpleNamespace(panel=panel, frame=None)
    window._live_sessions.append(fake_session)
    try:
        window.subtitle_font_size_spin.setValue(34)
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_size") == 34
        assert panel._font_size == 34
        assert "font-size: 34px;" in panel.result_browser.styleSheet()
        assert '"subtitle_font_size": 34' in window.config.path.read_text(encoding="utf-8")

        # Menu actions step the same font-size setting and stay in sync.
        window.action_font_larger.trigger()
        _spin(qapp, 0.05)
        assert window.config.get("subtitle_font_size") == 36
        assert window.subtitle_font_size_spin.value() == 36
        assert panel._font_size == 36
        window.action_font_smaller.trigger()
        window.action_font_smaller.trigger()
        _spin(qapp, 0.05)
        assert window.config.get("subtitle_font_size") == 32

        monkeypatch.setattr(QColorDialog, "getColor", staticmethod(lambda *a, **k: QColor("#FFAA00")))
        window._choose_subtitle_font_color()
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_color") == "#ffaa00"
        assert panel._font_color.name() == "#ffaa00"
        assert panel._text_color.name() == "#ffaa00"
        assert "color: #ffaa00;" in panel.result_browser.styleSheet()
        assert window.subtitle_font_auto_btn.isEnabled()
        assert window.subtitle_font_color_swatch.toolTip() == "#FFAA00"

        window._on_subtitle_font_family_changed(QFont("Microsoft YaHei UI"))
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_family") == "Microsoft YaHei UI"
        assert panel._font_family == "Microsoft YaHei UI"
        assert "'Microsoft YaHei UI', 'Segoe UI'" in panel.result_browser.styleSheet()

        # "自动" restores the background-based contrast colour.
        window.subtitle_font_auto_btn.click()
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_font_color") == ""
        assert panel._font_color is None
        assert panel._text_color.name() == panel._fg_color.name()
        assert not window.subtitle_font_auto_btn.isEnabled()

        # Reset restores every appearance default and paints active panels.
        window._choose_subtitle_font_color()
        window._reset_appearance()
        _spin(qapp, 0.1)
        assert window.config.get("subtitle_bg_color") == "#0C2228"
        assert window.config.get("subtitle_bg_opacity") == 96
        assert window.config.get("frame_color") == "#F08A6C"
        assert window.config.get("subtitle_font_size") == 26
        assert window.config.get("subtitle_font_color") == ""
        assert window.config.get("subtitle_font_family") == ""
        assert window.subtitle_font_size_spin.value() == 26
        assert panel._bg_color.name() == "#0c2228"
        assert panel._bg_opacity == 96
        assert panel._font_size == 26
        assert panel._font_family == ""
        assert panel._text_color.name() == panel._fg_color.name()
    finally:
        window._live_sessions = []
        panel.close()
        window.close()
        _spin(qapp, 0.2)
