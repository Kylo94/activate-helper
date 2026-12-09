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
    assert accounts_page.verification_summary(None, 3, 7) == "配置 3/7 就绪 · 登录态未检测"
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
    assert "ui.timer(0.3, lambda: asyncio.create_task(auto_verify()), once=True)" in source


def test_dashboard_log_follows_tail() -> None:
    source = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    start = source.index("def render_log()")
    end = source.index("def log(", start)
    assert "follow_log_tail()" in source[start:end]
    tail_start = source.index("async def scroll_log_tail")
    tail_end = source.index("def render_log(", tail_start)
    assert "ui.run_javascript(_SCROLL_LOG_BOTTOM_JS)" in source[tail_start:tail_end]
