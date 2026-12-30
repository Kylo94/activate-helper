"""工作台活动卡片进度条、状态配色、明细入口与跟随滚动回归。"""

from pathlib import Path

from app.ui import services
from app.ui.pages import dashboard_page


def test_run_progress_advances_and_finishes_full() -> None:
    """执行中按已结算步骤推进且封顶 90%，终态才扫满 100%。"""
    assert dashboard_page.run_progress("running", []) == 12
    assert dashboard_page.run_progress("running", [
        {"label": "a", "status": "success", "detail": "ok"},
        {"label": "b", "status": "skipped", "detail": "skip"},
    ]) == 44
    assert dashboard_page.run_progress("running", [
        {"label": f"s{i}", "status": "success", "detail": "ok"} for i in range(12)
    ]) == 90
    for status in ("success", "skipped", "failed", "error", "blocked", "stopped"):
        assert dashboard_page.run_progress(status, []) == 100


def test_card_run_html_carries_status_and_follow_anchor() -> None:
    """卡片进度层带 code/status/active/progress，供 CSS 配色与前端跟随读取。"""
    html_out = dashboard_page.card_run_html("dnf_sword_campaign", "running", 60, True)
    assert 'data-run-code="dnf_sword_campaign"' in html_out
    assert 'data-status="running"' in html_out
    assert 'data-active="1"' in html_out
    assert 'data-progress="60"' in html_out
    assert 'class="ah-card-fill" style="width:60%"' in html_out
    assert 'class="ah-card-bar"' in html_out

    idle = dashboard_page.card_run_html("dnf_sword_campaign", "idle", 0, False)
    assert 'data-active="0"' in idle
    assert "ah-card-fill" not in idle

    waiting = dashboard_page.card_run_html(
        "dnf_sword_campaign", "idle", 0, False, waiting=True
    )
    assert "ah-card-wait" in waiting
    assert "ah-card-spinner" in waiting
    assert "等待领取" in waiting
    assert "ah-card-wait" not in dashboard_page.card_run_html(
        "dnf_sword_campaign", "running", 40, True
    )


def test_scroll_to_card_js_targets_card_and_escapes_code() -> None:
    js = dashboard_page.scroll_to_card_js('a"b')
    assert '.ah-card-run[data-run-code="a&quot;b"]' in js
    assert "closest('.ah-activity-card')" in js
    assert "scrollIntoView({behavior:'smooth', block:'center'})" in js


def test_dashboard_has_no_bottom_log_card() -> None:
    """下方执行日志区已移除，进度与明细全部落在活动卡片上。"""
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "ah-log-card" not in src
    assert "ah-terminal" not in src
    assert "执行日志" not in src
    assert "clear_log" not in src
    assert '"明细", icon="list_alt"' in src
    assert "ah-card-run-host" in src
    assert "open_run_detail" in src


def test_theme_styles_card_progress_and_status_colors() -> None:
    from app.ui import theme

    assert ".ah-card-fill" in theme._CSS
    assert ".ah-card-bar" in theme._CSS
    assert '[data-status="success"]' in theme._CSS
    assert '[data-status="skipped"]' in theme._CSS
    assert '[data-status="failed"]' in theme._CSS
    assert ".ah-activity-card.is-running" in theme._CSS
    assert ".ah-activity-card.is-run-blurred" in theme._CSS
    assert ":not(.ah-card-run-host)" in theme._CSS
    # 标题区（活动名称/状态/明细）必须留在模糊层之上，执行中也能看清当前活动
    assert (
        ".ah-activity-card.is-run-blurred > "
        ":not(.ah-card-run-host):not(.ah-activity-head)"
    ) in theme._CSS
    # 未领取卡片的等待动画、登录态/设置标签与设置按钮区分色
    for cls in (
        ".ah-card-wait",
        ".ah-card-spinner",
        ".ah-card-run-host.is-waiting",
        ".ah-badge-session",
        ".ah-badge-session-critical",
        ".ah-activity-settings",
        ".ah-result-stats",
        ".ah-channel-badge.is-optional",
        ".ah-badge-caution",
        ".ah-activity-card.is-warning",
        "--ah-caution",
    ):
        assert cls in theme._CSS, cls


