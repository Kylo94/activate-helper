"""扩展凭证获取流程的纯逻辑测试（不打开浏览器）。"""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import quote

import pytest

from app.sessions.bbs_login import wait_for_bbs_cookies
from app.sessions.helper_link import parse_helper_share_url
from app.sessions.xinyue_login import wait_for_xinyue_tickets


def _context(cookies: list[dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: cookies)


def test_parse_helper_share_url_reads_all_credentials() -> None:
    url = (
        "https://game.qq.com/act?userId=504051073&nickname=Kylo"
        "&token=6C6bNrA4&uniqueRoleId=3482436497&serverId=11"
    )
    assert parse_helper_share_url(url) == {
        "helper_userId": "504051073",
        "helper_token": "6C6bNrA4",
        "helper_roleId": "3482436497",
    }


def test_parse_helper_share_url_handles_encoded_fragment() -> None:
    inner = "https://dnf.qq.com/act/?userId=100&token=abc&uniqueRoleId=200"
    url = "https://qun.qq.com/redirect?url=" + quote(inner, safe="")
    assert parse_helper_share_url(url)["helper_token"] == "abc"


def test_parse_helper_share_url_reports_missing_params() -> None:
    with pytest.raises(ValueError, match="token"):
        parse_helper_share_url("https://dnf.qq.com/act/?userId=100")


def test_wait_for_bbs_cookies_returns_cookie_string() -> None:
    context = _context(
        [
            {"name": "dh1tw_21056_auth", "value": "logged-in"},
            {"name": "formhash", "value": "abc123"},
        ]
    )
    result = wait_for_bbs_cookies(context, timeout=1)
    assert "dh1tw_21056_auth=logged-in" in result
    assert "formhash=abc123" in result


def test_password_login_validates_account_and_password() -> None:
    from app.sessions.password_login import collect_by_password, normalize_account

    assert normalize_account("o123456") == "123456"
    with pytest.raises(ValueError, match="QQ 号"):
        normalize_account("abc")
    with pytest.raises(ValueError, match="密码"):
        collect_by_password("123456", "", mode="normal")


def test_normalize_account_strips_leading_zero() -> None:
    """cookie uin 的前导 0 不能带进 ptlogin 的账号框（否则多一个 0）。"""
    from app.sessions.password_login import normalize_account

    assert normalize_account("o0903467977") == "903467977"
    assert normalize_account("003467977") == "3467977"
    assert normalize_account(" d903467977 ") == "903467977"


def test_password_login_url_uses_full_page_style() -> None:
    """账密登录用 style=20 整页登录框，避免扫码小窗裁切表单与验证码。"""
    from app.sessions.password_login import PASSWORD_LOGIN_URL

    assert "style=20" in PASSWORD_LOGIN_URL
    assert "style=34" not in PASSWORD_LOGIN_URL
    assert "xui.ptlogin2.qq.com" in PASSWORD_LOGIN_URL


def test_password_login_fills_and_submits() -> None:
    from app.sessions import password_login

    calls: list[tuple[object, ...]] = []

    class FakeLocator:
        def __init__(self, selector: str) -> None:
            self.selector = selector

        @property
        def first(self) -> FakeLocator:
            return self

        def click(self, timeout: int = 0) -> None:
            calls.append((self.selector, "click"))

        def fill(self, value: str, timeout: int = 0) -> None:
            calls.append((self.selector, "fill", value))

    class FakeFrame:
        def locator(self, selector: str) -> FakeLocator:
            return FakeLocator(selector)

    password_login._fill_credentials(FakeFrame(), "123456", "pwd")
    assert calls[0] == ("#switcher_plogin", "click")
    assert ("#u", "fill", "123456") in calls
    assert ("#p", "fill", "pwd") in calls
    assert calls[-1] == ("#login_button", "click")


def test_wait_for_bbs_cookies_reloads_before_returning(monkeypatch: pytest.MonkeyPatch) -> None:
    """论坛扫码后自动刷新一次，再按刷新后的 cookie 保存。"""
    from app.sessions import bbs_login

    monkeypatch.setattr(bbs_login.time, "sleep", lambda _: None)
    state = {"reload": 0}

    class FakePage:
        def reload(self, **kwargs: object) -> None:
            state["reload"] += 1

    context = _context([{"name": "dh1tw_21056_auth", "value": "logged-in"}])
    result = wait_for_bbs_cookies(context, timeout=1, page=FakePage())
    assert state["reload"] == 1
    assert "dh1tw_21056_auth=logged-in" in result


def test_wait_for_bbs_cookies_times_out_without_auth() -> None:
    context = _context([{"name": "formhash", "value": "abc123"}])
    with pytest.raises(TimeoutError, match="\\*_auth"):
        wait_for_bbs_cookies(context, timeout=0.01)


def test_wait_for_xinyue_tickets_prefers_xinyue_cookies() -> None:
    context = _context(
        [
            {"name": "openid", "value": "generic"},
            {"name": "xinyue_openid", "value": "xy-openid"},
            {"name": "xinyue_access_token", "value": "xy-token"},
        ]
    )
    assert wait_for_xinyue_tickets(context, timeout=1) == {
        "xy_openid": "xy-openid",
        "xy_token": "xy-token",
    }


def test_wait_for_xinyue_tickets_rejects_wrong_qq() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o99999"},
            {"name": "openid", "value": "oid"},
            {"name": "access_token", "value": "token"},
        ]
    )
    with pytest.raises(ValueError, match="不一致"):
        wait_for_xinyue_tickets(
            context, timeout=1, expected_uin="o12345"
        )


def test_wait_for_xinyue_tickets_accepts_o_prefixed_uin() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o12345"},
            {"name": "openid", "value": "oid"},
            {"name": "access_token", "value": "token"},
        ]
    )
    result = wait_for_xinyue_tickets(
        context, timeout=1, expected_uin="12345"
    )
    assert result["xy_openid"] == "oid"
