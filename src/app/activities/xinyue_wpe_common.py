"""心悦 WPE 网关的公共鉴权参数。

WPE 网关目前接受道聚城体系的 `openid`/`access_token`（appid 1101958653），
旧的心悦 appid 101478665 作为兜底保留。两个心悦活动与配置驱动的 HTTP 客户端
统一从这里取 appid，避免某个活动漏改后再次出现 `appid校验不通过`。
"""

from __future__ import annotations

from typing import Any, Protocol

# 顺序有语义：先用当前可用的道聚城票据，失败再试历史心悦 appid。
WPE_APPIDS = ("1101958653", "101478665")

_APPID_ERROR = "appid校验不通过"


class WpeHttp(Protocol):
    """WPE 请求所需的最小 HTTP 客户端接口。"""

    def post_json(
        self,
        url: str,
        *,
        json: Any,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


def wpe_headers(openid: str, token: str, appid: str = WPE_APPIDS[0]) -> dict[str, str]:
    """构造 WPE 网关鉴权头。"""
    return {
        "t-account-type": "qc",
        "t-mode": "true",
        "t-appid": appid,
        "t-openid": openid,
        "t-access-token": token,
        "Content-Type": "application/json",
    }


def is_appid_error(response: dict[str, Any]) -> bool:
    """响应是否属于 appid 与票据不匹配（此时重试无业务副作用）。"""
    return _APPID_ERROR in str(response.get("msg", ""))


def post_wpe(
    http: WpeHttp,
    url: str,
    payload: dict[str, Any],
    *,
    openid: str,
    token: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按兼容顺序发送 WPE 请求；仅在 appid 明确不匹配时换 appid 重试。"""
    response: dict[str, Any] = {}
    for appid in WPE_APPIDS:
        response = http.post_json(
            url,
            json=payload,
            headers=wpe_headers(openid, token, appid),
            params=params,
        )
        if not is_appid_error(response):
            return response
    return response
