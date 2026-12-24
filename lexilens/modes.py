"""Shared engine keys and labels for the translator and live OCR windows."""

from __future__ import annotations

ENGINE_LABELS = {
    "smart": "智能翻译",
    "neural": "本地神经",
    "dictionary": "本地词典",
    "local": "本地词典",
    "deepseek": "DeepSeek",
}


def engine_label(mode: str) -> str:
    return ENGINE_LABELS.get(str(mode or "smart").lower(), str(mode))


def normalize_translate_mode(value) -> str:
    """Map old/new stored values to a translator UI mode key."""
    mode = str(value or "smart").lower()
    if mode in {"smart", "neural", "dictionary", "deepseek"}:
        return mode
    if mode == "local":
        return "dictionary"
    return "smart"


def normalize_ocr_mode(value) -> str:
    """The OCR app offers smart / local-neural / explicit DeepSeek."""
    mode = str(value or "smart").lower()
    if mode in {"smart", "neural", "deepseek"}:
        return mode
    if mode in {"local", "dictionary"}:
        return "smart"
    return "smart"
