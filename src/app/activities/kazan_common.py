"""卡赞独立后台（kazan-api.qq.com）活动的公共能力。

卡赞系活动共用同一套两段式鉴权与约定，集中在此避免各活动硬编码：

* ``official-web/api/login`` 用道聚城签发的 QQ 互联票据换 ``x-auth-token``（JWT）；
* 业务接口带 ``x-auth-token`` 头部，业务码 ``code=0`` 为成功，``401`` 为登录失效；
* 端游角色绑定可复用 ``RoleBindingService.resolve_role()`` 的道聚城角色
  （``service_id`` 即卡赞 ``area``，``role_id`` 即 ``roleId``），实测两者一致；
* 领奖等写接口有服务端限频（code=-1 + 「请求过于频繁」），需节流 + 退避重试。

后续卡赞后台的其他活动应复用本模块，而不是复制鉴权/绑定/重试逻辑。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind

LOGIN_URL = "https://kazan-api.qq.com/kazan-act/official-web/api/login"
API_APPID = "1101958653"
AUTH_HEADER = "x-auth-token"

# 角色相关路径（活动 base 由具体活动传入）
ROLE_LIST_PATH = "/api/role/list"
ROLE_BIND_PATH = "/api/role/bind"
BIND_ROLE_PATH = "/api/role/getBindedRole"
BIND_ROLE_M_PATH = "/api/role/getMDNFBindedRole"

_LOGIN_WORDS = (
    "未登录",
    "登录态无效",
    "登录信息失效",
    "登录态过期",
    "token is expired",
    "token expired",
)
_ALREADY_WORDS = ("已领取", "已经领取", "领取过", "重复领取", "已达到上限", "已达上限")
_NOT_ELIGIBLE_WORDS = (
    "未绑定角色",
    "未预约",
    "未达成",
    "条件不满足",
    "里程碑未达成",
    "角色不存在",
)
# 限频：code 常为 -1，无法只靠 code 区分，必须以文案识别。
_FREQUENT_WORDS = ("请求过于频繁", "操作过于频繁", "请求过快", "稍后重试")

# 写接口节流与退避参数（秒）
CLAIM_INTERVAL = 1.5
RETRY_BASE_DELAY = 2.0
RETRY_MAX = 3


def as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def credentials(ctx: ActivityContext) -> tuple[str, str] | None:
    """取道聚城签发的 QQ 互联票据（openid/access_token）。"""
    openid = ctx.credentials.get("xy_openid", "") or ctx.openid
    token = ctx.credentials.get("xy_token", "") or ctx.access_token
    if openid and token:
        return openid, token
    return None


def login(ctx: ActivityContext, activity_id: str) -> str:
    """用 QQ 互联票据换取 ``x-auth-token``。"""
    pair = credentials(ctx)
    if pair is None:
        raise ActivityError(
            "未配置道聚城 QQ 互联票据（xy_openid/xy_token）", kind=ErrorKind.LOGIN_INVALID
        )
    openid, token = pair
    response = ctx.http.post_form(
        LOGIN_URL,
        {
            "appid": API_APPID,
            "openid": openid,
            "access_token": token,
            "acctype": "qc",
            "adtag": "",
            "activityId": activity_id,
        },
    )
    if as_int(response.get("code")) != 0:
        message = str(response.get("message") or "换取登录态失败")
        kind = error_kind(as_int(response.get("code")), message)
        raise ActivityError(f"卡赞活动登录失败: {message}", kind=kind)
    data = response.get("data") or {}
    auth_token = data.get("token") if isinstance(data, dict) else ""
    if not auth_token:
        raise ActivityError("卡赞活动登录未返回 token", kind=ErrorKind.SERVER)
    return str(auth_token)


def get(
    ctx: ActivityContext, base: str, path: str, auth_token: str, **params: Any
) -> dict[str, Any]:
    return ctx.http.get_json(
        base + path,
        headers={AUTH_HEADER: auth_token},
        params=params or None,
    )


def error_kind(code: int, message: str) -> ErrorKind:
    if code == 401 or any(w in message for w in _LOGIN_WORDS):
        return ErrorKind.LOGIN_INVALID
    if is_frequent(message):
        return ErrorKind.RISK_CONTROL
    if any(w in message for w in _ALREADY_WORDS):
        return ErrorKind.ALREADY_DONE
    if any(w in message for w in _NOT_ELIGIBLE_WORDS):
        return ErrorKind.NOT_ELIGIBLE
    return ErrorKind.SERVER


def is_frequent(message: str) -> bool:
    """是否服务端限频错误。"""
    return any(w in message for w in _FREQUENT_WORDS)


def post_with_retry(
    ctx: ActivityContext,
    url: str,
    data: dict[str, str],
    auth_token: str,
    *,
    interval: float = CLAIM_INTERVAL,
    retry_base: float = RETRY_BASE_DELAY,
    retry_max: int = RETRY_MAX,
    sleeper: Any = None,
) -> dict[str, Any]:
    """带节流的写接口请求：每次调用前 sleep ``interval``，遇限频指数退避重试。

    限频是业务码（HTTP 200 + code=-1），HttpClient 层不会自动重试，故在此处理。
    ``sleeper`` 默认运行时取 ``time.sleep``（而非默认参数绑定），便于测试 patch。
    """
    if sleeper is None:
        sleeper = time.sleep
    sleeper(interval)
    response: dict[str, Any] = {}
    for attempt in range(retry_max + 1):
        response = ctx.http.post_form(url, data, headers={AUTH_HEADER: auth_token})
        message = str(response.get("message") or "")
        if not is_frequent(message):
            return response
        if attempt >= retry_max:
            break
        delay = retry_base * (2**attempt)
        sleeper(delay)
    return response


def bound_role_id(response: dict[str, Any]) -> str:
    """从 getBindedRole 响应中取已绑定角色 ID，未绑定返回空串。"""
    data = response.get("data")
    if not isinstance(data, dict):
        return ""
    return str(data.get("roleId") or "")


def ensure_dnf_role_bound(
    ctx: ActivityContext,
    base: str,
    auth_token: str,
    details: list[str],
    *,
    resolve_role: Any = None,
) -> tuple[bool, str]:
    """确保卡赞活动已绑定端游角色，返回（是否有角色, 角色描述）。

    复用道聚城绑定角色（``service_id``=卡赞 area、``role_id``=roleId）：
    已绑定则直接返回；未绑定则先查 ``/api/role/list`` 确认角色存在，再自动绑定。
    ``resolve_role`` 可注入以便测试；默认走 ``RoleBindingService``。
    """
    current = get(ctx, base, BIND_ROLE_PATH, auth_token)
    role_id = bound_role_id(current)
    if role_id:
        name = str((current.get("data") or {}).get("roleName") or role_id)
        details.append(f"端游角色已绑定：{name}")
        return True, name

    if resolve_role is None:
        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http,
            activity_id="",
            act_url="",
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "kazan",
        )
        resolve_role = RoleBindingService(ctx, probe).resolve_role
    role = resolve_role(details)
    if role is None:
        details.append("道聚城未绑定 DNF 角色，无法自动绑定卡赞端游角色")
        return False, ""

    area = str(role.service_id or "")
    target_id = str(role.role_id or "")
    if not (area and target_id):
        details.append("道聚城角色缺少区服/角色 ID，无法自动绑定")
        return False, ""

    listed = get(ctx, base, ROLE_LIST_PATH, auth_token, area=area)
    role_list = (
        ((listed.get("data") or {}).get("roleList"))
        if isinstance(listed.get("data"), dict)
        else None
    )
    if not any(
        str((r or {}).get("roleId")) == target_id for r in (role_list or []) if isinstance(r, dict)
    ):
        details.append(f"卡赞区服 {area} 未找到道聚城角色 {target_id}，跳过自动绑定")
        return False, ""

    response = ctx.http.post_form(
        base + ROLE_BIND_PATH,
        {"roleId": target_id, "area": area},
        headers={AUTH_HEADER: auth_token},
    )
    if as_int(response.get("code")) != 0:
        message = str(response.get("message") or "自动绑定失败")
        details.append(f"端游角色自动绑定失败：{message}")
        return False, ""
    desc = f"{role.service_name}-{role.role_name}"
    details.append(f"已自动绑定端游角色：{desc}")
    return True, desc
