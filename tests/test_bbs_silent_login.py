"""论坛 skey 静默登录诊断的离线测试。"""

from urllib.parse import parse_qs, urlparse

import requests

from app.sessions.bbs_silent_login import (
    FORUM_APPID,
    FORUM_DAID,
    build_xlogin_url,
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
