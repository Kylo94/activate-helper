"""道聚城纯 HTTP 扫码实验的协议层测试（全部离线，不发真实请求）。"""

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions.djc_http_qr import (
    APPID,
    CLIENT_ID,
    DAID,
    REDIRECT_URI,
    S_URL,
    DjcQrError,
    build_authorize_payload,
    build_authorize_url,
    build_poll_payload,
    build_session,
    describe_cookies,
    extract_xlogin_url,
    follow_login,
    poll_once,
    redact_url,
    start_qr,
)
from app.sessions.qq_http_qr import hash33

_XLOGIN_LINE = (
    "  s_url = 'https://xui.ptlogin2.qq.com/cgi-bin/xlogin?appid=716027609"
    "&daid=383&style=33&s_url=' + encodeURIComponent(s_url);\n"
)
_AUTHORIZE_HTML = f"""
<script>
  var s_url = '{S_URL}';
{_XLOGIN_LINE}  s_url += ('&pt_feedback_link=x&theme=2');
</script>
"""


def test_build_authorize_url_uses_djc_client_id() -> None:
    url = build_authorize_url()
    params = parse_qs(urlparse(url).query)
    assert params["response_type"] == ["code"]
    assert params["client_id"] == [CLIENT_ID] == ["1101958653"]
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert "qc_redirect.html" in params["redirect_uri"][0]


def test_extract_xlogin_url_parses_page_script() -> None:
    url = extract_xlogin_url(_AUTHORIZE_HTML)
    params = parse_qs(urlparse(url).query)
    assert url.startswith("https://xui.ptlogin2.qq.com/cgi-bin/xlogin?")
    assert params["appid"] == [APPID]
    assert params["daid"] == [DAID]
    assert params["pt_3rd_aid"] == [CLIENT_ID]
    assert params["s_url"] == [S_URL]


def test_extract_xlogin_url_falls_back_when_page_changes() -> None:
    url = extract_xlogin_url("<html>改版了</html>")
    params = parse_qs(urlparse(url).query)
    assert params["appid"] == [APPID]
    assert params["daid"] == [DAID]
    assert params["pt_3rd_aid"] == [CLIENT_ID]
    assert params["s_url"] == [S_URL]


def test_build_session_defaults_to_no_proxy() -> None:
    session = build_session()
    assert session.trust_env is False
    assert "Chrome" in session.headers["User-Agent"]
    session.close()


def _fake_session(*, png: bytes = b"\x89PNG\r\nfake") -> tuple[SimpleNamespace, list[str]]:
    calls: list[str] = []

    def fake_get(url: str, timeout: int, **_: object) -> SimpleNamespace:
        calls.append(url)
        if "ptqrshow" in url:
            return SimpleNamespace(content=png, status_code=200)
        if "authorize" in url:
            return SimpleNamespace(text=_AUTHORIZE_HTML)
        return SimpleNamespace(text="ok")

    cookie = SimpleNamespace(get=lambda name: "sig-value" if name == "qrsig" else None)
    return SimpleNamespace(get=fake_get, cookies=cookie, headers={}), calls


def test_start_qr_returns_state() -> None:
    session, calls = _fake_session()
    state = start_qr(session)  # type: ignore[arg-type]
    assert state.qrsig == "sig-value"
    assert state.ptqrtoken == hash33("sig-value")
    assert state.png.startswith(b"\x89PNG")
    assert len(calls) == 3
    assert "authorize" in calls[0] and "xlogin" in calls[1] and "ptqrshow" in calls[2]


def test_start_qr_rejects_non_png() -> None:
    session, _ = _fake_session(png=b"<html>blocked</html>")
    with pytest.raises(DjcQrError, match="PNG"):
        start_qr(session)  # type: ignore[arg-type]


def test_build_poll_payload_uses_djc_oauth_params() -> None:
    state = SimpleNamespace(qrsig="sig", ptqrtoken=42)
    params = build_poll_payload(state)  # type: ignore[arg-type]
    assert params["aid"] == APPID
    assert params["daid"] == DAID
    assert params["pt_3rd_aid"] == CLIENT_ID
    assert params["u1"] == S_URL
    # 移动版 m_authorize 的透传参数，网页版带上会回「提交参数错误」
    assert "pt_openlogin_data" not in params


