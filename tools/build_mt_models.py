"""Convert downloaded OPUS-MT checkpoints to compact CTranslate2 INT8 packs.

Example (build machine only):
    python tools/download_mt_models.py
    python tools/build_mt_models.py
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / ".cache" / "mt_sources"
TARGET = ROOT / "resources" / "mt"


def main() -> int:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from ctranslate2.converters import TransformersConverter

    for pair in ("en-zh", "ja-en"):
        source = SOURCE / pair
        output = TARGET / pair
        if not (source / "pytorch_model.bin").exists():
            print(f"missing source checkpoint for {pair}: {source}", flush=True)
            return 2
        if (output / "model.bin").exists() and (output / "source.spm").exists():
            print(f"already converted {pair}", flush=True)
            continue
        if output.exists():
            shutil.rmtree(output)
        output.mkdir(parents=True, exist_ok=True)
        print(f"converting {pair} ...", flush=True)
        converter = TransformersConverter(
            str(source),
            copy_files=["source.spm", "target.spm"],
        )
        converter.convert(str(output), quantization="int8", force=True)
        print(f"done {pair}: {[p.name for p in output.iterdir()]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
