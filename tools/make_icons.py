"""Render the LexiLens icons without external design assets."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter, QPen

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "resources" / "icons"
_FONT_FAMILY = "Microsoft YaHei"


def draw_icon(kind: str) -> QImage:
    size = 512
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    background = QLinearGradient(0, 0, size, size)
    background.setColorAt(0.0, QColor("#1E5058"))
    background.setColorAt(0.62, QColor("#153A42"))
    background.setColorAt(1.0, QColor("#0E2931"))
    painter.setPen(Qt.NoPen)
    painter.setBrush(background)
    painter.drawRoundedRect(QRectF(8, 8, size - 16, size - 16), 112, 112)

    # Warm paper-like inner frame, echoing the UI's cream panels.
    painter.setPen(QPen(QColor(245, 239, 226, 42), 4))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(QRectF(25, 25, size - 50, size - 50), 96, 96)

    if kind == "translator":
        painter.setPen(QColor("#FAF5E9"))
        font = QFont(_FONT_FAMILY, 10)
        font.setBold(True)
        font.setPixelSize(270)
        painter.setFont(font)
        painter.drawText(QRectF(0, 78, size, 350), Qt.AlignHCenter | Qt.AlignVCenter, "译")
        # Coral accent: "meaning lands here" dot + short underline.
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#F08A6C"))
        painter.drawEllipse(QPointF(400, 117), 34, 34)
        painter.setBrush(QColor(250, 245, 233, 195))
        painter.drawRoundedRect(QRectF(146, 408, 220, 14), 7, 7)
        painter.setBrush(QColor("#82C8BA"))
        painter.drawEllipse(QPointF(394, 415), 14, 14)
    else:
        # Four scanning corners around a central character.
        pen = QPen(QColor("#FAF5E9"), 23, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        margin, length = 112, 104
        for x, y, dx, dy in ((margin, margin, 1, 1), (size - margin, margin, -1, 1),
                             (margin, size - margin, 1, -1), (size - margin, size - margin, -1, -1)):
            painter.drawLine(QPointF(x, y), QPointF(x + dx * length, y))
            painter.drawLine(QPointF(x, y), QPointF(x, y + dy * length))
        painter.setPen(QColor("#F9F3E6"))
        font = QFont(_FONT_FAMILY)
        font.setBold(True)
        font.setPixelSize(200)
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, "文")
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#F08A6C"))
        painter.drawEllipse(QPointF(394, 117), 26, 26)
    painter.end()
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance() or QGuiApplication([])
    global _FONT_FAMILY
    for font_file in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf"):
        candidate = Path("C:/Windows/Fonts") / font_file
        if candidate.exists():
            font_id = QFontDatabase.addApplicationFont(str(candidate))
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                _FONT_FAMILY = families[0]
                break
    for kind, name in (("translator", "lexilens"), ("ocr", "lexilens_ocr")):
        image = draw_icon(kind)
        master = OUT / f"{name}_512.png"
        image.save(str(master), "PNG")
        pil = Image.open(master).convert("RGBA")
        for size in (16, 24, 32, 48, 64, 128, 256):
            pil.resize((size, size), Image.Resampling.LANCZOS).save(OUT / f"{name}_{size}.png")
        pil.resize((256, 256), Image.Resampling.LANCZOS).save(
            OUT / f"{name}.ico",
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
        print("wrote", name)
    # Small chevron used by the QSS combo-box rule.
    chevron = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
    cd = ImageDraw.Draw(chevron)
    cd.line([(11, 18), (24, 31), (37, 18)], fill=(79, 99, 103, 255), width=5, joint="curve")
    chevron.resize((16, 16), Image.Resampling.LANCZOS).save(OUT / "chevron_down.png")
    app.quit()


if __name__ == "__main__":
    main()
