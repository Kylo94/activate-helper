"""DNF 助手编年史 HMAC-SHA1 签名（移植自旧版 encrypt.py）。

签名 = base64(HMAC-SHA1(secret, "METHOD&encodeURIComponent(path)&encodeURIComponent(data)"))
GET/POST 都返回原始 base64：sig 作为 URL 参数交给 requests 编码一次即可。
提前 quote_plus 会让 sig 被二次编码，服务端返回 401 api sig verification failed。
参数按 key 升序拼成 k=v&...。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any
from urllib.parse import quote

HMAC_SECRET = "nKJH89hh@8yoHJ98y&IOhIUt9hbOh98ht"
TG_HAPP_ID = "1000045"


def encode_uri_component(raw: str) -> str:
    """等价 JS encodeURIComponent（空格=%20，~=%7E）。"""
    return quote(raw, safe="").replace("~", "%7E")


def signature_data(data: dict[str, Any]) -> str:
    """按 key 升序拼 k=v。"""
    return "&".join(f"{key}={data[key]}" for key in sorted(data))


def make_signature(method: str, api_path: str, post_data: str) -> str:
    payload = "&".join(
        [method, encode_uri_component(api_path), encode_uri_component(post_data)]
    )
    return base64.b64encode(
        hmac.new(HMAC_SECRET.encode(), payload.encode(), hashlib.sha1).digest()
    ).decode()


def sign_params(method: str, api_path: str, params: dict[str, Any]) -> dict[str, Any]:
    """给参数加 tghappid/cRand/sig 三个签名字段。"""
    data = dict(params)
    data["tghappid"] = TG_HAPP_ID
    data["cRand"] = str(int(__import__("time").time() * 1000))
    data["sig"] = make_signature(method, api_path, signature_data(data))
    return data
