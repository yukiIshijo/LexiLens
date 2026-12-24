"""One shared, multi-page subtitle window with icon-only controls.

All live regions are pages of this single floating subtitle.  The page strip
appears when there is more than one page; page numbers match the on-screen
frame badges and the OCR window's page tabs.

The window is layered so the background colour/opacity is truly adjustable.
When it overlaps a watched region, the OCR window briefly hides it only for
the duration of the screen grab to avoid self-recognition.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QRegion
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

from .ui.icons import icon

SUBTITLE_WIDTH = 560


def clamp_panel_point(point: QPoint, available: QRect, panel_size: QSize) -> QPoint:
    x = min(max(point.x(), available.left()), max(available.left(), available.right() - panel_size.width() + 1))
    y = min(max(point.y(), available.top()), max(available.top(), available.bottom() - panel_size.height() + 1))
    return QPoint(x, y)


def choose_panel_position(
    region: QRect,
    available: QRect,
    panel_size: QSize,
    gap: int = 14,
    occupied: list[QRect] | None = None,
) -> QPoint:
    """Place the subtitle beside the active region without covering it."""
    occupied = occupied or []
    w, h = panel_size.width(), panel_size.height()
    raw_candidates = [
        QPoint(region.right() + 1 + gap, region.top()),
        QPoint(region.right() + 1 + gap, region.bottom() + 1 - h),
        QPoint(region.left() - gap - w, region.top()),
        QPoint(region.left() - gap - w, region.bottom() + 1 - h),
        QPoint(region.left(), region.bottom() + 1 + gap),
        QPoint(region.right() + 1 - w, region.bottom() + 1 + gap),
        QPoint(region.left(), region.top() - gap - h),
        QPoint(region.right() + 1 - w, region.top() - gap - h),
        QPoint(available.left() + 8, available.top() + 8),
        QPoint(available.right() - w - 8, available.top() + 8),
        QPoint(available.left() + 8, available.bottom() - h - 8),
        QPoint(available.right() - w - 8, available.bottom() - h - 8),
    ]
    best_point: QPoint | None = None
    best_score = 10**15
    for raw in raw_candidates:
        point = clamp_panel_point(raw, available, panel_size)
        rect = QRect(point, panel_size)
        overlap = rect.intersected(region)
        overlap_area = max(0, overlap.width()) * max(0, overlap.height())
        occupied_area = 0
        for other in occupied:
            part = rect.intersected(other)
            occupied_area += max(0, part.width()) * max(0, part.height())
        score = overlap_area * 20 + occupied_area
        if score == 0:
            return point
        if score < best_score:
            best_point, best_score = point, score
    return best_point or clamp_panel_point(available.topLeft(), available, panel_size)


def _luminance(color: QColor) -> float:
    def linear(value: int) -> float:
        channel = value / 255.0
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(color.red()) + 0.7152 * linear(color.green()) + 0.0722 * linear(color.blue())


def _blend(first: QColor, second: QColor, ratio: float) -> QColor:
    return QColor(
        int(round(first.red() * ratio + second.red() * (1 - ratio))),
        int(round(first.green() * ratio + second.green() * (1 - ratio))),
        int(round(first.blue() * ratio + second.blue() * (1 - ratio))),
    )


def _rgba(color: QColor, alpha: int) -> str:
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {int(alpha)})"


def _icon_button(name: str, tooltip: str, *, checkable: bool = False, close: bool = False) -> QPushButton:
    widget = QPushButton()
    widget.setProperty("kind", "liveClose" if close else "liveIcon")
    widget.setProperty("glyph", name)
    widget.setIcon(icon(name))
    widget.setIconSize(QSize(17, 17))
    widget.setFixedSize(28, 26)
    widget.setCheckable(checkable)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setToolTip(tooltip)
    widget.setAccessibleName(tooltip)
    return widget


class LiveTranslationPanel(QWidget):
    """Shared floating subtitle window: page tabs + icon toolbar + result."""

    pageSelected = Signal(int)
    pauseRequested = Signal(int)
    stopRequested = Signal(int)
    refreshRequested = Signal(int)
    retryRequested = Signal(int)
    copyRequested = Signal(int)
    pinToggled = Signal(bool)
    sizeChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(None)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("译镜 · 实时字幕页")
        self.setFixedWidth(SUBTITLE_WIDTH)

        self._drag_offset: QPoint | None = None
        self._state = "working"
        self._paused = False
        self._has_error = False
        self._retryable = False
        self._index = 1
        self._pages: list[dict] = []
        self._page_numbers: list[int] = []
        self._page_buttons: dict[int, QPushButton] = {}
        self._mode_label = ""
        self._source_text = ""
        self._source_display = ""
        self._status_text = "监听中 · 等待文字变化"
        self._bg_color = QColor("#0C2228")
        self._bg_opacity = 96
        self._fg_color = QColor("#FFF8EC")
        self._dim_color = QColor("#8FA9AD")
        self.allow_close = False
        self.pinned = False
        self.user_moved = False
        self._resizing = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.card = QFrame()
        self.card.setObjectName("LivePanel")
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(12, 6, 12, 9)
        layout.setSpacing(3)

        self.page_bar = QWidget()
        self.page_bar.setObjectName("LivePageBar")
        self.page_layout = QHBoxLayout(self.page_bar)
        self.page_layout.setContentsMargins(0, 0, 0, 2)
        self.page_layout.setSpacing(4)
        self.page_layout.addStretch(1)
        self.page_bar.hide()
        layout.addWidget(self.page_bar)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(2)
        self.grip = QLabel()
        self.grip.setFixedSize(22, 24)
        self.grip.setAlignment(Qt.AlignCenter)
        self.grip.setCursor(Qt.SizeAllCursor)
        self.grip.setToolTip("按住顶部拖动字幕；其它位置可点击穿透")
        toolbar.addWidget(self.grip)
        self.index_badge = QLabel("1")
        self.index_badge.setObjectName("LiveIndex")
        self.index_badge.setProperty("liveState", self._state)
        self.index_badge.setAlignment(Qt.AlignCenter)
        self.index_badge.setFixedSize(23, 23)
        toolbar.addWidget(self.index_badge)
        spacer = QWidget()
        spacer.setFixedHeight(24)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        toolbar.addWidget(spacer, 1)

        self.pin_button = _icon_button("pin", "固定字幕位置", checkable=True)
        self.pin_button.toggled.connect(self._on_pin_toggled)
        toolbar.addWidget(self.pin_button)
        self.pause_button = _icon_button("pause", "暂停这个字幕")
        self.pause_button.clicked.connect(lambda: self.pauseRequested.emit(self._index))
        toolbar.addWidget(self.pause_button)
        self.refresh_button = _icon_button("refresh", "立即刷新识别和翻译")
        self.refresh_button.clicked.connect(self._on_refresh_clicked)
        toolbar.addWidget(self.refresh_button)
        self.copy_button = _icon_button("copy", "复制译文")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(lambda: self.copyRequested.emit(self._index))
        toolbar.addWidget(self.copy_button)
        self.stop_button = _icon_button("close", "停止当前页面并关闭它的翻译", close=True)
        self.stop_button.clicked.connect(lambda: self.stopRequested.emit(self._index))
        toolbar.addWidget(self.stop_button)
        layout.addLayout(toolbar)

        self.result_browser = QTextBrowser()
        self.result_browser.setObjectName("liveResult")
        self.result_browser.setFrameShape(QFrame.NoFrame)
        self.result_browser.setOpenExternalLinks(False)
        self.result_browser.setPlaceholderText("译文会出现在这里")
        self.result_browser.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.result_browser.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.result_browser.document().setDocumentMargin(0)
        self.result_browser.setFixedHeight(34)
        self.result_browser.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(self.result_browser)

        self._refresh_theme()
        self._resize_to_content()

    # --------------------------------------------------------------- pages

    @property
    def state(self) -> str:
        return self._state

    def set_pages(self, pages: list[dict]) -> None:
        """Set the page strip.  Each page dict has number, tooltip and state."""
        self._pages = [dict(page) for page in pages]
        numbers = [int(page["number"]) for page in self._pages]
        if numbers != self._page_numbers:
            while self.page_layout.count():
                item = self.page_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            self._page_buttons = {}
            for page in self._pages:
                number = int(page["number"])
                chip = QPushButton(str(number))
                chip.setObjectName("LivePageTab")
                chip.setCheckable(True)
                chip.setFixedSize(28, 24)
                chip.setCursor(Qt.PointingHandCursor)
                chip.setFocusPolicy(Qt.NoFocus)
                chip.clicked.connect(lambda checked=False, n=number: self.pageSelected.emit(n))
                self._page_buttons[number] = chip
                self.page_layout.addWidget(chip)
            self.page_layout.addStretch(1)
            self._page_numbers = numbers
        self.page_bar.setVisible(len(numbers) > 1)
        for page in self._pages:
            number = int(page["number"])
            chip = self._page_buttons.get(number)
            if chip is None:
                continue
            chip.setChecked(number == self._index)
            chip.setToolTip(str(page.get("tooltip") or f"切换到页面 {number}"))
            chip.setAccessibleName(f"页面 {number}")
            chip.setProperty("pageState", str(page.get("state") or "listening"))
            chip.style().unpolish(chip)
            chip.style().polish(chip)
        self._refresh_page_chip_styles()
        self._resize_to_content()

    def set_active_page(self, number: int) -> None:
        self._index = int(number)
        if self.index_badge.text() != str(self._index):
            self.index_badge.setText(str(self._index))
        for page_number, chip in self._page_buttons.items():
            chip.setChecked(page_number == self._index)
        self._refresh_page_chip_styles()

    def _refresh_page_chip_styles(self) -> None:
        fg = self._fg_color
        bg = self._bg_color
        for number, chip in self._page_buttons.items():
            if number == self._index:
                chip.setStyleSheet(
                    "QPushButton#LivePageTab {"
                    f"background: {fg.name()}; color: {bg.name()}; border: 1px solid {fg.name()};"
                    " border-radius: 8px; font-size: 12px; font-weight: 700; padding: 0px; }"
                )
            else:
                chip.setStyleSheet(
                    "QPushButton#LivePageTab {"
                    f"background: transparent; color: {fg.name()}; border: 1px solid {_rgba(fg, 70)};"
                    " border-radius: 8px; font-size: 12px; font-weight: 600; padding: 0px; }"
                    "QPushButton#LivePageTab:hover {"
                    f"background: {_rgba(fg, 28)}; }}"
                )

    # --------------------------------------------------------------- theme

    def set_background(self, color, opacity: int) -> None:
        parsed = QColor(color)
        if not parsed.isValid():
            return
        self._bg_color = parsed
        self._bg_opacity = max(15, min(100, int(opacity)))
        if _luminance(parsed) > 0.55:
            self._fg_color = QColor("#102D34")
        else:
            self._fg_color = QColor("#FFF8EC")
        self._dim_color = _blend(self._fg_color, parsed, 0.58)
        self._refresh_theme()

    def _refresh_theme(self) -> None:
        fg = self._fg_color
        bg = self._bg_color
        dim = self._dim_color
        alpha = int(round(255 * self._bg_opacity / 100.0))
        border = _blend(fg, bg, 0.38)
        self.card.setStyleSheet(
            "QFrame#LivePanel {"
            f"background: {_rgba(bg, alpha)}; border: 1px solid {border.name()}; border-radius: 14px; }}"
        )
        self.result_browser.setStyleSheet(
            "QTextBrowser#liveResult {"
            " background: transparent; border: none; padding: 0px;"
            f" color: {fg.name()}; font-family: 'Segoe UI', 'Microsoft YaHei UI', 'Yu Gothic UI';"
            " font-size: 26px; font-weight: 600;"
            f" selection-background-color: {_rgba(fg, 85)}; selection-color: {bg.name()}; }}"
        )
        self.index_badge.setStyleSheet(
            "QLabel#LiveIndex {"
            f" background: {fg.name()}; color: {bg.name()};"
            " border: 1px solid rgba(255, 255, 255, 70); border-radius: 11px;"
            " font-size: 11px; font-weight: 700; }"
            "QLabel#LiveIndex[liveState=\"paused\"] { background: #D7A142; color: #1D1B14; }"
            "QLabel#LiveIndex[liveState=\"changed\"] { background: #D7A142; color: #1D1B14; }"
            "QLabel#LiveIndex[liveState=\"working\"] { background: #58A8C5; color: #071E24; }"
            "QLabel#LiveIndex[liveState=\"error\"] { background: #D75448; color: #FFF8EC; }"
            "QLabel#LiveIndex[liveState=\"flash\"] { background: #2BA986; color: #071E24; }"
        )
        # Qt's icon painter uses fixed colours, so repaint icons for this theme.
        for button in (
            self.pin_button, self.pause_button, self.refresh_button,
            self.copy_button, self.stop_button,
        ):
            glyph = button.property("glyph") or "copy"
            if button is self.pause_button:
                glyph = "play" if self._paused else "pause"
            button.setIcon(icon(str(glyph), color=fg.name(), disabled_color=dim.name()))
        self.grip.setPixmap(icon("grip", color=fg.name()).pixmap(QSize(18, 20)))
        self._refresh_page_chip_styles()
        self._refresh_button_styles()
        self._apply_badge_state()

    def _refresh_button_styles(self) -> None:
        fg = self._fg_color
        bg = self._bg_color
        hover = _rgba(fg, 28)
        pressed = _rgba(fg, 48)
        border_dim = _rgba(fg, 60)
        self.card.setStyleSheet(
            self.card.styleSheet()
            + "QPushButton[kind=\"liveIcon\"] { background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 0px; }"
            f"QPushButton[kind=\"liveIcon\"]:hover {{ background: {hover}; }}"
            f"QPushButton[kind=\"liveIcon\"]:pressed {{ background: {pressed}; }}"
            f"QPushButton[kind=\"liveIcon\"]:checked {{ background: {hover}; border: 1px solid #F1B55F; }}"
            f"QPushButton[kind=\"liveClose\"] {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 0px; }}"
            f"QPushButton[kind=\"liveClose\"]:hover {{ background: #B54539; }}"
            f"QPushButton[kind=\"liveClose\"]:pressed {{ background: #963A31; }}"
        )

    def _apply_badge_state(self) -> None:
        self.index_badge.setProperty("liveState", self._state)
        self.index_badge.style().unpolish(self.index_badge)
        self.index_badge.style().polish(self.index_badge)
        self._update_badge_tooltip()

    # --------------------------------------------------------------- view

    def render_page(self, view: dict) -> None:
        """Render the owner's active-page snapshot (no session objects here)."""
        self._index = int(view.get("index", self._index))
        self._state = str(view.get("state") or "listening")
        self._status_text = str(view.get("status_text") or "")
        self._mode_label = str(view.get("mode_label") or "")
        self._source_text = str(view.get("source_text") or "")
        self._source_display = str(view.get("source_display") or "")
        self._paused = bool(view.get("paused"))
        self._retryable = bool(view.get("error_retryable"))
        self._has_error = self._retryable
        if self.index_badge.text() != str(self._index):
            self.index_badge.setText(str(self._index))
        display = str(view.get("display_text") or "")
        if self.result_browser.toPlainText() != display:
            self.result_browser.setPlainText(display)
        self.copy_button.setEnabled(bool(view.get("copy_enabled")))
        refresh_tip = "重试翻译这段文字" if self._retryable else "立即刷新识别和翻译"
        self.refresh_button.setToolTip(refresh_tip)
        self.refresh_button.setAccessibleName(refresh_tip)
        pause_tip = "继续这个字幕页" if self._paused else "暂停这个字幕页"
        self.pause_button.setToolTip(pause_tip)
        self.pause_button.setAccessibleName(pause_tip)
        self.pause_button.setIcon(
            icon("play" if self._paused else "pause", color=self._fg_color.name(), disabled_color=self._dim_color.name())
        )
        stop_tip = f"停止页面 {self._index} 并移除它的选区"
        self.stop_button.setToolTip(stop_tip)
        self.stop_button.setAccessibleName(stop_tip)
        for number, chip in self._page_buttons.items():
            chip.setChecked(number == self._index)
        self._refresh_page_chip_styles()
        self._apply_badge_state()
        self._resize_to_content()

    def _update_badge_tooltip(self) -> None:
        source = f" · {self._source_text}" if self._source_text else ""
        mode = f" · {self._mode_label}" if self._mode_label else ""
        self.index_badge.setToolTip(
            f"字幕页 {self._index}{mode}{source}\n{self._status_text}"
        )

    def flash_status(self, status_text: str, milliseconds: int = 1500) -> None:
        self._status_text = status_text
        self.index_badge.setProperty("liveState", "flash")
        self.index_badge.style().unpolish(self.index_badge)
        self.index_badge.style().polish(self.index_badge)
        self._update_badge_tooltip()
        QTimer.singleShot(milliseconds, self._restore_after_flash)

    def _restore_after_flash(self) -> None:
        self.index_badge.setProperty("liveState", self._state)
        self.index_badge.style().unpolish(self.index_badge)
        self.index_badge.style().polish(self.index_badge)

    # --------------------------------------------------------------- sizing

    def _document_width(self) -> int:
        return SUBTITLE_WIDTH - 12 - 24 - 16

    def _resize_to_content(self) -> None:
        if self._resizing:
            return
        self._resizing = True
        try:
            document = self.result_browser.document()
            document.setTextWidth(self._document_width())
            desired = int(document.size().height()) + 2
            height = max(34, min(250, desired))
            if self.result_browser.height() != height:
                self.result_browser.setFixedHeight(height)
            self.layout().activate()
            self.adjustSize()
            self.sizeChanged.emit()
        finally:
            self._resizing = False

    # --------------------------------------------------------------- window

    def mousePressEvent(self, event) -> None:  # noqa: N802
        zone = 72 if self.page_bar.isVisible() else 42
        if event.button() == Qt.LeftButton and not self.pinned and event.position().y() <= zone:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and not self.pinned and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self.user_moved = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _on_refresh_clicked(self) -> None:
        if self._retryable:
            self.retryRequested.emit(self._index)
        else:
            self.refreshRequested.emit(self._index)

    def _on_pin_toggled(self, checked: bool) -> None:
        self.pinned = bool(checked)
        tip = "取消固定，允许拖动字幕" if checked else "固定字幕位置"
        self.pin_button.setToolTip(tip)
        self.pin_button.setAccessibleName(tip)
        if checked:
            self._drag_offset = None
        self.pinToggled.emit(self.pinned)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.allow_close:
            event.ignore()
            if self._page_numbers:
                self.stopRequested.emit(self._index)
            return
        event.accept()
