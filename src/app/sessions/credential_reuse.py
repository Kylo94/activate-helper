"""已有票据的跨渠道复用：不重新扫码，直接把一份凭证映射成另一渠道需要的字段。

背景：道聚城纯 HTTP 扫码（v1.7.0）拿到的 ``openid/access_token`` 属于 appid
``1101958653``，而心悦 WPE 网关恰好接受这个 appid 的票据（见
``app.activities.xinyue_wpe_common.WPE_APPIDS``）。因此道聚城登录后，心悦不需要
再单独扫码——同一对票据写进 ``xy_openid`` / ``xy_token`` 即可。

本模块只放无副作用的纯函数，便于离线验证；写库与同步时机由服务层决定。
"""

from __future__ import annotations

from app.activities.xinyue_wpe_common import WPE_APPIDS

# 道聚城纯 HTTP 扫码落库的 appid；与 WPE 网关接受的第一个 appid 一致。
DJC_APPID = WPE_APPIDS[0]


class ReuseError(ValueError):
    """源票据不足以复用（字段缺失或 appid 不匹配）。"""


def xinyue_from_djc(cookies: dict[str, str]) -> dict[str, str]:
    """把道聚城票据映射为心悦票据 ``xy_openid`` / ``xy_token``。

    校验规则：
    - ``openid`` 与 ``access_token`` 都必须非空；
    - 若源里带 ``appid``，必须是 WPE 网关接受的 appid 之一，避免把无关票据
      错写成心悦凭证；appid 缺失时按来源可信（道聚城 login_sessions）放行。

    :raises ReuseError: 字段缺失或 appid 明确不匹配。
    """
    openid = (cookies.get("openid") or "").strip()
    token = (cookies.get("access_token") or "").strip()
    if not openid or not token:
        raise ReuseError("道聚城票据缺少 openid 或 access_token，无法复用心悦票据")

    appid = (cookies.get("appid") or "").strip()
    if appid and appid not in WPE_APPIDS:
        raise ReuseError(
            f"道聚城票据 appid={appid} 不在心悦 WPE 网关接受列表 {WPE_APPIDS} 中，"
            "拒绝复用，避免写入无效心悦凭证"
        )

    return {"xy_openid": openid, "xy_token": token}
