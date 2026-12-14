"""执行日志：步骤统计与头部状态降级。

背景：Python 适配器把单项失败软跳过后整体仍返回 success，日志头部只看
record.status 会显示绿色 ✅，用户无法一眼看出内部有多少失败。这里验证
统计函数与头部降级规则的纯逻辑。
"""

from __future__ import annotations

from app.ui.services import StepTally, head_display_status, tally_steps


def _step(status: str) -> dict[str, str]:
    return {"label": "x", "status": status, "detail": ""}


def test_tally_counts_terminal_statuses_only() -> None:
    steps = [
        _step("success"), _step("success"), _step("skipped"),
        _step("failed"), _step("running"), _step("pending"), _step(""),
    ]
    assert tally_steps(steps) == StepTally(success=2, skipped=1, failed=1)


def test_tally_total_and_badge() -> None:
    tally = tally_steps([_step("success"), _step("failed")])
    assert tally.total == 2
    assert tally.badge() == "成功 1 · 跳过 0 · 失败 1"


def test_head_success_with_internal_failure_degrades_to_warning() -> None:
    """整体成功但内部有失败 → ⚠️ 警示色，不再用绿色误导。"""
    tally = tally_steps([_step("success"), _step("failed")])
    assert head_display_status("success", tally, settled=True) == ("⚠️", "ah-log-warn")


def test_head_skipped_with_internal_failure_degrades_to_warning() -> None:
    tally = tally_steps([_step("skipped"), _step("failed")])
    assert head_display_status("skipped", tally, settled=True) == ("⚠️", "ah-log-warn")


def test_head_success_without_failure_keeps_success_icon() -> None:
    tally = tally_steps([_step("success"), _step("skipped")])
    assert head_display_status("success", tally, settled=True) == ("✅", "ah-log-ok")


def test_head_failed_keeps_red_icon_not_weakened() -> None:
    """整体已 failed 时保留 ❌ 红色，不能被降级成黄色弱化语义。"""
    tally = tally_steps([_step("failed")])
    assert head_display_status("failed", tally, settled=True) == ("❌", "ah-log-fail")


def test_head_running_never_degrades() -> None:
    """执行中即使出现失败步骤也不降级，等落定再判。"""
    tally = tally_steps([_step("failed")])
    assert head_display_status("success", tally, settled=False) == ("✅", "ah-log-ok")
