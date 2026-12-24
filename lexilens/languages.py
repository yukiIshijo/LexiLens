from __future__ import annotations

import re

LANGUAGE_LABELS: dict[str, str] = {
    "auto": "自动识别",
    "en": "英语",
    "ja": "日语",
    "zh": "中文",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "pt": "葡萄牙语",
    "ru": "俄语",
    "it": "意大利语",
    "ar": "阿拉伯语",
    "th": "泰语",
    "vi": "越南语",
    "id": "印度尼西亚语",
}


def language_label(code: str) -> str:
    code = (code or "").lower()
    if code in LANGUAGE_LABELS:
        return LANGUAGE_LABELS[code]
    return code.upper() if code else "未知语言"


def detect_language(text: str) -> str:
    if re.search(r"[\u3040-\u30ff\u31f0-\u31ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar"
    return "en"


def is_cjk_language(code: str) -> bool:
    return code in {"ja", "zh", "ko"}


def source_option_labels(codes: list[str]) -> dict[str, str]:
    labels: dict[str, str] = {"auto": "自动识别"}
    for code in codes:
        labels[code] = language_label(code)
    labels.setdefault("en", "英语")
    labels.setdefault("ja", "日语")
    return labels
