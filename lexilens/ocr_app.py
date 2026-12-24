"""Desktop entry point for the screen-region OCR companion."""

from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__
from .ocr_window import OcrWindow
from .paths import resources_dir
from .translator_app import configure_windows
from .ui.theme import apply_theme


def main() -> int:
    configure_windows("LexiLens.OCR")
    app = QApplication(sys.argv)
    app.setApplicationName("LexiLens OCR")
    app.setApplicationDisplayName(APP_NAME + " OCR")
    app.setOrganizationName("LexiLens")
    app.setApplicationVersion(__version__)
    apply_theme(app)
    icon_file = resources_dir() / "icons" / "lexilens_ocr.ico"
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))
    window = OcrWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
