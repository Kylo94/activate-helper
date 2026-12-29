"""当天补跑去重：按账号 × 本地日期去重，避免当天重复领取或漏跑。

系统计划任务（Windows 任务计划程序 / launchd / crontab）在电脑关机或睡眠时会
错过触发时间。计划任务调用 ``run --all --catch-up``：若「今天」尚未成功执行过，
就补跑一次今天还没执行的活动，并把今天写入 ``daily_run_marks``；今天已执行过
则直接跳过，不会因多次触发或手动点击而重复领取。

注意：活动接口的状态都是按服务端当前时间计算的，昨天错过的奖励无法在今天补领，
因此这里只补「今天」，不会对过去日期重复跑同一批活动。同一天登录态失效导致
0 个活动执行时不写标记，允许稍后手动重试。
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select

from app.accounts import enabled_activity_codes
from app.config import Settings
from app.db import create_session
from app.models import DailyRunMark
from app.notify import NotifyItem
from app.runner import check_account_session, preflight_session, run_activity_for_account

DAILY_CATCHUP_DAYS = 3
MARK_KIND_DAILY = "daily"

AccountExecutor = Callable[[int, Settings, str | None], tuple[int, list[str], list[NotifyItem]]]


@dataclass(frozen=True)
class CatchupReport:
    """单个账号的补跑结果。"""

    account_id: int
    days_checked: list[str] = field(default_factory=list)
    days_run: list[str] = field(default_factory=list)
    executed: int = 0
    lines: list[str] = field(default_factory=list)
    notifications: list[NotifyItem] = field(default_factory=list)


def local_day(now: datetime.datetime | None = None) -> str:
    """返回本地日期键 ``YYYY-MM-DD``。"""
    return (now or datetime.datetime.now()).strftime("%Y-%m-%d")


def candidate_days(
    *, days: int = DAILY_CATCHUP_DAYS, now: datetime.datetime | None = None
) -> list[str]:
    """返回最近 ``days`` 天的日期键，按从旧到新排列（含今天）。"""
    days = max(1, int(days))
    base = now or datetime.datetime.now()
    return [
        (base - datetime.timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(days - 1, -1, -1)
    ]


def marked_days(account_id: int, *, kind: str = MARK_KIND_DAILY) -> set[str]:
    """读取该账号已标记执行过的日期。"""
    with create_session() as db:
        rows = db.scalars(
            select(DailyRunMark.day).where(
                DailyRunMark.game_account_id == account_id,
                DailyRunMark.kind == kind,
            )
        ).all()
    return {str(item) for item in rows}


def pending_days(
    account_id: int,
    *,
    now: datetime.datetime | None = None,
    kind: str = MARK_KIND_DAILY,
) -> list[str]:
    """返回今天是否待补跑：今天未标记时返回 ``[今天]``，否则为空。"""
    today = local_day(now)
    return [] if today in marked_days(account_id, kind=kind) else [today]


def mark_day(account_id: int, day: str, *, kind: str = MARK_KIND_DAILY) -> None:
    """幂等写入某天的执行标记。"""
    with create_session() as db:
        exists = db.scalar(
            select(DailyRunMark.id).where(
                DailyRunMark.game_account_id == account_id,
                DailyRunMark.day == day,
                DailyRunMark.kind == kind,
            )
        )
        if exists is None:
            db.add(DailyRunMark(game_account_id=account_id, day=day, kind=kind))
            db.commit()


def run_account_activities(
    account_id: int,
    settings: Settings,
    activity_code: str | None = None,
) -> tuple[int, list[str], list[NotifyItem]]:
    """执行单个账号的启用活动，返回 ``(执行数, 输出行, 通知项)``。"""
    codes = [activity_code] if activity_code else enabled_activity_codes(account_id)
    lines: list[str] = []
    notifications: list[NotifyItem] = []
    if not codes:
        lines.append(f"账号 #{account_id} 没有启用活动，请使用 activity-enable 添加。")
        return 0, lines, notifications

    name = f"#{account_id}"
    try:
        session_result = check_account_session(account_id=account_id, settings=settings)
    except Exception as exc:  # noqa: BLE001  无登录态/解密失败按整体拦截
        reason = f"登录态检查失败：{exc}"
        lines.append(f"账号 #{account_id} 跳过全部活动：{reason}")
        notifications.append(NotifyItem(name, "全部活动", "blocked", reason))
        return 0, lines, notifications

    executed = 0
    for code in codes:
        reason = preflight_session(
            account_id=account_id,
            settings=settings,
            activity_code=code,
            result=session_result,
        )
        if reason:
            lines.append(f"账号 #{account_id} 跳过 {code}：{reason}")
            notifications.append(NotifyItem(name, code, "blocked", reason))
            continue
        record = run_activity_for_account(
            account_id=account_id,
            activity_code=code,
            settings=settings,
            session_result=session_result,
        )
        executed += 1
        detail = f"｜{record.message}" if record.message else ""
        lines.append(f"#{record.id}\t{code}\t{record.status}{detail}")
        notifications.append(
            NotifyItem(name, code, record.status, record.message or "")
        )
    return executed, lines, notifications


def run_daily_catchup(
    account_id: int,
    settings: Settings,
    *,
    now: datetime.datetime | None = None,
    executor: AccountExecutor | None = None,
) -> CatchupReport:
    """当天补跑：今天未成功执行过时执行一次，今天已执行则跳过。"""
    today = local_day(now)
    days_run: list[str] = []
    lines: list[str] = []
    notifications: list[NotifyItem] = []
    if pending_days(account_id, now=now) == []:
        lines.append(f"账号 #{account_id} 今天（{today}）已执行过，跳过")
        return CatchupReport(
            account_id=account_id,
            days_checked=[today],
            lines=lines,
        )
    run_fn = executor or run_account_activities
    lines.append(f"账号 #{account_id} 当天补跑 {today}")
    executed, day_lines, day_notes = run_fn(account_id, settings, None)
    lines.extend(day_lines)
    notifications.extend(day_notes)
    total = executed
    if executed > 0:
        mark_day(account_id, today)
        days_run.append(today)
    else:
        lines.append(f"账号 #{account_id} {today} 未执行活动，保留补跑标记待重试")
    return CatchupReport(
        account_id=account_id,
        days_checked=[today],
        days_run=days_run,
        executed=total,
        lines=lines,
        notifications=notifications,
    )


def daily_status(
    account_id: int,
    *,
    days: int = DAILY_CATCHUP_DAYS,
    now: datetime.datetime | None = None,
) -> dict[str, object]:
    """返回某账号最近 ``days`` 天的执行记录与今天是否待补跑。"""
    dates = candidate_days(days=days, now=now)
    done = marked_days(account_id)
    return {
        "account_id": account_id,
        "days": dates,
        "done": [day for day in dates if day in done],
        "pending": pending_days(account_id, now=now),
    }
