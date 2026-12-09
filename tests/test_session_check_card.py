"""工作台顶部登录态检测卡片的轻量测试（不依赖浏览器）。"""

from __future__ import annotations

from pathlib import Path

from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult
from app.ui import session_check_card
from app.ui.pages import dashboard_page


def test_result_text_contains_all_three_channels() -> None:
    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="失效",
        helper_status=STATUS_OK,
        helper_detail="有效",
    )
    text = session_check_card.result_text(result)
    assert "道聚城：有效" in text
    assert "skey：失效" in text
    assert "助手：有效" in text


def test_hint_text_points_at_helper_when_only_helper_invalid() -> None:
    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_OK,
        skey_detail="有效",
        helper_status=STATUS_INVALID,
        helper_detail="失效",
    )
    hint = session_check_card.hint_text(result)
    assert "助手" in hint
    assert "二维码" in hint or "扫码" in hint


def test_workbench_renders_check_card_above_action_bar() -> None:
    source = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    card_pos = source.index("session_check_card.render(settings)")
    action_pos = source.index("# 操作栏置顶")
    assert card_pos < action_pos
