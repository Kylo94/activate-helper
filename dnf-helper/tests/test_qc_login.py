"""道聚城 QC 登录 cookie 轮询测试（不打开浏览器）。"""

from types import SimpleNamespace

import pytest

from app.sessions.qc_login import wait_for_qc_cookies


def _context(cookies: list[dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: cookies)


def test_wait_for_qc_cookies() -> None:
    context = _context(
        [
            {"name": "openid", "value": "oid"},
            {"name": "access_token", "value": "token"},
            {"name": "uin", "value": "o10001"},
        ]
    )
    cookies = wait_for_qc_cookies(context, timeout=1)
    assert cookies["openid"] == "oid"
    assert cookies["access_token"] == "token"


def test_wait_for_qc_cookies_reports_timeout() -> None:
    context = _context([{"name": "eas_sid", "value": "sid"}])
    with pytest.raises(TimeoutError, match="openid"):
        wait_for_qc_cookies(context, timeout=0.1)
