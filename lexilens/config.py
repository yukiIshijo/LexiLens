from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from .errors import SecretStoreError
from .paths import config_path
from .security import protect_secret, unprotect_secret

DEFAULT_CONFIG: dict[str, Any] = {
    "source_lang": "auto",
    "translate_mode": "smart",
    "deepseek_base_url": "https://api.deepseek.com",
    "deepseek_model": "deepseek-chat",
    "deepseek_api_key_enc": "",
    "disabled_dictionaries": [],
    "ocr_lang": "auto",
    "ocr_mode": "smart",
    "subtitle_bg_color": "#0C2228",
    "subtitle_bg_opacity": 96,
    "subtitle_font_size": 26,
    "subtitle_font_color": "",
    "subtitle_font_family": "",
    "frame_color": "#F08A6C",
    "capture_protection": True,
    "ocr_auto_translate": True,
    "translator_geometry": "",
    "ocr_geometry": "",
    "onboarding_seen": False,
}


class ConfigStore:
    """JSON settings with DPAPI-protected DeepSeek key.

    The DEEPSEEK_API_KEY environment variable takes precedence over the saved
    key; it is convenient for power users and never written to disk.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else config_path()
        self._lock = threading.RLock()
        self._data: dict[str, Any] = dict(DEFAULT_CONFIG)
        self._load_error = ""
        self.load()

    def load(self) -> None:
        with self._lock:
            self._data = dict(DEFAULT_CONFIG)
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        # 1.3.x used "local" for the dictionary-only engine.
                        # 1.4.0 makes "smart" (DeepSeek when configured, else
                        # local neural sentence translation) the default.
                        if raw.get("translate_mode") == "local":
                            raw["translate_mode"] = "smart"
                        if raw.get("ocr_mode") == "local":
                            raw["ocr_mode"] = "smart"
                        self._data.update(raw)
                except (OSError, ValueError) as exc:
                    self._load_error = f"配置文件无法读取，已使用默认设置：{exc}"

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, DEFAULT_CONFIG.get(key, default))

    def set(self, key: str, value: Any, *, save: bool = True) -> None:
        with self._lock:
            self._data[key] = value
            if save:
                self.save()

    def update(self, values: dict[str, Any], *, save: bool = True) -> None:
        with self._lock:
            self._data.update(values)
            if save:
                self.save()

    @property
    def load_error(self) -> str:
        return self._load_error

    def set_api_key(self, api_key: str) -> None:
        api_key = (api_key or "").strip()
        self.set("deepseek_api_key_enc", protect_secret(api_key) if api_key else "")

    def stored_api_key(self) -> str:
        token = str(self.get("deepseek_api_key_enc") or "")
        if not token:
            return ""
        try:
            return unprotect_secret(token)
        except SecretStoreError:
            return ""

    def api_key(self) -> str:
        env_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        return env_key or self.stored_api_key()

    def api_key_source(self) -> str:
        if os.environ.get("DEEPSEEK_API_KEY", "").strip():
            return "env"
        if str(self.get("deepseek_api_key_enc") or ""):
            return "saved"
        return "none"

    def has_api_key(self) -> bool:
        return bool(self.api_key())
