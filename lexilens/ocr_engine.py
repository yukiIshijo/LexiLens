"""Lazy, thread-safe RapidOCR wrapper used by the screen OCR companion."""

from __future__ import annotations

import re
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
        lines = merge_ocr_lines(self._parse_output(raw))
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
        return lines


def ocr_language_label(code: str) -> str:
    return OCR_LANGUAGE_LABELS.get(code, LANGUAGE_LABELS.get(code, code))


# --------------------------------------------------------------- line layout

_BLOCK_START = re.compile(
    r"^\s*(?:[•·●○▪◦▫‣⁃※]\s*"
    r"|[*-]\s+"
    r"|\d{1,3}(?:[.)．]\s+|[、]\s*)"
    r"|[（(]\s*\d+\s*[）)]"
    r"|[①-⑳]"
    r"|#+\s+)",
    re.UNICODE,
)
_CONTINUATION_WORDS = {
    "a", "an", "the", "and", "or", "but", "nor", "so", "yet", "for", "of", "to", "in", "on",
    "at", "by", "from", "with", "without", "into", "onto", "about", "over", "under", "between",
    "that", "which", "who", "whom", "whose", "where", "when", "while", "if", "because",
    "although", "though", "as", "than", "then", "is", "are", "was", "were", "be", "been",
    "being", "am", "has", "have", "had", "do", "does", "did", "will", "would", "can",
    "could", "shall", "should", "may", "might", "must", "not", "no", "very", "more", "most",
    "some", "any", "each", "every", "such", "this", "these", "those", "my", "your", "his",
    "her", "its", "our", "their",
}
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "no", "fig", "e.g", "i.e",
}
_CLOSING_PUNCT = "」』”’\"'）)\]】》〉"
_SENTENCE_END = "。．.!！?？…‥"


def _is_cjk(ch: str) -> bool:
    """True for CJK characters and CJK/full-width punctuation (no spaces between them)."""
    if not ch:
        return False
    code = ord(ch)
    return (
        0x3000 <= code <= 0x30FF  # CJK punctuation, hiragana, katakana
        or 0x3400 <= code <= 0x9FFF  # CJK ideographs
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF  # full-width forms
    )


def _line_box(line: OcrLine) -> tuple[float, float, float, float] | None:
    if not line.box:
        return None
    try:
        xs = [float(point[0]) for point in line.box]
        ys = [float(point[1]) for point in line.box]
    except (TypeError, ValueError, IndexError):
        return None
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _box_height(metrics: tuple[float, float, float, float]) -> float:
    return max(1.0, metrics[3] - metrics[1])


def _row_separator(left_text: str, right_text: str, gap: float, height: float) -> str:
    """Choose spacing when joining OCR boxes that sit on the same visual row."""
    if not left_text or not right_text:
        return ""
    left, right = left_text[-1], right_text[0]
    if right in ",.;:!?%)]}，。、；：！？）】」』”’":
        return ""
    if left in "([{（【「『“‘":
        return ""
    if _is_cjk(left) or _is_cjk(right):
        return ""
    if left == "-" and len(left_text) > 1 and left_text[-2].isalnum() and right.isalpha():
        return ""
    if gap > max(1.0, height * 0.08):
        return " "
    if left in ",;:!?.":
        return " "
    return ""


def _merge_row(members: list[tuple[OcrLine, tuple[float, float, float, float]]]) -> OcrLine:
    members = sorted(members, key=lambda item: item[1][0])
    if len(members) == 1:
        line, _metrics = members[0]
        return OcrLine(text=line.text, score=line.score, box=line.box)
    heights = [_box_height(metrics) for _, metrics in members]
    height = sum(heights) / len(heights)
    text = members[0][0].text.strip()
    total_weight = max(1, len(text))
    score_sum = members[0][0].score * total_weight
    previous_right = members[0][1][2]
    for line, metrics in members[1:]:
        piece = line.text.strip()
        gap = metrics[0] - previous_right
        text += _row_separator(text, piece, gap, height) + piece
        weight = max(1, len(piece))
        score_sum += line.score * weight
        total_weight += weight
        previous_right = max(previous_right, metrics[2])
    x0 = min(metrics[0] for _, metrics in members)
    y0 = min(metrics[1] for _, metrics in members)
    x1 = max(metrics[2] for _, metrics in members)
    y1 = max(metrics[3] for _, metrics in members)
    return OcrLine(
        text=text,
        score=score_sum / total_weight,
        box=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
    )


