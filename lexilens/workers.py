from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from .service import TranslationService


class TranslateWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, service: TranslationService, text: str, mode: str, source: str, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.text = text
        self.mode = mode
        self.source = source

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            result = self.service.translate(self.text, self.mode, self.source)
        except Exception as exc:  # friendly messages are generated in the core
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.done.emit(result)


class DeepSeekTestWorker(QThread):
    done = Signal(str, int)
    failed = Signal(str)

    def __init__(self, service: TranslationService, api_key: str, base_url: str, model: str, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.api_key = api_key
        self.base_url = base_url
        self.model = model

    def run(self) -> None:
        try:
            text, elapsed = self.service.test_deepseek(self.api_key, self.base_url, self.model)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.done.emit(text, elapsed)


class OcrWorker(QThread):
    done = Signal(object)
    failed = Signal(str)
    stage = Signal(str)

    def __init__(self, recognizer, image, parent=None, *, live: bool = False) -> None:
        super().__init__(parent)
        self.recognizer = recognizer
        self.image = image
        self.live = live

    def run(self) -> None:
        try:
            if not self.recognizer.loaded:
                self.stage.emit("正在加载本地 OCR 模型…")
            result = self.recognizer.recognize(self.image, live=self.live)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.done.emit(result)
