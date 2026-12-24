from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from .paths import history_path
from .textnorm import first_line


@dataclass
class HistoryItem:
    id: str
    created_at: str
    source_text: str
    translated_text: str
    source_lang: str
    mode: str
    origin: str = "translator"
    model: str = ""
    capture_path: str = ""

    @property
    def source_preview(self) -> str:
        return first_line(self.source_text.replace("\n", " "), 54)

    @property
    def translated_preview(self) -> str:
        return first_line(self.translated_text.replace("\n", " "), 64)

    def display_time(self) -> str:
        try:
            stamp = datetime.fromisoformat(self.created_at)
            return stamp.strftime("%m月%d日 %H:%M")
        except ValueError:
            return self.created_at[:16]


class HistoryStore:
    def __init__(self, path: str | os.PathLike | None = None, limit: int = 120) -> None:
        self.path = path or history_path()
        self.limit = limit
        self._lock = threading.RLock()
        self._items: list[HistoryItem] = []
        self.load()

    def load(self) -> None:
        with self._lock:
            self._items = []
            try:
                if not os.path.exists(self.path):
                    return
                with open(self.path, "r", encoding="utf-8") as handle:
                    raw = json.load(handle)
                for item in raw if isinstance(raw, list) else []:
                    try:
                        self._items.append(HistoryItem(**item))
                    except (TypeError, KeyError):
                        continue
            except (OSError, ValueError):
                self._items = []

    def save(self) -> None:
        with self._lock:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            tmp = str(self.path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump([asdict(item) for item in self._items], handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def items(self) -> list[HistoryItem]:
        with self._lock:
            return list(self._items)

    def append(
        self,
        source_text: str,
        translated_text: str,
        source_lang: str,
        mode: str,
        origin: str = "translator",
        model: str = "",
        capture_path: str = "",
    ) -> HistoryItem:
        with self._lock:
            item = HistoryItem(
                id=uuid.uuid4().hex,
                created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                source_text=source_text,
                translated_text=translated_text,
                source_lang=source_lang,
                mode=mode,
                origin=origin,
                model=model,
                capture_path=capture_path,
            )
            self._items.insert(0, item)
            self._items = self._items[: self.limit]
            self.save()
            return item

    def delete(self, item_id: str) -> None:
        with self._lock:
            self._items = [item for item in self._items if item.id != item_id]
            self.save()

    def update(self, item_id: str, **changes) -> HistoryItem | None:
        with self._lock:
            for item in self._items:
                if item.id == item_id:
                    for key, value in changes.items():
                        if hasattr(item, key):
                            setattr(item, key, value)
                    self.save()
                    return item
            return None

    def clear(self, origin: str | None = None) -> None:
        with self._lock:
            if origin is None:
                self._items = []
            else:
                self._items = [item for item in self._items if item.origin != origin]
            self.save()
