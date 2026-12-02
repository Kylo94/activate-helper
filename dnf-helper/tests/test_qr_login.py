"""扫码登录 cookie 轮询测试（不打开浏览器）。"""

from types import SimpleNamespace

import pytest

from app.sessions.qr_login import wait_for_cookies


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
