"""客户端 AI 排障建议测试：付费门控、白名单、缓存与降级。"""

from __future__ import annotations

from typing import Any

import pytest
import requests

import app.ai_advice as ai
from app.config import Settings


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    ai.clear_cache()


def _settings() -> Settings:
    return Settings(license_server_url="https://kylols.top", secret_key="test-secret-key-12345")


def _signal(**overrides: Any) -> ai.Signal:
    data: dict[str, Any] = {
        "activity_code": "xinyue_wpe",
        "error_kind": "login_invalid",
        "status": "failed",
        "step_failed": 1,
        "channels": (("xinyue", False), ("qq", True)),
    }
    data.update(overrides)
    return ai.Signal(**data)


class FakeResponse:
    def __init__(self, status_code: int, data: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self._data = data or {}

    def json(self) -> dict[str, Any]:
        return self._data


def test_signal_payload_has_no_free_text() -> None:
    payload = _signal().to_payload()
    assert set(payload) == {
        "activity_code",
        "error_kind",
        "status",
        "step_success",
        "step_skipped",
        "step_failed",
        "channels",
    }
    assert "message" not in payload
    assert "details" not in payload
    assert "uin" not in payload


def test_fetch_without_license_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: None)
    called = []
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: called.append(1))  # type: ignore[arg-type]
    assert ai.fetch_advice(_signal(), _settings()) is None
    assert not called


def test_fetch_without_server_url_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: ("123", "tok"))
    assert ai.fetch_advice(_signal(), Settings(license_server_url="")) is None


def test_fetch_paid_user_sends_only_whitelist(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(
        url: str, *, json: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> Any:
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return FakeResponse(
            200,
            {
                "advice_id": "login_invalid_xinyue",
                "title": "心悦登录态缺失",
                "steps": ["去扫码"],
                "reason": "心悦票据没导入",
                "source": "ai",
            },
        )

    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: ("123", "tok"))
    monkeypatch.setattr(ai, "_channel_ready", lambda _a, _s: (("xinyue", False), ("qq", True)))
    monkeypatch.setattr(ai, "get_machine_id", lambda: "mid-123")
    monkeypatch.setattr(ai.requests, "post", fake_post)

    result = ai.fetch_advice(_signal(), _settings(), account_id=1)
    assert result is not None
    assert result.source == "ai"
    assert result.advice_id == "login_invalid_xinyue"
    # 关键：请求体只有白名单字段，headers 才有凭证（走 HTTPS 到自有服务器）
    assert "message" not in captured["json"]
    assert "X-License" in captured["headers"] and captured["headers"]["X-License"] == "tok"
    assert captured["url"].endswith("/api/v1/ai/advice")


def test_fetch_degrades_on_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: ("123", "tok"))
    monkeypatch.setattr(ai, "_channel_ready", lambda _a, _s: ())
    monkeypatch.setattr(ai.requests, "post", boom)
    assert ai.fetch_advice(_signal(), _settings()) is None


def test_fetch_degrades_on_bad_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: ("123", "tok"))
    monkeypatch.setattr(ai, "_channel_ready", lambda _a, _s: ())
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResponse(503))
    assert ai.fetch_advice(_signal(), _settings()) is None


def test_fetch_caches_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_post(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        return FakeResponse(200, {"advice_id": "x", "title": "t", "steps": [], "source": "rule"})

    monkeypatch.setattr(ai, "_find_paid_account", lambda _s: ("123", "tok"))
    monkeypatch.setattr(ai, "_channel_ready", lambda _a, _s: ())
    monkeypatch.setattr(ai.requests, "post", fake_post)
    ai.fetch_advice(_signal(), _settings())
    ai.fetch_advice(_signal(), _settings())
    assert len(calls) == 1


def test_invalid_kind_never_calls_server(monkeypatch: pytest.MonkeyPatch) -> None:
    called = []
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: called.append(1))  # type: ignore[arg-type]
    assert ai.fetch_advice(_signal(error_kind="任意文本"), _settings()) is None
    assert not called
