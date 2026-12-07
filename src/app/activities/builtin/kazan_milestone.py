"""《地下城与勇士：卡赞》预约里程碑领奖活动。

页面：`https://kazan.qq.com/act/a20251210milestone/`，接口走卡赞独立后台
``https://kazan-api.qq.com/kazan-act/``。业务分两段路径：

* ``official-web``：``/api/login`` 用 QQ 互联票据换取 ``x-auth-token``（JWT）；
* ``a202602milestone``：状态/里程碑/领奖等所有业务接口，头部带 ``x-auth-token``。

票据只认道聚城签发的 QQ 互联 openid/access_token（appid 1101958653）。
里程碑分端游（level1..level6）和手游（level11..level16）两组，各 6 档；
领奖前需在网络预约过，并绑定对应端游/手游角色（手动选区服角色，脚本不自动绑定），
脚本只处理「可领取且未领取」的档位。
"""

from __future__ import annotations

from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

LOGIN_URL = "https://kazan-api.qq.com/kazan-act/official-web/api/login"
ACT_BASE = "https://kazan-api.qq.com/kazan-act/a202602milestone"
APPID = "1101958653"
ACTIVITY_ID = "a202602milestone"
STATUS_PATH = "/api/user/getStatus"
USER_LIST_PATH = "/api/milestone/userList"
BIND_ROLE_PATH = "/api/role/getBindedRole"
BIND_ROLE_M_PATH = "/api/role/getMDNFBindedRole"
CLAIM_PATH = "/api/gift/claimGift"

# 端游 6 档 + 手游 6 档；前端按钮 id<10 为端游、id>10 为手游。
DNF_LEVELS = tuple(f"level{i}" for i in range(1, 7))
MDNF_LEVELS = tuple(f"level{i}" for i in range(11, 17))

_LOGIN_WORDS = (
    "未登录",
    "登录态无效",
    "登录信息失效",
    "登录态过期",
    "token is expired",
    "token expired",
)
_ALREADY_WORDS = ("已领取", "已经领取", "领取过", "重复领取", "已达到上限", "已达上限")
_NOT_ELIGIBLE_WORDS = ("未绑定角色", "未预约", "未达成", "条件不满足", "里程碑未达成")


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _credentials(ctx: ActivityContext) -> tuple[str, str] | None:
    """取道聚城签发的 QQ 互联票据（openid/access_token）。"""
    openid = ctx.credentials.get("xy_openid", "") or ctx.openid
    token = ctx.credentials.get("xy_token", "") or ctx.access_token
    if openid and token:
        return openid, token
    return None


def _login(ctx: ActivityContext, openid: str, token: str) -> str:
    response = ctx.http.post_form(
        LOGIN_URL,
        {
            "appid": APPID,
            "openid": openid,
            "access_token": token,
            "acctype": "qc",
            "adtag": "",
            "activityId": ACTIVITY_ID,
        },
    )
    if _as_int(response.get("code")) != 0:
        message = str(response.get("message") or "换取登录态失败")
        kind = (
            ErrorKind.LOGIN_INVALID if any(w in message for w in _LOGIN_WORDS) else ErrorKind.SERVER
        )
        raise ActivityError(f"卡赞活动登录失败: {message}", kind=kind)
    data = response.get("data") or {}
    auth_token = data.get("token") if isinstance(data, dict) else ""
    if not auth_token:
        raise ActivityError("卡赞活动登录未返回 token", kind=ErrorKind.SERVER)
    return str(auth_token)


def _get(ctx: ActivityContext, path: str, auth_token: str) -> dict[str, Any]:
    return ctx.http.get_json(ACT_BASE + path, headers={"x-auth-token": auth_token})


def _error_kind(code: int, message: str) -> ErrorKind:
    if code == 401 or any(w in message for w in _LOGIN_WORDS):
        return ErrorKind.LOGIN_INVALID
    if any(w in message for w in _ALREADY_WORDS):
        return ErrorKind.ALREADY_DONE
    if any(w in message for w in _NOT_ELIGIBLE_WORDS):
        return ErrorKind.NOT_ELIGIBLE
    return ErrorKind.SERVER


def _gift_name(milestone: dict[str, Any]) -> str:
    for key in ("dnfGift", "mdnfGift"):
        gifts = milestone.get(key)
        if isinstance(gifts, list) and gifts and isinstance(gifts[0], dict):
            name = gifts[0].get("giftName")
            if name:
                return str(name)
    return str(milestone.get("milestoneName") or milestone.get("milestoneId") or "礼包")


