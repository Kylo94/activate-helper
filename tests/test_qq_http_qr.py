"""纯 HTTP 扫码登录原型的协议层测试（全部离线，不发真实请求）。"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions.qq_http_qr import (
    CANCELLED,
    EXPIRED,
    SCANNED,
    SUCCESS,
    WAITING,
    QrLoginError,
    QrState,
    _extract_xlogin_url,
    build_authorize_params,
    build_device_params,
    build_session,
    exchange_helper_token,
    hash33,
    parse_ptui_cb,
    parse_success_url,
    poll_once,
    poll_payload,
    start_qr,
)


def test_hash33_matches_qq_algorithm() -> None:
    assert hash33("") == 0
    assert hash33("A") == 65
    assert hash33("qrsig-abc") == 821548281
    assert hash33("test-token-123") == 600337777


def test_build_authorize_params_carries_fixed_sign_and_appid() -> None:
    params = build_authorize_params(ts=1234567890)
    assert params["sign"] == "2d8d386a605ac87b47c297f3cabf4344"
    assert params["client_id"] == "1105742785"
    assert params["time"] == "1234567890"
    assert params["response_type"] == "token"


def test_extract_xlogin_url_decodes_escapes() -> None:
    html = '<iframe src="https://xui.ptlogin2.qq.com/cgi-bin/xlogin?a=1\\u0026b=2"></iframe>'
    assert _extract_xlogin_url(html) == "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?a=1&b=2"


def test_extract_xlogin_url_raises_when_missing() -> None:
    with pytest.raises(QrLoginError, match="xlogin"):
        _extract_xlogin_url("<html>no iframe</html>")


@pytest.mark.parametrize(
    ("body", "expected_code"),
    [
        ("ptuiCB('66','0','','0','二维码未失效')", WAITING),
        ("ptuiCB('67','0','','0','二维码已扫描')", SCANNED),
        ("ptuiCB('65','0','','0','二维码已失效')", EXPIRED),
        ("ptuiCB('1','0','','0','已取消')", CANCELLED),
    ],
)
def test_parse_ptui_cb_status_codes(body: str, expected_code: str) -> None:
    assert parse_ptui_cb(body)[0] == expected_code


def test_parse_ptui_cb_success_extracts_url() -> None:
    body = "ptuiCB('0','0','https://connect.qq.com/#openid=abc&access_token=tok','0','登录成功')"
    code, payload = parse_ptui_cb(body)
    assert code == SUCCESS
    assert "access_token=tok" in payload


def test_parse_ptui_cb_success_falls_back_to_regex() -> None:
    body = "ptuiCB('0','0','proxy.htm','0','https://connect.qq.com/#openid=xyz')"
    code, payload = parse_ptui_cb(body)
    assert code == SUCCESS
    assert "openid=xyz" in payload


def test_parse_ptui_cb_rejects_non_callback() -> None:
    assert parse_ptui_cb("<html>error</html>")[0] == "-1"


def test_parse_success_url_keeps_only_known_fields() -> None:
    url = "https://connect.qq.com/#openid=oid&access_token=tok&pay_token=pay&evil=x&uin=12345"
    result = parse_success_url(url)
    assert result["openid"] == "oid"
    assert result["access_token"] == "tok"
    assert result["uin"] == "12345"
    assert "evil" not in result


def test_parse_success_url_handles_hash_ampersand() -> None:
    assert parse_success_url("#&openid=oid&access_token=tok")["openid"] == "oid"


def test_poll_payload_carries_openlogin_data_and_ptqrtoken() -> None:
    state = QrState(qrsig="sig", ptqrtoken=12345, openlogin_data="a=1&b=2", png=b"")
    params = poll_payload(state)
    assert params["ptqrtoken"] == "12345"
    assert params["pt_openlogin_data"] == "a=1&b=2"
    assert params["pt_3rd_aid"] == "1105742785"


def test_poll_once_decodes_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_get(url: str, timeout: int) -> SimpleNamespace:
        calls.append(url)
        return SimpleNamespace(text="ptuiCB('66','0','','0','未扫码')")

    session = SimpleNamespace(get=fake_get)
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    assert poll_once(session, state)[0] == WAITING
    assert calls and "ptqrlogin" in calls[0]


def test_start_qr_requires_png_and_qrsig(monkeypatch: pytest.MonkeyPatch) -> None:
    xlogin = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?a=1"
    authorize_html = f'<iframe src="{xlogin}"></iframe>'

    def fake_get(url: str, timeout: int) -> SimpleNamespace:
        if "m_authorize" in url:
            return SimpleNamespace(text=authorize_html)
        if "ptqrshow" in url:
            return SimpleNamespace(content=b"\x89PNG\r\nfake", status_code=200)
        return SimpleNamespace(text="xlogin page")

    cookie = SimpleNamespace(get=lambda name: "sig-value" if name == "qrsig" else None)
    cookie.get_dict = lambda: {"qrsig": "sig-value", "pt_login_sig": "pt"}  # type: ignore[attr-defined]
    session = SimpleNamespace(get=fake_get, cookies=cookie)

    state = start_qr(session)
    assert state.qrsig == "sig-value"
    assert state.ptqrtoken == hash33("sig-value")
    assert state.openlogin_data == "a=1"
    assert state.png.startswith(b"\x89PNG")
    assert state.cookies["pt_login_sig"] == "pt"


def test_start_qr_rejects_non_png(monkeypatch: pytest.MonkeyPatch) -> None:
    xlogin = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
    authorize_html = f'<iframe src="{xlogin}"></iframe>'

    def fake_get(url: str, timeout: int) -> SimpleNamespace:
        if "m_authorize" in url:
            return SimpleNamespace(text=authorize_html)
        if "ptqrshow" in url:
            return SimpleNamespace(content=b"<html>blocked</html>", status_code=403)
        return SimpleNamespace(text="xlogin page")

    cookie = SimpleNamespace(get=lambda name: "sig" if name == "qrsig" else None)
    cookie.get_dict = lambda: {"qrsig": "sig"}  # type: ignore[attr-defined]
    session = SimpleNamespace(get=fake_get, cookies=cookie)
    with pytest.raises(QrLoginError, match="PNG"):
        start_qr(session)


def test_build_device_params_includes_required_fields() -> None:
    params = build_device_params(uin="12345", now_ms=999)
    assert params["cUin"] == "12345"
    assert params["cRand"] == "999"
    assert params["cClientVersionCode"] == "2104130004"
    assert params["cDeviceId"]


def test_exchange_helper_token_sends_login_type_and_no_stale_auth() -> None:
    captured: dict[str, object] = {}

    def fake_post(
        url: str, data: dict[str, str], headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        captured.update({"url": url, "data": data, "headers": headers})
        return SimpleNamespace(content=b'{"returnCode":0,"data":{"userId":"u1"}}')

    session = SimpleNamespace(post=fake_post)
    oauth = {"openid": "oid", "access_token": "tok", "uin": "12345"}
    result = exchange_helper_token(session, oauth, uin="12345", now_ms=42)
    assert result["returnCode"] == 0
    data = captured["data"]
    assert isinstance(data, dict)
    assert data["loginType"] == "qqConnect"
    assert data["appOpenid"] == "oid"
    assert data["accessToken"] == "tok"
    assert data["uin"] == "12345"
    assert data["cUin"] == "12345"
    assert data["cRand"] == "42"
    assert "userId" not in data and "token" not in data
    assert captured["url"].endswith("/user/login")


def test_exchange_helper_token_omits_uin_when_unknown() -> None:
    captured: dict[str, str] = {}

    def fake_post(
        url: str, data: dict[str, str], headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        captured.update(data)
        return SimpleNamespace(content=b'{"returnCode":-20002}')

    session = SimpleNamespace(post=fake_post)
    exchange_helper_token(session, {"openid": "o", "access_token": "t"}, now_ms=1)
    assert "uin" not in captured
    assert captured["cUin"] == ""  # 设备指纹字段恒在，值留空而非残留旧账号
    assert captured["loginType"] == "qqConnect"


def test_build_session_defaults_to_no_proxy() -> None:
    session = build_session()
    assert session.trust_env is False
    assert "Android" in session.headers["User-Agent"]
    session.close()


def test_authorize_query_round_trips() -> None:
    params = build_authorize_params(ts=1)
    query = params["client_id"]
    parsed = parse_qs(f"client_id={query}")
    assert parsed["client_id"] == ["1105742785"]
    assert urlparse("https://xui.ptlogin2.qq.com/ssl/ptqrshow").path.endswith("ptqrshow")
