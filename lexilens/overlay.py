"""Full-screen region-selection overlay for screenshot OCR.

Each monitor gets its own frameless window with a frozen screenshot, so the
selection UI never appears in what gets recognized.  Coordinates stay in Qt
logical pixels for painting and are converted to physical pixels only when
cropping the high-DPI capture.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget


@dataclass
class ScreenCapture:
    screen: object
    geometry: QRect
    pixmap: QPixmap  # physical pixels
    background: QPixmap  # logical pixels, 1:1 with overlay widget
    dpr: float
    name: str


def capture_screens() -> list[ScreenCapture]:
    captures: list[ScreenCapture] = []
    for screen in QGuiApplication.screens():
        geometry = screen.geometry()
        pixmap = screen.grabWindow(0)
        if pixmap.isNull() or geometry.width() <= 0 or geometry.height() <= 0:
            continue
        dpr = float(pixmap.devicePixelRatio() or 1.0)
        background = pixmap.scaled(
            QSize(geometry.width(), geometry.height()),
            Qt.IgnoreAspectRatio,
            Qt.SmoothTransformation,
        )
        background.setDevicePixelRatio(1.0)
        captures.append(
            ScreenCapture(
                screen=screen,
                geometry=QRect(geometry),
                pixmap=pixmap,
                background=background,
                dpr=dpr,
                name=screen.name() or "display",
            )
        )
    return captures


def normalized_rect(start: QPoint, end: QPoint) -> QRect:
    return QRect(start, end).normalized()


class SelectionOverlay(QWidget):
    def __init__(
        self,
        capture: ScreenCapture,
        manager: "RegionSelector",
        *,
        title: str = "拖动鼠标，框选要识别的文字区域",
        subtitle: str = "松开鼠标开始识别  ·  Esc / 右键取消",
        multi: bool = False,
    ) -> None:
        super().__init__(None)
        self.capture = capture
        self.manager = manager
        self._title = title
        self._subtitle = subtitle
        self._multi = multi
        self._finished: list[QRect] = []
        self._start: QPoint | None = None
        self._end: QPoint | None = None
        self._dragging = False
        self._hover: QPoint | None = None
        # A regular frameless top-level window (rather than Qt.Tool) keeps the
        # overlay discoverable to Windows accessibility / automation tools,
        # which is useful for keyboard-first users and UI test harnesses.
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setGeometry(capture.geometry)
        if multi:
            self.setWindowTitle("译镜 · 多框翻译选区")
        elif "持续" in title:
            self.setWindowTitle("译镜 · 实时翻译选区")
        else:
            self.setWindowTitle("译镜 · 框选文字区域")

    def show_overlay(self) -> None:
        self.show()
        self.raise_()

    def selection_rect(self) -> QRect:
        if self._start is None or self._end is None:
            return QRect()
        return normalized_rect(self._start, self._end).intersected(self.rect())

    def finished_rects(self) -> list[QRect]:
        return list(self._finished)

    # --------------------------------------------------------------- Qt events

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        width, height = self.width(), self.height()
        painter.drawPixmap(0, 0, self.capture.background)
        painter.fillRect(0, 0, width, height, QColor(7, 18, 23, 146))

        if self._multi:
            for number, rect in enumerate(self._finished, start=1):
                self._draw_live_region(painter, rect, number)
            selection = self.selection_rect()
            valid = self._start is not None and selection.width() >= 2 and selection.height() >= 2
            if valid:
                self._draw_live_region(painter, selection, len(self._finished) + 1, active=True)
            elif self._hover is not None and not self._dragging:
                self._draw_crosshair(painter)
            if not self._dragging:
                self._draw_instruction(painter)
            else:
                self._draw_dimensions(painter, selection)
            painter.end()
            return

        selection = self.selection_rect()
        valid = self._start is not None and selection.width() >= 2 and selection.height() >= 2
        if valid:
            painter.save()
            painter.setClipRect(selection)
            painter.drawPixmap(selection, self.capture.background, selection)
            painter.restore()
            self._draw_selection_frame(painter, selection)
        else:
            self._draw_crosshair(painter)

        if not self._dragging and not valid:
            self._draw_instruction(painter)
        elif self._dragging:
            self._draw_dimensions(painter, selection)
        if valid and not self._dragging:
            self._draw_dimensions(painter, selection)
        painter.end()

    def _draw_live_region(self, painter: QPainter, rect: QRect, number: int, *, active: bool = False) -> None:
        painter.save()
        painter.setClipRect(rect)
        painter.drawPixmap(rect, self.capture.background, rect)
        painter.restore()
        self._draw_selection_frame(painter, rect)
        if active:
            # Dashed accent overlay while the pointer is still drawing it.
            pen = QPen(QColor(240, 138, 108, 210), 1, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
        # Number badge shared by in-progress and completed rectangles.
        radius = 12
        center_x = rect.left() + 18
        center_y = rect.top() + 18
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#E87355"))
        painter.drawEllipse(center_x - radius, center_y - radius, radius * 2, radius * 2)
        badge_font = QFont("Segoe UI")
        badge_font.setPixelSize(13)
        badge_font.setWeight(QFont.Bold)
        painter.setFont(badge_font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRect(center_x - radius, center_y - radius, radius * 2, radius * 2), Qt.AlignCenter, str(number))

    def _draw_crosshair(self, painter: QPainter) -> None:
        if self._hover is None or self._dragging:
            return
        x, y = self._hover.x(), self._hover.y()
        pen = QPen(QColor(248, 243, 232, 115), 1, Qt.DashLine)
        painter.setPen(pen)
        painter.drawLine(x, 0, x, self.height())
        painter.drawLine(0, y, self.width(), y)
        # A small teal coordinate tag is useful for precise screen ranges.
        if y > 38:
            label = f"{x}, {y}"
            metrics = painter.fontMetrics()
            box = QRect(x + 12, y + 12, metrics.horizontalAdvance(label) + 16, metrics.height() + 8)
            if box.right() > self.width() - 8:
                box.moveRight(x - 10)
            if box.bottom() > self.height() - 8:
                box.moveBottom(y - 10)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(15, 43, 50, 220))
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor("#F8F2E6"))
            painter.drawText(box, Qt.AlignCenter, label)

    def _draw_instruction(self, painter: QPainter) -> None:
        box_width = min(506, self.width() - 36)
        box_height = 86
        center_x = self.width() // 2
        top = 34 if self.height() > 220 else 10
        box = QRect(center_x - box_width // 2, top, box_width, box_height)
        painter.setPen(QPen(QColor(255, 255, 255, 38), 1))
        painter.setBrush(QColor(17, 43, 50, 236))
        painter.drawRoundedRect(box, 18, 18)
        dot_color = QColor("#F08A6C")
        painter.setPen(Qt.NoPen)
        painter.setBrush(dot_color)
        painter.drawEllipse(box.x() + 23, box.y() + 23, 9, 9)
        painter.setPen(QColor("#FBF5E8"))
        title_font = QFont("Microsoft YaHei UI")
        title_font.setPixelSize(18)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        title_rect = QRect(box.x() + 42, box.y() + 11, box.width() - 58, 34)
        painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, self._title)
        sub_font = QFont("Microsoft YaHei UI")
        sub_font.setPixelSize(12)
        painter.setFont(sub_font)
        painter.setPen(QColor("#B9D0D2"))
        sub_rect = QRect(box.x() + 42, box.y() + 45, box.width() - 58, 26)
        if self._multi:
            if self._finished:
                subtitle = f"已选 {len(self._finished)} 个区域 · 按 Enter 开始实时监听 · Esc / 右键取消"
            else:
                subtitle = "依次拖出多个区域 · 按 Enter 开始实时监听 · Esc / 右键取消"
        else:
            subtitle = self._subtitle
        painter.drawText(sub_rect, Qt.AlignLeft | Qt.AlignVCenter, subtitle)

    def _draw_selection_frame(self, painter: QPainter, selection: QRect) -> None:
        # Thin cream outline + coral corner brackets.
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 250, 240, 225), 1))
        painter.drawRect(selection.adjusted(0, 0, -1, -1))
        painter.setPen(QPen(QColor("#F08A6C"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        length = min(22, max(8, selection.width() // 4), max(8, selection.height() // 4))
        left, top, right, bottom = selection.left(), selection.top(), selection.right(), selection.bottom()
        for x, y, sx, sy in (
            (left, top, 1, 1), (right, top, -1, 1), (left, bottom, 1, -1), (right, bottom, -1, -1)
        ):
            painter.drawLine(x, y, x + sx * length, y)
            painter.drawLine(x, y, x, y + sy * length)

    def _draw_dimensions(self, painter: QPainter, selection: QRect) -> None:
        if selection.width() < 2 or selection.height() < 2:
            return
        text = f"{selection.width()} × {selection.height()}  px"
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(12)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 22
        height = metrics.height() + 12
        x = selection.left()
        y = selection.bottom() + 10
        if y + height > self.height() - 6:
            y = selection.bottom() - height - 10
        if x + width > self.width() - 6:
            x = self.width() - width - 6
        box = QRect(x, y, width, height)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1))
        painter.setBrush(QColor(17, 43, 50, 238))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(QColor("#FFF7E9"))
        painter.drawText(box, Qt.AlignCenter, text)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.RightButton:
            self.manager.cancel()
            return
        if event.button() == Qt.LeftButton:
            self._start = event.position().toPoint()
            self._end = self._start
            self._dragging = True
            self._hover = self._start
            self.setCursor(Qt.CrossCursor)
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        self._hover = pos
        if self._dragging and self._start is not None:
            self._end = pos
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton or not self._dragging or self._start is None:
            return
        self._end = event.position().toPoint()
        self._dragging = False
        selection = self.selection_rect()
        if self._multi:
            if selection.width() >= 8 and selection.height() >= 8:
                # Ignore a repeat release on essentially the same rectangle
                # (also protects against over-eager automation/synthetic input).
                duplicate = False
                area = selection.width() * selection.height()
                for existing in self._finished:
                    overlap = existing.intersected(selection)
                    smaller = min(area, existing.width() * existing.height())
                    if smaller > 0 and overlap.width() * overlap.height() >= smaller * 0.85:
                        duplicate = True
                        break
                if not duplicate and len(self._finished) < 12:
                    self._finished.append(selection)
            self._start = None
            self._end = None
            self.update()
            return
        if selection.width() >= 8 and selection.height() >= 8:
            self.manager.finish(self.capture, selection)
        else:
            self._start = None
            self._end = None
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            if self._multi:
                if self._finished:
                    self.manager.finish_multi()
                return
            selection = self.selection_rect()
            if selection.width() >= 8 and selection.height() >= 8:
                self.manager.finish(self.capture, selection)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.manager.cancel()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self._multi:
                if self._finished:
                    self.manager.finish_multi()
                return
            selection = self.selection_rect()
            if selection.width() >= 8 and selection.height() >= 8:
                self.manager.finish(self.capture, selection)

    def closeEvent(self, event) -> None:  # noqa: N802
        event.accept()


class RegionSelector(QObject):
    selected = Signal(object, object)  # QImage (physical pixels), metadata dict
    multipleSelected = Signal(object)  # list[(QImage, metadata dict)]
    cancelled = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._overlays: list[SelectionOverlay] = []
        self._done = False
        self._multi = False

    @property
    def active(self) -> bool:
        return bool(self._overlays)

    def _show_overlays(self, *, live: bool, multi: bool) -> bool:
        self._close_overlays()
        self._done = False
        self._multi = multi
        captures = capture_screens()
        if not captures:
            self.cancelled.emit()
            return False
        if multi:
            title = "拖动鼠标，依次框选多个要翻译的区域"
            subtitle = "依次拖出多个区域 · 按 Enter 开始实时监听 · Esc / 右键取消"
        elif live:
            title = "拖动鼠标，框选要持续翻译的文字区域"
            subtitle = "松开鼠标开始实时监听  ·  Esc / 右键取消"
        else:
            title = "拖动鼠标，框选要识别的文字区域"
            subtitle = "松开鼠标开始识别  ·  Esc / 右键取消"
        for capture in captures:
            overlay = SelectionOverlay(capture, self, title=title, subtitle=subtitle, multi=multi)
            self._overlays.append(overlay)
            overlay.show_overlay()
        # Put keyboard focus on the monitor where the pointer currently lives.
        cursor = QGuiApplication.primaryScreen().virtualCursorPos() if hasattr(QGuiApplication.primaryScreen(), "virtualCursorPos") else None
        if cursor is None:
            from PySide6.QtGui import QCursor
            cursor = QCursor.pos()
        target = next((item for item in self._overlays if item.capture.geometry.contains(cursor)), self._overlays[0])
        target.raise_()
        target.activateWindow()
        target.setFocus(Qt.OtherFocusReason)
        return True

    def start(self, *, live: bool = False) -> bool:
        return self._show_overlays(live=live, multi=False)

    def start_multi(self, *, live: bool = True) -> bool:
        """Open the overlay in multi-region mode: drag several boxes, Enter finishes."""
        return self._show_overlays(live=live, multi=True)

    def cancel(self) -> None:
        if self._done:
            return
        self._done = True
        self._close_overlays()
        self.cancelled.emit()

    def _crop(self, capture: ScreenCapture, local_rect: QRect):
        rect = local_rect.normalized().intersected(QRect(0, 0, capture.geometry.width(), capture.geometry.height()))
        if rect.width() < 8 or rect.height() < 8:
            return None, {}
        # Convert logical local coordinates to physical device pixels for the
        # crop.  Clamp because rounding at fractional DPI can overshoot by 1px.
        dpr = capture.dpr
        left = max(0, int(round(rect.left() * dpr)))
        top = max(0, int(round(rect.top() * dpr)))
        # QRect's right()/bottom() are inclusive, while width/height are
        # exclusive extents.  Using x+width avoids dropping one physical pixel
        # at fractional or 2x DPI scales.
        right = min(capture.pixmap.width(), int(round((rect.x() + rect.width()) * dpr)))
        bottom = min(capture.pixmap.height(), int(round((rect.y() + rect.height()) * dpr)))
        pixel_rect = QRect(left, top, max(1, right - left), max(1, bottom - top))
        cropped = capture.pixmap.copy(pixel_rect)
        cropped.setDevicePixelRatio(1.0)
        image = cropped.toImage()
        global_rect = QRect(rect)
        global_rect.translate(capture.geometry.topLeft())
        metadata = {
            "rect": [global_rect.x(), global_rect.y(), global_rect.width(), global_rect.height()],
            "screen_geometry": [
                capture.geometry.x(), capture.geometry.y(),
                capture.geometry.width(), capture.geometry.height(),
            ],
            "local_rect": [rect.x(), rect.y(), rect.width(), rect.height()],
            "screen": capture.name,
            "dpr": dpr,
            "width": image.width(),
            "height": image.height(),
        }
        return image, metadata

    def finish(self, capture: ScreenCapture, local_rect: QRect) -> None:
        if self._done:
            return
        self._done = True
        image, metadata = self._crop(capture, local_rect)
        self._close_overlays()
        if image is None:
            self.selected.emit(None, {})
            return
        self.selected.emit(image, metadata)

    def finish_multi(self) -> None:
        """Finish a multi-region selection and emit every cropped rectangle."""
        if self._done:
            return
        items = []
        for overlay in self._overlays:
            for rect in overlay.finished_rects():
                image, metadata = self._crop(overlay.capture, rect)
                if image is not None:
                    items.append((image, metadata))
        if not items:
            return
        self._done = True
        self._close_overlays()
        self.multipleSelected.emit(items)

    def _close_overlays(self) -> None:
        overlays, self._overlays = self._overlays, []
        for overlay in overlays:
            try:
                overlay.close()
                overlay.deleteLater()
            except RuntimeError:
                pass
