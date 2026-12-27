"""START 云游戏 DNF 夏日福利（act_id=320）活动适配器。

入口：https://my.start.qq.com/act/my_activity_v2/?group_id=7&act_id=320

页面是配置驱动的 SPA：任务、AMS flow_id 都由 ``query-act`` 下发，适配器只固定
group_id/act_id，按配置里的任务领取可领取奖励，再用下发的两个抽奖 flow 消耗
任务赠送的抽奖券。鉴权使用 START 账号 Cookie ``start_token``，通过账号扩展凭证
``start_token`` 导入（QQ skey / 道聚城票据不能替代）。

未绑定 START 游戏账号、非会员等条件不满足时，AMS 会返回对应 code；适配器按
``NOT_ELIGIBLE`` 跳过该项，不把它当成脚本故障。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities import start_common as sc
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

GROUP_ID = 7
ACT_ID = 320
CLAIM_INTERVAL = 1.5
LOTTERY_INTERVAL = 1.5
MAX_LOTTERY_PER_FLOW = 20

_STATUS_LABELS = {
    sc.TASK_STATUS_NO: "未完成",
    sc.TASK_STATUS_YES: "可领取",
    sc.TASK_STATUS_RECEIVED: "已领取",
    sc.TASK_STATUS_CANNOT_COMPLETE: "无法完成",
    sc.TASK_STATUS_CANNOT_PROVIDE: "无法领取",
}


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _reason(exc: ActivityError) -> str:
    """去掉 ``AMS 流程 x/y失败：`` 前缀，只保留业务原因用于跳过提示。"""
    text = str(exc)
    return text.split("失败：", 1)[-1] if "失败：" in text else text


def _lottery_flows(dnf_config: dict[str, Any]) -> list[tuple[str, int, int, int]]:
    """返回 ``(名称, activity_id, 查询券 flow_id, 抽奖 flow_id)``。"""
    result: list[tuple[str, int, int, int]] = []
    for label, key in (("幸运抽奖", "ams_flow_id1"), ("DNF 抽奖", "ams_flow_id2")):
        flow = sc.json_object(dnf_config.get(key))
        activity_id = _as_int(flow.get("activity_id")) or ACT_ID
        lottery_id = _as_int(flow.get("lottery"))
        query_id = _as_int(flow.get("query_ticket"))
        if lottery_id and query_id:
            result.append((label, activity_id, query_id, lottery_id))
    return result


@register
class StartDnfCloudWelfareActivity(Activity):
    required_sessions = ()  # 只用 start_token，完全不依赖 QQ/QC 登录态
    manual_notes = "需在账号页导入 START Token；云游戏登录态不能用 QQ skey 代替"

    # 用户确认该活动截止时间为长期有效：官方未公布下线日期，
    # 任务/抽奖流程又从活动配置动态读取，因此不设结束时间（窗口外跳过逻辑不生效）。
    start_time = ""
    end_time = ""
    """START 云游戏会员夏日福利：自动领取 DNF 云游戏任务与抽奖券奖励。"""

    code = "start_dnf_cloud_welfare"
    homepage = "https://my.start.qq.com/act/my_activity_v2/?group_id=7&act_id=320"
    name = "START DNF云游戏福利"
    description = (
        "START 云游戏 DNF 夏日福利（act_id=320）：按活动配置领取每日/每周/每月任务"
        "及会员礼包，并消耗任务赠送的抽奖券；需导入 start_token"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        try:
            token = sc.require_start_token(ctx)
        except ValueError as exc:
            detail = f"{exc}，跳过 START 云游戏福利"
            details.append(detail)
            emit("读取 START 凭证", "skipped", detail)
            return ActivityResult.skip(detail, details=details)

        try:
            act_data = sc.query_act(ctx, token, GROUP_ID, ACT_ID)
        except ActivityError as exc:
            emit("查询活动配置", "failed", str(exc))
            raise
        dnf_config, tasks = sc.parse_activity_config(act_data)
        if not dnf_config or not tasks:
            detail = "活动配置里没有 DNF 任务，跳过"
            details.append(detail)
            emit("查询活动配置", "skipped", detail)
            return ActivityResult.skip(detail, details=details)
        details.append(f"活动 {act_data.get('title') or ACT_ID}，共 {len(tasks)} 个任务")
        emit("查询活动配置", "success", f"共 {len(tasks)} 个任务")

        ids = sc.task_ids(tasks)
        try:
            statuses = sc.query_task_status(ctx, token, ids)
        except ActivityError as exc:
            emit("查询任务状态", "failed", str(exc))
            raise
        claimable: list[str] = []
        received: list[str] = []
        counts: dict[int, int] = {}
        skip_reasons: dict[str, int] = {}
        for task_id in ids:
            task = tasks[task_id]
            name = str(task.get("name") or task_id)
            code = sc.task_status_code(statuses.get(task_id, {}))
            label = _STATUS_LABELS.get(code, f"状态 {code}")
            details.append(f"{name}：{label}")
            counts[code] = counts.get(code, 0) + 1
            if code == sc.TASK_STATUS_YES:
                claimable.append(task_id)
                emit(name, "success", label)
            else:
                if code == sc.TASK_STATUS_RECEIVED:
                    received.append(task_id)
                skip_reasons[label] = skip_reasons.get(label, 0) + 1
                emit(name, "skipped", label)
        summary_parts = [
            f"{label} {counts[code]} 项"
            for code, label in _STATUS_LABELS.items()
            if counts.get(code)
        ]
        status_summary = "，".join(summary_parts) or f"共 {len(ids)} 项"
        details.append(status_summary)
        emit("查询任务状态", "success", status_summary)

        claimed = 0
        # 未处于「可领取」的任务（未完成/已领取/无法完成/无法领取）都计入跳过，
        # 领取阶段再叠加条件不满足而跳过的可领取任务。
        skipped = len(ids) - len(claimable)
        failed: list[str] = []
        for index, task_id in enumerate(claimable):
            task = tasks[task_id]
            name = str(task.get("name") or task_id)
            if index > 0:
                time.sleep(CLAIM_INTERVAL)
            try:
                sc.claim_task(ctx, token, task_id, task)
            except ActivityError as exc:
                if exc.kind is ErrorKind.LOGIN_INVALID:
                    emit(f"领取-{name}", "failed", str(exc))
                    raise
                if exc.kind in (ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE):
                    skipped += 1
                    reason = _reason(exc)
                    skip_reasons[reason] = skip_reasons.get(reason, 0) + 1
                    details.append(f"{name} 跳过：{reason}")
                    emit(f"领取-{name}", "skipped", reason)
                    continue
                failed.append(f"{name}: {exc}")
                emit(f"领取-{name}", "failed", str(exc))
                continue
            claimed += 1
            details.append(f"{name} 领取成功")
            emit(f"领取-{name}", "success", "领取成功")

        lottery_details: list[str] = []
        for label, lottery_activity_id, query_flow, lottery_flow in _lottery_flows(dnf_config):
            try:
                ticket = sc.query_ticket(ctx, token, lottery_activity_id, query_flow)
            except ActivityError as exc:
                if exc.kind is ErrorKind.LOGIN_INVALID:
                    raise
                if exc.kind in (ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE):
                    lottery_details.append(f"{label}跳过：{_reason(exc)}")
                    emit(f"{label}查询抽奖券", "skipped", _reason(exc))
                    continue
                failed.append(f"{label}查询抽奖券: {exc}")
                lottery_details.append(f"{label}查询抽奖券失败：{exc}")
                emit(f"{label}查询抽奖券", "failed", str(exc))
                continue
            if ticket <= 0:
                lottery_details.append(f"{label}暂无抽奖券")
                continue
            count = min(ticket, MAX_LOTTERY_PER_FLOW)
            wins = 0
            drawn = 0
            stopped = False
            for index in range(count):
                if index > 0:
                    time.sleep(LOTTERY_INTERVAL)
                try:
                    prize = sc.lottery(ctx, token, lottery_activity_id, lottery_flow)
                except ActivityError as exc:
                    if exc.kind is ErrorKind.LOGIN_INVALID:
                        raise
                    if exc.kind in (ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE):
                        lottery_details.append(f"{label}第 {index + 1} 次跳过：{_reason(exc)}")
                    else:
                        failed.append(f"{label}第 {index + 1} 次抽奖: {exc}")
                    stopped = True
                    break
                drawn += 1
                if prize["iPackageId"] and prize["iPackageId"] != "0":
                    wins += 1
                    prize_name = prize["sPackageName"] or prize["iPackageId"]
                    lottery_details.append(f"{label}获得 {prize_name}")
            summary = f"抽奖 {drawn} 次，中奖 {wins} 次"
            if stopped and drawn < count:
                summary += f"（原计划 {count} 次）"
            details.append(f"{label}{summary}")
            emit(label, "success", summary)

        details.extend(lottery_details)
        if failed:
            raise ActivityError(
                f"START 云游戏福利有 {len(failed)} 项失败：{failed[0]}",
                kind=ErrorKind.SERVER,
                details=details + failed,
            )

        skip_parts = [
            f"{reason} {count} 项" for reason, count in skip_reasons.items() if count
        ]
        skip_detail = f"（{'，'.join(skip_parts)}）" if skip_parts else ""
        message = f"START 云游戏福利处理完成：领取 {claimed} 项，跳过 {skipped} 项{skip_detail}"
        details.append(message)
        emit("任务领奖", "success", f"领取 {claimed} 项，跳过 {skipped} 项{skip_detail}")
        return ActivityResult(True, message, details=details)
