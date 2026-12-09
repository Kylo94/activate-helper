"""微信游戏圈「签到有礼」活动（ACS aid=658894）。

二维码 `a20250116index/pc/activity/qrcode2.png` 指向已结束的「每日抽补给」
（aid=618853）；当前微信游戏圈 DNF 频道实际可做的是「签到有礼」
（aid=658894，tab_id=162375），本活动以它为准。

接口与动作：
- `POST /cgi-bin/gameacsplatformwap/getacsactinfo`：拉活动配置与签到状态。
- `POST /cgi-bin/gameacsplatformwap/acsactionexec`：
  - `action_sign_in`（组件 222112，参数 `{}`）：每日签到。
  - `action_send_reward`（组件 222111，参数 reward_id/ck/serial/amount）：领取签到档位奖励。
  - `action_save_partition_info`（组件 222114）：自动绑定 DNF 角色。

微信票据由客户端注入 URL query，脚本不能自行签发；账号扩展凭证
`wechat_game_url` 保存一份带票据的完整页面 URL，运行时提取鉴权参数。

微信号未绑定 DNF 角色时（is_reg=false），脚本复用道聚城绑定角色（大区 ID 与
微信 partition_id 一致）自动提交 `action_save_partition_info`，无需在微信里
手动选区服；QQ 互联授权（is_auth/is_grant）完成后长期有效。缺少道聚城登录态
或绑定失败时才跳过领奖。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities import wechat_acs_common as acs
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.ide import IdeClient
from app.activities.registry import register
from app.services.role_binding import DnfRole, RoleBindingService

BID = "acs_page"
AID = "658894"
KID = "A1Obt6ah6RdLSO8M1TOMAhr8yX04iwB5qC8iJ_1WiKYIdu0tRq7LUr79GZL8Ws46wNgG5x2Sj3Jm1ofhYzkipw-v2"
PID = 0
PTID = 2  # Android（前端 ptid：IOS=1 / ANDROID=2 / MAC=3 / WIN=4）

SIGN_IN_COMPONENT = "222112"
REWARD_COMPONENT = "222111"
ROLE_COMPONENT = "222114"
WX_APPID = "wx59d0befe3cd8bedb"
ROLE_PLAT_ID = 1  # 1=Android，与 ptid=2 的微信客户端对应

# 签到档位状态：1=未达成，2=已签到可领取，3=已领取。
SIGN_IN_CLAIMABLE = 2

CLAIM_INTERVAL = 1.5


def _component_map(data: dict[str, Any]) -> dict[str, Any]:
    """取组件 action_data_map，兼容返回 list 或 dict 两种结构。"""
    result: dict[str, Any] = {}
    entry = data.get("component_result_list") or []
    if isinstance(entry, dict):
        entry = list(entry.values())
    for item in entry:
        if isinstance(item, dict):
            result.update(item.get("action_data_map") or {})
    return result


def _reward_received(data: dict[str, Any]) -> dict[str, int]:
    """reward_id -> 已领取次数。"""
    received: dict[str, int] = {}
    action_map = _component_map(data)
    info = action_map.get("action_get_reward_detail") or {}
    for reward in info.get("reward_list") or []:
        if not isinstance(reward, dict):
            continue
        rid = str(reward.get("reward_id") or "")
        if rid:
            received[rid] = acs.as_int(reward.get("received_count"))
    return received


def _resolve_bind_role(
    ctx: ActivityContext,
    details: list[str],
    resolve_role: Any | None = None,
) -> DnfRole | None:
    """复用道聚城绑定角色作为微信侧绑定目标。

    微信 ``partition_id`` 与道聚城 ``service_id`` 是同一套大区 ID（1=广东一区、
    13=东北一区等），因此可直接复用。``resolve_role`` 可注入以便测试。
    """
    if resolve_role is None:
        probe = IdeClient(
            http=ctx.http,
            activity_id="",
            act_url="",
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "wechat-role-binding",
        )
        resolve_role = RoleBindingService(ctx, probe).resolve_role
    role = resolve_role(details)
    if role is None:
        details.append("道聚城未绑定 DNF 角色，无法自动绑定微信游戏账号")
        return None
    if not (role.service_id and role.role_id):
        details.append("道聚城角色缺少区服/角色 ID，无法自动绑定微信游戏账号")
        return None
    return role


def _bind_wechat_role(
    ctx: ActivityContext,
    auth: dict[str, str],
    role: DnfRole,
    details: list[str],
    emit: Any,
) -> bool:
    """提交 action_save_partition_info 并检查绑定结果，返回是否绑定成功。"""
    params = {
        "appid": WX_APPID,
        "area": "",
        "partition_id": role.service_id,
        "partition_name": role.service_name,
        "role_id": role.role_id,
        "role_name": role.role_name,
        "ck": "qq",
        "role_plat_id": ROLE_PLAT_ID,
    }
    emit("自动绑定角色", "running", f"{role.service_name}-{role.role_name}")
    acs.action(
        ctx,
        bid=BID,
        aid=AID,
        kid=KID,
        pid=PID,
        ptid=PTID,
        actions={"action_save_partition_info": (ROLE_COMPONENT, params)},
        auth=auth,
    )
    # 绑定接口可能不立即生效，复查一次 is_reg 确认。
    check = acs.get_act_info(ctx, BID, AID, KID, PID, PTID, auth)
    check_crm = acs.merge_component_results(check.get("data") or {})
    check_info = _component_map(check_crm.get("game_role") or {}).get("action_get_init_info") or {}
    bound = bool((check_info.get("user_partition_info") or {}).get("is_reg"))
    desc = f"{role.service_name}-{role.role_name}"
    if bound:
        details.append(f"微信游戏账号已自动绑定 DNF 角色：{desc}")
        emit("自动绑定角色", "success", desc)
    else:
        details.append(f"微信绑定角色请求已提交，但状态未生效：{desc}")
        emit("自动绑定角色", "skipped", f"状态未生效：{desc}")
    return bound


@register
class WechatCircleSigninActivity(Activity):
    manual_notes = (
        "需在微信内完成一次 QQ 互联授权；"
        "票据链接须从微信客户端打开活动页取得"
    )

    start_time = "2026-11-26 00:00:00"
    end_time = "2026-12-23 23:59:59"
    """微信游戏圈 DNF「签到有礼」：每日签到并领取已达成档位奖励。"""

    code = "wechat_circle_signin"
    # 签到入口在 PC DNF 活动页；票据需在微信客户端内获取，见 docs/activity-generation/
    homepage = "https://dnf.qq.com/act/a20250116index/"
    name = "微信游戏圈签到有礼"
    description = (
        "微信游戏圈 DNF 频道每日签到+领取签到档位奖励；"
        "需先把带票据的微信游戏 URL 写入 wechat_game_url 凭证；"
        "微信号未绑定 DNF 角色时复用道聚城角色自动绑定"
    )

    def __init__(self, resolve_role: Any | None = None) -> None:
        """``resolve_role`` 可注入以便测试；默认走道聚城 RoleBindingService。"""
        self._resolve_role = resolve_role

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        try:
            auth = acs.auth_from_ctx(ctx)
        except ValueError as exc:
            detail = f"{exc}，跳过微信游戏圈签到"
            details.append(detail)
            emit("读取微信凭证", "skipped", detail)
            return ActivityResult.skip(detail, details=details)

        try:
            info_resp = acs.get_act_info(ctx, BID, AID, KID, PID, PTID, auth)
        except ActivityError as exc:
            if exc.kind is ErrorKind.NOT_ELIGIBLE and "活动已结束" in str(exc):
                detail = "微信游戏圈签到活动已结束，跳过"
                details.append(detail)
                emit("查询签到活动", "skipped", detail)
                return ActivityResult.skip(
                    detail, details=details, category=ErrorKind.NOT_ELIGIBLE.value
                )
            emit("查询签到活动", "failed", str(exc))
            raise
        data = info_resp.get("data") or {}
        crm = acs.merge_component_results(data)

        sign_info = (
            _component_map(crm.get("sign_in") or {}).get("action_get_sign_in_init_info") or {}
        )
        role_info = _component_map(crm.get("game_role") or {}).get("action_get_init_info") or {}
        act_info = _component_map(crm.get("acs_act_base") or {}).get("action_get_act_info") or {}
        details.append(f"活动 {act_info.get('act_title') or AID}")

        signed_count = acs.as_int(sign_info.get("sign_in_total_count"))
        today_signed = bool(sign_info.get("is_today_sign_in"))
        details.append(f"累计签到 {signed_count} 天，今日{'已' if today_signed else '未'}签到")
        emit(
            "查询签到活动",
            "success",
            f"累计签到 {signed_count} 天，今日{'已' if today_signed else '未'}签到",
        )

        if not today_signed:
            try:
                acs.action(
                    ctx,
                    bid=BID,
                    aid=AID,
                    kid=KID,
                    pid=PID,
                    ptid=PTID,
                    actions={"action_sign_in": (SIGN_IN_COMPONENT, {})},
                    auth=auth,
                )
            except ActivityError as exc:
                if exc.kind is ErrorKind.ALREADY_DONE:
                    details.append("今日已签到（服务端判重），继续检查奖励")
                    emit("每日签到", "skipped", str(exc))
                else:
                    emit("每日签到", "failed", str(exc))
                    raise
            else:
                details.append("每日签到成功")
                emit("每日签到", "success", "今日签到成功")
        else:
            details.append("今日已签到，跳过签到动作")
            emit("每日签到", "skipped", "今日已签到")

        # 奖励领取需要绑定 DNF 角色；未绑定时用道聚城角色自动绑定。
        partition = role_info.get("user_partition_info") or {}
        if not isinstance(partition, dict):
            partition = {}
        is_reg = bool(partition.get("is_reg"))
        ck = str(partition.get("ck") or "weixin")
        if not is_reg:
            role = _resolve_bind_role(ctx, details, self._resolve_role)
            if role is None:
                detail = "微信号未绑定 DNF 角色，且道聚城无可用角色，签到档位奖励跳过"
                details.append(detail)
                emit("领取签到奖励", "skipped", detail)
                return ActivityResult.skip(
                    f"今日签到已处理；{detail}",
                    details=details,
                    category=ErrorKind.NOT_ELIGIBLE.value,
                )
            try:
                is_reg = _bind_wechat_role(ctx, auth, role, details, emit)
            except ActivityError as exc:
                detail = f"微信角色自动绑定失败：{exc}"
                details.append(detail)
                emit("自动绑定角色", "failed", detail)
                return ActivityResult.skip(
                    f"今日签到已处理；{detail}",
                    details=details,
                    category=ErrorKind.NOT_ELIGIBLE.value,
                )
            if not is_reg:
                detail = "微信角色绑定已提交但暂未生效，本次签到档位奖励跳过"
                details.append(detail)
                emit("领取签到奖励", "skipped", detail)
                return ActivityResult.skip(
                    f"今日签到已处理；{detail}",
                    details=details,
                    category=ErrorKind.NOT_ELIGIBLE.value,
                )

        received = _reward_received(crm.get("reward_send") or {})
        conf_list = sign_info.get("sign_in_conf_list") or []
        claimable: list[tuple[str, str]] = []
        for item in conf_list:
            if not isinstance(item, dict):
                continue
            if acs.as_int(item.get("sign_in_status")) != SIGN_IN_CLAIMABLE:
                continue
            reward_id = str(item.get("reward_id") or "")
            if not reward_id or received.get(reward_id, 0) > 0:
                continue
            claimable.append((str(item.get("title") or reward_id), reward_id))

        if not claimable:
            detail = "没有待领取的签到档位奖励"
            details.append(detail)
            emit("领取签到奖励", "skipped", detail)
            return ActivityResult.skip(detail, details=details)

        claimed = 0
        failed: list[str] = []
        sleeper = time.sleep
        for index, (title, reward_id) in enumerate(claimable):
            if index > 0:
                sleeper(CLAIM_INTERVAL)
            try:
                acs.action(
                    ctx,
                    bid=BID,
                    aid=AID,
                    kid=KID,
                    pid=PID,
                    ptid=PTID,
                    actions={
                        "action_send_reward": (
                            REWARD_COMPONENT,
                            {"reward_id": reward_id, "ck": ck, "serial": "", "amount": 0},
                        )
                    },
                    auth=auth,
                )
            except ActivityError as exc:
                if exc.kind is ErrorKind.ALREADY_DONE:
                    details.append(f"{title}({reward_id}) 已领取")
                    emit(f"领取-{title}", "skipped", str(exc))
                    continue
                failed.append(f"{title}({reward_id}): {exc}")
                emit(f"领取-{title}", "failed", str(exc))
            else:
                claimed += 1
                details.append(f"{title}({reward_id}) 领取成功")
                emit(f"领取-{title}", "success", "领取成功")

        if failed:
            raise ActivityError(
                f"微信签到奖励领取失败 {len(failed)} 项: {failed[0]}",
                kind=ErrorKind.SERVER,
                details=details + failed,
            )

        message = f"微信签到处理完成，领取 {claimed} 项，跳过 {len(claimable) - claimed} 项"
        details.append(message)
        emit("领取签到奖励", "success", f"领取 {claimed} 项")
        return ActivityResult(True, message, details=details)
