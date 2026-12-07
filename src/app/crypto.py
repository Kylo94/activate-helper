"""腾讯道聚城签名原语（crypto 模块）。

sDjcSign = RSA(AES-ECB/PKCS5(QQ号 + 设备ID + 毫秒时间戳 + appVersion)) 的 hex。
AES 共享密钥与 RSA 公钥均取自旧版道聚城客户端（客户端内置值，非秘密）。
"""

import time
from functools import lru_cache

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_der_public_key

from app.paths import resource_root

# 旧版道聚城客户端内置的 AES-ECB 共享密钥（对应 sDjcSign 的 app 侧实现）
DJC_AES_KEY = "se35d32s63r7m23m"
_ASSET_PATH = resource_root() / "app" / "assets" / "public_key.der"


@lru_cache(maxsize=1)
def _load_djc_public_key() -> RSAPublicKey:
    key = load_der_public_key(_ASSET_PATH.read_bytes())
    assert isinstance(key, RSAPublicKey)
    return key


def _aes_ecb_encrypt(key_bytes: bytes, data: bytes) -> bytes:
    """AES-ECB + PKCS7（=PKCS5）加密。"""
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key_bytes), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def make_djc_sign(
    qq_number: str, device_id: str, app_version: str, now_ms: int | None = None
) -> str:
    """生成一次请求的 sDjcSign（旧版：QQ号 + 设备ID + 时间戳 + appVersion）。"""
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000.0)
    raw = f"{qq_number}+{device_id}+{now_ms}+{app_version}".encode()
    aes_out = _aes_ecb_encrypt(DJC_AES_KEY.encode(), raw)
    encrypted = _load_djc_public_key().encrypt(aes_out, asym_padding.PKCS1v15())
    return encrypted.hex()


def make_djc_sign_v2(
    openid: str, device_id: str, app_version: str, now_ms: int | None = None
) -> str:
    """新版道聚城签名（2026-12 APK 反编译 addDjcSignParams 确认）：

    明文 = ``strH + "+" + strE + "+" + strValueOf2 + "+" + strValueOf``
    = ``openid + "+" + 设备ID + "+" + System.currentTimeMillis() - offset + "+" + appVersion``

    注意：签名时间戳是**毫秒**（``currentTimeMillis()``），而 ``djcRequestId`` 用微秒。
    之前把微秒传给签名导致服务端验签失败（"目前访问人数过多"）。
    """
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000.0)
    raw = f"{openid}+{device_id}+{now_ms}+{app_version}".encode()
    aes_out = _aes_ecb_encrypt(DJC_AES_KEY.encode(), raw)
    encrypted = _load_djc_public_key().encrypt(aes_out, asym_padding.PKCS1v15())
    return encrypted.hex()
