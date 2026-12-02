"""本地登录态加密：Fernet 密钥由 DNF_SECRET_KEY 派生。"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def _derive_fernet_key(secret_key: str) -> bytes:
    digest = hashlib.sha256(secret_key.encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, secret_key: str) -> str:
    """加密敏感字段（如 skey、完整 cookie JSON）。"""
    return Fernet(_derive_fernet_key(secret_key)).encrypt(plaintext.encode()).decode()


def decrypt_secret(token: str, secret_key: str) -> str:
    """解密由 encrypt_secret 产出的密文。"""
    try:
        return Fernet(_derive_fernet_key(secret_key)).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("无法解密登录态，可能密钥已变更") from exc
