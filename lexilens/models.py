from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Entry:
    source: str
    translation: str
    brief: str = ""
    phonetic: str = ""
    reading: str = ""
    pos: str = ""

    def __post_init__(self) -> None:
        self.source = str(self.source).strip()
        self.translation = str(self.translation).strip()
        self.brief = str(self.brief or "").strip()
        self.phonetic = str(self.phonetic or "").strip()
        self.reading = str(self.reading or "").strip()
        self.pos = str(self.pos or "").strip()

    @property
    def gloss(self) -> str:
        if self.brief:
            return self.brief
        first = self.translation.splitlines()[0] if self.translation else self.source
        return first[:36] + ("…" if len(first) > 36 else "")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"source": self.source, "translation": self.translation}
        for key in ("brief", "phonetic", "reading", "pos"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Entry | None":
        # Accept the common aliases used by exported / third-party CSV files.
        source = data.get("source") or data.get("word") or data.get("term") or data.get("expression")
        translation = (
            data.get("translation")
            or data.get("meaning")
            or data.get("definition")
            or data.get("gloss")
            or data.get("zh")
        )
        if source is None or translation is None:
            return None
        source = str(source).strip()
        translation = str(translation).replace("\\n", "\n").strip()
        if not source or not translation:
            return None
        return cls(
            source=source,
            translation=translation,
            brief=str(data.get("brief") or ""),
            phonetic=str(data.get("phonetic") or ""),
            reading=str(data.get("reading") or ""),
            pos=str(data.get("pos") or ""),
        )


@dataclass
class DictionaryData:
    id: str
    name: str
    source: str
    entries: list[Entry] = field(default_factory=list)
    target: str = "zh"
    source_label: str = ""
    description: str = ""
    version: str = "1.0"
    license: str = ""
    attribution: str = ""
    origin: str = "user"
    forms: dict[str, str] = field(default_factory=dict)
    file_path: str = ""
    builtin: bool = False
    enabled: bool = True

    @property
    def count(self) -> int:
        return len(self.entries)

    @property
    def display_source(self) -> str:
        return self.source_label or self.source.upper()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "id": self.id,
            "name": self.name,
            "source": self.source,
            "source_label": self.source_label,
            "target": self.target,
            "version": self.version,
            "description": self.description,
            "license": self.license,
            "attribution": self.attribution,
            "origin": "builtin" if self.builtin else "user",
            "entries": [entry.to_dict() for entry in self.entries],
            "forms": dict(self.forms),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, path: str = "", builtin: bool = False) -> "DictionaryData":
        dictionary_id = str(data.get("id") or "").strip()
        name = str(data.get("name") or dictionary_id or "未命名词典").strip()
        source = str(data.get("source") or "").strip().lower()
        if not source:
            raise ValueError("词典缺少 source（源语言代码）。")
        if not dictionary_id:
            dictionary_id = f"user.{source}-zh.{abs(hash(name)) % 1000000:06d}"
        raw_entries = data.get("entries")
        entries: list[Entry] = []
        if isinstance(raw_entries, list):
            for item in raw_entries:
                if isinstance(item, dict):
                    entry = Entry.from_dict(item)
                    if entry:
                        entries.append(entry)
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    entry = Entry.from_dict({"source": item[0], "translation": item[1]})
                    if entry:
                        entries.append(entry)
        elif isinstance(raw_entries, dict):
            for source_term, translation in raw_entries.items():
                entry = Entry.from_dict({"source": source_term, "translation": translation})
                if entry:
                    entries.append(entry)
        forms = data.get("forms") if isinstance(data.get("forms"), dict) else {}
        clean_forms = {
            str(key).strip().lower(): str(value).strip().lower()
            for key, value in forms.items()
            if str(key).strip() and str(value).strip()
        }
        return cls(
            id=dictionary_id,
            name=name,
            source=source,
            entries=entries,
            target=str(data.get("target") or "zh").lower(),
            source_label=str(data.get("source_label") or "").strip(),
            description=str(data.get("description") or "").strip(),
            version=str(data.get("version") or "1.0"),
            license=str(data.get("license") or "").strip(),
            attribution=str(data.get("attribution") or "").strip(),
            origin=str(data.get("origin") or ("builtin" if builtin else "user")),
            forms=clean_forms,
            file_path=path,
            builtin=builtin,
        )


@dataclass
class Segment:
    source: str
    translation: str = ""
    kind: str = "word"  # word | particle | unknown | punctuation | space
    matched: bool = False
    base: str = ""
    dict_id: str = ""
    dict_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TranslationHit:
    dictionary_id: str
    dictionary_name: str
    entry: Entry

    def to_dict(self) -> dict[str, Any]:
        return {
            "dictionary_id": self.dictionary_id,
            "dictionary_name": self.dictionary_name,
            "entry": self.entry.to_dict(),
        }


@dataclass
class TranslationResult:
    text: str
    mode: str
    source_lang: str
    source_display: str
    segments: list[Segment] = field(default_factory=list)
    hits: list[TranslationHit] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    untranslated: int = 0
    model: str = ""
    elapsed_ms: int = 0
    exact: bool = False
    source_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "mode": self.mode,
            "source_lang": self.source_lang,
            "source_display": self.source_display,
            "segments": [segment.to_dict() for segment in self.segments],
            "hits": [hit.to_dict() for hit in self.hits],
            "notes": list(self.notes),
            "untranslated": self.untranslated,
            "model": self.model,
            "elapsed_ms": self.elapsed_ms,
            "exact": self.exact,
            "source_text": self.source_text,
        }
