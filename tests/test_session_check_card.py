"""工作台顶部登录态检测卡片的轻量测试（不依赖浏览器）。"""

from __future__ import annotations

from pathlib import Path

from app.session_verify import STATUS_INVALID, STATUS_OK, STATUS_UNKNOWN, SessionCheckResult
from app.ui import session_check_card
from app.ui.pages import dashboard_page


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


def test_channel_rows_are_short_and_independently_colored() -> None:
    rows = session_check_card.channel_rows(
        _result(qc=STATUS_INVALID, skey=STATUS_OK, helper=STATUS_UNKNOWN)
    )
    assert [row[0] for row in rows] == ["skey", "qc", "helper"]
    assert [row[1] for row in rows] == ["✅ 有效", "❌ 失效", "⚪ 未检测"]
    assert [row[2] for row in rows] == ["text-positive", "text-negative", "ah-muted"]
    assert [row[3] for row in rows] == ["skey 详情", "道聚城详情", "助手详情"]


def test_summary_text_does_not_repeat_channel_details() -> None:
    assert session_check_card.summary_text(_result()) == "✅ 三路均有效"
    failed = session_check_card.summary_text(_result(helper=STATUS_INVALID))
    assert "失效" in failed
    assert "助手详情" not in failed
    assert len(failed) < 30


def test_workbench_renders_check_card_above_action_bar() -> None:
    source = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    card_pos = source.index("session_check_card.render(settings)")
    action_pos = source.index("# 操作栏置顶")
    assert card_pos < action_pos