def test_batch_blur_only_marks_unclaimed_cards_waiting() -> None:
    """只有本轮「未领取（排队等待）」的卡片模糊；领取中与已结束的卡片保持清晰。"""
    assert dashboard_page.should_blur_card("idle", active=True, in_batch=True)
    assert not dashboard_page.should_blur_card("running", active=True, in_batch=True)
    for status in ("success", "skipped", "failed", "error", "blocked", "stopped"):
        assert not dashboard_page.should_blur_card(status, active=True, in_batch=True)
    assert not dashboard_page.should_blur_card("idle", active=False, in_batch=True)
    assert not dashboard_page.should_blur_card("idle", active=False, in_batch=False)
    assert not dashboard_page.should_blur_card("running", active=True, in_batch=False)
    assert not dashboard_page.should_blur_card("idle", active=True, in_batch=False)

    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "batch_codes.clear()" in src
    assert "batch_codes.update(selected)" in src
    assert "is-run-blurred" in src
    assert "is-waiting" in src
    assert "waiting=blurred" in src


def test_status_badges_separate_warning_from_skip_and_failure() -> None:
    """登录失效显示橙色警告，与跳过（黄）和失败（红）区分。"""
    assert dashboard_page._STATUS_TAG["blocked"] == ("⚠️ 警告", "ah-badge-caution")
    assert dashboard_page._RUN_STATE_TAG["blocked"] == ("⚠️ 警告", "ah-badge-caution")
    assert dashboard_page._RUN_STATE_CLS["blocked"] == "is-warning"
    assert dashboard_page._STATUS_TAG["skipped"][1] == "ah-badge-warning"
    assert dashboard_page._STATUS_TAG["failed"][1] == "ah-badge-negative"


def test_batch_tally_and_completion_dialog() -> None:
    """所有活动跑完后弹出「所有都已经完成」，下方统计成功/跳过/警告/失败。"""
    run_state = {
        "a": {"runs": [{"status": "success"}, {"status": "success"}]},
        "b": {"runs": [{"status": "skipped"}]},
        "c": {"runs": [{"status": "failed"}, {"status": "blocked"}]},
    }
    counts = dashboard_page.batch_tally(run_state, ["a", "b", "c"])
    assert counts == {"success": 2, "skipped": 1, "warning": 1, "failed": 1}
    assert (
        dashboard_page.batch_result_text(counts)
        == "成功 2 · 跳过 1 · 警告 1 · 失败 1"
    )
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "所有都已经完成" in src
    assert "show_batch_result(batch_tally(run_state, selected))" in src
    assert "ah-result-stats" in src


def test_detail_rendering_still_reuses_task_card_html() -> None:
    """明细弹窗复用折叠式任务卡：结论即折叠开关，仅列可见步骤。"""
    html_out = dashboard_page.task_card_html(
        {
            "status": "success",
            "name": "登仙录·鉴宝",
            "account": "龙神",
            "message": "登仙录·鉴宝：点赞动态 1 次",
            "elapsed": "1.2s",
            "steps": [
                {"label": "点赞动态", "status": "running", "detail": ""},
                {"label": "点赞动态", "status": "success", "detail": "点赞动态 1 次"},
                {"label": "查询", "status": "success", "detail": "GET https://example.com"},
            ],
        }
    )
    assert html_out.startswith('<details class="ah-task">')
    assert "明细 1" in html_out
    assert "点赞动态 1 次" in html_out
    assert "https://example.com" not in html_out