@register
class KazanMilestoneActivity(Activity):
    """领取卡赞预约里程碑中「可领取且未领取」的端游/手游礼包。"""

    code = "kazan_milestone"
    name = "卡赞预约里程碑"
    description = (
        "自动领取卡赞预约里程碑礼包（端游6档+手游6档）；"
        "需道聚城 QQ 互联票据、已预约并绑定对应游戏角色"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        pair = _credentials(ctx)
        if pair is None:
            return ActivityResult.skip(
                "未配置道聚城 QQ 互联票据（xy_openid/xy_token），跳过卡赞预约里程碑",
                details=details,
            )
        openid, token = pair

        try:
            auth_token = _login(ctx, openid, token)
        except ActivityError as exc:
            emit("登录卡赞活动", "failed", str(exc))
            raise
        details.append("登录成功，取得 x-auth-token")
        emit("登录卡赞活动", "success", "已换取活动登录态")

        status = _get(ctx, STATUS_PATH, auth_token)
        if _as_int(status.get("code")) != 0:
            message = str(status.get("message") or "查询活动状态失败")
            kind = _error_kind(_as_int(status.get("code")), message)
            emit("查询活动状态", "failed", message)
            raise ActivityError(f"查询卡赞活动状态失败: {message}", kind=kind, details=details)
        status_data = status.get("data") or {}
        if not status_data.get("isReserved"):
            detail = "账号尚未预约卡赞，脚本不自动预约（需手机号短信），跳过"
            details.append(detail)
            emit("查询活动状态", "skipped", detail)
            return ActivityResult.skip(detail, details=details)
        details.append("已预约卡赞")

        listing = _get(ctx, USER_LIST_PATH, auth_token)
        if _as_int(listing.get("code")) != 0:
            message = str(listing.get("message") or "查询里程碑失败")
            kind = _error_kind(_as_int(listing.get("code")), message)
            emit("查询里程碑", "failed", message)
            raise ActivityError(f"查询卡赞里程碑失败: {message}", kind=kind, details=details)
        data = listing.get("data") or {}
        progress = data.get("progress") or ""
        dnf_list = data.get("milestoneList") or []
        mdnf_list = data.get("mdnfMiletoneList") or []
        details.append(
            f"全网预约进度 {progress}，端游 {len(dnf_list)} 档 / 手游 {len(mdnf_list)} 档"
        )
        emit(
            "查询里程碑",
            "success",
            f"进度 {progress}，端游 {len(dnf_list)} 档 / 手游 {len(mdnf_list)} 档",
        )

        bind_dnf = _get(ctx, BIND_ROLE_PATH, auth_token)
        bind_mdnf = _get(ctx, BIND_ROLE_M_PATH, auth_token)
        has_dnf_role = (
            bool((bind_dnf.get("data") or {}).get("roleId"))
            if isinstance(bind_dnf.get("data"), dict)
            else False
        )
        has_mdnf_role = (
            bool((bind_mdnf.get("data") or {}).get("roleId"))
            if isinstance(bind_mdnf.get("data"), dict)
            else False
        )
        dnf_flag = "是" if has_dnf_role else "否"
        mdnf_flag = "是" if has_mdnf_role else "否"
        details.append(f"绑定角色：端游={dnf_flag}，手游={mdnf_flag}")

        claimed = 0
        skipped = 0
        for group_name, milestones, need_role, has_role, levels in (
            ("端游", dnf_list, True, has_dnf_role, DNF_LEVELS),
            ("手游", mdnf_list, True, has_mdnf_role, MDNF_LEVELS),
        ):
            for milestone in milestones:
                if not isinstance(milestone, dict):
                    continue
                mid = str(milestone.get("milestoneId") or "")
                if mid not in levels:
                    continue
                name = f"{group_name}-{_gift_name(milestone)}"
                label = f"领取-{mid}"
                if milestone.get("claimed"):
                    detail = "已领取，跳过"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                    continue
                if not milestone.get("receiveable"):
                    detail = "里程碑未达成/不可领取，跳过"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                    continue
                if need_role and not has_role:
                    detail = f"未绑定{group_name}角色，跳过（请在活动页手动绑定）"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                    continue

                response = ctx.http.post_form(
                    ACT_BASE + CLAIM_PATH,
                    {"milestoneId": mid},
                    headers={"x-auth-token": auth_token},
                )
                code = _as_int(response.get("code"))
                message = str(response.get("message") or "")
                if code == 0:
                    detail = "领取成功"
                    details.append(f"{name}：{detail}")
                    emit(label, "success", detail)
                    claimed += 1
                elif _error_kind(code, message) == ErrorKind.ALREADY_DONE:
                    detail = f"已领取过，跳过（{message}）"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                else:
                    kind = _error_kind(code, message)
                    emit(label, "failed", message or "领取失败")
                    raise ActivityError(
                        f"卡赞里程碑领奖失败（{mid}）: {message or code}",
                        kind=kind,
                        details=details,
                    )

        if claimed == 0 and skipped == 0:
            return ActivityResult.skip("卡赞预约里程碑无可领取礼包", details=details)
        return ActivityResult(
            True,
            f"卡赞预约里程碑：领取 {claimed} 项，跳过 {skipped} 项",
            details=details,
            skipped=(claimed == 0),
        )
