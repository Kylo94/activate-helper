"""DNF WeGame 专属嘉年华（``a20261102wegame``，AMS 白模板活动）。

页面：`https://dnf.qq.com/cp/a20261102wegame/index.html`
Milo actId：`10823922149596548`；act.desc.js 里真正的 ``iActivityId`` 是
``1082548``，网关 ``x6m5.ams.game.qq.com/ams/ame/amesvr``。

流程 token 来自页面 ``js/tgodp.js``，对应的数字 flowId 来自同目录的
``act.desc.js -> alias``。初始化流程一次性返回资格 ``jHolds`` 与队伍累计硬币
``iPoints``；脚本按 ``hold_*`` 的 ``iUsedNum/iLeftNum`` 判断是否已领，再依次
领取见面礼、游园会任务硬币、硬币兑换、加倍奖励并消耗抽奖次数。

绑定角色依赖 Milo 托管弹层（角色查询串含 ``ams_md5str/ams_checkparam``），
纯 HTTP 无法复现；未绑定时按跳过处理并提示用户先在活动页绑定。
"""

from __future__ import annotations

from typing import Any

from app.activities import milo_common as mc
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

MILO_ACT_ID = "10823922149596548"  # 仅用于定位 act.desc.js；接口里用 AMS_ACTIVITY_ID
AMS_ACTIVITY_ID = "1082548"
SDID = "76e8b7987d05775457790250647b961f"
ACT_URL = "https://dnf.qq.com/cp/a20261102wegame/index.html"

# token -> act.desc.js alias -> iFlowId
FLOW_BIND_QUERY = "1277876"  # Eryceg          查询绑定角色
FLOW_BIND_COMMIT = "1277877"  # GFcG5n  托管弹层提交绑定，脚本不调用
FLOW_INIT = "1277885"  # 61rvRK          初始化（jHolds / iPoints / sInviteCode）
FLOW_WELCOME = "1277890"  # 7MS7bL          嘉年华惊喜见面礼
FLOW_SHARE = "1277894"  # duoztk          每日分享
FLOW_EXCHANGE = "1277896"  # zu4Yuy          硬币兑换奖池（iTier 0-9）
FLOW_LOTTERY = "1277897"  # xzfnL9          嘉年华幸运抽奖
FLOW_DOUBLE = "1277898"  # OMfxOG          奖励加倍（iTier 0-3）
FLOW_TASK_COIN = (
    "1278086",  # fo1scb  任务1 每日 WeGame 登录      +15
    "1278087",  # ABU7xa  任务2 太初之路              +20
    "1278088",  # zSKvTx  任务3 每日深渊              +20
    "1278089",  # zM8gF6  任务4 末世录（周）          +30
    "1278090",  # 1yEA5C  任务5 米歇尔（周）          +30
    "1278091",  # ms7uXN  任务6 每日分享              +10
)

EXCHANGE_COIN_NEED = (300, 600, 900, 1000, 1500, 2000, 2500, 3000, 3500, 4000)
DOUBLE_COIN_NEED = (1000, 3000, 5000, 6000)
TASK_HOLD_KEYS = (
    "hold_daily_loginCoin",
    "hold_daily_taichuCopy",
    "hold_daily6_shenyuanCopy",
    "hold_thursday6_moshiluCopy",
    "hold_saturday6_mixieerCopy",
    "hold_daily_shareCopy",
)
PACKAGE_INDEX = {
    "9060723": 0,
    "9060724": 1,
    "9060725": 2,
    "9060727": 3,
    "9060730": 4,
    "9060729": 5,
    "9060728": 6,
    "9060726": 7,
}
MAX_LOTTERY = 20

