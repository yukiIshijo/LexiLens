from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from .config import ConfigStore
from .languages import language_label
from .models import DictionaryData, Entry
from .paths import bundled_dictionaries_dir, user_dictionaries_dir
from .textnorm import derive_brief, normalize_key

SOURCE_ALIASES = {"source", "word", "term", "expression", "headword", "原文", "词条", "单词", "词语"}
TRANSLATION_ALIASES = {
    "translation", "meaning", "definition", "gloss", "zh", "translation_zh",
    "译文", "释义", "中文", "翻译", "中文释义",
}
PHONETIC_ALIASES = {"phonetic", "pronunciation", "ipa", "音标", "发音"}
READING_ALIASES = {"reading", "kana", "假名", "读音"}
BRIEF_ALIASES = {"brief", "gloss_short", "简释", "速释"}
POS_ALIASES = {"pos", "part_of_speech", "词性"}


class DictionaryImportError(Exception):
    pass


class DictionaryRepository:
    """Loads bundled and user dictionaries and keeps lookup indices warm."""

    def __init__(
        self,
        config: ConfigStore | None = None,
        builtin_dir: Path | str | None = None,
        user_dir: Path | str | None = None,
    ) -> None:
        self.config = config or ConfigStore()
        self.builtin_dir = Path(builtin_dir) if builtin_dir else bundled_dictionaries_dir()
        self.user_dir = Path(user_dir) if user_dir else user_dictionaries_dir()
        self._lock = threading.RLock()
        self._dictionaries: dict[str, DictionaryData] = {}
        self._by_dictionary: dict[str, dict[str, Entry]] = {}
        self._exact: dict[str, dict[str, tuple[Entry, DictionaryData]]] = {}
        self._forms: dict[str, dict[str, str]] = {}
        self.warnings: list[str] = []
        self.reload()

    def reload(self) -> None:
        with self._lock:
            disabled = set(self.config.get("disabled_dictionaries") or [])
            loaded: dict[str, DictionaryData] = {}
            warnings: list[str] = []
            sources: list[tuple[Path, bool]] = []
            if self.builtin_dir.exists():
                sources.extend((path, True) for path in sorted(self.builtin_dir.glob("*.json")))
            if self.user_dir.exists():
                sources.extend((path, False) for path in sorted(self.user_dir.glob("*.json")))
            for path, builtin in sources:
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(raw, dict):
                        raise ValueError("JSON 顶层必须是对象")
                    dictionary = DictionaryData.from_dict(raw, path=str(path), builtin=builtin)
                    dictionary.enabled = dictionary.id not in disabled
                    if dictionary.id in loaded:
                        warnings.append(f"已忽略 ID 重复的词典：{path.name}（{dictionary.id}）")
                        continue
                    loaded[dictionary.id] = dictionary
                except Exception as exc:
                    warnings.append(f"无法加载 {path.name}：{exc}")
            self._dictionaries = loaded
            self.warnings = warnings
            self._rebuild_indices()

    def _rebuild_indices(self) -> None:
        exact: dict[str, dict[str, tuple[Entry, DictionaryData]]] = {}
        forms: dict[str, dict[str, str]] = {}
        by_dictionary: dict[str, dict[str, Entry]] = {}
        for dictionary in self._dictionaries.values():
            if not dictionary.enabled or dictionary.target != "zh":
                continue
            by_dictionary[dictionary.id] = {
                normalize_key(entry.source): entry
                for entry in dictionary.entries
                if normalize_key(entry.source)
            }
            lang_index = exact.setdefault(dictionary.source, {})
            lang_forms = forms.setdefault(dictionary.source, {})
            for key, base in dictionary.forms.items():
                lang_forms.setdefault(normalize_key(key), normalize_key(base))
            # User dictionaries take precedence over bundled ones on a tie.
            ordered = [dictionary] + [
                item for item in self._dictionaries.values()
                if item.id != dictionary.id and item.target == "zh"
                and item.enabled and item.source == dictionary.source and not item.builtin
            ] if not dictionary.builtin else [dictionary]
            for item in ordered:
                for entry in item.entries:
                    key = normalize_key(entry.source)
                    if key:
                        lang_index[key] = (entry, item)
        self._exact = exact
        self._forms = forms
        self._by_dictionary = by_dictionary

    # ------------------------------------------------------------------ reads

    def all_dictionaries(self) -> list[DictionaryData]:
        with self._lock:
            return list(self._dictionaries.values())

    def builtin_dictionaries(self) -> list[DictionaryData]:
        return [item for item in self.all_dictionaries() if item.builtin]

    def user_dictionaries(self) -> list[DictionaryData]:
        return [item for item in self.all_dictionaries() if not item.builtin]

    def get(self, dictionary_id: str) -> DictionaryData | None:
        with self._lock:
            return self._dictionaries.get(dictionary_id)

    def enabled_dictionaries(self) -> list[DictionaryData]:
        with self._lock:
            return [item for item in self._dictionaries.values() if item.enabled]

    def for_source(self, source: str) -> list[DictionaryData]:
        with self._lock:
            return [
                item for item in self._dictionaries.values()
                if item.enabled and item.source == source and item.target == "zh"
            ]

    def source_codes(self) -> list[str]:
        codes: list[str] = []
        for code in ["en", "ja"] + [item.source for item in self.all_dictionaries()]:
            if code and code not in codes:
                codes.append(code)
        return codes

    def lookup(self, source: str, term: str, limit: int = 20) -> list[tuple[Entry, DictionaryData]]:
        key = normalize_key(term)
        source = (source or "").lower()
        if not key:
            return []
        with self._lock:
            results: list[tuple[Entry, DictionaryData]] = []
            seen: set[tuple[str, str]] = set()
            # Enabled dictionaries in load order, including any not in the
            # primary language index (kept for defensive consistency).
            for dictionary in self._dictionaries.values():
                if not dictionary.enabled or dictionary.source != source or dictionary.target != "zh":
                    continue
                entry = self._index_get(dictionary, key)
                if entry and (entry.source.casefold(), dictionary.id) not in seen:
                    results.append((entry, dictionary))
                    seen.add((entry.source.casefold(), dictionary.id))
                    if len(results) >= limit:
                        break
            return results

    def _index_get(self, dictionary: DictionaryData, key: str) -> Entry | None:
        return self._by_dictionary.get(dictionary.id, {}).get(key)

    def indexed_lookup(self, source: str, key: str) -> tuple[Entry, DictionaryData] | None:
        """Fast lookup used by LocalDictionaryTranslator (key must be normalized)."""
        source = (source or "").lower()
        lang_index = self._exact.get(source, {})
        hit = lang_index.get(key)
        if hit:
            return hit
        lang_forms = self._forms.get(source, {})
        base = lang_forms.get(key)
        if base:
            return lang_index.get(base)
        return None

    def lookup_key(self, source: str, key: str) -> tuple[Entry, DictionaryData] | None:
        with self._lock:
            return self.indexed_lookup(source, key)

    def exact_hits(self, source: str, term: str) -> list[tuple[Entry, DictionaryData]]:
        key = normalize_key(term)
        source = (source or "").lower()
        if not key:
            return []
        hits: list[tuple[Entry, DictionaryData]] = []
        for dictionary in self.for_source(source):
            entry = self._index_get(dictionary, key)
            if entry:
                hits.append((entry, dictionary))
        if not hits:
            resolved = self.indexed_lookup(source, key)
            if resolved:
                hits.append(resolved)
        return hits

    def forms_for_source(self, source: str) -> dict[str, str]:
        return self._forms.get(source, {})

    def search(self, query: str, limit: int = 200) -> list[tuple[Entry, DictionaryData]]:
        needle = normalize_key(query)
        if not needle:
            return []
        starts: list[tuple[Entry, DictionaryData]] = []
        contains: list[tuple[Entry, DictionaryData]] = []
        for dictionary in self.enabled_dictionaries():
            if dictionary.target != "zh":
                continue
            for entry in dictionary.entries:
                source_key = normalize_key(entry.source)
                if source_key == needle:
                    starts.insert(0, (entry, dictionary))
                elif source_key.startswith(needle):
                    starts.append((entry, dictionary))
                elif needle in source_key or needle in entry.translation.casefold():
                    contains.append((entry, dictionary))
                if len(starts) + len(contains) >= limit * 3:
                    break
            if len(starts) + len(contains) >= limit * 3:
                break
        starts.sort(key=lambda pair: (-len(normalize_key(pair[0].source)) if normalize_key(pair[0].source) == needle else len(pair[0].source), pair[0].source.casefold()))
        combined = starts + contains
        return combined[:limit]

    # ----------------------------------------------------------------- writes

    def _next_user_id(self, source: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", source.lower()).strip("-") or "custom"
        while True:
            candidate = f"user.{slug}-zh.{uuid.uuid4().hex[:8]}"
            if candidate not in self._dictionaries:
                return candidate

    def _save_dictionary(self, dictionary: DictionaryData) -> Path:
        if dictionary.builtin:
            raise DictionaryImportError("内置词典不可修改。")
        self.user_dir.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9._-]+", "-", dictionary.id).strip(".-") or f"user-{uuid.uuid4().hex[:8]}"
        dictionary.id = safe_id
        target = self.user_dir / f"{safe_id}.json"
        temp = target.with_suffix(".json.tmp")
        temp.write_text(json.dumps(dictionary.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, target)
        dictionary.file_path = str(target)
        return target

    def create_dictionary(
        self,
        name: str,
        source: str,
        source_label: str,
        entries: list[Entry] | None = None,
        description: str = "",
    ) -> DictionaryData:
        name = (name or "").strip()
        source = (source or "").strip().lower()
        if not name:
            raise DictionaryImportError("请填写词典名称。")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,15}", source):
            raise DictionaryImportError("源语言代码应为 1–16 位小写字母、数字、短横线或下划线，例如 ko、fr 或 pt-br。")
        if source == "zh":
            raise DictionaryImportError("目标语言为中文，源语言不能是 zh。")
        clean_name = name[:60]
        dictionary_id = f"user.{source}-zh.{uuid.uuid4().hex[:8]}"
        dictionary = DictionaryData(
            id=dictionary_id,
            name=clean_name,
            source=source,
            source_label=(source_label or language_label(source)).strip()[:40],
            entries=list(entries or []),
            description=(description or "").strip()[:240],
            license="用户自建",
            attribution="用户导入或创建",
            origin="user",
            builtin=False,
            enabled=True,
        )
        self._save_dictionary(dictionary)
        self.reload()
        return self.get(dictionary.id) or dictionary

    def update_dictionary(
        self,
        dictionary_id: str,
        *,
        name: str | None = None,
        source_label: str | None = None,
        description: str | None = None,
        entries: list[Entry] | None = None,
    ) -> DictionaryData:
        dictionary = self.get(dictionary_id)
        if not dictionary:
            raise DictionaryImportError("词典不存在。")
        if dictionary.builtin:
            raise DictionaryImportError("内置词典不可编辑，可以停用或补充导入自己的词典。")
        if name is not None:
            clean = name.strip()
            if not clean:
                raise DictionaryImportError("词典名称不能为空。")
            dictionary.name = clean[:60]
        if source_label is not None:
            dictionary.source_label = source_label.strip()[:40] or language_label(dictionary.source)
        if description is not None:
            dictionary.description = description.strip()[:240]
        if entries is not None:
            dictionary.entries = list(entries)
        self._save_dictionary(dictionary)
        self.reload()
        return self.get(dictionary.id) or dictionary

    def delete_user_dictionary(self, dictionary_id: str) -> None:
        dictionary = self.get(dictionary_id)
        if not dictionary:
            return
        if dictionary.builtin:
            raise DictionaryImportError("内置词典不可删除，可以在词典列表中停用。")
        target = Path(dictionary.file_path).resolve()
        root = self.user_dir.resolve()
        if target.parent != root:
            raise DictionaryImportError("出于安全考虑，只能删除用户词典目录内的文件。")
        if target.exists():
            target.unlink()
        disabled = [item for item in (self.config.get("disabled_dictionaries") or []) if item != dictionary_id]
        self.config.set("disabled_dictionaries", disabled)
        self.reload()

    def set_enabled(self, dictionary_id: str, enabled: bool) -> None:
        dictionary = self.get(dictionary_id)
        if not dictionary:
            return
        disabled = set(self.config.get("disabled_dictionaries") or [])
        if enabled:
            disabled.discard(dictionary_id)
        else:
            disabled.add(dictionary_id)
        self.config.set("disabled_dictionaries", sorted(disabled))
        dictionary.enabled = enabled
        self.reload()

    def import_file(
        self,
        path: Path | str,
        *,
        name: str = "",
        source: str = "",
        source_label: str = "",
        description: str = "",
    ) -> DictionaryData:
        path = Path(path)
        if not path.exists() or not path.is_file():
            raise DictionaryImportError("找不到要导入的文件。")
        if path.stat().st_size > 80 * 1024 * 1024:
            raise DictionaryImportError("文件超过 80 MB，请先拆分后再导入。")
        suffix = path.suffix.lower()
        parsed = self.parse_import_file(path)
        chosen_name = name.strip() or parsed.get("name") or path.stem
        chosen_source = source.strip().lower() or parsed.get("source") or ""
        if not chosen_source:
            raise DictionaryImportError("请指定这份词典的源语言代码（例如 ko 或 fr）。")
        entries: list[Entry] = parsed["entries"]
        if not entries:
            raise DictionaryImportError("文件中没有可用词条。请确认包含原文和中文释义两列。")
        label = source_label.strip() or parsed.get("source_label") or language_label(chosen_source)
        dictionary = DictionaryData(
            id="pending",
            name=chosen_name,
            source=chosen_source,
            source_label=label,
            entries=entries,
            description=description.strip() or f"从 {path.name} 导入",
            version=str(parsed.get("version") or "1.0"),
            license=str(parsed.get("license") or "用户导入"),
            attribution=str(parsed.get("attribution") or f"用户导入：{path.name}"),
            origin="user",
            forms=parsed.get("forms", {}) if (parsed.get("source") or chosen_source) == chosen_source else {},
            builtin=False,
            enabled=True,
        )
        dictionary.id = self._next_user_id(chosen_source)
        self._save_dictionary(dictionary)
        self.reload()
        return self.get(dictionary.id) or dictionary

    def export_dictionary(self, dictionary_id: str, path: Path | str) -> None:
        dictionary = self.get(dictionary_id)
        if not dictionary:
            raise DictionaryImportError("词典不存在。")
        path = Path(path)
        if path.suffix.lower() == ".csv":
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["source", "translation", "phonetic", "reading", "brief", "pos"])
                for entry in dictionary.entries:
                    writer.writerow([entry.source, entry.translation, entry.phonetic, entry.reading, entry.brief, entry.pos])
        else:
            path.write_text(json.dumps(dictionary.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def write_template_csv(path: Path | str) -> None:
        with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["source", "translation", "phonetic", "reading", "brief", "pos"])
            writer.writerow(["안녕하세요", "你好", "", "", "你好", "感叹词"])
            writer.writerow(["감사합니다", "谢谢", "", "", "谢谢", "感叹词"])

    @staticmethod
    def parse_import_file(path: Path) -> dict[str, Any]:
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
            except (UnicodeError, ValueError) as exc:
                raise DictionaryImportError(f"JSON 文件无法解析：{exc}") from exc
            return _parse_json_payload(raw, path.stem)
        if suffix in {".csv", ".tsv", ".txt"}:
            text = _read_text_file(path)
            return _parse_delimited_payload(text, suffix)
        raise DictionaryImportError("仅支持 JSON、CSV、TSV 或 TXT 文件。")


def _read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DictionaryImportError("无法识别文件编码，请另存为 UTF-8 后重试。")


def _parse_json_payload(raw: Any, fallback_name: str) -> dict[str, Any]:
    if isinstance(raw, dict):
        if isinstance(raw.get("entries"), (list, dict)):
            try:
                dictionary = DictionaryData.from_dict(raw)
            except Exception as exc:
                raise DictionaryImportError(f"词典 JSON 格式不正确：{exc}") from exc
            return {
                "name": dictionary.name,
                "source": dictionary.source,
                "source_label": dictionary.source_label,
                "entries": dictionary.entries,
                "forms": dictionary.forms,
                "license": dictionary.license,
                "attribution": dictionary.attribution,
                "version": dictionary.version,
            }
        # A plain {"word": "释义"} mapping is the easiest format to generate.
        if raw and all(not isinstance(value, (dict, list)) for value in raw.values()):
            entries: list[Entry] = []
            for source, translation in raw.items():
                entry = Entry.from_dict({"source": source, "translation": translation})
                if entry:
                    entries.append(entry)
            return {"name": fallback_name, "source": "", "source_label": "", "entries": _finalize_entries(entries)}
        raise DictionaryImportError("JSON 应为 {\"source\":\"...\",\"entries\":[...]} 或 {\"单词\":\"释义\"} 格式。")
    if isinstance(raw, list):
        entries: list[Entry] = []
        for item in raw:
            if isinstance(item, dict):
                entry = Entry.from_dict(item)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                entry = Entry.from_dict({"source": item[0], "translation": item[1]})
            else:
                entry = None
            if entry:
                entries.append(entry)
        return {"name": fallback_name, "source": "", "source_label": "", "entries": _finalize_entries(entries)}
    raise DictionaryImportError("JSON 顶层必须是对象或数组。")


def _parse_delimited_payload(text: str, suffix: str) -> dict[str, Any]:
    if not text.strip():
        raise DictionaryImportError("文件为空。")
    sample = "\n".join(text.splitlines()[:30])
    delimiter = "\t" if suffix == ".tsv" else ","
    if suffix == ".txt":
        delimiter = "\t" if sample.count("\t") >= sample.count(",") and "\t" in sample else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delimiter = dialect.delimiter
    except csv.Error:
        pass
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise DictionaryImportError("文件为空。")
    header = [re.sub(r"^\ufeff", "", cell).strip().casefold() for cell in rows[0]]
    mapping: dict[str, int] = {}
    for index, title in enumerate(header):
        if title in SOURCE_ALIASES:
            mapping.setdefault("source", index)
        elif title in TRANSLATION_ALIASES:
            mapping.setdefault("translation", index)
        elif title in PHONETIC_ALIASES:
            mapping.setdefault("phonetic", index)
        elif title in READING_ALIASES:
            mapping.setdefault("reading", index)
        elif title in BRIEF_ALIASES:
            mapping.setdefault("brief", index)
        elif title in POS_ALIASES:
            mapping.setdefault("pos", index)
    has_header = "source" in mapping and "translation" in mapping
    if not has_header:
        mapping = {"source": 0, "translation": 1}
    entries: list[Entry] = []
    for row in rows[1:] if has_header else rows:
        if len(row) <= max(mapping.values()):
            continue
        payload = {key: row[index] for key, index in mapping.items() if index < len(row)}
        entry = Entry.from_dict(payload)
        if entry:
            entries.append(entry)
    return {"name": "", "source": "", "source_label": "", "entries": _finalize_entries(entries)}


def _finalize_entries(entries: list[Entry]) -> list[Entry]:
    deduped: dict[str, Entry] = {}
    for entry in entries:
        if not entry.brief:
            entry.brief = derive_brief(entry.translation, entry.source)
        key = normalize_key(entry.source)
        if key:
            deduped[key] = entry
    return list(deduped.values())