def _card(code: str, *, tier: str = "free", last_status: str = "") -> services.ActivityCard:
    return services.ActivityCard(
        code=code,
        name=code,
        engine="python",
        available=True,
        unavailable_reason="",
        description="",
        homepage="",
        window_status="长期有效",
        enabled=False,
        last_status=last_status,
        last_message="",
        last_time="",
        tier=tier,
    )


def test_activity_list_groups_by_enabled_state() -> None:
    """工作台活动分区按勾选（启用）状态拆分，不再按免费/更新（tier）拆分。"""
    cards = [
        _card("a_free", tier="free"),
        _card("b_paid", tier="paid"),
        _card("c_free", tier="free"),
        _card("d_paid", tier="paid"),
    ]
    enabled, disabled = dashboard_page.split_enabled_groups(
        cards, {"b_paid", "d_paid"}
    )
    assert [c.code for c in enabled] == ["b_paid", "d_paid"]
    assert [c.code for c in disabled] == ["a_free", "c_free"]

    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert 'render_card_group("已启用", enabled_cards)' in src
    assert 'render_card_group("未启用", disabled_cards)' in src
    assert "长期有效 · 免费脚本" not in src
    assert '"更新脚本"' not in src
    assert "schedule_regroup()" in src


def test_grid_signature_changes_only_when_rendered_data_changes() -> None:
    """工作台增量刷新签名：数据一致时不变，状态/勾选/账号变化时改变。"""
    cards = [_card("a", last_status="success"), _card("b", last_status="")]
    sig = dashboard_page.grid_signature([1], [], {"a": True, "b": False}, cards)
    assert sig == dashboard_page.grid_signature([1], [], {"a": True, "b": False}, cards)
    assert sig != dashboard_page.grid_signature(
        [1], [], {"a": True, "b": False}, [_card("a", last_status="failed"), cards[1]]
    )
    assert sig != dashboard_page.grid_signature([1], [], {"a": False, "b": False}, cards)
    assert sig != dashboard_page.grid_signature([1, 2], [], {"a": True, "b": False}, cards)



def test_card_actions_disabled_while_running_and_until_batch_finishes() -> None:
    """当前领取活动的运行/设置按钮禁用；批量任务须整批结束才解除。"""
    assert dashboard_page.should_disable_card_actions(
        "a", status="idle", running_active=True, in_batch=True
    )
    assert dashboard_page.should_disable_card_actions(
        "a", status="running", running_active=True, in_batch=False
    )
    # 批量中某活动已跑完：只要整批还没结束仍保持禁用
    assert dashboard_page.should_disable_card_actions(
        "a", status="success", running_active=True, in_batch=True
    )
    # 整批结束后解除
    assert not dashboard_page.should_disable_card_actions(
        "a", status="success", running_active=False, in_batch=False
    )
    # 未参与本轮运行的其他卡片不受影响
    assert not dashboard_page.should_disable_card_actions(
        "other", status="idle", running_active=True, in_batch=False
    )

    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert '"run_btn": run_btn' in src
    assert '"settings_btn": settings_btn' in src
    assert "should_disable_card_actions(" in src

    from app.ui import theme

    assert ".ah-activity-run:not(.q-btn--disabled):not(.disabled):hover" in theme._CSS
    assert ".ah-activity-settings:not(.q-btn--disabled):not(.disabled):hover" in theme._CSS
    assert ".ah-activity-settings.q-btn--disabled" in theme._CSS


def test_detail_runs_follow_account_display_order() -> None:
    """明细里的账号顺序按账号页展示顺序（如 井一 在 井二 前），而非完成先后。"""
    runs = [
        {"account": "井二", "status": "success"},
        {"account": "井一", "status": "success"},
        {"account": "未排序", "status": "skipped"},
    ]
    ordered = dashboard_page.sort_runs_by_account(runs, ["井一", "井二"])
    assert [r["account"] for r in ordered] == ["井一", "井二", "未排序"]
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "sort_runs_by_account(" in src
