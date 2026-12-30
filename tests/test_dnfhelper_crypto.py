"""助手原生接口 XXTEA 加密/解密测试（离线）。"""

from __future__ import annotations

import gzip

from app.sessions.dnfhelper_crypto import (
    decrypt_bytes,
    encrypt_bytes,
    encrypt_text,
    parse_response,
)

# 与参考客户端 lib/xxtea.js 同一明文的加密结果（逐字节对照）
VECTOR_PLAIN = "hello world test 123 中文 & x=1"
VECTOR_HEX = (
    "e54b52881013965913405947c988e3f0"
    "ba74873afeefe05a5dcf8936ba978c71"
    "b8d00f5a805e40d9"
)


def test_encrypt_matches_reference_vector() -> None:
    assert encrypt_text(VECTOR_PLAIN).hex() == VECTOR_HEX


def test_decrypt_round_trips_utf8() -> None:
    raw = encrypt_text(VECTOR_PLAIN)
    assert decrypt_bytes(raw).decode("utf-8") == VECTOR_PLAIN


def test_decrypt_rejects_wrong_key_or_garbage() -> None:
    assert decrypt_bytes(b"") is None
    assert decrypt_bytes(b"abc") is None
    assert decrypt_bytes(b"\x00\x01\x02\x03") is None


def test_parse_response_reads_encrypted_json() -> None:
    raw = encrypt_text('{"result":0,"returnCode":0,"data":{"userId":"u1"}}')
    assert parse_response(raw) == {
        "result": 0,
        "returnCode": 0,
        "data": {"userId": "u1"},
    }


def test_parse_response_reads_encrypted_gzip_json() -> None:
    body = gzip.compress(b'{"result":0,"returnCode":0,"data":[]}')
    assert parse_response(encrypt_bytes(body)) == {
        "result": 0,
        "returnCode": 0,
        "data": [],
    }


def test_parse_response_falls_back_to_plaintext_json() -> None:
    raw = b'{"result":0,"returnCode":0,"data":[]}'
    assert parse_response(raw) == {"result": 0, "returnCode": 0, "data": []}
