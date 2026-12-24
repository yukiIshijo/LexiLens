"""Small, dependency-free painted icons used by subtitle and frame controls."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

_NORMAL = "#E8F3F2"
_DISABLED = "#58777D"


def _paint_glyph(painter: QPainter, name: str, color: str) -> None:
    color = QColor(color)
    painter.setPen(QPen(color, 5.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    if name == "pause":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(19, 15, 9, 34), 4, 4)
        painter.drawRoundedRect(QRectF(36, 15, 9, 34), 4, 4)
    elif name == "play":
        painter.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([QPointF(22, 13), QPointF(51, 32), QPointF(22, 51)]))
    elif name == "pin":
        # A map pin is instantly recognizable as "keep this in place".
        path = QPainterPath()
        path.moveTo(32, 57)
        path.cubicTo(22, 44, 13, 34, 13, 25)
        path.cubicTo(13, 14, 22, 7, 32, 7)
        path.cubicTo(42, 7, 51, 14, 51, 25)
        path.cubicTo(51, 34, 42, 44, 32, 57)
        path.closeSubpath()
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.drawEllipse(QPointF(32, 25), 6.0, 6.0)
    elif name == "refresh":
        rect = QRectF(14, 14, 36, 36)
        painter.drawArc(rect, 38 * 16, 286 * 16)
        # Arrow head at the clockwise end of the arc.
        angle = math.radians(38)
        cx, cy, radius = 32.0, 32.0, 18.0
        x = cx + radius * math.cos(angle)
        y = cy - radius * math.sin(angle)
        painter.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(color)
        painter.drawPolygon(
            QPolygonF([QPointF(x + 1, y - 8), QPointF(x + 11, y - 5), QPointF(x + 5, y + 6)])
        )
    elif name == "copy":
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(24, 13, 25, 29), 4, 4)
        path = QPainterPath()
        path.moveTo(20, 22)
        path.lineTo(17, 22)
        path.quadTo(12, 22, 12, 27)
        path.lineTo(12, 47)
        path.quadTo(12, 52, 17, 52)
        path.lineTo(34, 52)
        path.quadTo(40, 52, 40, 46)
        path.lineTo(40, 44)
        painter.drawPath(path)
    elif name == "close":
        painter.drawLine(QPointF(19, 19), QPointF(45, 45))
        painter.drawLine(QPointF(45, 19), QPointF(19, 45))
    elif name == "grip":
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for y in (20, 32, 44):
            painter.drawEllipse(QPointF(24, y), 3.1, 3.1)
            painter.drawEllipse(QPointF(40, y), 3.1, 3.1)
    else:
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(32, 32), 16, 16)


def icon(
    name: str,
    *,
    disabled: bool = True,
    color: str | None = None,
    disabled_color: str | None = None,
) -> QIcon:
    """Return a crisp painted QIcon; disabled rendering gracefully dims it."""
    result = QIcon()
    modes = [(QIcon.Mode.Normal, color or _NORMAL)]
    if disabled:
        modes.append((QIcon.Mode.Disabled, disabled_color or _DISABLED))
    for mode, paint_color in modes:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        _paint_glyph(painter, name, paint_color)
        painter.end()
        result.addPixmap(pixmap, mode, QIcon.State.Off)
    return result


def status_dot(color: str, size: int = 10) -> QIcon:
    """Small painted status dot used on OCR page tabs."""
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(QPointF(12, 12), 5.0, 5.0)
    painter.end()
    return QIcon(pixmap)
