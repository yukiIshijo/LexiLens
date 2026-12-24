"""Tiny local OpenAI-compatible endpoint for manual UI integration checks.

Usage: python tools/mock_deepseek_server.py --port 8765
Never use this as a real translation service; it only returns fixed text.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = payload.get("messages", [])
        system = messages[0].get("content", "") if messages else ""
        is_probe = "连接测试助手" in system
        content = "连接成功" if is_probe else "她每天学习日语。"
        reply = {"model": payload.get("model", "deepseek-chat"), "choices": [{"message": {"role": "assistant", "content": content}}]}
        print(f"{time.strftime('%H:%M:%S')} POST {self.path} auth={bool(self.headers.get('Authorization'))} model={payload.get('model')} probe={is_probe}", flush=True)
        raw = json.dumps(reply, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Mock DeepSeek listening on http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
