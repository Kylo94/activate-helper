"""DNF 井盖杯挑战赛（``a20261126covers``，AMS 白模板活动）。

页面：`https://dnf.qq.com/cp/a20261126covers/index.html`
Milo actId：`10778389173494469`；act.desc.js 中真正的 ``iActivityId`` 是
``1077469``，网关 ``x6m5.ams.game.qq.com/ams/ame/amesvr``。

页面 ``js/tgodp.js`` 用短 token 调 ``Milo.emit``，数字 flowId 来自同目录
``act.desc.js -> alias``。初始化 flow 一次性返回 ``jHolds`` 与累计战令经验；
脚本按资格项领取四周见面礼（按周开放时间）、每日/每周任务经验、重复任务经验
与 30 级战令奖励，并在执行详情里逐项列出「任务名 + 经验值」与领取结果。

游戏内胜负、5 场决斗场条件、组队邀请与排行榜奖励不在自动化范围内。组队等级奖励
只在活动页已有队伍且队伍人数达到门槛时领取，脚本不会替用户创建队伍（加入后不可退出）。
"""

from __future__ import annotations

import datetime
from typing import Any

from app.activities import milo_common as mc
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

MILO_ACT_ID = "10778389173494469"  # 仅用于定位 act.desc.js；接口里用 AMS_ACTIVITY_ID
AMS_ACTIVITY_ID = "1077469"
SDID = "11c563446a20fcfd19ab984674991abf"
ACT_URL = "https://dnf.qq.com/cp/a20261126covers/index.html"

# token -> act.desc.js alias -> iFlowId
FLOW_BIND_QUERY = "1275392"  # Y4oZxH       查询绑定角色
FLOW_BIND_COMMIT = "1275393"  # TU99yr       托管弹层提交绑定，脚本不调用
FLOW_INIT = "1275385"  # bbd66d            初始化（jHolds / totalUexp / teamList）
FLOW_ALL_REWARD = "1276599"  # UszQuj       四周见面礼，sData.rewardId=1..4
FLOW_RANK_REWARD = "1276601"  # ysn4Bv       排行榜奖励，需上榜，脚本不主动调用
FLOW_DAY_TASK = (
    "1276603",  # oSIie7  每日任务1 登录一次游戏          +50 经验
    "1276604",  # muEC8h  每日任务2 累计在线30分钟         +50 经验
    "1276605",  # JSP07E  每日任务3 消耗50疲劳值           +50 经验
    "1276606",  # bGgcrb  每日任务4 完成1次决斗场          +50 经验
)
FLOW_WEEK_TASK = (
    "1276610",  # Y2MZNu  每周任务1 完成10次公平决斗场      +200 经验
    "1276614",  # zHKHyY  每周任务2 完成10次斗神决斗场      +200 经验
)
FLOW_WEEK_REPEAT = (
    "1276615",  # 7TaX5H  重复任务3 公平决斗场获胜5次       +100 经验
    "1276647",  # XzIh6l  重复任务4 斗神决斗场获胜5次       +100 经验
)
FLOW_LV_1_10 = "1276940"  # QZYYz0
FLOW_LV_11_20 = "1279795"  # dETfcO
FLOW_LV_21_30 = "1279796"  # QAPub0

DAY_TASK_EXP = 50
WEEK_TASK_EXP = 200
REPEAT_TASK_EXP = 100
MAX_REPEAT_PER_WEEK = 16
MAX_LEVEL = 30
EXP_PER_LEVEL = 1000

# 见面礼按周开放（业务时区）。官网规则：每周参与 5 场决斗场后当周可领，
# 未到开放时间的周次不能领取——过去因无脑领第 4 周触发「暂未开放领取」硬失败，
# 导致后续任务与领取列表全部不执行。
ALL_REWARD_WINDOWS = {
    1: ("2026-11-26 10:00:00", "2026-11-29 23:59:59"),
    2: ("2026-11-30 00:00:00", "2026-12-06 23:59:59"),
    3: ("2026-12-07 00:00:00", "2026-12-13 23:59:59"),
    4: ("2026-12-14 00:00:00", "2026-12-20 23:59:59"),
}
DAY_TASK_NAMES = ("登录一次游戏", "累计在线30分钟", "消耗50疲劳值", "完成1次决斗场")
WEEK_TASK_NAMES = ("完成10次公平决斗场", "完成10次斗神决斗场")
REPEAT_TASK_NAMES = ("公平决斗场获胜5次", "斗神决斗场获胜5次")

