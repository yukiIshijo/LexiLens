"""Lazy, thread-safe RapidOCR wrapper used by the screen OCR companion."""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

from .errors import OCRUnavailableError
from .languages import LANGUAGE_LABELS

OCR_LANGUAGE_IDS = ("auto", "ja", "en", "zh")
OCR_LANGUAGE_LABELS = {
    "auto": "自动 · 日/英/中混合",
    "ja": "日语（兼顾英文）",
    "en": "English",
    "zh": "简体中文",
}


@dataclass
class OcrLine:
    text: str
    score: float = 0.0
    box: list[list[float]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OcrResult:
    text: str
    lines: list[OcrLine]
    elapsed_ms: int
    language: str
    engine: str = "RapidOCR · PP-OCRv6 (ONNX)"
    image_size: tuple[int, int] = (0, 0)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def mean_score(self) -> float:
        if not self.lines:
            return 0.0
        return sum(line.score for line in self.lines) / len(self.lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "lines": [line.to_dict() for line in self.lines],
            "elapsed_ms": self.elapsed_ms,
            "language": self.language,
            "engine": self.engine,
            "image_size": list(self.image_size),
        }


def _prepare_image(image):
    """Add a quiet margin and upscale small captures for better recognition."""
    from PIL import Image, ImageOps

    if isinstance(image, (str, bytes)):
        return image
    rgb = image.convert("RGB")
    w, h = rgb.size
    bordered = ImageOps.expand(rgb, border=18, fill=(255, 255, 255))
    bw, bh = bordered.size
    scale = 1.0
    if bw < 900 and bh < 1800:
        scale = 2.0
    elif bw < 560:
        scale = 1.6
    if scale > 1.0:
        target = (min(int(bw * scale), 2800), min(int(bh * scale), 3600))
        if target[0] > bw and target[1] > bh:
            bordered = bordered.resize(target, Image.Resampling.LANCZOS)
    return bordered


class OcrRecognizer:
    def __init__(self, language: str = "auto") -> None:
        self.language = language if language in OCR_LANGUAGE_IDS else "auto"
        self._engine = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._engine is not None

    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr import RapidOCR
        except Exception as exc:  # pragma: no cover - depends on local install
            raise OCRUnavailableError(
                "OCR 引擎未安装。请运行 install.cmd 安装依赖，或使用已构建的便携版。"
            ) from exc
        try:
            # PP-OCRv6 small is bundled with rapidocr and is multilingual
            # (Chinese, Japanese and English), so the same offline model can
            # serve every UI option without a first-run download.
            self._engine = RapidOCR(params={"Global.log_level": "error"})
        except Exception as exc:
            raise OCRUnavailableError(
                f"OCR 模型加载失败：{exc}。请确认安装完整，且 models 目录存在。"
            ) from exc
        return self._engine

    def warmup(self) -> None:
        with self._lock:
            self._get_engine()

    def recognize(self, image, *, live: bool = False) -> OcrResult:
        from PIL import Image

        started = time.perf_counter()
        try:
            if isinstance(image, Image.Image):
                source_size = image.size
                prepared = image.convert("RGB") if live else _prepare_image(image)
            else:
                with Image.open(image) as opened:
                    rgb = opened.convert("RGB")
                    source_size = rgb.size
                    prepared = rgb if live else _prepare_image(rgb)
        except Exception as exc:
            raise OCRUnavailableError(f"图片无法读取：{exc}") from exc
        if min(source_size) < 8:
            raise OCRUnavailableError("选区太小，请拖选一块包含文字的屏幕区域。")
        with self._lock:
            engine = self._get_engine()
            try:
                # Live captures already come from a crisp screen crop.  Skip
                # extra upscaling and the 180-degree classifier: that cuts a
                # typical single-line frame from ~2.4 s to ~1.4 s on CPU.
                raw = engine(prepared, use_cls=False) if live else engine(prepared)
            except Exception as exc:
                raise OCRUnavailableError(f"文字识别失败：{exc}") from exc
        lines = self._parse_output(raw)
        text = "\n".join(line.text for line in lines).strip()
        return OcrResult(
            text=text,
            lines=lines,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            language=self.language,
            image_size=(int(source_size[0]), int(source_size[1])),
        )

    @staticmethod
    def _parse_output(raw: Any) -> list[OcrLine]:
        if raw is None:
            return []
        txts = getattr(raw, "txts", None)
        if txts is None:
            return []
        boxes = getattr(raw, "boxes", None)
        scores = getattr(raw, "scores", None)
        lines: list[OcrLine] = []
        for index, text in enumerate(txts or []):
            value = str(text or "").strip()
            if not value:
                continue
            score = 0.0
            try:
                score = float(scores[index]) if scores is not None and index < len(scores) else 0.0
            except (TypeError, ValueError, IndexError):
                score = 0.0
            box = None
            try:
                if boxes is not None and index < len(boxes):
                    box = [
                        [round(float(point[0]), 1), round(float(point[1]), 1)]
                        for point in boxes[index]
                    ]
            except (TypeError, ValueError, IndexError):
                box = None
            lines.append(OcrLine(text=value, score=score, box=box))
        lines.sort(key=lambda line: (round((line.box[0][1] if line.box else 0) / 12), (line.box[0][0] if line.box else 0)))
        return lines


def ocr_language_label(code: str) -> str:
    return OCR_LANGUAGE_LABELS.get(code, LANGUAGE_LABELS.get(code, code))