def test_poll_once_parses_status() -> None:
    calls: list[str] = []
    session = SimpleNamespace(
        get=lambda url, timeout: (
            calls.append(url) or SimpleNamespace(text="ptuiCB('67','0','','0','已扫码')")
        )
    )
    state = SimpleNamespace(qrsig="sig", ptqrtoken=1, openlogin_data="")
    assert poll_once(session, state)[0] == "67"  # type: ignore[arg-type]
    assert calls and "ptqrlogin" in calls[0]


def test_redact_url_hides_one_time_tickets() -> None:
    url = redact_url(
        "https://daoju.qq.com/connect/qc_redirect.html?code=abcdef&state=STATE#access_token=xyz"
    )
    assert "abcdef" not in url
    assert "xyz" not in url
    assert "code=***" in url
    assert "state=STATE" in url


def test_describe_cookies_marks_key_fields() -> None:
    lines = describe_cookies(
        {"openid": "1234567890", "uin": "o12345", "qrsig": "sig"}
    )
    assert any("openid = 12345678" in line for line in lines)
    assert any("[无] access_token" in line for line in lines)
    assert any("qrsig" in line for line in lines)


def test_build_authorize_payload_mimics_pc_page() -> None:
    payload = build_authorize_payload("p-skey-value", now_ms=1700000000000)
    assert payload["response_type"] == "code"
    assert payload["client_id"] == CLIENT_ID
    assert payload["redirect_uri"] == REDIRECT_URI
    assert payload["from_ptlogin"] == "1"
    assert payload["update_auth"] == "1"
    assert payload["openapi"] == "1010"
    assert payload["auth_time"] == "1700000000000"
    assert payload["g_tk"].isdigit()
    assert payload["ui"]


def test_follow_login_exchanges_code_for_tickets() -> None:
    calls: list[str] = []
    jar: dict[str, str] = {"p_skey": "VAQp93AaBC"}
    callback = "https://daoju.qq.com/connect/qc_redirect.html?code=abcdef&state=STATE"

    def fake_get(url: str, timeout: int, **_: object) -> SimpleNamespace:
        calls.append(url)
        if "qc_redirect" in url:
            jar.update({"openid": "1234567890", "access_token": "token-value"})
        if "mall" in url:
            jar["skey"] = "djc-skey-value"
        return SimpleNamespace(status_code=200, history=[], url=url, headers={})

    def fake_post(url: str, data: dict[str, str], timeout: int) -> SimpleNamespace:
        calls.append(url)
        return SimpleNamespace(text=json.dumps({"ret": 0, "callback": callback}))

    session = SimpleNamespace(
        get=fake_get, post=fake_post, cookies=SimpleNamespace(get_dict=lambda: jar)
    )
    reports: list[str] = []
    follow_login(session, "https://ssl.ptlogin2.graph.qq.com/check_sig?x=1", reports.append)  # type: ignore[arg-type]
    assert any("graph.qq.com/oauth2.0/authorize" in call for call in calls)
    assert any("code=***" in line for line in reports)
    assert any("openid = 12345678" in line for line in reports)
    assert any("skey = djc-ske" in line for line in reports)


def test_follow_login_rejects_non_json_authorize_response() -> None:
    def fake_get(url: str, timeout: int, **_: object) -> SimpleNamespace:
        return SimpleNamespace(status_code=200, history=[], url=url, headers={})

    session = SimpleNamespace(
        get=fake_get,
        post=lambda *args, **kwargs: SimpleNamespace(text="<html>error</html>"),
        cookies=SimpleNamespace(get_dict=lambda: {"p_skey": "abc"}),
    )
    with pytest.raises(DjcQrError, match="不是 JSON"):
        follow_login(session, "https://check_sig", lambda _: None)  # type: ignore[arg-type]
