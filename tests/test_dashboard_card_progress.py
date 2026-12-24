"""工作台活动卡片进度条、状态配色、明细入口与跟随滚动回归。"""

from pathlib import Path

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
