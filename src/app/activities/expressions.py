"""配置活动可用的安全表达式函数白名单。

配置只能调用这里登记的函数，不能执行任意 Python 表达式；所有函数均为纯计算，
不访问网络，也不读取账号之外的状态。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from app.activities.templating import get_path
from app.chronicle_sign import make_signature
from app.http.tencent import calc_g_tk


def _has_path(value: Any, path: str) -> bool:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "hash33": lambda value: calc_g_tk(str(value)),
    "gtk": lambda value: calc_g_tk(str(value)),
    "hmac_sha1": lambda key, message: base64.b64encode(
        hmac.new(str(key).encode(), str(message).encode(), hashlib.sha1).digest()
    ).decode(),
    "make_signature": make_signature,
    "base64": lambda value: base64.b64encode(str(value).encode()).decode(),
    "urlencode": lambda value: quote(str(value), safe=""),
    "json_encode": lambda value: json.dumps(
        value, ensure_ascii=False, separators=(",", ":")
    ),
    "json_decode": lambda value: (
        json.loads(value) if isinstance(value, str) else value
    ),
    "json_get": lambda value, path: get_path(
        json.loads(value) if isinstance(value, str) else value, str(path)
    ),
    "json_get_default": lambda value, path, default: (
        get_path(json.loads(value) if isinstance(value, str) else value, str(path))
        if _has_path(json.loads(value) if isinstance(value, str) else value, str(path))
        else default
    ),
    "coalesce": lambda *values: next((value for value in values if value), ""),
    "is_digit": lambda value: 1 if str(value).strip().isdigit() else 0,
    "safe_int": lambda value, default=0: (
        int(value) if str(value).strip().lstrip("-").isdigit() else int(default)
    ),
    "floor_div": lambda value, divisor: int(value) // int(divisor),
    "min": min,
    "max": max,
    "uuid": lambda: uuid.uuid4().hex,
    "ts": lambda: int(time.time()),
    "ts_ms": lambda: int(time.time() * 1000),
    "dict_items": lambda value: [
        {"key": key, "value": item} for key, item in dict(value).items()
    ],
    "len": len,
    "str": str,
    "int": int,
}


def call(name: str, args: list[Any]) -> Any:
    """调用白名单函数；未知函数名直接报错，避免静默写错配置。"""
    func = FUNCTIONS.get(name)
    if func is None:
        raise ValueError(f"未知表达式函数 {name}")
    return func(*args)
