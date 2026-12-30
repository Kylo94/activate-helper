"""纯 HTTP 扫码登录原型的协议层测试（全部离线，不发真实请求）。"""

import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions.qq_http_qr import (
    CANCELLED,
    EXPIRED,
    SCANNED,
    SUCCESS,
    WAITING,
    HelperTickets,
    QrLoginError,
    QrState,
    _extract_xlogin_url,
    build_authorize_params,
    build_device_params,
    build_session,
    check_uin_matches,
    collect_helper_tickets,
    exchange_helper_token,
    fetch_chat_roles,
    hash33,
    parse_ptui_cb,
    parse_success_url,
    pick_main_role,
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


def test_parse_success_url_keeps_expires_in() -> None:
    url = "https://connect.qq.com/#openid=oid&access_token=tok&expires_in=7776000"
    assert parse_success_url(url)["expires_in"] == "7776000"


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


def test_exchange_helper_token_sends_encrypted_login_form() -> None:
    from app.sessions.dnfhelper_crypto import decrypt_bytes, encrypt_text

    captured: dict[str, object] = {}

    def fake_post(
        url: str, data: bytes, headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        captured.update({"url": url, "data": data, "headers": headers})
        return SimpleNamespace(
            content=encrypt_text('{"returnCode":0,"data":{"userId":"u1"}}')
        )

    session = SimpleNamespace(post=fake_post)
    oauth = {"openid": "oid", "access_token": "tok", "uin": "12345"}
    result = exchange_helper_token(session, oauth, uin="12345", now_ms=42)
    assert result["returnCode"] == 0
    raw = captured["data"]
    assert isinstance(raw, bytes)
    plain = decrypt_bytes(raw)
    assert plain is not None
    parsed = parse_qs(plain.decode("utf-8"), keep_blank_values=True)
    data = {key: value[0] for key, value in parsed.items()}
    assert data["loginType"] == "qqConnect"
    assert data["appOpenid"] == "oid"
    assert data["accessToken"] == "tok"
    assert data["uin"] == "12345"
    assert data["cUin"] == "12345"
    assert data["cRand"] == "42"
    assert "userId" not in data and "token" not in data
    assert captured["url"].endswith("/user/login")


def test_exchange_helper_token_omits_uin_when_unknown() -> None:
    from app.sessions.dnfhelper_crypto import decrypt_bytes

    captured: dict[str, object] = {}

    def fake_post(
        url: str, data: bytes, headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        captured["data"] = data
        return SimpleNamespace(content=b'{"returnCode":-20002}')

    session = SimpleNamespace(post=fake_post)
    result = exchange_helper_token(session, {"openid": "o", "access_token": "t"}, now_ms=1)
    assert result["returnCode"] == -20002
    raw = captured["data"]
    assert isinstance(raw, bytes)
    plain = decrypt_bytes(raw)
    assert plain is not None
    data = {
        key: value[0]
        for key, value in parse_qs(plain.decode("utf-8"), keep_blank_values=True).items()
    }
    assert "uin" not in data
    assert data["cUin"] == ""  # 设备指纹字段恒在，值留空而非残留旧账号
    assert data["loginType"] == "qqConnect"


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


# ---- 正式化：角色补齐、账号校验、完整采集 ----


def test_fetch_chat_roles_parses_roles() -> None:
    payload = b'{"returnCode":0,"data":{"roles":[{"roleId":"r1","isMainRole":false},'
    payload += b'{"roleId":"r2","isMainRole":true}]}}'
    captured: dict[str, object] = {}

    def fake_post(
        url: str, data: dict[str, str], headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        captured.update({"url": url, "data": data, "headers": headers})
        return SimpleNamespace(content=payload)

    session = SimpleNamespace(post=fake_post)
    roles = fetch_chat_roles(session, "u1", "tk", "12345", now_ms=99)
    assert [r["roleId"] for r in roles] == ["r1", "r2"]
    data = captured["data"]
    assert isinstance(data, dict)
    assert data["userId"] == "u1" and data["token"] == "tk"
    assert data["gameId"] == "10014"
    assert data["cRand"] == "99"
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["gh-header"].endswith("-u1")


def test_fetch_chat_roles_tolerates_empty_data() -> None:
    session = SimpleNamespace(post=lambda _url, **_: SimpleNamespace(content=b'{"returnCode":-1}'))
    assert fetch_chat_roles(session, "u", "t", "1") == []


def test_pick_main_role_prefers_flagged_role() -> None:
    roles = [
        {"roleId": "first", "isMainRole": False},
        {"roleId": "main", "isMainRole": True},
    ]
    picked = pick_main_role(roles)
    assert picked is not None and picked["roleId"] == "main"


def test_pick_main_role_falls_back_to_first() -> None:
    picked = pick_main_role([{"roleId": "only"}])
    assert picked is not None and picked["roleId"] == "only"
    assert pick_main_role([]) is None


def test_check_uin_matches_strips_prefix() -> None:
    tickets = HelperTickets(credentials={}, uin="o12345", nickname="")
    check_uin_matches(tickets, "12345")  # 不抛异常即通过
    with pytest.raises(QrLoginError, match="不一致"):
        check_uin_matches(tickets, "99999")


def test_check_uin_matches_skips_when_either_missing() -> None:
    check_uin_matches(HelperTickets(credentials={}, uin="", nickname=""), "12345")
    check_uin_matches(HelperTickets(credentials={}, uin="o12345", nickname=""), "")


def _success_session(
    user_payload: bytes,
    roles_payload: bytes,
    *,
    fragment: str = "openid=oid&access_token=tok&uin=12345",
) -> SimpleNamespace:
    """构造一次成功扫码所需的 session（轮询→换票→取角色）。"""

    def fake_get(url: str, timeout: int) -> SimpleNamespace:
        if "ptqrlogin" in url:
            return SimpleNamespace(
                text=(
                    f"ptuiCB('0','0','https://connect.qq.com/#{fragment}',"
                    "'0','登录成功')"
                )
            )
        return SimpleNamespace(text="")

    def fake_post(
        url: str, data: dict[str, str], headers: dict[str, str], timeout: int
    ) -> SimpleNamespace:
        if "/user/login" in url:
            return SimpleNamespace(content=user_payload)
        if "/game/chatroles" in url:
            return SimpleNamespace(content=roles_payload)
        return SimpleNamespace(content=b"{}")

    return SimpleNamespace(get=fake_get, post=fake_post)


def test_collect_helper_tickets_returns_full_trio() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":{"userId":"u1","token":"tk","uin":"o12345","userName":"nick"}}',
        b'{"returnCode":0,"data":{"roles":[{"roleId":"role-9","isMainRole":true}]}}',
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    progress: list[str] = []
    tickets = collect_helper_tickets(
        session, state, expected_uin="12345", on_progress=progress.append
    )
    assert tickets.credentials == {
        "helper_userId": "u1",
        "helper_token": "tk",
        "helper_roleId": "role-9",
    }
    assert tickets.uin == "o12345"
    assert tickets.nickname == "nick"
    assert any("扫码状态" in msg for msg in progress)


def test_collect_helper_tickets_rejects_wrong_account() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":{"userId":"u1","token":"tk","uin":"o999"}}',
        b'{"returnCode":0,"data":{"roles":[{"roleId":"r","isMainRole":true}]}}',
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="不一致"):
        collect_helper_tickets(session, state, expected_uin="12345")


def test_collect_helper_tickets_requires_role() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":{"userId":"u1","token":"tk","uin":"o12345"}}',
        b'{"returnCode":0,"data":{"roles":[]}}',
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="helper_roleId"):
        collect_helper_tickets(session, state)


def test_collect_helper_tickets_reports_login_error() -> None:
    session = _success_session(b'{"returnCode":-20002,"returnMsg":"server busy"}', b"{}")
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="-20002"):
        collect_helper_tickets(session, state)


def test_collect_helper_tickets_records_oauth_expiry() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":{"userId":"u1","token":"tk","uin":"o12345"}}',
        b'{"returnCode":0,"data":{"roles":[{"roleId":"role-9","isMainRole":true}]}}',
        fragment="openid=oid&access_token=tok&uin=12345&expires_in=7776000",
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    before = int(time.time())
    tickets = collect_helper_tickets(session, state)
    after = int(time.time())
    assert "expires_at" in tickets.oauth
    expires_at = int(tickets.oauth["expires_at"])
    assert before + 7776000 <= expires_at <= after + 7776000


def test_collect_helper_tickets_omits_expiry_when_missing() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":{"userId":"u1","token":"tk","uin":"o12345"}}',
        b'{"returnCode":0,"data":{"roles":[{"roleId":"role-9","isMainRole":true}]}}',
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    tickets = collect_helper_tickets(session, state)
    assert "expires_at" not in tickets.oauth


def test_collect_helper_tickets_missing_data_reports_context() -> None:
    session = _success_session(
        b'{"returnCode":0,"data":[],"returnMsg":"ok"}',
        b"{}",
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError) as excinfo:
        collect_helper_tickets(session, state)
    message = str(excinfo.value)
    assert "助手登录响应缺少 data" in message
    assert "returnCode=0" in message
    assert "returnMsg=ok" in message
    assert "data=[]" in message


def test_collect_helper_tickets_fails_fast_on_unknown_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.sessions.qq_http_qr as mod

    monkeypatch.setattr(mod, "poll_once", lambda session, state: ("2", "账号存在异常"))
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError) as excinfo:
        collect_helper_tickets(SimpleNamespace(), state)
    message = str(excinfo.value)
    assert "扫码状态异常（2）" in message
    assert "账号存在异常" in message


