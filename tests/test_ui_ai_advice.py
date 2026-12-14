"""UI 服务层 AI 排障建议封装测试。"""

from __future__ import annotations

import pytest

from app.ai_advice import Advice
from app.config import Settings
from app.ui import services


def _row(**overrides: object) -> services.RecordRow:
    data = {
        "id": 1,
        "account": "测试",
        "account_id": 3,
        "code": "xinyue_wpe",
        "name": "心悦特权专区",
        "status": "failed",
        "icon": "❌",
        "category": "login_invalid",
        "message": "[login_invalid] 登录态失效｜敏感信息 uin=o123 skey=xxx",
        "started": "",
        "finished": "",
        "duration": "1.0s",
    }
    data.update(overrides)
    return services.RecordRow(**data)  # type: ignore[arg-type]


def test_can_show_only_failures_with_category() -> None:
    settings = Settings()
    assert services.can_show_ai_advice(_row(), settings) is True
    assert services.can_show_ai_advice(_row(status="success"), settings) is False
    assert services.can_show_ai_advice(_row(status="skipped"), settings) is False
    assert services.can_show_ai_advice(_row(category=""), settings) is False


def test_fetch_record_advice_never_forwards_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = {}

    def fake_fetch(signal, settings, *, account_id=None):  # type: ignore[no-untyped-def]
        captured["signal"] = signal
        return Advice("x", "标题", ("步骤一",), "原因", "ai")

    monkeypatch.setattr("app.ai_advice.fetch_advice", fake_fetch)
    result = services.fetch_record_advice(_row(), Settings())
    assert result == ("标题", ("步骤一",), "原因")
    # 关键：Signal 只有结构化字段，不含 message 里的 uin/skey
    payload = captured["signal"].to_payload()
    assert "message" not in payload
    assert "uin" not in str(payload)
    assert "skey" not in str(payload)


def test_fetch_record_advice_returns_none_when_unpaid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.ai_advice.fetch_advice", lambda *a, **k: None)
    assert services.fetch_record_advice(_row(), Settings()) is None


def test_build_action_carries_all_callback_fields() -> None:
    """操作列载荷必须同时带 id（AI 回调）/code+account（设置回调）。

    回归：曾漏掉 id 导致点 AI 按钮后 on_ai_advice 静默 return。
    """
    from app.ui.pages.records_page import build_action

    row = _row(id=308, code="dnf_wegame", account_id=7)
    action = build_action(row, Settings(), paid=True)
    assert action["id"] == 308
    assert action["code"] == "dnf_wegame"
    assert action["account"] == 7
    assert action["ai"] is True


def test_build_action_ai_flag_respects_paid_and_status() -> None:
    from app.ui.pages.records_page import build_action

    settings = Settings()
    assert build_action(_row(status="failed"), settings, paid=True)["ai"] is True
    assert build_action(_row(status="failed"), settings, paid=False)["ai"] is False
    assert build_action(_row(status="success"), settings, paid=True)["ai"] is False
