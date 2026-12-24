"""Download the two OPUS-MT source models used to build the local NMT pack.

Run once on a build machine (not required by end users):
    python tools/download_mt_models.py

The original Hugging Face hosts are not reachable from every network; the
mirror is attempted first.  Proxy auto-detection is disabled for this script
because the local capture proxy can break streaming downloads.
"""

from __future__ import annotations

import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / ".cache" / "mt_sources"
MODELS = {
    "en-zh": "Helsinki-NLP/opus-mt-en-zh",
    # Official OPUS-MT Japanese->English model.  Japanese->Chinese is done as
    # a two-stage local pipeline ja->en->zh, which is markedly more reliable
    # than the small community ja->zh fine-tunes tried during development.
    "ja-en": "Helsinki-NLP/opus-mt-ja-en",
}
FILES = [
    "config.json", "pytorch_model.bin", "source.spm", "target.spm",
    "vocab.json", "generation_config.json", "tokenizer_config.json",
    "special_tokens_map.json",
]
HOSTS = ["https://hf-mirror.com", "https://huggingface.co"]


def download_one(session: requests.Session, repo: str, filename: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 0:
        print("cached", target.name, target.stat().st_size, flush=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    last_error = None
    for attempt in range(24):
        existing = part.stat().st_size if part.exists() else 0
        host = HOSTS[(attempt // 4) % len(HOSTS)]
        url = f"{host}/{repo}/resolve/main/{filename}"
        headers = {"Range": f"bytes={existing}-"} if existing else {}
        try:
            with session.get(url, headers=headers, stream=True, timeout=(20, 60)) as response:
                if response.status_code == 404:
                    print("not found (optional)", repo, filename, flush=True)
                    return
                response.raise_for_status()
                content_length = int(response.headers.get("Content-Length") or 0)
                if existing and response.status_code == 206:
                    skip = 0
                    expected = content_length + existing
                elif existing and response.status_code == 200:
                    # Some mirror/CDN nodes ignore Range and send the whole
                    # file.  Skip the bytes already on disk rather than
                    # restarting a multi-hundred-MB download.
                    skip = existing
                    expected = content_length
                    print(f"  full response; skipping {existing / 1048576:.0f} MB already saved", flush=True)
                else:
                    skip = 0
                    expected = content_length
                with part.open("ab" if existing else "wb") as stream:
                    total = existing
                    last_report = total // (32 * 1024 * 1024)
                    for chunk in response.iter_content(512 * 1024):
                        if chunk:
                            if skip:
                                if len(chunk) <= skip:
                                    skip -= len(chunk)
                                    continue
                                chunk = chunk[skip:]
                                skip = 0
                            stream.write(chunk)
                            total += len(chunk)
                            bucket = total // (32 * 1024 * 1024)
                            if bucket != last_report:
                                last_report = bucket
                                print(f"  {repo} {filename}: {total / 1048576:.0f} MB", flush=True)
                actual = part.stat().st_size
                if expected and actual < expected:
                    print(f"  short read {repo} {filename}: {actual}/{expected}; resuming", flush=True)
                    continue
                part.replace(target)
                print("saved", key_prefix(repo), filename, actual, flush=True)
                return
        except Exception as exc:  # noqa: BLE001 - resume from the .part file
            last_error = exc
            print("retry", repo, filename, "attempt", attempt + 1, type(exc).__name__, str(exc)[:100], flush=True)
            continue
    raise RuntimeError(f"Could not download {repo}/{filename}: {last_error}")


def key_prefix(repo: str) -> str:
    return repo.split("/")[-1]


def main() -> int:
    session = requests.Session()
    session.trust_env = False
    for key, repo in MODELS.items():
        for filename in FILES:
            target = DEST / key / filename
            try:
                download_one(session, repo, filename, target)
            except Exception as exc:  # noqa: BLE001
                # Optional files (special_tokens_map, generation_config) may be 404.
                print("skip", key, filename, str(exc)[:160], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
