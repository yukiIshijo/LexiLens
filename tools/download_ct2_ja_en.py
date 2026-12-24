"""Fetch a small, pre-converted CTranslate2 INT8 ja->en model.

`sankity/opus-mt-ja-en-ct2-int8` is an Apache-2.0 conversion of the official
Helsinki-NLP/opus-mt-ja-en checkpoint with CTranslate2 4.9.4.  Using this
artifact avoids downloading the 300 MB PyTorch checkpoint just to convert it
to the same 77 MB INT8 model.  Since 1.5.0 Japanese->Chinese prefers the
direct ja-zh model; this ja->en model remains bundled as the two-stage
ja->en -> en-zh fallback when the direct model is missing or produces an
obviously degenerate short sentence.
"""

from __future__ import annotations

import sys
from pathlib import Path

import requests

from download_mt_models import download_one

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "resources" / "mt" / "ja-en"
REPO = "sankity/opus-mt-ja-en-ct2-int8"
FILES = ["config.json", "model.bin", "shared_vocabulary.json", "source.spm", "target.spm", "vocab.json"]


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
