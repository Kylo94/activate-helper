"""浏览器启动目标测试：复用系统 Chrome/Edge 与无头新模式的兜底逻辑。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.sessions import browser


def test_detect_system_browser_linux_prefers_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(browser, "os", SimpleNamespace(environ={}))
    monkeypatch.setattr(
        browser.shutil,
        "which",
        lambda name: "/usr/bin/google-chrome" if name == "google-chrome" else None,
    )
    target = browser.detect_system_browser()
    assert target is not None
    assert target.label == "Google Chrome"
    assert target.channel == "chrome"
    assert target.launch_kwargs() == {"channel": "chrome"}


def test_detect_system_browser_linux_falls_back_to_chromium(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(browser, "os", SimpleNamespace(environ={}))
    monkeypatch.setattr(
        browser.shutil,
        "which",
        lambda name: "/usr/bin/chromium" if name == "chromium" else None,
    )
    target = browser.detect_system_browser()
    assert target is not None
    assert target.label == "Chromium"
    assert target.channel == ""
    assert target.launch_kwargs() == {"executable_path": "/usr/bin/chromium"}


def test_detect_system_browser_none_when_nothing_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(browser, "os", SimpleNamespace(environ={}))
    monkeypatch.setattr(browser.shutil, "which", lambda _name: None)
    assert browser.detect_system_browser() is None


def test_launch_target_prefers_bundled_chromium_with_new_headless(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """已装 Chromium 时优先它；headless 用 channel=chromium 新无头模式，免 Headless Shell。"""
    exe = tmp_path / "chrome"
    exe.write_text("bin")
    fake_pw = SimpleNamespace(chromium=SimpleNamespace(executable_path=str(exe)))
    assert browser._launch_target(fake_pw, headless=True) == {"channel": "chromium"}
    assert browser._launch_target(fake_pw, headless=False) == {}


def test_launch_target_falls_back_to_system_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pw = SimpleNamespace(chromium=SimpleNamespace(executable_path="/no/such/chrome"))
    monkeypatch.setattr(
        browser,
        "detect_system_browser",
        lambda: browser.BrowserTarget(label="Microsoft Edge", channel="msedge"),
    )
    assert browser._launch_target(fake_pw, headless=True) == {"channel": "msedge"}
    assert browser._launch_target(fake_pw, headless=False) == {"channel": "msedge"}


def test_launch_target_raises_when_no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pw = SimpleNamespace(chromium=SimpleNamespace(executable_path="/no/such/chrome"))
    monkeypatch.setattr(browser, "detect_system_browser", lambda: None)
    with pytest.raises(browser.BrowserKernelMissing):
        browser._launch_target(fake_pw, headless=False)


def test_launch_headless_uses_system_channel_and_new_headless(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    fake_pw = SimpleNamespace(
        chromium=SimpleNamespace(
            executable_path="/no/such/chrome",
            launch=lambda **kwargs: calls.append(kwargs) or "browser",
        )
    )
    monkeypatch.setattr(
        browser,
        "detect_system_browser",
        lambda: browser.BrowserTarget(label="Google Chrome", channel="chrome"),
    )
    assert browser.launch_headless(fake_pw) == "browser"
    assert calls == [{"headless": True, "channel": "chrome"}]


def test_ensure_browser_accepts_system_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pw = SimpleNamespace(chromium=SimpleNamespace(executable_path="/no/such/chrome"))
    monkeypatch.setattr(browser, "detect_system_browser", lambda: None)
    with pytest.raises(browser.BrowserKernelMissing):
        browser.ensure_browser(fake_pw)
    monkeypatch.setattr(
        browser,
        "detect_system_browser",
        lambda: browser.BrowserTarget(label="Microsoft Edge", channel="msedge"),
    )
    browser.ensure_browser(fake_pw)  # 不抛异常即通过


def test_new_login_context_passes_loopback_flags(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """登录窗口必须带上放行本机回环地址的启动参数，否则头像快捷登录不出现。"""
    monkeypatch.setattr(browser, "BROWSER_PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(
        browser, "_launch_target", lambda pw, headless: {"channel": "msedge"}
    )
    launched: list[dict[str, Any]] = []

    class FakeChromium:
        def launch(self, **kwargs: Any) -> SimpleNamespace:
            launched.append(kwargs)
            return SimpleNamespace(new_context=lambda **_: SimpleNamespace())

        def launch_persistent_context(
            self, path: str, **kwargs: Any
        ) -> SimpleNamespace:
            launched.append(kwargs)
            return SimpleNamespace()

    fake_pw = SimpleNamespace(chromium=FakeChromium())
    browser.new_login_context(fake_pw, persistent=False)
    browser.new_login_context(fake_pw, persistent=True)
    assert len(launched) == 2
    for kwargs in launched:
        assert kwargs["channel"] == "msedge"
        assert set(browser.ALLOW_LOOPBACK_ARGS) <= set(kwargs["args"])
