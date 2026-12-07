"""道聚城纯 HTTP 扫码实验的协议层测试（全部离线，不发真实请求）。"""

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
    build_authorize_url,
    build_poll_payload,
    build_session,
    describe_cookies,
    extract_xlogin_url,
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
