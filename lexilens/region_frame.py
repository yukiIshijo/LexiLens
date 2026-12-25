"""Hollow on-screen frames around monitored regions.

Each frame is made of:
  * a click-through border/badge layer (WS_EX_TRANSPARENT via
    Qt.WindowTransparentForInput), which never intercepts mouse input;
  * tiny interactive handle windows: a top grip to move, four corner grips to
    resize, and a × button to cancel that region's live translation.

The interior therefore clicks through to whatever app is beneath it.  All
frame windows are excluded from screen capture on supported Windows versions.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QWidget

PAD = 20
BADGE_RADIUS = 13.0
MIN_REGION_WIDTH = 96
MIN_REGION_HEIGHT = 34


def exclude_from_capture(widget: QWidget, enabled: bool = True) -> None:
    if sys.platform != "win32":
        return
    try:
        # WDA_EXCLUDEFROMCAPTURE = 0x11; WDA_NONE = 0x00 removes the exclusion.
        ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11 if enabled else 0x00)
    except Exception:
        pass


def _luminance(color: QColor) -> float:
    def linear(value: int) -> float:
        channel = value / 255.0
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(color.red()) + 0.7152 * linear(color.green()) + 0.0722 * linear(color.blue())


def _text_on(color: QColor) -> QColor:
    return QColor("#102D34") if _luminance(color) > 0.55 else QColor("#FFF8EC")


def _corner_cursor(kind: str):
    if kind == "nw" or kind == "se":
        return Qt.SizeFDiagCursor
    if kind == "ne" or kind == "sw":
        return Qt.SizeBDiagCursor
    if kind == "move":
        return Qt.SizeAllCursor
    return Qt.PointingHandCursor


class FrameVisualOverlay(QWidget):
    """The visible frame outline and number badge; fully mouse-transparent."""

    def __init__(self, frame: "RegionFrame", index: int) -> None:
        super().__init__(None)
        self.frame = frame
        self.index = index
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        # Layered translucent background so the border band and corner badge
        # can be painted semi-transparently while the mask keeps the interior
        # outside the window region (click-through).
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setToolTip("翻译选区框架：半透明边框；框内点击穿透，仅拖动、缩放、× 控件可交互")

    def update_mask(self) -> None:
        """Only the drawn border band and corner badge belong to this window.

        The mask keeps the hollow interior outside the window region so mouse
        input passes straight through to the app beneath; the translucent
        background then lets the border band and badge be semi-transparent.
        """
        w, h = self.frame.region.width(), self.frame.region.height()
        outer = QRect(PAD - 3, PAD - 3, w + 6, h + 6)
        inner = QRect(PAD + 3, PAD + 3, max(0, w - 6), max(0, h - 6)).intersected(outer)
        mask = QRegion(outer).subtracted(QRegion(inner))
        badge = int(BADGE_RADIUS * 2)
        mask = mask.united(
            QRegion(QRect(PAD - int(BADGE_RADIUS), PAD - int(BADGE_RADIUS), badge, badge), QRegion.Ellipse)
        )
        self.setMask(mask)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        border = QRectF(PAD, PAD, self.frame.region.width(), self.frame.region.height())
        dark = QColor("#102D34")
        dark.setAlpha(150)
        accent = QColor(self.frame.color)
        accent.setAlpha(205)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(dark, 6.0, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        painter.drawRect(border)
        painter.setPen(QPen(accent, 2.0, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        painter.drawRect(border)
        # Number badge sits on the top-left corner of the border (visual only).
        cx, cy = float(PAD), float(PAD)
        painter.setPen(Qt.NoPen)
        badge_dark = QColor("#102D34")
        badge_dark.setAlpha(205)
        painter.setBrush(badge_dark)
        painter.drawEllipse(QPointF(cx, cy), BADGE_RADIUS, BADGE_RADIUS)
        badge_fill = QColor(self.frame.color)
        badge_fill.setAlpha(225)
        painter.setBrush(badge_fill)
        painter.drawEllipse(QPointF(cx, cy), BADGE_RADIUS - 2.0, BADGE_RADIUS - 2.0)
        font = QFont("Segoe UI")
        font.setPixelSize(12)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        text_color = _text_on(self.frame.color)
        text_color.setAlpha(245)
        painter.setPen(text_color)
        painter.drawText(QRectF(cx - 12, cy - 12, 24, 24), Qt.AlignCenter, str(self.index))
        painter.end()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_from_capture(self, self.frame.capture_protection)

    def closeEvent(self, event) -> None:  # noqa: N802
        event.accept()


class FrameHandle(QWidget):
    """Interactive grip (move / resize / cancel) drawn as a tiny control."""

    def __init__(self, frame: "RegionFrame", kind: str) -> None:
        super().__init__(None)
        self.frame = frame
        self.kind = kind
        self._pressed = False
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(_corner_cursor(kind))
        sizes = {"move": QSize(42, 22), "cancel": QSize(28, 28)}
        self.setFixedSize(sizes.get(kind, QSize(24, 24)))
        self.setToolTip(self._tooltip())
        self.setAccessibleName(self._tooltip())
        self.setFocusPolicy(Qt.NoFocus)
        self._apply_mask()

    def _apply_mask(self) -> None:
        """Shape the tiny window to its visible grip so everything else passes clicks."""
        w, h = self.width(), self.height()
        if self.kind == "cancel":
            self.setMask(QRegion(QRect(2, 2, w - 4, h - 4), QRegion.Ellipse))
        elif self.kind == "move":
            path = QPainterPath()
            path.addRoundedRect(QRectF(2, 2, w - 4, h - 4), 8, 8)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        else:
            cx, cy = w // 2, h // 2
            path = QPainterPath()
            path.addRoundedRect(QRectF(cx - 7, cy - 7, 14, 14), 2, 2)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def _tooltip(self) -> str:
        if self.kind == "move":
            return "拖动移动翻译区域"
        if self.kind == "cancel":
            return "取消这个选区的翻译并移除框架（位于边框外右上角）"
        return "拖动这个角调整翻译区域大小"

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind == "move":
            pill = QRect(2, 2, self.width() - 4, self.height() - 4)
            edge = QColor(self.frame.color)
            edge.setAlpha(210)
            painter.setPen(QPen(edge, 1.5))
            painter.setBrush(QColor(14, 38, 45, 185))
            painter.drawRoundedRect(pill, 8, 8)
            painter.setPen(Qt.NoPen)
            dots = QColor("#FFF6E7")
            dots.setAlpha(230)
            painter.setBrush(dots)
            for row in (-5, 0, 5):
                painter.drawEllipse(QPointF(cx - 3.2, cy + row), 1.7, 1.7)
                painter.drawEllipse(QPointF(cx + 3.2, cy + row), 1.7, 1.7)
        elif self.kind == "cancel":
            edge = QColor("#102D34")
            edge.setAlpha(200)
            fill = QColor(self.frame.color)
            fill.setAlpha(215)
            painter.setPen(QPen(edge, 1.4))
            painter.setBrush(fill)
            painter.drawEllipse(QPointF(cx, cy), 11.3, 11.3)
            cross = _text_on(self.frame.color)
            cross.setAlpha(240)
            painter.setPen(QPen(cross, 2.3, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(cx - 4.0, cy - 4.0), QPointF(cx + 4.0, cy + 4.0))
            painter.drawLine(QPointF(cx + 4.0, cy - 4.0), QPointF(cx - 4.0, cy + 4.0))
        else:
            # Corner nub: paint the full mask coral, then a cream inset.
            fill = QColor(self.frame.color)
            fill.setAlpha(215)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(cx - 7, cy - 7, 14.0, 14.0), 2.2, 2.2)
            inset = QColor("#FFF8EC") if _luminance(self.frame.color) <= 0.55 else QColor("#102D34")
            inset.setAlpha(235)
            painter.setBrush(inset)
            painter.drawRoundedRect(QRectF(cx - 4.9, cy - 4.9, 9.8, 9.8), 1.4, 1.4)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        self._pressed = True
        if self.kind != "cancel":
            self.frame.begin_edit(self.kind, event.globalPosition().toPoint())
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pressed and self.kind != "cancel":
            self.frame.drag_to(event.globalPosition().toPoint())
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton or not self._pressed:
            return
        self._pressed = False
        if self.kind == "cancel":
            self.frame.request_cancel()
        else:
            self.frame.end_edit()
        event.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        exclude_from_capture(self, self.frame.capture_protection)

    def closeEvent(self, event) -> None:  # noqa: N802
        event.accept()


class RegionFrame(QObject):
    """Controller for one monitored region's frame + handles."""

    editStarted = Signal()
    regionChanging = Signal(QRect)
    regionCommitted = Signal(QRect)
    editEnded = Signal()
    cancelRequested = Signal()

    def __init__(self, region: QRect, screen_geometry: QRect, index: int, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.region = QRect(region)
        self.screen_geometry = QRect(screen_geometry)
        self.index = index
        self.color = QColor("#F08A6C")
        self.capture_protection = True
        self._kind: str | None = None
        self._press_global = QPoint()
        self._original_region = QRect(region)
        self._closed = False
        self.visual = FrameVisualOverlay(self, index)
        self.handles: dict[str, FrameHandle] = {
            kind: FrameHandle(self, kind) for kind in ("move", "nw", "ne", "sw", "se", "cancel")
        }
        self._apply_geometry()
        self.visual.show()
        for handle in self.handles.values():
            handle.show()
        self._raise_handles()

    # ------------------------------------------------------------- geometry

    def set_capture_protection(self, enabled: bool) -> None:
        """Turn Windows capture exclusion on/off for this frame and its handles."""
        self.capture_protection = bool(enabled)
        exclude_from_capture(self.visual, self.capture_protection)
        for handle in self.handles.values():
            exclude_from_capture(handle, self.capture_protection)

    def set_color(self, value) -> None:
        color = QColor(value) if not isinstance(value, QColor) else QColor(value)
        if not color.isValid():
            return
        self.color = color
        self.visual.update()
        for handle in self.handles.values():
            handle.update()

    def set_index(self, index: int) -> None:
        self.index = int(index)
        self.visual.index = self.index
        self.visual.update()

    def _cancel_center(self) -> QPoint:
        """Cancel button sits outside the frame, just past the top-right corner."""
        r = self.region
        sg = self.screen_geometry
        x = r.x() + r.width() + 16
        y = r.y() - 16
        if sg.isValid():
            half = 14
            x = min(max(x, sg.left() + half), sg.right() - half + 1)
            y = min(max(y, sg.top() + half), sg.bottom() - half + 1)
        return QPoint(x, y)

    def _corner_center(self, kind: str) -> QPoint:
        r = self.region
        return {
            "nw": r.topLeft(),
            "ne": QPoint(r.x() + r.width(), r.y()),
            "sw": QPoint(r.x(), r.y() + r.height()),
            "se": QPoint(r.x() + r.width(), r.y() + r.height()),
            "move": QPoint(r.x() + r.width() // 2, r.y()),
            # Outside the frame, past the top-right corner (clear of resize grips).
            "cancel": self._cancel_center(),
        }[kind]

    def _apply_geometry(self) -> None:
        r = self.region
        self.visual.setGeometry(r.adjusted(-PAD, -PAD, PAD, PAD))
        self.visual.update_mask()
        for kind, handle in self.handles.items():
            center = self._corner_center(kind)
            w, h = handle.width(), handle.height()
            handle.move(center.x() - w // 2, center.y() - h // 2)
        # The visual frame has just resized; the small handles must stay on top.
        self._raise_handles()

    def _raise_handles(self) -> None:
        for handle in self.handles.values():
            handle.raise_()

    def _clamped_move(self, delta: QPoint) -> QRect:
        sg = self.screen_geometry
        w, h = self._original_region.width(), self._original_region.height()
        x = min(max(self._original_region.x() + delta.x(), sg.left()), sg.x() + sg.width() - w)
        y = min(max(self._original_region.y() + delta.y(), sg.top()), sg.y() + sg.height() - h)
        return QRect(x, y, w, h)

    def _resized(self, delta: QPoint) -> QRect:
        sg = self.screen_geometry
        o = self._original_region
        x1, y1, x2, y2 = o.x(), o.y(), o.x() + o.width(), o.y() + o.height()
        # Work in exclusive right/bottom edges, then clamp corner movement.
        if self._kind in {"nw", "sw"}:
            x1 = min(max(x1 + delta.x(), sg.left()), x2 - MIN_REGION_WIDTH)
        if self._kind in {"ne", "se"}:
            x2 = max(min(x2 + delta.x(), sg.x() + sg.width()), x1 + MIN_REGION_WIDTH)
        if self._kind in {"nw", "ne"}:
            y1 = min(max(y1 + delta.y(), sg.top()), y2 - MIN_REGION_HEIGHT)
        if self._kind in {"sw", "se"}:
            y2 = max(min(y2 + delta.y(), sg.y() + sg.height()), y1 + MIN_REGION_HEIGHT)
        return QRect(x1, y1, x2 - x1, y2 - y1)

    # ---------------------------------------------------------------- actions

    def begin_edit(self, kind: str, global_pos: QPoint) -> None:
        if self._closed or kind not in {"move", "nw", "ne", "sw", "se"}:
            return
        self._kind = kind
        self._press_global = QPoint(global_pos)
        self._original_region = QRect(self.region)
        self.editStarted.emit()

    def drag_to(self, global_pos: QPoint) -> None:
        if self._kind is None:
            return
        delta = global_pos - self._press_global
        new_region = self._clamped_move(delta) if self._kind == "move" else self._resized(delta)
        if new_region != self.region:
            self.region = new_region
            self._apply_geometry()
            self.regionChanging.emit(QRect(new_region))

    def end_edit(self) -> None:
        if self._kind is None:
            return
        self._kind = None
        changed = self.region != self._original_region
        if changed:
            self.regionCommitted.emit(QRect(self.region))
        self.editEnded.emit()

    def request_cancel(self) -> None:
        if not self._closed:
            self.cancelRequested.emit()

    def hide(self) -> None:
        self.visual.hide()
        for handle in self.handles.values():
            handle.hide()

    def show(self) -> None:
        if self._closed:
            return
        self._apply_geometry()
        self.visual.show()
        for handle in self.handles.values():
            handle.show()
        self._raise_handles()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._kind = None
        for window in [self.visual, *self.handles.values()]:
            try:
                window.close()
                window.deleteLater()
            except RuntimeError:
                pass
