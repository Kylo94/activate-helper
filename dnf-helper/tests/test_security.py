"""安全原语测试：本地登录态加密。"""

import pytest

from app.security import decrypt_secret, encrypt_secret


def test_fernet_roundtrip() -> None:
    encrypted = encrypt_secret("skey-secret-value", "test-key")
    assert encrypted != "skey-secret-value"
    assert decrypt_secret(encrypted, "test-key") == "skey-secret-value"


def test_fernet_wrong_key() -> None:
    encrypted = encrypt_secret("skey", "key-a")
    with pytest.raises(ValueError):
        decrypt_secret(encrypted, "key-b")
