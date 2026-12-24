"""Protect the DeepSeek API key with Windows DPAPI (current-user scope)."""

from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

from .errors import SecretStoreError

_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _load_apis():
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_ptr = ctypes.POINTER(_DataBlob)
    crypt32.CryptProtectData.argtypes = [
        blob_ptr, wintypes.LPCWSTR, blob_ptr, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, blob_ptr,
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        blob_ptr, ctypes.POINTER(wintypes.LPWSTR), blob_ptr, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, blob_ptr,
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def is_available() -> bool:
    return sys.platform == "win32"


def protect_secret(secret: str) -> str:
    if not secret:
        return ""
    if not is_available():
        raise SecretStoreError("当前系统不支持 Windows DPAPI，无法安全保存 API Key。")
    crypt32, kernel32 = _load_apis()
    blob_in, _buffer = _blob(secret.encode("utf-8"))
    blob_out = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in), "LexiLens DeepSeek API Key", None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
    )
    if not ok:
        raise SecretStoreError(f"Windows DPAPI 加密失败（错误码 {ctypes.get_last_error()}）。")
    try:
        encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
    return _PREFIX + base64.b64encode(encrypted).decode("ascii")


def unprotect_secret(token: str) -> str:
    if not token:
        return ""
    if not token.startswith(_PREFIX):
        raise SecretStoreError("API Key 的保存格式无法识别，请在设置中重新保存。")
    if not is_available():
        raise SecretStoreError("当前系统不支持 Windows DPAPI，无法读取已保存的 API Key。")
    try:
        encrypted = base64.b64decode(token[len(_PREFIX):])
    except Exception as exc:  # pragma: no cover - corrupted settings file
        raise SecretStoreError("API Key 数据已损坏，请在设置中重新保存。") from exc
    crypt32, kernel32 = _load_apis()
    blob_in, _buffer = _blob(encrypted)
    blob_out = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecretStoreError("无法解密已保存的 API Key（可能更换了 Windows 用户），请在设置中重新保存。")
    try:
        plain = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as exc:  # pragma: no cover
        raise SecretStoreError("API Key 数据已损坏，请在设置中重新保存。") from exc
