"""微信游戏圈 ACS 活动公共能力。

微信游戏中心的 ACS 页面（`game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/`）
所有业务请求都由微信客户端在 URL 上注入 ``uin/key/pass_ticket/exportkey``，
普通 HTTP 客户端必须先拿到一份带这些票据的完整页面 URL 才能调用接口。

票据可从微信内置浏览器当前页面 URL（右上角「… → 复制链接」）复制，或从
「发送给好友/文件传输助手」产出的 ``comm/openlink`` 包装链接里提取（见
``docs/activity-generation/wechat_circle_signin.md``），加密存到账号扩展凭证
``wechat_game_url``，活动运行时从该 URL 提取鉴权参数。

所有 ACS 活动共享 ``getacsactinfo``（拉配置）和 ``acsactionexec``（执行动作）
两个接口；动作名、组件 key、参数格式由具体活动定义，本模块只负责协议封装。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind

ACS_BASE = "https://game.weixin.qq.com/cgi-bin/gameacsplatformwap"
GET_ACT_INFO_PATH = "/getacsactinfo"
ACTION_EXEC_PATH = "/acsactionexec"
BUILD_VERSION = 2026102916

# 微信客户端注入到每个 CGI URL 上的鉴权参数。
AUTH_QUERY_KEYS = (
    "uin",
    "key",
    "pass_ticket",
    "exportkey",
    "abtest_cookie",
    "wx_header",
)
REQUIRED_AUTH_KEYS = ("uin", "key", "pass_ticket")

CREDENTIAL_KEY = "wechat_game_url"

# ACS 返回码：查询/动作失败时用于错误分级。
ALREADY_DONE_CODES = {197034088}
ACTIVITY_ENDED_CODES = {197033606}
LOGIN_INVALID_CODES = {40001, 40048}
NOT_ELIGIBLE_CODES = {197034002}
RISK_CONTROL_KEYWORDS = ("频繁", "风控", "环境异常", "操作过快")


def as_int(value: Any) -> int:
    """把 ACS 返回码统一转 int；无法解析时返回 0。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_wechat_game_url(raw: str) -> dict[str, str]:
    """从带微信票据的活动 URL 中提取鉴权 query。

    支持两种形态：一是微信内置浏览器当前页地址（``circlecenter/index.html``
    直接带 ``uin/key/pass_ticket/exportkey``）；二是「发送给好友/文件传输助手」
    产出的 ``cgi-bin/comm/openlink`` 包装链接，票据在内层 ``url=`` 参数里。
    缺少任意一项必需票据都直接报错，避免用半套凭证发出无效请求。
    """
    text = raw.strip()
    parsed = urlparse(text)
    query = parse_qs(parsed.query)
    # 微信分享链接：外层 openlink 的 url= 参数里才是带票据的真实活动页地址。
    if "comm/openlink" in parsed.path and query.get("url"):
        text = query["url"][0]
        query = parse_qs(urlparse(text).query)
    auth: dict[str, str] = {}
    for key in AUTH_QUERY_KEYS:
        values = query.get(key)
        if values and values[0]:
            auth[key] = values[0]
    missing = [key for key in REQUIRED_AUTH_KEYS if not auth.get(key)]
    if missing:
        raise ValueError(f"微信游戏 URL 缺少鉴权参数: {', '.join(missing)}")
    return auth


def auth_from_ctx(ctx: ActivityContext) -> dict[str, str]:
    """读取账号扩展凭证里的微信游戏 URL 并解析鉴权参数。"""
    raw = (ctx.credentials or {}).get(CREDENTIAL_KEY, "").strip()
    if not raw:
        raise ValueError(f"未配置 {CREDENTIAL_KEY} 凭证")
    return parse_wechat_game_url(raw)


def error_kind(errcode: int, message: str) -> ErrorKind:
    """按 ACS 返回码/文案映射项目统一错误分类。"""
    if errcode in LOGIN_INVALID_CODES:
        return ErrorKind.LOGIN_INVALID
    if errcode in ALREADY_DONE_CODES:
        return ErrorKind.ALREADY_DONE
    if errcode in ACTIVITY_ENDED_CODES or errcode in NOT_ELIGIBLE_CODES:
        return ErrorKind.NOT_ELIGIBLE
    if any(keyword in message for keyword in RISK_CONTROL_KEYWORDS):
        return ErrorKind.RISK_CONTROL
    return ErrorKind.SERVER


def request(
    ctx: ActivityContext,
    path: str,
    req: dict[str, Any],
    auth: Mapping[str, str],
) -> dict[str, Any]:
    """POST 一个 ACS 接口并校验 errcode。"""
    response = ctx.http.post_json(
        ACS_BASE + path,
        json={"req": req, "build_version": BUILD_VERSION},
        params=dict(auth),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Referer": "https://game.weixin.qq.com/",
            "Origin": "https://game.weixin.qq.com",
        },
    )
    errcode = as_int(response.get("errcode"))
    if errcode != 0:
        message = str(response.get("errmsg") or "ACS 接口返回失败")
        raise ActivityError(
            f"微信 ACS 接口失败({errcode}): {message}",
            kind=error_kind(errcode, message),
        )
    return response


def get_act_info(
    ctx: ActivityContext,
    bid: str,
    aid: str,
    kid: str,
    pid: int,
    ptid: int,
    auth: Mapping[str, str],
) -> dict[str, Any]:
    """拉取 ACS 活动配置与用户状态。"""
    req: dict[str, Any] = {"bid": bid, "aid": aid, "pid": pid, "kid": kid, "ptid": ptid}
    return request(ctx, GET_ACT_INFO_PATH, req, auth)


def action(
    ctx: ActivityContext,
    *,
    bid: str,
    aid: str,
    kid: str,
    pid: int,
    ptid: int,
    actions: Mapping[str, tuple[str, Mapping[str, Any]]],
    auth: Mapping[str, str],
) -> dict[str, Any]:
    """执行一个或多个 ACS 动作。

    ``actions`` 的 value 为 ``(后端组件 key, 动作参数)``；参数在这里统一序列化成
    JSON 字符串，与前端 ``acsactionexec`` 的请求体保持一致。
    """
    comm: dict[str, dict[str, str]] = {}
    for name, (component_key, params) in actions.items():
        comm[name] = {
            "key": component_key,
            "param": json.dumps(dict(params), ensure_ascii=False, separators=(",", ":")),
        }
    req: dict[str, Any] = {
        "bid": bid,
        "aid": aid,
        "pid": pid,
        "kid": kid,
        "ptid": ptid,
        "pver": 1,
        "params_map": {},
        "comm_action_params_map": comm,
    }
    return request(ctx, ACTION_EXEC_PATH, req, auth)


def merge_component_results(data: Mapping[str, Any]) -> dict[str, Any]:
    """合并 ACS 响应中的 front_comp_page 与 component_results_map。"""
    merged: dict[str, Any] = dict(data.get("component_results_map") or {})
    raw_front = data.get("front_comp_page")
    if isinstance(raw_front, str) and raw_front:
        try:
            front = json.loads(raw_front)
        except (TypeError, ValueError):
            front = {}
        if isinstance(front, dict):
            for name, crm in (front.get("component_results_map") or {}).items():
                merged.setdefault(name, crm)
    return merged
