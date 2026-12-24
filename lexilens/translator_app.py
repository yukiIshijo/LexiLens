"""Desktop entry point for the dictionary translator."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__
from .paths import resources_dir
from .translator_window import TranslatorWindow
from .ui.theme import apply_theme


def configure_windows(app_id: str) -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def main() -> int:
    configure_windows("LexiLens.Translator")
    app = QApplication(sys.argv)
    app.setApplicationName("LexiLens Translator")
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("LexiLens")
    app.setApplicationVersion(__version__)
    apply_theme(app)
    icon_file = resources_dir() / "icons" / "lexilens.ico"
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))
    window = TranslatorWindow()
    if "--settings" in sys.argv:
        window._go_to_page(3)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