def test_collect_helper_tickets_waits_through_known_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """66 未扫 / 67 已扫待确认属于中间态，应继续轮询而不是报异常。"""
    import app.sessions.qq_http_qr as mod

    calls = {"n": 0}
    states = iter([(SCANNED, "已扫描"), (WAITING, "未扫码")])

    def fake_poll(session: object, state: object) -> tuple[str, str]:
        calls["n"] += 1
        return next(states)

    monkeypatch.setattr(mod, "poll_once", fake_poll)
    monkeypatch.setattr(mod.time, "sleep", lambda _seconds: None)
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="取消"):
        collect_helper_tickets(
            SimpleNamespace(), state, is_stopped=lambda: calls["n"] >= 2
        )
    assert calls["n"] == 2


def test_collect_helper_tickets_stops_when_requested() -> None:
    session = SimpleNamespace(
        get=lambda **_: SimpleNamespace(text="ptuiCB('66','0','','0','未扫码')")
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="取消"):
        collect_helper_tickets(session, state, is_stopped=lambda: True)


def test_check_uin_matches_accepts_padded_cookie_uin() -> None:
    """账号 uin 带 o0 前缀、扫码返回纯数字，应判为同一账号。"""
    tickets = HelperTickets(credentials={}, uin="903467977", nickname="")
    check_uin_matches(tickets, "o0903467977")  # 不抛异常即通过
