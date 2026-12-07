"""微信游戏圈「签到有礼」活动（ACS aid=658894）。

二维码 `a20250116index/pc/activity/qrcode2.png` 指向已结束的「每日抽补给」
（aid=618853）；当前微信游戏圈 DNF 频道实际可做的是「签到有礼」
（aid=658894，tab_id=162375），本活动以它为准。

接口与动作：
- `POST /cgi-bin/gameacsplatformwap/getacsactinfo`：拉活动配置与签到状态。
- `POST /cgi-bin/gameacsplatformwap/acsactionexec`：
  - `action_sign_in`（组件 222112，参数 `{}`）：每日签到。
  - `action_send_reward`（组件 222111，参数 reward_id/ck/serial/amount）：领取签到档位奖励。

微信票据由客户端注入 URL query，脚本不能自行签发；账号扩展凭证
`wechat_game_url` 保存一份带票据的完整页面 URL，运行时提取鉴权参数。

领奖前需要在活动页把微信号与 DNF 游戏账号绑定；未绑定时签到可做，
但奖励领取会跳过并提示绑定。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities import wechat_acs_common as acs
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

BID = "acs_page"
AID = "658894"
KID = "A1Obt6ah6RdLSO8M1TOMAhr8yX04iwB5qC8iJ_1WiKYIdu0tRq7LUr79GZL8Ws46wNgG5x2Sj3Jm1ofhYzkipw-v2"
PID = 0
PTID = 2  # Android（前端 ptid：IOS=1 / ANDROID=2 / MAC=3 / WIN=4）

SIGN_IN_COMPONENT = "222112"
REWARD_COMPONENT = "222111"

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


@register
class WechatCircleSigninActivity(Activity):
    """微信游戏圈 DNF「签到有礼」：每日签到并领取已达成档位奖励。"""

    code = "wechat_circle_signin"
    name = "微信游戏圈签到有礼"
    description = (
        "微信游戏圈 DNF 频道每日签到+领取签到档位奖励；"
        "需先把带票据的微信游戏 URL 写入 wechat_game_url 凭证，且微信号已绑定 DNF 角色"
    )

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

        # 奖励领取需要绑定 DNF 角色；未绑定时仍保留签到结果，只跳过领奖。
        partition = role_info.get("user_partition_info") or {}
        if not isinstance(partition, dict):
            partition = {}
        is_reg = bool(partition.get("is_reg"))
        ck = str(partition.get("ck") or "weixin")
        if not is_reg:
            detail = "微信号尚未绑定 DNF 游戏账号，签到档位奖励跳过（请在活动页完成绑定）"
            details.append(detail)
            emit("领取签到奖励", "skipped", detail)
            return ActivityResult.skip(
                f"今日签到已处理；{detail}", details=details, category=ErrorKind.NOT_ELIGIBLE.value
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
