"""论坛 skey 静默登录诊断的离线测试。"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from app.sessions.bbs_silent_login import (
    FORUM_APPID,
    FORUM_DAID,
    FORUM_URL,
    build_xlogin_url,
    collect_bbs_cookie_via_skey,
    has_forum_auth,
    inject_qq_cookies,
    looks_logged_in,
    trace_hops,
)


def test_build_xlogin_url_uses_forum_appid() -> None:
    params = parse_qs(urlparse(build_xlogin_url()).query)
    assert params["appid"] == [FORUM_APPID]
    assert params["daid"] == [FORUM_DAID]
    assert params["s_url"] == ["https://dnf.gamebbs.qq.com/"]


def test_build_xlogin_url_custom_s_url() -> None:
    params = parse_qs(urlparse(build_xlogin_url(s_url="https://example.com/")).query)
    assert params["s_url"] == ["https://example.com/"]


def test_inject_qq_cookies_only_nonempty() -> None:
    session = requests.Session()
    injected = inject_qq_cookies(
        session, {"uin": "o123", "skey": "@abc", "p_skey": "", "other": "x"}
    )
    assert injected == ["uin", "skey"]
    jar = {c.name: c.domain for c in session.cookies}
    assert jar["uin"] == ".qq.com"
    assert "other" not in jar


def test_looks_logged_in_with_quick_login_hint() -> None:
    html = "var ptui_loginuin = 'o123'; var qlogin = {};"
    assert looks_logged_in(html) is True


def test_looks_logged_in_with_default_uin() -> None:
    html = "defaultUin:'o123'"
    assert looks_logged_in(html) is True


def test_looks_logged_in_false_when_only_qr() -> None:
    html = "<div class='qrlogin'><img id='qrlogin_img'></div> var ptui_loginuin = '';"
    assert looks_logged_in(html) is False


def test_has_forum_auth() -> None:
    assert has_forum_auth({"TQjV_2132_auth": "abc"}) is True
    assert has_forum_auth({"TQjV_2132_auth": ""}) is False
    assert has_forum_auth({"other": "abc"}) is False


def test_trace_hops_lists_history_and_final() -> None:
    response = requests.Response()
    response.status_code = 200
    response.url = "https://example.com/final"
    hop = requests.Response()
    hop.status_code = 302
    hop.url = "https://example.com/redirect"
    response.history.append(hop)
    lines = trace_hops(response)
    assert len(lines) == 2
    assert "302" in lines[0] and "redirect" in lines[0]
    assert "200" in lines[1] and "final" in lines[1]


def test_collect_bbs_cookie_returns_empty_without_skey() -> None:
    assert collect_bbs_cookie_via_skey({"uin": "o123"}) == ""


def test_collect_bbs_cookie_returns_serialized_auth_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """落地 *_auth 时把它序列化成 bbs_cookie；xlogin 页面无快捷标记也不影响。"""
    import app.sessions.bbs_silent_login as module

    fake_session = SimpleNamespace(
        cookies=SimpleNamespace(
            set=lambda *a, **k: None,
            get_dict=lambda: {"TQjV_2132_auth": "abc123", "TQjV_2132_saltkey": "salt"},
        ),
        get=lambda *a, **k: SimpleNamespace(url=FORUM_URL),
        close=lambda: None,
    )
    monkeypatch.setattr(module, "build_main_session", lambda **_: fake_session)
    cookie = collect_bbs_cookie_via_skey({"uin": "o123", "skey": "@valid-skey-xyz"})
    assert "TQjV_2132_auth=abc123" in cookie
    assert "TQjV_2132_saltkey=salt" in cookie


def test_collect_bbs_cookie_empty_when_no_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    """skey 失效（未落地 auth）时返回空串，让调用方走扫码兜底。"""
    import app.sessions.bbs_silent_login as module

    fake_session = SimpleNamespace(
        cookies=SimpleNamespace(set=lambda *a, **k: None, get_dict=lambda: {"qrsig": "x"}),
        get=lambda *a, **k: SimpleNamespace(url=FORUM_URL),
        close=lambda: None,
    )
    monkeypatch.setattr(module, "build_main_session", lambda **_: fake_session)
    assert collect_bbs_cookie_via_skey({"uin": "o123", "skey": "@stale-skey-xyz"}) == ""


def test_collect_bbs_cookie_swallows_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """网络异常也返回空串，不打断调用方登录主流程。"""
    import app.sessions.bbs_silent_login as module

    def boom(*_: object, **__: object) -> None:
        raise OSError("network down")

    fake_session = SimpleNamespace(
        cookies=SimpleNamespace(set=lambda *a, **k: None, get_dict=lambda: {}),
        get=boom,
        close=lambda: None,
    )
    monkeypatch.setattr(module, "build_main_session", lambda **_: fake_session)
    assert collect_bbs_cookie_via_skey({"skey": "@x-long-enough"}) == ""


def test_collect_bbs_cookie_skips_non_at_skey_without_network() -> None:
    """格式明显无效的 skey 直接返回空串，不发任何网络请求。"""
    assert collect_bbs_cookie_via_skey({"skey": "scanned-skey"}) == ""
    assert collect_bbs_cookie_via_skey({"skey": "@short"}) == ""
