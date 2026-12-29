"""Webhook 通知测试（不触网：monkeypatch urlopen）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.notify import (
    NotifyItem,
    build_summary,
    detect_webhook_type,
    notify_summary,
    send_webhook,
)


def test_detect_webhook_type() -> None:
    assert (
        detect_webhook_type("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x", "auto")
        == "wecom"
    )
    assert (
        detect_webhook_type("https://oapi.dingtalk.com/robot/send?access_token=x", "auto")
        == "dingtalk"
    )
    assert detect_webhook_type("https://api.telegram.org/bot123/sendMessage", "auto") == "telegram"
    assert detect_webhook_type("https://example.com/hook", "auto") == "generic"
    # 显式配置优先于 URL 推断
    assert detect_webhook_type("https://qyapi.weixin.qq.com/x", "generic") == "generic"


def test_build_summary_counts() -> None:
    items = [
        NotifyItem("大号", "签到", "success"),
        NotifyItem("大号", "编年史", "skipped", "已领取"),
        NotifyItem("小号", "小酱油", "failed", "风控"),
        NotifyItem("小号", "心悦", "blocked", "登录失效"),
    ]
    title, text = build_summary(items)
    assert (
        "成功 1" in title
        and "跳过 1" in title
        and "警告 1" in title
        and "失败 1" in title
    )
    assert "✅ 大号 · 签到" in text
    assert "⏭ 大号 · 编年史：已领取" in text
    assert "❌ 小号 · 小酱油：风控" in text
    assert "⚠️ 小号 · 心悦" in text


@dataclass
class _FakeResponse:
    status: int

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: Any) -> None:
        pass


def test_send_webhook_success(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float) -> _FakeResponse:
        captured["url"] = req.full_url
        captured["body"] = req.data
        captured["timeout"] = timeout
        return _FakeResponse(200)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    ok = send_webhook("https://example.com/hook", "generic", "标题", "正文", timeout=3.0)
    assert ok is True
    assert b"\xe6\xa0\x87\xe9\xa2\x98" in captured["body"]  # UTF-8 中文
    assert captured["timeout"] == 3.0


def test_send_webhook_failure_is_swallowed(monkeypatch: Any) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise OSError("network down")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    assert send_webhook("https://example.com/hook", "generic", "t", "x") is False


def _settings(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, secret_key="test-secret-key-123456", **kwargs)


def test_notify_summary_respects_enabled_flag(monkeypatch: Any) -> None:
    called: list[Any] = []
    monkeypatch.setattr("app.notify.send_webhook", lambda *a, **k: called.append((a, k)) or True)
    items = [NotifyItem("大号", "签到", "success")]

    # 未启用：不发送
    assert notify_summary(_settings(), items) is False
    assert called == []

    # 启用但无 URL：不发送
    assert notify_summary(_settings(webhook_enabled=True), items) is False
    assert called == []

    # 启用且有 URL：发送
    assert (
        notify_summary(
            _settings(webhook_enabled=True, webhook_url="https://example.com/hook"), items
        )
        is True
    )
    assert len(called) == 1


def test_notify_summary_no_items(monkeypatch: Any) -> None:
    called: list[Any] = []
    monkeypatch.setattr("app.notify.send_webhook", lambda *a, **k: called.append(1) or True)
    assert (
        notify_summary(_settings(webhook_enabled=True, webhook_url="https://example.com/hook"), [])
        is False
    )
    assert called == []
