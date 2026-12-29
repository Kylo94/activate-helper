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


def test_visible_steps_keep_conclusions_drop_debug() -> None:
    """日志只显示有结论的步骤；进行中/空文案/技术调试行不进主视图。"""
    from app.ui.pages.dashboard_page import is_user_visible_step, user_visible_steps

    steps = [
        {"label": "查询", "status": "success", "detail": "查询成功"},
        {"label": "条件", "status": "skipped", "detail": ""},
        {"label": "领取", "status": "running", "detail": "正在领"},
        {"label": "内部", "status": "success", "detail": "GET https://x.y/z"},
        {"label": "领取", "status": "success", "detail": "领到 3 个道具"},
        {"label": "心悦", "status": "failed", "detail": "接口返回 40006"},
    ]
    assert is_user_visible_step(steps[0]) is True
    assert is_user_visible_step(steps[1]) is False  # 无结论
    assert is_user_visible_step(steps[2]) is False  # 未落定
    assert is_user_visible_step(steps[3]) is False  # 技术噪音
    visible = user_visible_steps(steps)
    assert [s["detail"] for s in visible] == ["查询成功", "领到 3 个道具", "接口返回 40006"]


def test_task_summary_prefers_task_message_then_steps() -> None:
    """结论摘要优先任务级文案，为空时回退到可见步骤。"""
    from app.ui.pages.dashboard_page import task_result_summary

    steps = [{"label": "领", "status": "success", "detail": "领到 3 个道具"}]
    assert task_result_summary("success", "领取成功｜细节A；细节B", steps) == "领取成功"
    assert task_result_summary("success", "", steps) == "领到 3 个道具"
    assert task_result_summary("failed", "", []) == "领取失败"
    assert task_result_summary("skipped", "", []) == "无可领取（跳过）"
    assert task_result_summary("blocked", "", []) == "登录态失效（警告）"


def test_task_card_owns_its_detail_and_has_no_loose_view_button() -> None:
    """明细必须属于所在活动的卡片内部，且不再有独立「查看明细」文字。

    回归点：旧版把结论做成一张卡、把「查看明细」放到卡外缩进显示，
    多个活动连排时用户分不清某个明细属于上面还是下面的活动。
    """
    from app.ui.pages.dashboard_page import task_card_html

    task = {
        "status": "success",
        "name": "助手编年史",
        "account": "小号",
        "message": "领取成功",
        "elapsed": "3.2s",
        "steps": [
            {"label": "查询", "status": "success", "detail": "查询成功"},
            {"label": "领取", "status": "success", "detail": "领到 3 个道具"},
        ],
    }
    html_out = task_card_html(task)
    # 结论行本身即折叠开关，明细在 details 内部
    assert html_out.startswith('<details class="ah-task">')
    assert '<summary class="ah-task-head">' in html_out
    assert '<div class="ah-step-list">' in html_out
    assert (
        html_out.index("<summary")
        < html_out.index('<div class="ah-step-list">')
        < html_out.index("</details>")
    )
    # 活动名与明细同处一张卡，不再出现夹在卡间的独立「查看明细」
    assert "助手编年史" in html_out
    assert "查看明细" not in html_out
    assert "明细 2" in html_out  # 仅保留卡内的轻量计数提示


def test_running_task_has_no_detail_toggle() -> None:
    """执行中的任务没有落定明细，不应出现可展开的折叠块。"""
    from app.ui.pages.dashboard_page import task_card_html

    html_out = task_card_html(
        {
            "status": "running",
            "name": "助手编年史",
            "account": "小号",
            "message": "正在执行…",
            "elapsed": "0.0s",
            "steps": [{"label": "领取", "status": "running", "detail": "正在领"}],
        }
    )
    assert "<details" not in html_out
    assert '<div class="ah-task">' in html_out
    assert "正在执行…" in html_out
