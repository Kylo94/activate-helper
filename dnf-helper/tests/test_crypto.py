"""crypto 模块（sDjcSign 签名）单元测试。

注意：PKCS1v1_5 加密含随机填充（服务端解密会忽略填充字节），
因此两次相同输入的密文不同是正常现象，不断言确定性。
"""

import re

from app.crypto import make_djc_sign


def test_make_djc_sign_is_hex() -> None:
    sign = make_djc_sign("10001", "device-1", "v13.0.0", now_ms=1700000000000)
    assert re.fullmatch(r"[0-9a-f]+", sign) is not None


def test_make_djc_sign_length_matches_rsa_key() -> None:
    # RSA-2048 + PKCS1v1_5 密文为 256 字节 → 512 个 hex 字符
    sign = make_djc_sign("10001", "device-1", "v13.0.0", now_ms=1700000000000)
    assert len(sign) == 512


def test_make_djc_sign_varies_with_inputs() -> None:
    a = make_djc_sign("10001", "device-1", "v13.0.0", now_ms=1)
    b = make_djc_sign("10001", "device-1", "v13.0.0", now_ms=2)
    c = make_djc_sign("10002", "device-1", "v13.0.0", now_ms=1)
    d = make_djc_sign("10001", "device-2", "v13.0.0", now_ms=1)
    assert len({a, b, c, d}) == 4
