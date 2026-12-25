"""Semi-transparent floating ball for the OCR companion.

A small always-on-top ball that can be dragged anywhere and snapped to any
screen edge.  When docked it hides most of itself at the edge and slides out
on hover; clicking opens a compact menu whose entries call the OCR window's
existing actions/methods (no duplicated logic).
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from .region_frame import exclude_from_capture

BALL_SIZE = 52
PEEK_SIZE = 22
DOCK_EDGES = ("left", "right", "top", "bottom")


class FloatingBall(QWidget):
    """Small translucent floating ball with drag-to-edge auto-hide."""

    def __init__(self, owner) -> None:
        super().__init__(None)
        self.owner = owner
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(BALL_SIZE, BALL_SIZE)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("译镜悬浮球：点击打开菜单；按住拖到屏幕边缘自动吸附隐藏")
        self.setAccessibleName("译镜悬浮球")

        self.ball_size = BALL_SIZE
        self.peek_size = PEEK_SIZE
        self.dock_edge: str | None = None
        self.expanded = True
        self._dock_screen_name = ""
        self._dock_axis = 0
        self._flush_pos = QPoint()
        self._hidden_pos = QPoint()
        self._pressed = False
        self._dragging = False
        self._press_global = QPoint()
        self._drag_offset = QPoint()
        self._menu_open = False
        self._capture_protection = True
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.setInterval(180)
        self._collapse_timer.timeout.connect(self._maybe_collapse)

    # ------------------------------------------------------------- appearance

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(3.0, 3.0, self.width() - 6.0, self.height() - 6.0)
        # Soft translucent outer halo + dark glass body.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(8, 24, 29, 105))
        painter.drawEllipse(rect.adjusted(-1.0, -1.0, 1.0, 1.0))
        fill = QColor("#0C2228")
        fill.setAlpha(190)
        ring = QColor("#FFF8EC")
        ring.setAlpha(145)
        painter.setBrush(fill)
        painter.setPen(QPen(ring, 1.6))
        painter.drawEllipse(rect)
        # Small coral accent arc, matching the frame/subtitle palette.
        accent = QColor("#F08A6C")
        accent.setAlpha(230)
        painter.setPen(QPen(accent, 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(rect.adjusted(5.0, 5.0, -5.0, -5.0), 40 * 16, 110 * 16)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(21)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        text = QColor("#FFF8EC")
        text.setAlpha(238)
        painter.setPen(text)
        painter.drawText(self.rect(), Qt.AlignCenter, "译")
        painter.end()

    def set_capture_protection(self, enabled: bool) -> None:
        self._capture_protection = bool(enabled)
        exclude_from_capture(self, self._capture_protection)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_from_capture(self, self._capture_protection)

    # ---------------------------------------------------------------- screens

    def _screen_by_name(self, name: str):
        for screen in QGuiApplication.screens():
            if (screen.name() or "display") == name:
                return screen
        return None

    def _dock_screen(self):
        screen = self._screen_by_name(self._dock_screen_name)
        if screen is not None:
            return screen
        return (
            QGuiApplication.screenAt(self.frameGeometry().center())
            or QGuiApplication.primaryScreen()
        )

    @staticmethod
    def _clamp(value: float, low: int, high: int) -> int:
        if high < low:
            high = low
        return int(min(max(value, low), high))

    # ------------------------------------------------------------------ docking

    def dock_initially(self, screen=None) -> None:
        """Start as a half-hidden tab on the right screen edge."""
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        axis = available.top() + int(available.height() * 0.32)
        self.dock_to_edge("right", collapsed=True, screen=screen, axis=axis)

    def dock_to_edge(
        self,
        edge: str,
        *,
        collapsed: bool = True,
        screen=None,
        axis: int | None = None,
    ) -> None:
        if edge not in DOCK_EDGES:
            edge = "right"
        screen = screen or self._dock_screen()
        if screen is None:
            return
        self._dock_screen_name = screen.name() or "display"
        self.dock_edge = edge
        if axis is None:
            axis = self.y() if edge in ("left", "right") else self.x()
        self._dock_axis = int(axis)
        self._recompute_dock()
        self.expanded = not collapsed
        self.move(self._flush_pos if not collapsed else self._hidden_pos)
        self.update()

    def _recompute_dock(self) -> None:
        if self.dock_edge is None:
            return
        screen = self._dock_screen()
        if screen is None:
            return
        available = screen.availableGeometry()
        edge = self.dock_edge
        if edge in ("left", "right"):
            y = self._clamp(
                self._dock_axis, available.top(), available.bottom() - BALL_SIZE + 1
            )
            self._dock_axis = y
            flush_x = available.left() if edge == "left" else available.right() - BALL_SIZE + 1
            hidden_x = (
                available.left() - (BALL_SIZE - PEEK_SIZE)
                if edge == "left"
                else available.right() - PEEK_SIZE + 1
            )
            self._flush_pos = QPoint(flush_x, y)
            self._hidden_pos = QPoint(hidden_x, y)
        else:
            x = self._clamp(
                self._dock_axis, available.left(), available.right() - BALL_SIZE + 1
            )
            self._dock_axis = x
            flush_y = available.top() if edge == "top" else available.bottom() - BALL_SIZE + 1
            hidden_y = (
                available.top() - (BALL_SIZE - PEEK_SIZE)
                if edge == "top"
                else available.bottom() - PEEK_SIZE + 1
            )
            self._flush_pos = QPoint(x, flush_y)
            self._hidden_pos = QPoint(x, hidden_y)

    def expand(self) -> None:
        if self.dock_edge is None or self.expanded:
            return
        self._recompute_dock()
        self.move(self._flush_pos)
        self.expanded = True
        self.update()

    def collapse(self) -> None:
        if self.dock_edge is None or not self.expanded:
            return
        if self._menu_open or self._dragging:
            return
        self._recompute_dock()
        self.move(self._hidden_pos)
        self.expanded = False
        self.update()

    def _maybe_collapse(self) -> None:
        if self._menu_open or self._dragging or self._pressed:
            return
        if self.dock_edge is not None and self.expanded and not self.underMouse():
            self.collapse()

    def snap_to_edge(self, global_pos: QPoint | None = None) -> None:
        """Snap to whichever screen edge is closest and collapse to a peek."""
        point = global_pos if global_pos is not None else self.frameGeometry().center()
        screen = QGuiApplication.screenAt(point) or self._dock_screen()
        if screen is None:
            return
        available = screen.availableGeometry()
        rect = self.frameGeometry()
        center = rect.center()
        distances = {
            "left": abs(center.x() - available.left()),
            "right": abs(available.right() - center.x()),
            "top": abs(center.y() - available.top()),
            "bottom": abs(available.bottom() - center.y()),
        }
        edge = min(distances, key=lambda key: distances[key])
        axis = rect.y() if edge in ("left", "right") else rect.x()
        self.dock_to_edge(edge, collapsed=True, screen=screen, axis=axis)

    # --------------------------------------------------------------- hovering

    def enterEvent(self, event) -> None:  # noqa: N802
        self._collapse_timer.stop()
        if self.dock_edge is not None and not self.expanded:
            self.expand()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if (
            self.dock_edge is not None
            and self.expanded
            and not self._menu_open
            and not self._dragging
            and not self._pressed
        ):
            self._collapse_timer.start()
        super().leaveEvent(event)

    # ------------------------------------------------------------------ mouse

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self._collapse_timer.stop()
        self._pressed = True
        self._dragging = False
        self._press_global = event.globalPosition().toPoint()
        if self.dock_edge is not None and not self.expanded:
            self.expand()
        self._drag_offset = self._press_global - self.frameGeometry().topLeft()
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._pressed or not (event.buttons() & Qt.LeftButton):
            super().mouseMoveEvent(event)
            return
        current = event.globalPosition().toPoint()
        if not self._dragging:
            distance = (current - self._press_global).manhattanLength()
            if distance >= QApplication.startDragDistance():
                self._dragging = True
                self.dock_edge = None
                self.expanded = True
                self._collapse_timer.stop()
                self.setCursor(Qt.ClosedHandCursor)
        if self._dragging:
            self.move(current - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton or not self._pressed:
            super().mouseReleaseEvent(event)
            return
        was_dragging = self._dragging
        self._pressed = False
        self._dragging = False
        self.setCursor(Qt.PointingHandCursor)
        if was_dragging:
            self.snap_to_edge(event.globalPosition().toPoint())
        else:
            self.open_menu()
        event.accept()

    # ------------------------------------------------------------------- menu

    def build_menu(self) -> QMenu:
        """Build the popup using the owner's existing actions/methods."""
        menu = QMenu(self)
        owner = self.owner
        for name in ("action_live", "action_multi", "action_capture", "action_open_image"):
            action = getattr(owner, name, None)
            if action is not None:
                menu.addAction(action)
        menu.addSeparator()
        font_action = getattr(owner, "action_font_dialog", None)
        if font_action is not None:
            menu.addAction(font_action)
        font_color = menu.addAction("字体颜色…")
        font_color.triggered.connect(lambda checked=False: owner._choose_subtitle_font_color())
        for name in ("action_font_larger", "action_font_smaller"):
            action = getattr(owner, name, None)
            if action is not None:
                menu.addAction(action)
        background = menu.addAction("字幕背景颜色…")
        background.triggered.connect(lambda checked=False: owner._choose_subtitle_color())
        frame_color = menu.addAction("选区框颜色…")
        frame_color.triggered.connect(lambda checked=False: owner._choose_frame_color())
        reset_action = getattr(owner, "action_reset_appearance", None)
        if reset_action is not None:
            menu.addAction(reset_action)
        menu.addSeparator()
        recent_action = getattr(owner, "action_recent", None)
        if recent_action is not None:
            menu.addAction(recent_action)
        show_main = menu.addAction("显示主窗口")
        show_main.triggered.connect(lambda checked=False: owner._show_main_window())
        return menu

    def _menu_position(self, menu: QMenu) -> QPoint:
        menu.ensurePolished()
        size = menu.sizeHint()
        width, height = max(1, size.width()), max(1, size.height())
        if self.dock_edge is not None:
            available = self._dock_screen().availableGeometry()
        else:
            screen = (
                QGuiApplication.screenAt(self.frameGeometry().center())
                or QGuiApplication.primaryScreen()
            )
            available = screen.availableGeometry()
        rect = self.frameGeometry()
        if self.dock_edge == "left":
            x = rect.right() + 6
        elif self.dock_edge == "right":
            x = rect.left() - width - 6
        else:
            x = rect.center().x() - width // 2
        if self.dock_edge == "top":
            y = rect.bottom() + 6
        elif self.dock_edge == "bottom":
            y = rect.top() - height - 6
        else:
            y = rect.center().y() - height // 2
        x = self._clamp(x, available.left() + 4, available.right() - width - 4)
        y = self._clamp(y, available.top() + 4, available.bottom() - height - 4)
        return QPoint(int(x), int(y))

    def open_menu(self) -> None:
        if self.dock_edge is not None and not self.expanded:
            self.expand()
        menu = self.build_menu()
        self._menu_open = True
        self._collapse_timer.stop()
        try:
            menu.exec(self._menu_position(menu))
        finally:
            self._menu_open = False
            menu.deleteLater()
            if self.dock_edge is not None and not self.underMouse():
                self._collapse_timer.start()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._collapse_timer.stop()
        event.accept()
