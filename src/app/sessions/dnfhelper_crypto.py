"""DNF 助手原生接口的 XXTEA 表单加解密。

2026-12 起 ``/user/login`` 要求请求体先 XXTEA 加密（请求头
``Content-Encrypt`` / ``Accept-Encrypt`` 为空表示接受密文），响应也整包
加密返回；其他原生接口（chatroles / moment 等）仍接受明文表单。
明文调 ``/user/login`` 会得到 ``returnCode=0`` 但 ``data=[]``，看起来像
「响应缺少 data」。

算法与客户端一致：明文按 4 字节小端打包成 uint32，长度不足 4 的倍数时
多带一个长度尾字；``sum`` 与 ``delta`` 全程按 uint32 截断。
"""

from __future__ import annotations

import gzip
import json
from typing import Any

_XTEA_DELTA = 0x9E3779B9
_XTEA_MASK = 0xFFFFFFFF

# 助手客户端兜底密钥（随 APK 大版本更新，换版后若响应无法解密需重新提取）
XXTEA_KEY = b"502ccc35a0e27a28"


def _to_u32(data: bytes, *, include_length: bool) -> list[int]:
    n = len(data) >> 2
    if len(data) & 3:
        n += 1
    words = [0] * (n + 1 if include_length else n)
    if include_length:
        words[n] = len(data)
    for i, byte in enumerate(data):
        words[i >> 2] |= byte << ((i & 3) << 3)
    return words


def _to_bytes(words: list[int], *, include_length: bool) -> bytes | None:
    n = len(words) << 2
    if include_length:
        last = words[-1]
        n -= 4
        if last < n - 3 or last > n:
            return None
        n = last
    out = bytearray(n)
    for i in range(n):
        out[i] = (words[i >> 2] >> ((i & 3) << 3)) & 0xFF
    return bytes(out)


def _to_key(key: bytes) -> list[int]:
    words = [0, 0, 0, 0]
    for i, byte in enumerate(key):
        words[i >> 2] |= byte << ((i & 3) << 3)
    return words


def _mix(sum_: int, y: int, z: int, key: list[int], p: int, e: int) -> int:
    return (
        (((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4)))
        ^ ((sum_ ^ y) + (key[(p & 3) ^ e] ^ z))
    ) & _XTEA_MASK


def _encrypt_words(words: list[int], key: list[int]) -> list[int]:
    n = len(words) - 1
    z = words[n]
    sum_ = 0
    rounds = 6 + 52 // len(words)
    while rounds > 0:
        rounds -= 1
        sum_ = (sum_ + _XTEA_DELTA) & _XTEA_MASK
        e = (sum_ >> 2) & 3
        for p in range(n):
            y = words[p + 1]
            z = words[p] = (words[p] + _mix(sum_, y, z, key, p, e)) & _XTEA_MASK
        # JS 的 for 循环结束后 p == n，末尾一步用它算 key 下标
        p = n
        y = words[0]
        z = words[n] = (words[n] + _mix(sum_, y, z, key, p, e)) & _XTEA_MASK
    return words


def _decrypt_words(words: list[int], key: list[int]) -> list[int]:
    n = len(words) - 1
    y = words[0]
    sum_ = ((6 + 52 // len(words)) * _XTEA_DELTA) & _XTEA_MASK
    while sum_ != 0:
        e = (sum_ >> 2) & 3
        for p in range(n, 0, -1):
            z = words[p - 1]
            y = words[p] = (words[p] - _mix(sum_, y, z, key, p, e)) & _XTEA_MASK
        z = words[n]
        y = words[0] = (words[0] - _mix(sum_, y, z, key, 0, e)) & _XTEA_MASK
        sum_ = (sum_ - _XTEA_DELTA) & _XTEA_MASK
    return words


def encrypt_bytes(data: bytes, key: bytes = XXTEA_KEY) -> bytes:
    """把明文字节加密成 XXTEA 密文字节。"""
    words = _encrypt_words(_to_u32(data, include_length=True), _to_key(key))
    result = _to_bytes(words, include_length=False)
    if result is None:  # pragma: no cover - 不含长度尾字时恒不会失败
        raise ValueError("XXTEA 加密失败")
    return result


def encrypt_text(plain: str, key: bytes = XXTEA_KEY) -> bytes:
    """把字符串加密成 XXTEA 密文字节。"""
    return encrypt_bytes(plain.encode("utf-8"), key)


def decrypt_bytes(raw: bytes, key: bytes = XXTEA_KEY) -> bytes | None:
    """解密 XXTEA 密文；结构不合法（密钥不对）时返回 None。"""
    if not raw or len(raw) % 4 != 0:
        return None
    words = [
        int.from_bytes(raw[i : i + 4], "little") for i in range(0, len(raw), 4)
    ]
    return _to_bytes(_decrypt_words(words, _to_key(key)), include_length=True)


def parse_response(raw: bytes, key: bytes = XXTEA_KEY) -> dict[str, Any] | None:
    """解析助手原生响应：兼容密文（XXTEA，可能再包 gzip）与明文 JSON。"""
    text = raw.strip()
    if text.startswith(b"{"):
        try:
            data = json.loads(text.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            return data
    plain = decrypt_bytes(raw, key)
    if plain is None:
        return None
    if len(plain) >= 2 and plain[:2] == b"\x1f\x8b":
        try:
            plain = gzip.decompress(plain)
        except OSError:
            return None
    try:
        data = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None
