from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def app_home(tmp_path, monkeypatch):
    home = tmp_path / "LexiLensHome"
    monkeypatch.setenv("LEXILENS_HOME", str(home))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return home


@pytest.fixture
def config(app_home):
    from lexilens.config import ConfigStore

    return ConfigStore()


@pytest.fixture
def repository(config):
    from lexilens.dictionaries import DictionaryRepository

    return DictionaryRepository(config)


@pytest.fixture
def service(config, repository):
    from lexilens.service import TranslationService

    return TranslationService(config, repository)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    from lexilens.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    yield app


def _font(candidates: list[str], size: int):
    for candidate in candidates:
        path = Path("C:/Windows/Fonts") / candidate
        if path.exists():
            return ImageFont.truetype(str(path), size)
    pytest.skip("Required Windows fonts are not installed for OCR sample generation")


@pytest.fixture(scope="session")
def ocr_samples(tmp_path_factory):
    base = tmp_path_factory.mktemp("ocr_samples")
    samples = {}
    specs = [
        (
            "en",
            "I love programming.\nHello, how are you?",
            ["segoeui.ttf", "arial.ttf"],
        ),
        (
            "ja",
            "私は学生です。\n彼女は毎日日本語を勉強しています。\nこんにちは、ありがとう。",
            ["YuGothM.ttc", "msgothic.ttc", "meiryo.ttc"],
        ),
    ]
    for name, text, fonts in specs:
        font = _font(fonts, 34)
        lines = text.splitlines()
        image = Image.new("RGB", (820, 62 * len(lines) + 48), "white")
        draw = ImageDraw.Draw(image)
        for index, line in enumerate(lines):
            draw.text((28, 22 + index * 62), line, font=font, fill=(24, 34, 42))
        path = base / f"{name}.png"
        image.save(path)
        samples[name] = path
    return samples
