"""配置活动的认证插件注册表。

``http_client`` 只保留 none/skey/qc/djc_sign/xinyue 五种内置方式；平台特有的
签名与票据通过这里按名字注册，活动配置写 ``auth: "milo"`` 等即可，避免每个
活动都写一份 Python 适配器。
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind

AuthPlugin = Callable[
    [ActivityContext, dict[str, Any], dict[str, str], dict[str, Any], Any],
    tuple[dict[str, str], dict[str, Any], Any],
]

_REGISTRY: dict[str, AuthPlugin] = {}


def register(name: str) -> Callable[[AuthPlugin], AuthPlugin]:
    """把一个认证插件登记到配置引擎。"""

    def decorate(func: AuthPlugin) -> AuthPlugin:
        _REGISTRY[name] = func
        return func

    return decorate


def apply(
    name: str,
    ctx: ActivityContext,
    spec: dict[str, Any],
    params: dict[str, Any],
    headers: dict[str, str],
    body: Any,
) -> tuple[dict[str, str], dict[str, Any], Any]:
    """应用命名插件；未注册的认证名原样返回，由调用方按内置方式处理。"""
    plugin = _REGISTRY.get(name)
    if plugin is None:
        return headers, params, body
    return plugin(ctx, spec, params, headers, body)


@register("milo")
def _milo(
    ctx: ActivityContext,
    spec: dict[str, Any],
    params: dict[str, Any],
    headers: dict[str, str],
    body: Any,
) -> tuple[dict[str, str], dict[str, Any], Any]:
    """Milo/AMS 白模板：补登录 Cookie、g_tk、Referer/eas_url。

    与 ``milo_common._auth`` 对齐：优先 QQ 主态 uin/skey，缺失时回退
    QC 互联票据（道聚城 appid 1101958653，g_tk 按固定 skey 计算）。
    """
    from app.http.qc_ams import resolve_ams_auth

    auth = resolve_ams_auth(
        uin=ctx.uin,
        skey=ctx.skey,
        device_id=getattr(ctx, "device_id", ""),
        openid=ctx.openid,
        access_token=ctx.access_token,
    )
    if not auth.ready:
        raise ActivityError(
            "缺少 QQ 主态 skey 或 QC 互联登录态，无法调用 Milo 活动接口",
            kind=ErrorKind.LOGIN_INVALID,
        )
    cookie, g_tk = auth.cookie, auth.g_tk

    page_url = str(spec.get("page_url") or spec.get("referer") or "")
    merged_headers = {**headers, "Cookie": cookie}
    if page_url:
        merged_headers["Referer"] = page_url
        merged_headers["eas_url"] = page_url
        merged_headers.setdefault("Origin", "https://dnf.qq.com")
    merged_params = dict(params)
    merged_params["g_tk"] = str(g_tk)
    return merged_headers, merged_params, body


@register("ceiba")
def _ceiba(
    ctx: ActivityContext,
    spec: dict[str, Any],
    params: dict[str, Any],
    headers: dict[str, str],
    body: Any,
) -> tuple[dict[str, str], dict[str, Any], Any]:
    base = {
        "Content-Type": "application/json",
        "T-MODE": "true",
        "T-ACT-ENV": "production",
        "T-DEVICE-TYPE": "pc",
        "X-Request-Source": "ceiba",
        "x-request-id": uuid.uuid4().hex,
    }
    return {**base, **headers}, params, body


@register("start")
def _start(
    ctx: ActivityContext,
    spec: dict[str, Any],
    params: dict[str, Any],
    headers: dict[str, str],
    body: Any,
) -> tuple[dict[str, str], dict[str, Any], Any]:
    from app.activities.start_common import parse_start_token

    token = parse_start_token(ctx.credentials.get("start_token", ""))
    if not token:
        raise ActivityError(
            "未配置 START 云游戏 start_token，请在账号页「START 云游戏 → QQ 官方登录」"
            "扫码获取（或手工导入 Token）"
        )
    merged_headers = {**headers, "start_token": token}
    return merged_headers, params, body


@register("helper_hmac")
def _helper_hmac(
    ctx: ActivityContext,
    spec: dict[str, Any],
    params: dict[str, Any],
    headers: dict[str, str],
    body: Any,
) -> tuple[dict[str, str], dict[str, Any], Any]:
    from app.chronicle_sign import sign_params
    from app.http.tencent import qq_number

    token = ctx.credentials.get("helper_token", "")
    user_id = ctx.credentials.get("helper_userId", "")
    # 与线上脚本/助手原生签名一致：cookie uin 需去掉 o/d 前缀（保留前导 0）
    verify = base64.b64encode(
        f"{token};{qq_number(ctx.uin)};{user_id}".encode()
    ).decode()
    merged_headers = {**headers, "Clsq-Verify": verify}
    merged_params = dict(params)
    if spec.get("sign"):
        # 配置里的 method 可能是 POST_FORM/GET_TEXT 等传输方式，签名只认 HTTP 动词
        method = str(spec.get("method", "POST")).upper().split("_")[0]
        path = urlparse(str(spec.get("url", ""))).path
        merged_params = dict(sign_params(method, path, merged_params))
    return merged_headers, merged_params, body
