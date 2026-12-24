"""Build a one-folder portable Windows bundle with PyInstaller.

The bundle contains one dependency tree and two executables.  LexiLens-OCR.exe
is a copy of LexiLens.exe; the shared launcher chooses the program from its
executable name.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lexilens import __version__ as VERSION  # noqa: E402

DIST = ROOT / "dist"
APP_DIR = DIST / f"LexiLens-{VERSION}"
STAGING = DIST / ".pyinstaller-output"
WORK = ROOT / "build" / "pyinstaller"
ZIP_PATH = DIST / f"LexiLens-Portable-{VERSION}.zip"


def run(args: list[str]) -> None:
    print(">", " ".join(str(a) for a in args), flush=True)
    subprocess.run(args, cwd=str(ROOT), check=True)


def main() -> None:
    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)
    if STAGING.exists():
        shutil.rmtree(STAGING)
    WORK.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "LexiLens",
        "--distpath", str(STAGING),
        "--workpath", str(WORK),
        "--specpath", str(WORK),
        "--paths", str(ROOT),
        "--icon", str(ROOT / "resources" / "icons" / "lexilens.ico"),
        "--version-file", str(ROOT / "resources" / "version_info.txt"),
        "--add-data", f"{ROOT / 'resources'};resources",
        "--collect-all", "rapidocr",
        "--collect-all", "ctranslate2",
        "--collect-all", "sentencepiece",
        "--exclude-module", "tkinter",
        "--exclude-module", "pytest",
        "--exclude-module", "torch",
        "--exclude-module", "transformers",
        "--exclude-module", "spacy",
        "--exclude-module", "stanza",
        "--exclude-module", "argostranslate",
        "app_launcher.py",
    ]
    run(command)
    staged_app = STAGING / "LexiLens"
    if not (staged_app / "LexiLens.exe").exists():
        raise SystemExit(f"PyInstaller did not produce {staged_app / 'LexiLens.exe'}")
    shutil.move(str(staged_app), str(APP_DIR))
    shutil.rmtree(STAGING, ignore_errors=True)
    shutil.copy2(APP_DIR / "LexiLens.exe", APP_DIR / "LexiLens-OCR.exe")

    for name in ("README.md", "THIRD_PARTY_NOTICES.md", "LICENSE"):
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, APP_DIR / name)
    if (ROOT / "screenshots").exists():
        shutil.copytree(ROOT / "screenshots", APP_DIR / "screenshots", dirs_exist_ok=True)

    (APP_DIR / "启动翻译器.cmd").write_text(
        '@echo off\r\nstart "" "%~dp0LexiLens.exe"\r\n', encoding="ascii"
    )
    (APP_DIR / "启动截屏翻译.cmd").write_text(
        '@echo off\r\nstart "" "%~dp0LexiLens-OCR.exe"\r\n', encoding="ascii"
    )
    readme = (
        f"译镜 LexiLens {VERSION} 便携版\r\n"
        "================================\r\n\r\n"
        "翻译器：双击 LexiLens.exe 或「启动翻译器.cmd」\r\n"
        "截屏取词：双击 LexiLens-OCR.exe 或「启动截屏翻译.cmd」\r\n\r\n"
        "无需安装 Python 或联网下载 OCR / 本地神经翻译模型。DeepSeek 模式需要在翻译器的「设置」里填写自己的 API Key。\r\n"
        "截图/录屏里看不到 OCR 主窗口或选区框架时，这是默认的「截图录屏保护」；可在 OCR 左侧栏自行切换开/关。\r\n"
        "数据目录：%LOCALAPPDATA%\\LexiLens\r\n\r\n"
        "完整说明见 README.md。\r\n"
    )
    (APP_DIR / "使用说明.txt").write_text(readme, encoding="utf-8-sig")

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    print("Zipping portable bundle...", flush=True)
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(APP_DIR.rglob("*")):
            if path.is_file():
                archive.write(path, Path(f"LexiLens-{VERSION}") / path.relative_to(APP_DIR))
    print(f"Built {APP_DIR}")
    print(f"Zip: {ZIP_PATH} ({ZIP_PATH.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    main()
