"""Fetch the pre-converted CTranslate2 INT8 Japanese->Chinese model.

`guxiangzhuier/opus-mt-ja-zh-ct2-int8` is a compact conversion of the
community OPUS-MT ja->zh fine-tune (`shun89/opus-mt-ja-zh`).  The bundled
engine uses it as the primary Japanese->Chinese pipeline and falls back to
the older two-stage ja->en->zh route when the direct output looks degenerate.

Run once on a build machine (not required by end users):
    python tools/download_ct2_ja_zh.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import requests

from download_mt_models import download_one

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "resources" / "mt" / "ja-zh"
REPO = "guxiangzhuier/opus-mt-ja-zh-ct2-int8"
FILES = ["config.json", "model.bin", "shared_vocabulary.json", "source.spm", "target.spm"]


def main() -> int:
    session = requests.Session()
    session.trust_env = False
    DEST.mkdir(parents=True, exist_ok=True)
    for filename in FILES:
        try:
            download_one(session, REPO, filename, DEST / filename)
        except Exception as exc:  # noqa: BLE001
            print("failed", filename, str(exc)[:160], flush=True)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
