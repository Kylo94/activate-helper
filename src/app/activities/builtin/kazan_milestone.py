"""《地下城与勇士：卡赞》预约里程碑领奖活动。

页面：`https://kazan.qq.com/act/a20251210milestone/`，接口走卡赞独立后台。
鉴权、角色绑定、限流重试等通用能力在 ``app.activities.kazan_common``，
后续同后台活动应复用该模块。

里程碑分端游（level1..level6）和手游（level11..level16）两组，各 6 档；
领奖前需在网络预约过，并绑定对应端游/手游角色。端游角色从道聚城自动绑定
（实测卡赞 area=道聚城 service_id、roleId 一致）；手游暂无可靠数据源，
未绑定时跳过并提示手动绑定。
"""

from __future__ import annotations

from typing import Any

from app.activities import kazan_common as kc
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

ACT_BASE = "https://kazan-api.qq.com/kazan-act/a202602milestone"
ACTIVITY_ID = "a202602milestone"
STATUS_PATH = "/api/user/getStatus"
USER_LIST_PATH = "/api/milestone/userList"
CLAIM_PATH = "/api/gift/claimGift"

# 端游 6 档 + 手游 6 档；前端按钮 id<10 为端游、id>10 为手游。
DNF_LEVELS = tuple(f"level{i}" for i in range(1, 7))
MDNF_LEVELS = tuple(f"level{i}" for i in range(11, 17))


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
    one_time = True
    manual_notes = (
        "预约需手机号+短信验证码，脚本只负责领取；"
        "手游角色需在活动页手动绑定（端游自动）"
    )
    start_time = "2026-11-20 10:00:00"
    end_time = "2026-12-31 23:59:59"
    """领取卡赞预约里程碑中「可领取且未领取」的端游/手游礼包。"""

    code = "kazan_milestone"
    homepage = "https://kazan.qq.com/act/a20251210milestone/"
    name = "卡赞预约里程碑"
    description = (
        "自动领取卡赞预约里程碑礼包（端游6档+手游6档）；"
        "需道聚城 QQ 互联票据、已预约，端游角色自动绑定、手游需手动绑定"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        if kc.credentials(ctx) is None:
            return ActivityResult.skip(
                "未配置道聚城 QQ 互联票据（xy_openid/xy_token），跳过卡赞预约里程碑",
                details=details,
            )

        try:
            auth_token = kc.login(ctx, ACTIVITY_ID)
        except ActivityError as exc:
            emit("登录卡赞活动", "failed", str(exc))
            raise
        details.append("登录成功，取得 x-auth-token")
        emit("登录卡赞活动", "success", "已换取活动登录态")

        status = kc.get(ctx, ACT_BASE, STATUS_PATH, auth_token)
        status_code = kc.as_int(status.get("code"))
        if status_code != 0:
            message = str(status.get("message") or "查询活动状态失败")
            emit("查询活动状态", "failed", message)
            raise ActivityError(
                f"查询卡赞活动状态失败: {message}",
                kind=kc.error_kind(status_code, message),
                details=details,
            )
        if not (status.get("data") or {}).get("isReserved"):
            detail = "账号尚未预约卡赞，脚本不自动预约（需手机号短信），跳过"
            details.append(detail)
            emit("查询活动状态", "skipped", detail)
            return ActivityResult.skip(detail, details=details)
        details.append("已预约卡赞")

        listing = kc.get(ctx, ACT_BASE, USER_LIST_PATH, auth_token)
        list_code = kc.as_int(listing.get("code"))
        if list_code != 0:
            message = str(listing.get("message") or "查询里程碑失败")
            emit("查询里程碑", "failed", message)
            raise ActivityError(
                f"查询卡赞里程碑失败: {message}",
                kind=kc.error_kind(list_code, message),
                details=details,
            )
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

        # 端游角色：未绑定时用道聚城角色自动绑定；手游暂无可靠数据源。
        has_dnf_role, dnf_desc = kc.ensure_dnf_role_bound(ctx, ACT_BASE, auth_token, details)
        emit(
            "绑定端游角色",
            "success" if has_dnf_role else "skipped",
            dnf_desc or "无法自动绑定端游角色",
        )
        mdnf_bound = kc.get(ctx, ACT_BASE, kc.BIND_ROLE_M_PATH, auth_token)
        has_mdnf_role = bool(kc.bound_role_id(mdnf_bound))
        if not has_mdnf_role:
            details.append("手游角色未绑定，手游礼包将跳过（请在活动页手动绑定）")

        claimed = 0
        skipped = 0
        for group_name, milestones, has_role, levels in (
            ("端游", dnf_list, has_dnf_role, DNF_LEVELS),
            ("手游", mdnf_list, has_mdnf_role, MDNF_LEVELS),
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
                if not has_role:
                    detail = f"未绑定{group_name}角色，跳过（请在活动页手动绑定）"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                    continue

                response = kc.post_with_retry(
                    ctx,
                    ACT_BASE + CLAIM_PATH,
                    {"milestoneId": mid},
                    auth_token,
                )
                code = kc.as_int(response.get("code"))
                message = str(response.get("message") or "")
                if code == 0:
                    detail = "领取成功"
                    details.append(f"{name}：{detail}")
                    emit(label, "success", detail)
                    claimed += 1
                elif kc.error_kind(code, message) == ErrorKind.ALREADY_DONE:
                    detail = f"已领取过，跳过（{message}）"
                    details.append(f"{name}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                else:
                    kind = kc.error_kind(code, message)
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
