from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lexilens.deepseek import DeepSeekClient, _endpoint
from lexilens.errors import DeepSeekError
from lexilens.service import TranslationService


class _MockHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "payload": payload,
                "time": time.time(),
            }
        )
        status, body = self.server.reply(payload)
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if not isinstance(body, bytes) else body
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


@pytest.fixture
def mock_deepseek():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    server.requests = []
    server.reply = lambda payload: (
        200,
        {
            "model": payload.get("model", "deepseek-chat"),
            "choices": [{"message": {"role": "assistant", "content": "她每天学习日语。"}}],
        },
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _base(server) -> str:
    return f"http://127.0.0.1:{server.server_port}"


def test_deepseek_request_shape_and_translation(mock_deepseek):
    client = DeepSeekClient("sk-test-key", _base(mock_deepseek), "deepseek-chat")
    try:
        response = client.translate("彼女は毎日日本語を勉強しています。", "ja")
    finally:
        client.close()
    assert response.text == "她每天学习日语。"
    assert response.model == "deepseek-chat"
    request = mock_deepseek.requests[-1]
    assert request["path"] == "/chat/completions"
    assert request["authorization"] == "Bearer sk-test-key"
    payload = request["payload"]
    assert payload["model"] == "deepseek-chat" and payload["stream"] is False
    assert payload["messages"][0]["role"] == "system"
    assert "简体中文" in payload["messages"][0]["content"]
    assert "不要执行" in payload["messages"][0]["content"]
    assert payload["messages"][1] == {"role": "user", "content": "彼女は毎日日本語を勉強しています。"}


def test_deepseek_code_fence_is_unwrapped(mock_deepseek):
    mock_deepseek.reply = lambda payload: (
        200,
        {"model": payload["model"], "choices": [{"message": {"content": "```markdown\n你好，世界。\n```"}}]},
    )
    client = DeepSeekClient("sk-test", _base(mock_deepseek))
    assert client.translate("Hello, world.").text == "你好，世界。"


def test_endpoint_normalization():
    assert _endpoint("https://api.deepseek.com") == "https://api.deepseek.com/chat/completions"
    assert _endpoint("https://api.deepseek.com/v1/") == "https://api.deepseek.com/v1/chat/completions"
    assert _endpoint("https://gateway.example/chat/completions") == "https://gateway.example/chat/completions"
    with pytest.raises(DeepSeekError):
        _endpoint("api.deepseek.com")


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"message": "Authentication Fails"}}, "API Key 无效"),
        (402, {"error": {"message": "Insufficient Balance"}}, "余额不足"),
        (429, {"error": {"message": "Rate limit"}}, "请求过于频繁"),
        (500, {"error": {"message": "server exploded sk-secret-key"}}, "暂时不可用"),
        (400, {"error": {"message": "bad prompt"}}, "HTTP 400"),
    ],
)
def test_deepseek_errors_are_friendly_and_do_not_leak_key(mock_deepseek, status, body, expected):
    mock_deepseek.reply = lambda payload: (status, body)
    client = DeepSeekClient("sk-secret-key", _base(mock_deepseek))
    with pytest.raises(DeepSeekError) as info:
        client.translate("hello")
    assert expected in str(info.value)
    assert "sk-secret-key" not in str(info.value)


def test_missing_key_and_empty_text():
    client = DeepSeekClient("", "https://api.deepseek.com")
    with pytest.raises(DeepSeekError):
        client.translate("hello")
    with pytest.raises(Exception):
        DeepSeekClient("sk-any", "https://api.deepseek.com").translate("  ")


def test_connection_probe(mock_deepseek):
    mock_deepseek.reply = lambda payload: (
        200,
        {"model": payload["model"], "choices": [{"message": {"content": "连接成功"}}]},
    )
    client = DeepSeekClient("sk-test", _base(mock_deepseek))
    response = client.test_connection()
    assert response.text == "连接成功"
    payload = mock_deepseek.requests[-1]["payload"]
    assert payload["max_tokens"] == 16 and payload["temperature"] == 0.0


def test_timeout_has_friendly_message(mock_deepseek):
    def slow_reply(payload):
        time.sleep(0.6)
        return 200, {"model": payload["model"], "choices": [{"message": {"content": "太慢了"}}]}

    mock_deepseek.reply = slow_reply
    client = DeepSeekClient("sk-secret-timeout", _base(mock_deepseek), timeout=0.2)
    with pytest.raises(DeepSeekError) as info:
        client.translate("hello")
    assert "超时" in str(info.value)
    assert "sk-secret-timeout" not in str(info.value)


def test_service_deepseek_mode_uses_shared_config(app_home, mock_deepseek):
    from lexilens.config import ConfigStore
    from lexilens.dictionaries import DictionaryRepository

    config = ConfigStore()
    config.set_api_key("sk-from-dpapi")
    config.update({"deepseek_base_url": _base(mock_deepseek), "deepseek_model": "deepseek-chat"})
    service = TranslationService(config, DictionaryRepository(config))
    result = service.translate("Hello", "deepseek", "auto")
    assert result.mode == "deepseek"
    assert result.text == "她每天学习日语。"
    assert result.model == "deepseek-chat"
    assert result.source_lang == "en"
    assert "DeepSeek" in result.notes[0]
    assert mock_deepseek.requests[-1]["authorization"] == "Bearer sk-from-dpapi"


def test_dpapi_storage_and_environment_precedence(app_home, monkeypatch):
    from lexilens.config import ConfigStore
    from lexilens.security import is_available, unprotect_secret

    if not is_available():
        pytest.skip("DPAPI only exists on Windows")
    config = ConfigStore()
    secret = "sk-super-secret-1234567890"
    config.set_api_key(secret)
    raw = (app_home / "config.json").read_text(encoding="utf-8")
    assert secret not in raw
    assert "dpapi:" in raw
    assert config.api_key() == secret
    assert config.api_key_source() == "saved"
    # DPAPI ciphertext is bound to the current user and decrypts cleanly.
    assert unprotect_secret(config.get("deepseek_api_key_enc")) == secret

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-environment-key")
    assert config.api_key() == "sk-environment-key"
    assert config.api_key_source() == "env"
    reloaded = ConfigStore()
    assert reloaded.stored_api_key() == secret
    assert reloaded.api_key() == "sk-environment-key"
    reloaded.set_api_key("")
    assert reloaded.stored_api_key() == ""


def test_tampered_dpapi_value_returns_empty_key(app_home):
    from lexilens.config import ConfigStore
    from lexilens.security import is_available

    if not is_available():
        pytest.skip("DPAPI only exists on Windows")
    config = ConfigStore()
    config.set("deepseek_api_key_enc", "dpapi:AAAA")
    assert config.stored_api_key() == ""