_SOFT_FAIL_KINDS = {ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE}


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _call(
    ctx: ActivityContext,
    label: str,
    flow_id: str,
    sdata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return mc.call(
        ctx,
        label=label,
        flow_id=flow_id,
        activity_id=AMS_ACTIVITY_ID,
        sdid=SDID,
        sdata=sdata,
    )


def _soft_call(
    ctx: ActivityContext,
    label: str,
    flow_id: str,
    sdata: dict[str, Any] | None = None,
) -> bool:
    """单项领取：已领取/条件未达按跳过，登录失效与风控向上抛出。"""
    try:
        _call(ctx, label, flow_id, sdata)
        return True
    except ActivityError as exc:
        if exc.kind in _SOFT_FAIL_KINDS:
            _emit(ctx, label, "skipped", str(exc))
            return False
        raise


@register
class DnfWegameCarnivalActivity(Activity):
    manual_notes = (
        "深渊、太初之路等游戏内任务需自己完成；"
        "未绑定活动角色时需先在活动页手动绑定一次"
    )

    start_time = "2026-11-27 00:00:00"
    end_time = "2026-12-23 23:59:59"
    code = "dnf_wegame_carnival"
    homepage = ACT_URL
    name = "DNF WeGame嘉年华"
    description = (
        "WeGame 专属嘉年华（a20261102wegame）：领取见面礼、游园会任务硬币、"
        "硬币兑换与加倍奖励，并消耗幸运抽奖次数；需先在活动页绑定角色"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        if not ctx.skey and not (ctx.openid and ctx.access_token):
            return ActivityResult(
                False,
                "缺少 QQ 主态 skey 或 QC 互联登录态，无法调用 AMS 白模板活动接口。",
                category=ErrorKind.LOGIN_INVALID.value,
            )

        details: list[str] = []
        claimed = 0
        skipped = 0

        # 先查绑定角色，未绑定时用道聚城角色 + AMS 校验串自动提交绑定。
        if not mc.ensure_role_bound(
            ctx,
            details=details,
            query_flow=FLOW_BIND_QUERY,
            commit_flow=FLOW_BIND_COMMIT,
            activity_id=AMS_ACTIVITY_ID,
            sdid=SDID,
            page_url=ACT_URL,
        ):
            message = "道聚城未绑定 DNF 角色，无法自动绑定活动角色，跳过。"
            return ActivityResult.skip(
                message, details=details, category=ErrorKind.NOT_ELIGIBLE.value
            )

        init_res = _call(ctx, "初始化活动", FLOW_INIT)
        jdata = mc.jdata(init_res)
        holds = jdata.get("jHolds") or {}
        if not isinstance(holds, dict):
            holds = {}
        points = _as_int(jdata.get("iPoints"))
        details.append(f"小队累计硬币 {points}")
        shared = mc.is_used(holds.get("hold_daily_shareFlag"))

        # 模块1：周年庆典见面礼
        if mc.is_used(holds.get("hold_total_welcome")):
            details.append("见面礼：已领取")
            skipped += 1
            _emit(ctx, "领取见面礼", "skipped", "已领取")
        elif _soft_call(ctx, "领取见面礼", FLOW_WELCOME):
            claimed += 1
            details.append("见面礼：已领取")

        # 每日分享是任务6的前置，前端未分享时先调 share 流程记录标记。
        if not shared and not mc.is_used(holds.get("hold_daily_shareCopy")):
            if _soft_call(ctx, "记录每日分享", FLOW_SHARE):
                shared = True
                details.append("每日分享：已记录")

        # 模块2：6 项游园会任务硬币
        for index, flow_id in enumerate(FLOW_TASK_COIN):
            label = f"游园会任务{index + 1}硬币"
            if mc.is_used(holds.get(TASK_HOLD_KEYS[index])):
                details.append(f"{label}：已领取")
                skipped += 1
                _emit(ctx, label, "skipped", "已领取")
                continue
            if index == 5 and not shared:
                details.append(f"{label}：今日尚未分享，跳过")
                skipped += 1
                _emit(ctx, label, "skipped", "今日尚未分享")
                continue
            if _soft_call(ctx, label, flow_id):
                claimed += 1
                details.append(f"{label}：已领取")

        # 模块3：硬币兑换奖池（10 档，领取不消耗硬币）
        for tier, need in enumerate(EXCHANGE_COIN_NEED):
            label = f"硬币兑换{tier + 1}"
            if mc.is_used(holds.get(f"hold_total_ex_reward_{tier}")):
                details.append(f"{label}：已领取")
                skipped += 1
                continue
            if points < need:
                details.append(f"{label}：硬币不足（{points}/{need}）")
                skipped += 1
                _emit(ctx, label, "skipped", f"硬币不足（{points}/{need}）")
                continue
            if _soft_call(ctx, label, FLOW_EXCHANGE, {"iTier": tier}):
                claimed += 1
                details.append(f"{label}：已领取")

        # 模块5：组队累计硬币加倍奖励（4 档）
        for tier, need in enumerate(DOUBLE_COIN_NEED):
            label = f"加倍奖励{tier + 1}"
            if mc.is_used(holds.get(f"hold_total_double_reward_{tier}")):
                details.append(f"{label}：已领取")
                skipped += 1
                continue
            if points < need:
                details.append(f"{label}：硬币不足（{points}/{need}）")
                skipped += 1
                _emit(ctx, label, "skipped", f"硬币不足（{points}/{need}）")
                continue
            if _soft_call(ctx, label, FLOW_DOUBLE, {"iTier": tier}):
                claimed += 1
                details.append(f"{label}：已领取")

        # 模块4：每日幸运抽奖（当日剩余次数来自 hold_daily_lottery）
        remain = min(mc.left_num(holds.get("hold_daily_lottery")), MAX_LOTTERY)
        drawn = 0
        for _ in range(remain):
            try:
                res = _call(ctx, "嘉年华幸运抽奖", FLOW_LOTTERY)
            except ActivityError as exc:
                if exc.kind in _SOFT_FAIL_KINDS:
                    details.append(f"幸运抽奖：{exc}")
                    _emit(ctx, "嘉年华幸运抽奖", "skipped", str(exc))
                    break
                raise
            package_id = str(mc.jdata(res).get("iPackageId", ""))
            if package_id in PACKAGE_INDEX:
                prize_index = PACKAGE_INDEX[package_id] + 1
                details.append(f"幸运抽奖：第 {drawn + 1} 次，奖品序号 {prize_index}")
            else:
                details.append(f"幸运抽奖：第 {drawn + 1} 次，奖品 {package_id or '未知'}")
            drawn += 1
            claimed += 1
        if remain == 0:
            details.append("幸运抽奖：今日无剩余次数")
            _emit(ctx, "嘉年华幸运抽奖", "skipped", "今日无剩余次数")

        message = (
            f"DNF WeGame 嘉年华执行完成：成功 {claimed} 项，跳过 {skipped} 项，"
            f"抽奖 {drawn} 次"
        )
        return ActivityResult(True, message, details=details)