def _group_visual_rows(lines: list[OcrLine]) -> list[OcrLine]:
    """Group OCR boxes into visual lines, sort left-to-right, and merge each row."""
    boxed: list[tuple[OcrLine, tuple[float, float, float, float]]] = []
    unboxed: list[OcrLine] = []
    for line in lines:
        metrics = _line_box(line)
        if metrics is None:
            unboxed.append(line)
        else:
            boxed.append((line, metrics))
    if not boxed:
        return [OcrLine(text=line.text, score=line.score, box=line.box) for line in unboxed]

    rows: list[dict[str, Any]] = []
    for line, metrics in sorted(
        boxed, key=lambda item: ((item[1][1] + item[1][3]) / 2.0, item[1][0])
    ):
        center = (metrics[1] + metrics[3]) / 2.0
        height = _box_height(metrics)
        best = None
        best_distance = float("inf")
        for row in rows:
            distance = abs(center - row["center"])
            tolerance = max(height, row["height"]) * 0.55
            vertical_overlap = min(metrics[3], row["y1"]) - max(metrics[1], row["y0"])
            if distance <= tolerance and (vertical_overlap > 0 or distance <= row["height"] * 0.45):
                if distance < best_distance:
                    best, best_distance = row, distance
        if best is None:
            rows.append({
                "members": [(line, metrics)],
                "center": center,
                "height": height,
                "y0": metrics[1],
                "y1": metrics[3],
            })
        else:
            best["members"].append((line, metrics))
            members = best["members"]
            best["center"] = sum(
                (item[1][1] + item[1][3]) / 2.0 for item in members
            ) / len(members)
            best["height"] = sum(_box_height(item[1]) for item in members) / len(members)
            best["y0"] = min(best["y0"], metrics[1])
            best["y1"] = max(best["y1"], metrics[3])

    rows.sort(key=lambda row: (row["center"], row["y0"]))
    merged = [_merge_row(row["members"]) for row in rows]
    # Boxless lines keep their original relative order after boxed rows.
    merged.extend(OcrLine(text=line.text, score=line.score, box=line.box) for line in unboxed)
    return merged


def _ends_sentence(text: str) -> bool:
    core = str(text or "").rstrip()
    while core and core[-1] in _CLOSING_PUNCT:
        core = core[:-1]
    if not core:
        return False
    if core[-1] not in _SENTENCE_END:
        return False
    if core.endswith("."):
        match = re.search(r"([A-Za-z][A-Za-z.]*)$", core)
        if match and match.group(1).lower().rstrip(".") in _ABBREVIATIONS:
            return False
    return True


def _starts_block(text: str) -> bool:
    return bool(_BLOCK_START.match(str(text or "")))


def _is_wrapped_continuation(previous: OcrLine, current: OcrLine) -> bool:
    """Detect a purely visual line wrap inside one sentence/paragraph.

    Intentional newlines are preserved for sentence endings, bullet/numbered
    list items, headings, and paragraph-sized vertical gaps.
    """
    left = str(previous.text or "").strip()
    right = str(current.text or "").strip()
    if not left or not right:
        return False
    if _ends_sentence(left) or _starts_block(right):
        return False
    prev_box = _line_box(previous)
    next_box = _line_box(current)
    if prev_box is not None and next_box is not None:
        height = max(_box_height(prev_box), _box_height(next_box))
        gap = next_box[1] - prev_box[3]
        if gap > height * 0.9:
            return False
    left_last, right_first = left[-1], right[0]
    if _is_cjk(left_last) or _is_cjk(right_first):
        # Do not glue a Japanese/Chinese line to a new English sentence.
        if _is_cjk(left_last) and right_first.isascii() and right_first.isupper():
            return False
        return True
    if right_first in ",.;:!?%)]}":
        return True
    if left_last == "-" and len(left) >= 2 and left[-2].isalnum() and right_first.isalpha():
        return True
    if right_first.islower():
        return True
    if left_last in ",;:([{":
        return True
    last_word = re.search(r"([A-Za-z][A-Za-z']*)\W*$", left)
    if last_word and last_word.group(1).lower() in _CONTINUATION_WORDS:
        return True
    return False


def _wrapped_separator(left_text: str, right_text: str) -> str:
    if not left_text or not right_text:
        return ""
    left, right = left_text[-1], right_text[0]
    if _is_cjk(left) or _is_cjk(right):
        return ""
    if left == "-" and len(left_text) > 1 and left_text[-2].isalnum() and right.isalpha():
        return ""
    if right in ",.;:!?%)]}":
        return ""
    if left in "([{":
        return ""
    return " "


def _combine_wrapped(previous: OcrLine, current: OcrLine) -> OcrLine:
    left = str(previous.text or "").strip()
    right = str(current.text or "").strip()
    text = left + _wrapped_separator(left, right) + right
    prev_box = _line_box(previous)
    next_box = _line_box(current)
    box = None
    if prev_box is not None and next_box is not None:
        box = [
            [min(prev_box[0], next_box[0]), min(prev_box[1], next_box[1])],
            [max(prev_box[2], next_box[2]), min(prev_box[1], next_box[1])],
            [max(prev_box[2], next_box[2]), max(prev_box[3], next_box[3])],
            [min(prev_box[0], next_box[0]), max(prev_box[3], next_box[3])],
        ]
    weight_a, weight_b = max(1, len(left)), max(1, len(right))
    score = (previous.score * weight_a + current.score * weight_b) / (weight_a + weight_b)
    return OcrLine(text=text, score=score, box=box)


def merge_ocr_lines(lines: list[OcrLine]) -> list[OcrLine]:
    """Rebuild logical OCR lines from RapidOCR boxes.

    1. Boxes on the same visual row are sorted left-to-right and joined with
       language-aware spacing instead of being separated by newlines.
    2. Soft-wrapped continuation lines inside one sentence/paragraph are joined
       back together, while sentence breaks, list items and paragraph gaps keep
       their line breaks.
    """
    visual_lines = _group_visual_rows(list(lines or []))
    if not visual_lines:
        return []
    logical: list[OcrLine] = []
    for line in visual_lines:
        if logical and _is_wrapped_continuation(logical[-1], line):
            logical[-1] = _combine_wrapped(logical[-1], line)
        else:
            logical.append(OcrLine(
                text=str(line.text or "").strip(),
                score=line.score,
                box=line.box,
            ))
    return logical
