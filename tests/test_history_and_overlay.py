from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QPixmap

from lexilens.history import HistoryStore


def test_history_append_update_delete_and_reload(app_home):
    store = HistoryStore()
    item = store.append("Hello", "", "en", "local", origin="ocr", capture_path="capture.png")
    assert store.items()[0].id == item.id
    updated = store.update(item.id, translated_text="你好", mode="deepseek", model="deepseek-chat")
    assert updated and updated.translated_text == "你好"
    reloaded = HistoryStore()
    assert reloaded.items()[0].capture_path == "capture.png"
    assert reloaded.items()[0].translated_text == "你好"
    reloaded.delete(item.id)
    assert reloaded.items() == []

    store.append("one", "一", "en", "local", origin="translator")
    store.append("two", "二", "en", "deepseek", origin="ocr")
    store.clear("ocr")
    assert [item.source_text for item in store.items()] == ["one"]
    store.clear()
    assert store.items() == []


def test_region_selector_crops_in_physical_pixels(qapp):
    from lexilens.overlay import RegionSelector, ScreenCapture

    # A 2x display: a 200x100 logical monitor has a 400x200 physical capture.
    pixmap = QPixmap(400, 200)
    pixmap.fill(QColor("#FFFFFF"))
    from PySide6.QtGui import QPainter

    painter = QPainter(pixmap)
    painter.fillRect(20, 40, 60, 40, QColor("#FF0000"))  # logical 10,20,30,20
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    background = QPixmap(200, 100)
    background.fill(QColor("#000000"))
    capture = ScreenCapture(None, QRect(100, 50, 200, 100), pixmap, background, 2.0, "TEST")
    selector = RegionSelector()
    received = []
    selector.selected.connect(lambda image, metadata: received.append((image, metadata)))
    selector.finish(capture, QRect(10, 20, 30, 20))
    assert received, "finish() should emit a cropped image"
    image, metadata = received[0]
    assert image.width() == 60 and image.height() == 40
    assert metadata["rect"] == [110, 70, 30, 20]
    assert metadata["dpr"] == 2.0
    assert metadata["width"] == 60 and metadata["height"] == 40
    assert image.pixelColor(30, 20).red() > 220


def test_region_selector_finish_multi_emits_each_crop(qapp):
    from lexilens.overlay import RegionSelector, ScreenCapture

    pixmap = QPixmap(400, 200)
    pixmap.fill(QColor("#FFFFFF"))
    pixmap.setDevicePixelRatio(2.0)
    background = QPixmap(200, 100)
    background.fill(QColor("#000000"))
    capture = ScreenCapture(None, QRect(100, 50, 200, 100), pixmap, background, 2.0, "TEST")

    class StubOverlay:
        def __init__(self, screen_capture, rects):
            self.capture = screen_capture
            self._rects = list(rects)
            self.closed = False

        def finished_rects(self):
            return list(self._rects)

        def close(self):
            self.closed = True

        def deleteLater(self):
            pass

    overlay = StubOverlay(capture, [QRect(10, 20, 30, 20), QRect(100, 50, 40, 30)])
    selector = RegionSelector()
    selector._overlays = [overlay]
    received = []
    selector.multipleSelected.connect(received.append)
    selector.finish_multi()
    assert overlay.closed
    assert selector.active is False
    assert len(received) == 1
    items = received[0]
    assert len(items) == 2
    first_image, first_meta = items[0]
    second_image, second_meta = items[1]
    assert (first_image.width(), first_image.height()) == (60, 40)
    assert (second_image.width(), second_image.height()) == (80, 60)
    assert first_meta["rect"] == [110, 70, 30, 20]
    assert second_meta["rect"] == [200, 100, 40, 30]
