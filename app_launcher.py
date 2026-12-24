"""Single PyInstaller entry point for both desktop programs.

``LexiLens.exe`` opens the translator.  ``LexiLens-OCR.exe`` (a copy of the
same bundle with a different name) and ``LexiLens.exe ocr`` open the OCR tool.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    executable_name = Path(sys.executable).stem.lower()
    args = sys.argv[1:]
    wants_ocr = executable_name.endswith("ocr") or (args and args[0] == "ocr")
    if wants_ocr:
        from lexilens.ocr_app import main as ocr_main

        return ocr_main()
    from lexilens.translator_app import main as translator_main

    return translator_main()


if __name__ == "__main__":
    raise SystemExit(main())
