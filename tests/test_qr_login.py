"""扫码登录 cookie 轮询测试（不打开浏览器）。"""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.sessions.qr_login import _ensure_browser, wait_for_cookies


def _context(cookies: list[dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: cookies)


def test_wait_for_cookies_accepts_uin_and_skey() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o10001"},
            {"name": "skey", "value": "abc"},
            {"name": "openid", "value": "oid"},
        ]
    )
    cookies = wait_for_cookies(context, timeout=1)
    assert cookies["uin"] == "o10001"
    assert cookies["skey"] == "abc"
    assert cookies["openid"] == "oid"


def test_wait_for_cookies_normalizes_p_uin() -> None:
    context = _context(
        [
            {"name": "p_uin", "value": "o20002"},
            {"name": "skey", "value": "def"},
        ]
    )
    cookies = wait_for_cookies(context, timeout=1)
    assert cookies["uin"] == "o20002"


def test_wait_for_cookies_rejects_p_skey_only() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o30003"},
            {"name": "p_skey", "value": "fallback-skey"},
        ]
    )
    with pytest.raises(TimeoutError, match="skey"):
        wait_for_cookies(context, timeout=0.1)


def test_wait_for_cookies_reports_timeout() -> None:
    context = _context([{"name": "openid", "value": "oid"}])
    with pytest.raises(TimeoutError, match="缺少 cookie"):
        wait_for_cookies(context, timeout=0.1)


def _playwright_stub(exists: bool) -> SimpleNamespace:
    return SimpleNamespace(
        chromium=SimpleNamespace(
            executable_path=str(Path("chromium") / "chrome.exe"),
        )
    )


def test_ensure_browser_skips_when_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: True)
    called: list[object] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append((a, k)))
    _ensure_browser(_playwright_stub(exists=True))
    assert called == []


def test_ensure_browser_falls_back_to_mirror(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: False)
    calls: list[dict[str, object]] = []

    def fake_run(*args: object, **kwargs: object) -> None:
        calls.append({"args": args, "kwargs": kwargs})
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, "playwright install")

    monkeypatch.setattr(subprocess, "run", fake_run)
    _ensure_browser(_playwright_stub(exists=False))
    assert len(calls) == 2
    assert (
        calls[1]["kwargs"].get("env", {}).get("PLAYWRIGHT_DOWNLOAD_HOST")
        == "https://npmmirror.com/mirrors/playwright"
    )


def test_ensure_browser_raises_friendly_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: False)

    def always_fail(*args: object, **kwargs: object) -> None:
        raise subprocess.CalledProcessError(1, "playwright install")

    monkeypatch.setattr(subprocess, "run", always_fail)
    with pytest.raises(RuntimeError, match="浏览器内核自动安装失败"):
        _ensure_browser(_playwright_stub(exists=False))
