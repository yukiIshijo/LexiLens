from __future__ import annotations

import csv
import json

import pytest

from lexilens.dictionaries import DictionaryImportError, DictionaryRepository
from lexilens.models import Entry


def test_create_add_translate_disable_and_delete_custom_dictionary(service, repository):
    created = repository.create_dictionary(
        name="韩汉小词典",
        source="ko",
        source_label="한국어",
        entries=[Entry(source="안녕하세요", translation="你好", brief="你好")],
        description="测试自建词典",
    )
    assert created.id.startswith("user.ko-zh.")
    assert created.count == 1
    assert "ko" in repository.source_codes()

    result = service.translate("안녕하세요", "local", "auto")
    assert result.source_lang == "ko" and result.text == "你好" and result.exact

    repository.update_dictionary(
        created.id,
        entries=[Entry(source="안녕하세요", translation="你好；您好", brief="你好"), Entry(source="감사합니다", translation="谢谢", brief="谢谢")],
    )
    assert service.translate("감사합니다", "local", "ko").text == "谢谢"
    repository.set_enabled(created.id, False)
    with pytest.raises(Exception):
        service.translate("감사합니다", "local", "ko")
    repository.set_enabled(created.id, True)
    assert service.translate("감사합니다", "local", "ko").text == "谢谢"

    repository.delete_user_dictionary(created.id)
    assert repository.get(created.id) is None
    assert not list(repository.user_dir.glob("*.json"))


def test_csv_import_and_export_roundtrip(repository, tmp_path, service):
    source = tmp_path / "fr.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["source", "translation", "phonetic", "reading", "brief", "pos"])
        writer.writerow(["bonjour", "你好；早上好", "bɔ̃ʒuʁ", "", "你好", "感叹词"])
        writer.writerow(["merci", "谢谢", "mɛʁsi", "", "谢谢", "感叹词"])
    imported = repository.import_file(source, source="fr", source_label="法语")
    assert imported.count == 2
    assert imported.source == "fr"
    assert service.translate("bonjour", "local", "fr").text == "你好"
    assert service.translate("merci", "local", "fr").text == "谢谢"

    exported = tmp_path / "export.csv"
    repository.export_dictionary(imported.id, exported)
    assert "bonjour" in exported.read_text(encoding="utf-8-sig")
    exported_json = tmp_path / "export.json"
    repository.export_dictionary(imported.id, exported_json)
    payload = json.loads(exported_json.read_text(encoding="utf-8"))
    assert payload["source"] == "fr" and len(payload["entries"]) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"hola": "你好", "gracias": "谢谢"},
        [{"source": "hola", "translation": "你好"}, {"word": "gracias", "meaning": "谢谢"}],
    ],
)
def test_import_json_mapping_and_list(repository, tmp_path, payload):
    path = tmp_path / "spanish.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    dictionary = repository.import_file(path, name="西语小词典", source="es", source_label="西班牙语")
    assert dictionary.count == 2
    assert repository.exact_hits("es", "hola")[0][0].gloss == "你好"


def test_import_plain_two_column_txt(repository, tmp_path):
    path = tmp_path / "de.txt"
    path.write_text("danke\t谢谢\nhallo\t你好\n", encoding="utf-8")
    dictionary = repository.import_file(path, source="de", source_label="德语")
    assert dictionary.count == 2
    assert repository.exact_hits("de", "danke")[0][0].brief == "谢谢"


def test_invalid_imports_and_protected_builtins(repository, tmp_path):
    with pytest.raises(DictionaryImportError):
        repository.create_dictionary("坏代码", "zh", "中文", [])
    with pytest.raises(DictionaryImportError):
        repository.create_dictionary("坏代码", "Not A Code!", "x", [])
    with pytest.raises(DictionaryImportError):
        repository.delete_user_dictionary("builtin.en-zh")
    with pytest.raises(DictionaryImportError):
        repository.update_dictionary("builtin.en-zh", name="改不了")
    with pytest.raises(DictionaryImportError):
        repository.import_file(tmp_path / "missing.csv", source="fr")
    empty = tmp_path / "empty.csv"
    empty.write_text("source,translation\n", encoding="utf-8")
    with pytest.raises(DictionaryImportError):
        repository.import_file(empty, source="fr")
    with pytest.raises(DictionaryImportError):
        repository.import_file(empty.with_suffix(".xlsx"), source="fr")


def test_import_respects_source_override(repository, tmp_path):
    path = tmp_path / "custom.json"
    path.write_text(json.dumps({"id": "x", "name": "Imported", "source": "en", "entries": [{"source": "ciao", "translation": "你好"}]}, ensure_ascii=False), encoding="utf-8")
    imported = repository.import_file(path, source="it", source_label="意大利语")
    assert imported.source == "it" and imported.count == 1
    assert repository.exact_hits("it", "ciao")[0][0].gloss == "你好"


def test_repository_recovers_from_corrupt_user_file(app_home, config):
    home_dicts = app_home / "dictionaries"
    home_dicts.mkdir(parents=True, exist_ok=True)
    (home_dicts / "broken.json").write_text("{not json", encoding="utf-8")
    repo = DictionaryRepository(config)
    assert len(repo.builtin_dictionaries()) == 2
    assert any("无法加载" in warning for warning in repo.warnings)
