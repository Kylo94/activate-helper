"""账号页「配置就绪」与「登录态有效」分离展示的轻量测试。"""

from __future__ import annotations

from pathlib import Path

from app.session_verify import STATUS_INVALID, STATUS_OK, STATUS_UNKNOWN, SessionCheckResult
from app.ui.pages import accounts_page, dashboard_page


def _result(
    qc: str = STATUS_OK, skey: str = STATUS_OK, helper: str = STATUS_OK
) -> SessionCheckResult:
    return SessionCheckResult(
        qc_status=qc,
        qc_detail="道聚城详情",
        skey_status=skey,
        skey_detail="skey 详情",
        helper_status=helper,
        helper_detail="助手详情",
    )


def test_marks_distinguish_invalid_ok_and_unknown() -> None:
    marks = accounts_page.verification_marks(
        _result(qc=STATUS_INVALID, skey=STATUS_OK, helper=STATUS_UNKNOWN)
    )
    assert marks["djc"][1] == "negative"
    assert marks["djc"][2] == "已配置 · 登录态失效"
    assert marks["djc"][4] == "道聚城详情"
    assert marks["qq"][1] == "positive"
    assert marks["helper"][1] == "warning"
    assert accounts_page.verification_marks(None) == {}


def test_summary_separates_configured_from_verified() -> None:
    assert accounts_page.verification_summary(None, 3, 7) == "配置 3/7 就绪 · 登录态未验证"
    assert accounts_page.verification_summary(_result(), 7, 7) == (
        "配置 7/7 就绪 · 登录态已验证"
    )
    failed = accounts_page.verification_summary(
        _result(qc=STATUS_INVALID, helper=STATUS_INVALID), 7, 7
    )
    assert "QQ" not in failed
    assert "道聚城" in failed and "助手" in failed


def test_accounts_page_automatically_probes_on_entry() -> None:
    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "async def auto_verify" in source
    assert "ui.timer(0.3, lambda: spawn(auto_verify()), once=True)" in source
    assert "asyncio.create_task" not in source


def test_accounts_page_has_manual_verify_button_in_login_channel() -> None:
    """账号页「登录渠道」卡片提供手动登录态检测按钮，走 manual_verify。"""
    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "async def manual_verify" in source
    assert '"登录态检测"' in source
    assert 'on_click=manual_verify' in source
    assert 'holder["verify_btn"]' in source
    # 失效明细仍由本页渠道行呈现（verification_marks 保留）
    assert "def verification_marks" in source


def test_channel_card_view_reflects_login_state_not_just_credentials() -> None:
    """凭证就绪不等于登录态有效：失效卡片必须是红色，未验证为待验证。"""
    ok = accounts_page.channel_card_view(
        True, ("check_circle", "positive", "已就绪 · 已验证", "text-caption text-positive", "")
    )
    assert ok[0] == "check_circle" and ok[1] == "positive"
    assert ok[2] == "登录态有效" and ok[4] == "is-ready"

    bad = accounts_page.channel_card_view(
        True, ("error", "negative", "已配置 · 登录态失效", "text-caption text-negative", "")
    )
    assert bad[0] == "error" and bad[1] == "negative"
    assert bad[2] == "登录态失效" and bad[4] == "is-bad"
    assert "is-ready" not in bad[3]

    pending = accounts_page.channel_card_view(True, None)
    assert pending[2] == "待验证" and pending[4] == "is-pending"
    unknown = accounts_page.channel_card_view(
        True, ("help_outline", "warning", "已就绪 · 未验证", "text-caption ah-muted", "")
    )
    assert unknown[2] == "待验证" and unknown[4] == "is-pending"
    unconfigured = accounts_page.channel_card_view(False, None)
    assert unconfigured[2] == "" and unconfigured[4] == ""


def test_channel_row_view_reflects_login_state() -> None:
    marks = accounts_page.verification_marks(
        _result(qc=STATUS_INVALID, skey=STATUS_OK, helper=STATUS_UNKNOWN)
    )
    icon, color, text, _cls = accounts_page.channel_row_view(
        "djc", True, marks, "已就绪（派生渠道）", "未登录提示"
    )
    assert icon == "error" and color == "negative" and "登录态失效" in text
    _icon, _color, text, _cls = accounts_page.channel_row_view(
        "qq", True, marks, "已就绪（派生渠道）", "未登录提示"
    )
    assert text == "已就绪（派生渠道）"
    _icon, _color, text, _cls = accounts_page.channel_row_view(
        "helper", True, marks, "已就绪（派生渠道）", "未登录提示"
    )
    assert "待验证" in text
    _icon, _color, text, _cls = accounts_page.channel_row_view(
        "bbs", False, marks, "已就绪（派生渠道）", "未登录提示"
    )
    assert text == "未登录提示"


def test_accounts_verify_sync_avoids_duplicate_inflight_probes() -> None:
    """账号页按账号跟踪探测、工作台检测中不并发重复探测，避免两页结果不同步。"""
    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "verifying_ids: set[int] = set()" in source
    assert "session_check_card.check_in_progress()" in source
    assert "if changed:\n            spawn(auto_verify())" in source
    assert "verifying[" not in source
    card_source = Path(__file__).parents[1].joinpath(
        "src/app/ui/session_check_card.py"
    ).read_text(encoding="utf-8")
    assert "def claim_auto_check()" in card_source
    assert "def check_in_progress()" in card_source
    assert "spawn(do_check(all_accounts=True))" in card_source
    # 检测结果始终写回共享缓存，不因代次变化丢弃
    assert "merged = merge_cached_healths(healths, checked_at, settings)" in card_source


def test_shared_health_refresh_never_reenters_auto_verify() -> None:
    """共享缓存刷新只重建显示，不得再触发 auto_verify，否则空账号会陷入探测死循环。"""
    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "def refresh_credentials(*, trigger_verify: bool = True) -> None:" in source
    assert "refresh_credentials(trigger_verify=False)" in source
    assert "refresh_accounts_meta()\n        refresh_credentials()" not in source
    assert "if trigger_verify:\n            sync_credentials_changed()" in source
    # sync_credentials_changed 仍只在凭证变化/进页刷新路径触发一次探测
    assert "def sync_credentials_changed() -> None:" in source


def test_run_follows_active_card_via_frontend_observer() -> None:
    """执行跟随当前活动卡片走前端 MutationObserver，不依赖服务端 client 上下文。"""
    from app.ui import theme

    theme_src = Path(theme.__file__).read_text(encoding="utf-8")
    assert "_RUN_FOLLOW_JS" in theme_src
    assert "MutationObserver" in theme._RUN_FOLLOW_JS
    assert '.ah-card-run[data-active="1"]' in theme._RUN_FOLLOW_JS
    assert "scrollIntoView" in theme._RUN_FOLLOW_JS
    assert "block: 'center'" in theme._RUN_FOLLOW_JS
    assert "ui.add_head_html(_RUN_FOLLOW_JS)" in theme_src
    # 滚动位置保持只观察网格直接子节点，避免卡片内进度更新干扰跟随
    assert "obs.observe(area, { childList: true });" in theme._SCROLL_KEEP_JS

    # dashboard 不应再保留失效的服务端滚动兜底（后台任务里 run_javascript 会静默失败）
    dash_src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "_SCROLL_LOG_JS" not in dash_src
    assert "follow_log_tail" not in dash_src