_SOFT_FAIL_KINDS = {ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE}


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _now(ctx: ActivityContext) -> datetime.datetime:
    from app.core.timeutil import now_in_tz, resolve_tz

    return now_in_tz(resolve_tz(ctx.timezone))


def _week_open(week: int, now: datetime.datetime) -> bool:
    """该周见面礼是否已到开放时间（只判开始，结束由服务端兜底）。"""
    window = ALL_REWARD_WINDOWS.get(week)
    if not window:
        return True
    start = datetime.datetime.fromisoformat(window[0]).replace(tzinfo=now.tzinfo)
    return now >= start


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
        page_url=ACT_URL,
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


def _level_flow(level: int) -> str:
    if level <= 10:
        return FLOW_LV_1_10
    if level <= 20:
        return FLOW_LV_11_20
    return FLOW_LV_21_30


@register
class DnfCoverChallengeActivity(Activity):
    manual_notes = (
        "决斗场、在线时长等游戏内行为需自己完成；"
        "11–30 级战令奖励需先在活动页组满 2/3 人队伍"
    )

    start_time = "2026-11-26 10:00:00"
    end_time = "2026-12-27 23:59:59"
    code = "dnf_cover_challenge"
    homepage = ACT_URL
    name = "DNF井盖杯挑战赛"
    description = (
        "井盖杯挑战赛（a20261126covers）：领取四周见面礼、每日/每周与重复任务战令经验、"
        "30 级战令奖励；游戏内决斗场行为与组队邀请需用户自行完成"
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
        claimed_exp = 0
        now = _now(ctx)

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
        data = mc.jdata(init_res)
        holds = data.get("jHolds") or {}
        if not isinstance(holds, dict):
            holds = {}
        total_exp = _as_int(data.get("totalUexp"))
        week_exp = _as_int(data.get("uexp"))
        details.append(f"战令累计经验 {total_exp}（本周 {week_exp}）")

        # 模块1：四周决斗场见面礼——只领已到开放时间的周次，未开放软跳过不中断。
        for week in range(1, 5):
            label = f"第{week}周见面礼"
            if not _week_open(week, now):
                details.append(f"{label}：尚未开放（{ALL_REWARD_WINDOWS[week][0][:10]} 起）")
                skipped += 1
                _emit(ctx, label, "skipped", "尚未开放")
                continue
            if mc.is_used(holds.get(f"total_all_reward_{week}")):
                details.append(f"{label}：已领取")
                skipped += 1
                _emit(ctx, label, "skipped", "已领取")
            elif _soft_call(ctx, label, FLOW_ALL_REWARD, {"rewardId": week}):
                claimed += 1
                details.append(f"{label}：已领取")

        # 模块2：每日任务经验（游戏内行为需用户自行完成）
        day_lines: list[str] = []
        for index, flow in enumerate(FLOW_DAY_TASK, start=1):
            label = f"每日任务{index}经验"
            name = DAY_TASK_NAMES[index - 1]
            if mc.is_used(holds.get(f"daily_task{index}")):
                day_lines.append(f"{name} 已领取")
                skipped += 1
                _emit(ctx, label, "skipped", "已领取")
            elif _soft_call(ctx, label, flow):
                claimed += 1
                claimed_exp += DAY_TASK_EXP
                day_lines.append(f"{name} +{DAY_TASK_EXP}")
        details.append("每日任务：" + ("、".join(day_lines) if day_lines else "无"))

        # 每周任务经验
        week_lines: list[str] = []
        for index, flow in enumerate(FLOW_WEEK_TASK, start=1):
            label = f"每周任务{index}经验"
            name = WEEK_TASK_NAMES[index - 1]
            if mc.is_used(holds.get(f"week_wtask{index}")):
                week_lines.append(f"{name} 已领取")
                skipped += 1
                _emit(ctx, label, "skipped", "已领取")
            elif _soft_call(ctx, label, flow):
                claimed += 1
                claimed_exp += WEEK_TASK_EXP
                week_lines.append(f"{name} +{WEEK_TASK_EXP}")
        details.append("每周任务：" + ("、".join(week_lines) if week_lines else "无"))

        # 每周重复任务：任务3/4 共享 16 次上限。
        dedup_left = mc.left_num(holds.get("week_wtask_dedup"))
        repeat_done = 0
        if dedup_left <= 0:
            details.append("重复任务经验：本周已达上限")
            skipped += 1
            _emit(ctx, "重复任务经验", "skipped", "本周已达上限")
        else:
            repeat_lines: list[str] = []
            for index, flow in enumerate(FLOW_WEEK_REPEAT, start=3):
                remain = min(mc.left_num(holds.get(f"week_wtask{index}")), dedup_left)
                for _ in range(remain):
                    label = f"重复任务{index}经验"
                    if not _soft_call(ctx, label, flow):
                        break
                    claimed += 1
                    claimed_exp += REPEAT_TASK_EXP
                    repeat_done += 1
                    dedup_left -= 1
                if remain:
                    repeat_lines.append(f"{REPEAT_TASK_NAMES[index - 3]} 可领{remain}次")
            repeat_suffix = f"（{'、'.join(repeat_lines)}）" if repeat_lines else ""
            details.append(f"重复任务经验：{repeat_done} 次{repeat_suffix}")

        # 模块3：战令等级奖励。单人仅解锁 1-10 级，2 人队 11-20，3 人队 21-30。
        team = data.get("teamList") or []
        team_size = len(team) if isinstance(team, list) else 0
        max_level = 10
        if mc.is_used(holds.get("total_team")):
            max_level = 30 if team_size >= 3 else 20 if team_size >= 2 else 10
        details.append(f"战令等级上限 {max_level}（队伍人数 {team_size}）")

        exp_now = total_exp + claimed_exp
        level_claimed = 0
        level_skipped = 0
        level_not_ready = 0
        level_lines: list[str] = []
        for level in range(1, MAX_LEVEL + 1):
            label = f"战令{level}级奖励"
            if mc.is_used(holds.get(f"total_lv_{level}")):
                level_skipped += 1
                skipped += 1
                _emit(ctx, label, "skipped", "已领取")
                continue
            if exp_now < level * EXP_PER_LEVEL:
                level_not_ready += 1
                continue
            if level > max_level:
                level_skipped += 1
                skipped += 1
                _emit(ctx, label, "skipped", f"需 {level // 10 + 1} 人队伍解锁")
                continue
            if _soft_call(ctx, label, _level_flow(level), {"rewardId": level}):
                claimed += 1
                level_claimed += 1
                level_lines.append(f"Lv{level}")
        if level_not_ready:
            # 经验不足的等级不会发请求（mc.call 自然也没有步骤日志），
            # 这里补一条汇总步骤，否则 UI 里看起来像完全没检查战令。
            next_level = min(MAX_LEVEL, exp_now // EXP_PER_LEVEL + 1)
            need = max(0, next_level * EXP_PER_LEVEL - exp_now)
            _emit(
                ctx,
                "战令奖励",
                "skipped",
                f"累计经验 {exp_now}，距 {next_level} 级还差 {need} 经验，"
                f"{level_not_ready} 级未达标（每级 {EXP_PER_LEVEL} 经验）",
            )
        details.append(
            f"战令奖励：领取 {level_claimed} 级，已领/未解锁 {level_skipped} 级，"
            f"经验不足 {level_not_ready} 级"
            + (f"（{'、'.join(level_lines)}）" if level_lines else "")
        )

        message = (
            f"DNF 井盖杯挑战赛执行完成：成功 {claimed} 项，跳过 {skipped} 项，"
            f"战令经验 +{claimed_exp}"
        )
        return ActivityResult(True, message, details=details)
