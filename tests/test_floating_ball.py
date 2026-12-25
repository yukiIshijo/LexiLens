from __future__ import annotations

import time
from types import SimpleNamespace


def _spin(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def test_floating_ball_is_small_translucent_and_snaps_to_each_edge(qapp):
    from PySide6.QtCore import Qt

    from lexilens.floating_ball import BALL_SIZE, PEEK_SIZE, FloatingBall

    ball = FloatingBall(SimpleNamespace())
    ball.show()
    _spin(qapp, 0.1)
    try:
        screen = qapp.primaryScreen()
        available = screen.availableGeometry()
        assert BALL_SIZE <= 60
        assert PEEK_SIZE < BALL_SIZE
        assert ball.width() == BALL_SIZE and ball.height() == BALL_SIZE
        assert ball.testAttribute(Qt.WA_TranslucentBackground)
        assert bool(ball.windowFlags() & Qt.WindowStaysOnTopHint)
        assert bool(ball.windowFlags() & Qt.FramelessWindowHint)
        # Rendered ball is translucent (pixels have partial alpha, not opaque).
        image = ball.grab().toImage()
        center_alpha = image.pixelColor(ball.width() // 2, ball.height() // 2).alpha()
        assert 0 < center_alpha < 255

        for edge in ("left", "right"):
            ball.dock_to_edge(edge, collapsed=True, screen=screen, axis=available.top() + 120)
            assert ball.dock_edge == edge and ball.expanded is False
            visible = ball.frameGeometry().intersected(available)
            assert (visible.width(), visible.height()) == (PEEK_SIZE, BALL_SIZE)
            assert visible.top() == available.top() + 120
            if edge == "left":
                assert ball.x() == available.left() - (BALL_SIZE - PEEK_SIZE)
            else:
                assert ball.x() == available.right() - PEEK_SIZE + 1

            ball.expand()
            assert ball.expanded is True
            visible = ball.frameGeometry().intersected(available)
            assert (visible.width(), visible.height()) == (BALL_SIZE, BALL_SIZE)
            if edge == "left":
                assert ball.x() == available.left()
            else:
                assert ball.x() == available.right() - BALL_SIZE + 1

            ball.collapse()
            assert ball.expanded is False
            assert ball.frameGeometry().intersected(available).width() == PEEK_SIZE

        for edge in ("top", "bottom"):
            ball.dock_to_edge(edge, collapsed=True, screen=screen, axis=available.left() + 100)
            visible = ball.frameGeometry().intersected(available)
            assert (visible.width(), visible.height()) == (BALL_SIZE, PEEK_SIZE)
            assert visible.left() == available.left() + 100
            if edge == "top":
                assert ball.y() == available.top() - (BALL_SIZE - PEEK_SIZE)
            else:
                assert ball.y() == available.bottom() - PEEK_SIZE + 1
            ball.expand()
            assert ball.frameGeometry().intersected(available).height() == BALL_SIZE
            ball.collapse()
            assert ball.frameGeometry().intersected(available).height() == PEEK_SIZE

        # After a free drag, the ball snaps to the closest edge and hides to a peek.
        ball.dock_edge = None
        ball.move(available.right() - BALL_SIZE - 8, available.top() + 160)
        ball.snap_to_edge(ball.frameGeometry().center())
        assert ball.dock_edge == "right" and ball.expanded is False
        assert ball.frameGeometry().intersected(available).width() == PEEK_SIZE

        ball.move(available.left() + 200, available.top() + 4)
        ball.snap_to_edge(ball.frameGeometry().center())
        assert ball.dock_edge == "top" and ball.expanded is False
        assert ball.frameGeometry().intersected(available).height() == PEEK_SIZE
    finally:
        ball.close()
        _spin(qapp, 0.05)


def test_floating_ball_menu_calls_existing_window_functions(qapp, app_home):
    from lexilens.ocr_window import OcrWindow

    window = OcrWindow()
    try:
        ball = window.floating_ball
        menu = ball.build_menu()
        actions = [action for action in menu.actions() if not action.isSeparator()]
        texts = [action.text() for action in actions]
        for expected in (
            "实时选区翻译", "多框翻译", "单次截屏", "打开图片…",
            "字幕字体…", "字体颜色…", "增大字幕字号", "减小字幕字号",
            "字幕背景颜色…", "选区框颜色…", "恢复默认外观",
            "最近取词…", "显示主窗口",
        ):
            assert expected in texts
        by_text = {action.text(): action for action in actions}
        # Menu entries reuse the original QActions instead of duplicating logic.
        assert by_text["实时选区翻译"] is window.action_live
        assert by_text["多框翻译"] is window.action_multi
        assert by_text["单次截屏"] is window.action_capture
        assert by_text["打开图片…"] is window.action_open_image
        assert by_text["字幕字体…"] is window.action_font_dialog
        assert by_text["增大字幕字号"] is window.action_font_larger
        assert by_text["减小字幕字号"] is window.action_font_smaller
        assert by_text["恢复默认外观"] is window.action_reset_appearance
        assert by_text["最近取词…"] is window.action_recent
        menu.deleteLater()

        calls: list[str] = []
        window._choose_subtitle_font_color = lambda: calls.append("font-color")
        window._choose_subtitle_color = lambda: calls.append("bg-color")
        window._choose_frame_color = lambda: calls.append("frame-color")
        window._show_main_window = lambda: calls.append("show-main")
        menu2 = ball.build_menu()
        by_text2 = {
            action.text(): action for action in menu2.actions() if not action.isSeparator()
        }
        by_text2["字体颜色…"].trigger()
        by_text2["字幕背景颜色…"].trigger()
        by_text2["选区框颜色…"].trigger()
        by_text2["显示主窗口"].trigger()
        assert calls == ["font-color", "bg-color", "frame-color", "show-main"]
        menu2.deleteLater()
    finally:
        window.close()


def test_ocr_window_shows_floating_ball_and_hides_it_during_capture(
    qapp, app_home, monkeypatch
):
    import lexilens.ocr_window as ocr_module
    from lexilens.ocr_window import OcrWindow

    window = OcrWindow()
    window.resize(1320, 850)
    window.show()
    _spin(qapp, 0.2)
    try:
        ball = window.floating_ball
        assert ball is not None and ball.isVisible()
        assert ball.dock_edge == "right" and ball.expanded is False
        available = qapp.primaryScreen().availableGeometry()
        assert ball.frameGeometry().intersected(available).width() == ball.peek_size

        # Capture protection setting applies to the ball as well.
        window._on_capture_protection_toggled(False)
        _spin(qapp, 0.05)
        assert ball._capture_protection is False
        window._on_capture_protection_toggled(True)
        _spin(qapp, 0.05)
        assert ball._capture_protection is True

        # The ball hides while the region-selection overlay is active and
        # returns collapsed to its edge afterwards.
        monkeypatch.setattr(ocr_module.QTimer, "singleShot", staticmethod(lambda *a, **k: None))
        window._begin_capture("live")
        _spin(qapp, 0.05)
        assert not ball.isVisible()
        window._on_region_cancelled()
        _spin(qapp, 0.1)
        assert ball.isVisible()
        assert ball.dock_edge == "right" and ball.expanded is False
        assert ball.frameGeometry().intersected(available).width() == ball.peek_size
    finally:
        window.close()
        _spin(qapp, 0.1)
