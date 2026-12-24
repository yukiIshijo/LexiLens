"""One monitored screen region = one independent live translation session."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRect, QTimer
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication

from .languages import detect_language, language_label
from .live_panel import LiveTranslationPanel
from .modes import engine_label
from .ocr_engine import OCR_LANGUAGE_LABELS
from .paths import captures_dir
from .region_frame import RegionFrame
from .workers import OcrWorker, TranslateWorker


def qimage_to_pil(image: QImage):
    from PIL import Image

    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    image.save(data, "PNG")
    data.close()
    return Image.open(io.BytesIO(bytes(data.data()))).convert("RGB").copy()


def grab_live_region(region: dict):
    """Grab the current pixels of a logical screen rectangle as a PIL image."""
    screen_name = region.get("screen")
    screen = next(
        (item for item in QGuiApplication.screens() if (item.name() or "display") == screen_name),
        None,
    )
    if screen is None:
        raise RuntimeError("选区的显示器已断开。请停止这个字幕，把窗口移回后重新框选。")
    geometry = screen.geometry()
    saved_geometry = region.get("screen_geometry")
    if saved_geometry and [
        geometry.x(), geometry.y(), geometry.width(), geometry.height()
    ] != list(saved_geometry):
        raise RuntimeError("显示器布局或分辨率已变化。请停止这个字幕并重新框选。")
    pixmap = screen.grabWindow(0)
    if pixmap.isNull():
        raise RuntimeError("无法抓取选区所在的屏幕。")
    local = region.get("local_rect")
    if not local:
        global_rect = region.get("rect") or [0, 0, 200, 80]
        local = [
            global_rect[0] - geometry.x(), global_rect[1] - geometry.y(),
            global_rect[2], global_rect[3],
        ]
    dpr = float(pixmap.devicePixelRatio() or 1.0)
    left = max(0, int(round(local[0] * dpr)))
    top = max(0, int(round(local[1] * dpr)))
    right = min(pixmap.width(), int(round((local[0] + local[2]) * dpr)))
    bottom = min(pixmap.height(), int(round((local[1] + local[3]) * dpr)))
    if right - left < 4 or bottom - top < 4:
        raise RuntimeError("选区已超出当前屏幕范围。请停止这个字幕后重新框选。")
    cropped = pixmap.copy(QRect(left, top, right - left, bottom - top))
    cropped.setDevicePixelRatio(1.0)
    return qimage_to_pil(cropped.toImage())


class LiveSession(QObject):
    """State machine for one page/rectangle of the shared multi-page subtitle.

    The OCR window owns a shared poll timer and calls ``tick()`` on every
    active session.  Only one OCR or translation call can be in flight per
    session; results from a stopped/restarted generation are ignored.
    """

    def __init__(
        self,
        owner,
        session_id: int,
        sequence: int,
        region: dict,
        initial_image,
        mode: str,
        source: str,
        recognizer,
        *,
        source_label: str = "",
    ) -> None:
        super().__init__(owner)
        self.owner = owner
        self.id = session_id
        self.sequence = sequence
        self.region = dict(region)
        self.mode = str(mode or "smart").lower()
        if self.mode in {"local", "dictionary"}:
            self.mode = "smart"
        self.source = source or "auto"
        self.recognizer = recognizer
        self.source_label = source_label
        self.active = False
        self.paused = False
        self.busy = False
        self.capture_error = False
        self.generation = 0
        self.last_hash = ""
        self.candidate_hash = ""
        self.stable = 0
        self.last_text = ""
        self.last_image = initial_image
        self.last_result = None
        self.history_id: str | None = None
        self.capture_path = ""
        self.panel: LiveTranslationPanel | None = None
        self.frame: RegionFrame | None = None
        self.editing_region = False
        self._region_changed_pending = False
        self.mode_label = engine_label(self.mode)
        self.status = "working"
        self.status_text = "正在启动实时监听…"
        self.placeholder: str | None = "正在识别并翻译选区内容…"
        self.error_retryable = False
        self.start(initial_image)

    # ------------------------------------------------------------- lifecycle

    def start(self, initial_image) -> None:
        self.active = True
        self.paused = False
        self.busy = False
        self.capture_error = False
        self.generation += 1
        self.last_hash = hashlib.sha1(initial_image.tobytes()).hexdigest()
        self.candidate_hash = ""
        self.stable = 0
        self.last_text = ""
        self.last_image = initial_image
        self.last_result = None
        self.history_id = None
        directory = captures_dir()
        directory.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.capture_path = str(directory / f"live_{today}_{self.id}.png")
        try:
            initial_image.save(self.capture_path, "PNG")
        except OSError:
            pass
        region_rect = QRect(*self.region.get("rect", [0, 0, 200, 80]))
        screen_geometry = QRect(*self.region.get(
            "screen_geometry",
            [self.owner.x(), self.owner.y(), self.owner.width(), self.owner.height()],
        ))
        frame = RegionFrame(region_rect, screen_geometry, self.sequence, self)
        frame.editStarted.connect(self._begin_region_edit)
        frame.regionChanging.connect(self._preview_region_change)
        frame.regionCommitted.connect(self._commit_region_rect)
        frame.editEnded.connect(self._end_region_edit)
        frame.cancelRequested.connect(lambda: self.owner._end_live_session(self))
        if hasattr(self.owner, "_frame_color"):
            frame.set_color(self.owner._frame_color())
        if hasattr(self.owner, "_capture_protection_enabled"):
            frame.set_capture_protection(self.owner._capture_protection_enabled())
        self.frame = frame
        panel = LiveTranslationPanel()
        panel.set_background(self.owner._subtitle_bg_color(), self.owner._subtitle_bg_opacity())
        if hasattr(self.owner, "_subtitle_font_size"):
            panel.set_font(
                size=self.owner._subtitle_font_size(),
                color=self.owner._subtitle_font_color_raw(),
                family=self.owner._subtitle_font_family_raw(),
            )
        panel.pauseRequested.connect(lambda _number: self.toggle_pause())
        panel.stopRequested.connect(lambda _number: self.owner._end_live_session(self))
        panel.refreshRequested.connect(lambda _number: self.force_refresh())
        panel.retryRequested.connect(lambda _number: self.retry())
        panel.copyRequested.connect(lambda _number: self.copy_result())
        panel.sizeChanged.connect(self._panel_size_changed)
        self.panel = panel
        self.refresh_panel()
        panel.show()
        self.status = "working"
        self.status_text = "正在启动实时监听…"
        self.placeholder = "正在识别并翻译选区内容…"
        self.error_retryable = False
        self._notify()
        self.owner._ensure_live_timer()
        self._process_image(self.generation, initial_image, initial=True)

    def stop(self) -> None:
        if not self.active and self.frame is None:
            return
        self.active = False
        self.generation += 1
        self.busy = False
        self.editing_region = False
        frame, self.frame = self.frame, None
        if frame is not None:
            frame.close()
        panel, self.panel = self.panel, None
        if panel is not None:
            panel.allow_close = True
            panel.close()
            panel.deleteLater()

    def _notify(self) -> None:
        callback = getattr(self.owner, "_on_live_session_changed", None)
        if callback is not None:
            callback(self)

    def set_page_number(self, number: int) -> None:
        self.sequence = int(number)
        if self.frame is not None:
            self.frame.set_index(self.sequence)
        self._notify()

    def refresh_panel(self) -> None:
        """Render this page's own subtitle window from the session state."""
        panel = self.panel
        if panel is None:
            return
        source = f"\n{self.last_text[:70]}" if self.last_text else ""
        panel.set_pages(
            [
                {
                    "number": self.sequence,
                    "state": self.status,
                    "tooltip": f"页面 {self.sequence} · {self.mode_label} · {self.status_text}{source}",
                }
            ]
        )
        if self.placeholder is not None:
            display = self.placeholder
        elif self.last_result is not None:
            display = self.last_result.text
        else:
            display = "正在等待译文…"
        panel.render_page(
            {
                "index": self.sequence,
                "state": self.status,
                "status_text": self.status_text,
                "mode_label": self.mode_label,
                "source_text": self.last_text,
                "source_display": self._source_display(self.last_text) if self.last_text else "",
                "paused": self.paused,
                "display_text": display,
                "copy_enabled": bool(self.placeholder is None and self.last_result is not None),
                "error_retryable": self.error_retryable,
            }
        )

    def _panel_size_changed(self) -> None:
        if self.active and self.panel is not None:
            QTimer.singleShot(0, lambda: self.owner._place_live_panel(self))

    def _is_current(self, gen: int) -> bool:
        return bool(self.active and gen == self.generation)

    def _source_option_label(self) -> str:
        if self.source == "auto":
            return "自动识别"
        if self.source in OCR_LANGUAGE_LABELS:
            return OCR_LANGUAGE_LABELS[self.source]
        return language_label(self.source)

    def _source_display(self, text: str) -> str:
        if self.source == "auto":
            return language_label(detect_language(text))
        return language_label(self.source)

    def hide_chrome(self) -> None:
        if self.panel is not None:
            self.panel.hide()
        if self.frame is not None:
            self.frame.hide()

    def show_chrome(self) -> None:
        if not self.active:
            return
        if self.frame is not None:
            self.frame.show()
        if self.panel is not None:
            self.panel.show()
            self.owner._place_live_panel(self)

    # ------------------------------------------------------------- region edit

    def _begin_region_edit(self) -> None:
        if not self.active:
            return
        self.editing_region = True
        self._region_changed_pending = False
        self.candidate_hash = ""
        self.stable = 0
        self.status = "working"
        self.status_text = "正在调整翻译选区…"
        self._notify()

    def _preview_region_change(self, _rect: QRect) -> None:
        # Visual frame/handles already moved themselves.  Polling stays paused
        # until the user releases the grip; only then is OCR restarted.
        pass

    def _region_metadata_for_rect(self, rect: QRect) -> dict:
        screen = QGuiApplication.screenAt(rect.center())
        if screen is not None:
            geometry = screen.geometry()
            name = screen.name() or "display"
        else:
            old = self.region.get("screen_geometry") or [
                self.owner.x(), self.owner.y(), self.owner.width(), self.owner.height(),
            ]
            geometry = QRect(*old)
            name = self.region.get("screen") or "display"
        return {
            "rect": [rect.x(), rect.y(), rect.width(), rect.height()],
            "screen_geometry": [
                geometry.x(), geometry.y(), geometry.width(), geometry.height(),
            ],
            "local_rect": [
                rect.x() - geometry.x(), rect.y() - geometry.y(),
                rect.width(), rect.height(),
            ],
            "screen": name,
            "dpr": 1.0,
        }

    def _commit_region_rect(self, rect: QRect) -> None:
        if not self.active:
            return
        self.region = self._region_metadata_for_rect(QRect(rect))
        self._region_changed_pending = True
        # Invalidate any in-flight OCR/translation result for the old region.
        self.generation += 1
        self.busy = False
        self.capture_error = False
        self.last_hash = ""
        self.candidate_hash = ""
        self.stable = 0
        self.last_text = ""
        self.last_result = None
        self.last_image = None
        if self.history_id:
            self.owner.history.update(
                self.history_id,
                source_text="",
                translated_text="",
                capture_path=self.capture_path,
            )
            self.owner._refresh_history_list()
        self.last_result = None
        self.error_retryable = False
        if self.paused:
            self.placeholder = "选区已调整。点继续图标后重新识别并翻译。"
            self.status = "paused"
            self.status_text = "已暂停 · 选区已调整"
        else:
            self.placeholder = "正在识别并翻译选区内容…"
            self.status = "working"
            self.status_text = "已更新选区，正在重新识别…"
        self._notify()
        self.owner._mirror_live_session(self)

    def _end_region_edit(self) -> None:
        self.editing_region = False
        if not self.active:
            return
        if self._region_changed_pending:
            self._region_changed_pending = False
            if not self.paused:
                self.force_refresh()
            return
        if not self.busy:
            if self.paused:
                self.status = "paused"
                self.status_text = "已暂停 · 选区未改动"
            else:
                self.status = "listening"
                self.status_text = "监听中 · 选区未改动"
            self._notify()

    # ---------------------------------------------------------------- polling

    def _set_status(self, status: str, text: str) -> None:
        self.status = status
        self.status_text = text
        self._notify()

    def tick(self) -> None:
        if not self.active or self.paused or self.busy or self.capture_error or self.editing_region:
            return
        gen = self.generation
        try:
            image = self.owner._capture_live_region(self.region)
        except Exception as exc:
            self._capture_failed(str(exc))
            return
        if image is None:
            return
        fingerprint = hashlib.sha1(image.tobytes()).hexdigest()
        if fingerprint == self.last_hash:
            # Pixels are still the frame last handled by OCR: no OCR, no API.
            if self.candidate_hash:
                self.candidate_hash = ""
                self.stable = 0
                self._set_status("listening", "监听中 · 等待文字变化")
            return
        if fingerprint != self.candidate_hash:
            self.candidate_hash = fingerprint
            self.stable = 1
            self._set_status("changed", "检测到选区变化，等待文字稳定…")
            return
        self.stable += 1
        if self.stable < getattr(self.owner, "LIVE_STABLE_FRAMES", 2):
            self._set_status("changed", "检测到选区变化，等待文字稳定…")
            return
        self.stable = 0
        self.candidate_hash = ""
        self.last_hash = fingerprint
        self._process_image(gen, image, initial=False)

    def _process_image(self, gen: int, image, *, initial: bool) -> None:
        if not self._is_current(gen):
            return
        self.busy = True
        self.error_retryable = False
        if initial or self.last_result is None:
            self.placeholder = "正在识别并翻译选区内容…"
        self.status = "working"
        self.status_text = "正在识别选区文字…" if initial else "检测到画面变化，正在重新识别…"
        self._notify()
        worker = OcrWorker(self.recognizer, image, self.owner, live=True)
        self.owner._track_worker(worker)
        worker.stage.connect(lambda message, g=gen: self._ocr_stage(g, message))
        worker.done.connect(lambda result, g=gen, img=image: self._ocr_done(g, result, img))
        worker.failed.connect(lambda message, g=gen: self._ocr_failed(g, message))
        worker.start()

    def _ocr_stage(self, gen: int, message: str) -> None:
        if self._is_current(gen) and self.busy:
            self._set_status("working", message)

    def _ocr_done(self, gen: int, result, image) -> None:
        if not self._is_current(gen):
            return
        self.busy = False
        text = (result.text or "").strip()
        if not text:
            self.last_text = ""
            self.last_result = None
            self.placeholder = "等待选区中出现可识别的文字…"
            self.error_retryable = False
            self._set_status("listening", "监听中 · 未识别到文字")
            self.owner._mirror_live_session(self)
            return
        if text == self.last_text:
            # Pixels changed (animation, hover, caret...), words did not.
            self._set_status("listening", "监听中 · 文字没有变化")
            return

        self.last_text = text
        self.last_image = image
        self.last_result = None
        try:
            image.save(self.capture_path, "PNG")
        except OSError:
            pass
        self._update_history(translated_text="", source_lang=detect_language(text), mode=self.mode, model="")
        self.owner._mirror_live_session(self)
        self._translate(gen, text)

    def _translate(self, gen: int, text: str) -> None:
        if not self._is_current(gen):
            return
        self.busy = True
        self.placeholder = "正在翻译…"
        self.error_retryable = False
        self.status = "working"
        self.status_text = f"文字已变化，正在调用{self.mode_label}…"
        self._notify()
        worker = TranslateWorker(self.owner.service, text, self.mode, self.source, self.owner)
        self.owner._track_worker(worker)
        worker.done.connect(lambda result, g=gen: self._translation_done(result) if self._is_current(g) else None)
        worker.failed.connect(lambda message, g=gen: self._translation_failed(message) if self._is_current(g) else None)
        worker.start()

    def _translation_done(self, result) -> None:
        self.busy = False
        self.last_result = result
        self.placeholder = None
        self.error_retryable = False
        self._update_history(
            translated_text=result.text,
            source_lang=result.source_lang,
            mode=result.mode,
            model=result.model,
        )
        if self.paused:
            self.status = "paused"
            self.status_text = "已暂停 · 译文已更新"
        else:
            self.status = "listening"
            self.status_text = "监听中 · 等待文字变化"
        self._notify()
        self.owner._mirror_live_session(self)

    def _translation_failed(self, message: str) -> None:
        self.busy = False
        self.last_result = None
        self.placeholder = "这次没有翻译成功\n\n" + message
        self.error_retryable = True
        self._set_status("error", "监听中 · 可点重试图标或等文字再变化")
        self.owner._mirror_live_session(self)

    def _ocr_failed(self, message: str) -> None:
        self.busy = False
        self.last_result = None
        self.placeholder = "识别没有成功：\n" + message
        self.error_retryable = False
        self._set_status("error", "监听中 · 文字识别失败，可点刷新图标")
        self.owner._mirror_live_session(self)

    def _capture_failed(self, message: str) -> None:
        self.busy = False
        self.capture_error = True
        self.last_result = None
        self.placeholder = message + " 可点刷新图标再次抓取，或停止这个页面。"
        self.error_retryable = False
        self._set_status("error", "监听中 · 抓取失败，可重试或停止")
        self.owner._mirror_live_session(self)

    # --------------------------------------------------------------- controls

    def toggle_pause(self) -> None:
        if not self.active:
            return
        if self.paused:
            self.paused = False
            self.candidate_hash = ""
            self.stable = 0
            self.last_hash = ""
            self.status = "listening"
            self.status_text = "监听中 · 等待文字变化"
            self._notify()
            self.owner._ensure_live_timer()
        else:
            self.paused = True
            self._set_status("paused", "已暂停 · 不抓取也不调用翻译引擎")

    def force_refresh(self) -> None:
        if not self.active or self.paused or self.busy or self.editing_region:
            return
        gen = self.generation
        try:
            image = self.owner._capture_live_region(self.region)
        except Exception as exc:
            self._capture_failed(str(exc))
            return
        if image is None:
            return
        self.capture_error = False
        self.candidate_hash = ""
        self.stable = 0
        self.last_hash = hashlib.sha1(image.tobytes()).hexdigest()
        self.last_text = ""
        self.owner._ensure_live_timer()
        self._process_image(gen, image, initial=False)

    def retry(self) -> None:
        if not self.active or self.paused or self.busy or not self.last_text.strip():
            return
        self._translate(self.generation, self.last_text)

    def copy_result(self) -> None:
        if self.last_result is None:
            return
        QApplication.clipboard().setText(self.last_result.text)
        callback = getattr(self.owner, "_on_live_session_copied", None)
        if callback is not None:
            callback(self)

    def _update_history(
        self,
        *,
        translated_text: str,
        source_lang: str,
        mode: str,
        model: str,
    ) -> None:
        """Maintain exactly one history row for this live session."""
        updated = None
        if self.history_id:
            updated = self.owner.history.update(
                self.history_id,
                source_text=self.last_text,
                translated_text=translated_text,
                source_lang=source_lang,
                mode=mode,
                model=model,
                capture_path=self.capture_path,
            )
        if updated is None:
            item = self.owner.history.append(
                source_text=self.last_text,
                translated_text=translated_text,
                source_lang=source_lang,
                mode=mode,
                origin="ocr",
                model=model,
                capture_path=self.capture_path,
            )
            self.history_id = item.id
        self.owner._refresh_history_list()
