"""道聚城移动端 OAuth 扫码实验的协议层测试（全部离线，不发真实请求）。"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions.djc_mobile_qr import (
    APPID,
    CLIENT_ID,
    DAID,
    U1,
    QrLoginError,
    build_poll_payload,
    collect_djc_tickets,
    poll_once,
    run_login,
    start_mobile_qr,
)
from app.sessions.qq_http_qr import QrState, hash33

_AUTHORIZE_HTML = (
    '<iframe src="https://xui.ptlogin2.qq.com/cgi-bin/xlogin?appid=716027609'
    '&pt_3rd_aid=1101958653&daid=381&style=35&s_url=http%3A%2F%2Fconnect.qq.com"></iframe>'
)


def _fake_session(
    *, png: bytes = b"\x89PNG\r\nfake", poll: str = "ptuiCB('66','0','','0','未扫码')"
) -> tuple[SimpleNamespace, list[str]]:
    calls: list[str] = []

    def fake_get(url: str, timeout: int, **_: object) -> SimpleNamespace:
        calls.append(url)
        if "m_authorize" in url:
            return SimpleNamespace(text=_AUTHORIZE_HTML)
        if "ptqrshow" in url:
            return SimpleNamespace(content=png, status_code=200)
        if "ptqrlogin" in url:
            return SimpleNamespace(text=poll)
        return SimpleNamespace(text="ok")

    cookie = SimpleNamespace(get=lambda name: "sig-value" if name == "qrsig" else None)
    cookie.get_dict = lambda: {}  # type: ignore[attr-defined]
    return SimpleNamespace(get=fake_get, cookies=cookie, headers={}), calls


def test_start_mobile_qr_uses_djc_appid() -> None:
    session, calls = _fake_session()
    state = start_mobile_qr(session)  # type: ignore[arg-type]
    assert state.qrsig == "sig-value"
    assert state.ptqrtoken == hash33("sig-value")
    assert state.png.startswith(b"\x89PNG")
    assert len(calls) == 3
    params = parse_qs(urlparse(calls[0]).query)
    assert params["client_id"] == [CLIENT_ID] == ["1101958653"]
    qr_params = parse_qs(urlparse(calls[2]).query)
    assert qr_params["appid"] == [APPID]
    assert qr_params["daid"] == [DAID] == ["381"]
    assert qr_params["pt_3rd_aid"] == [CLIENT_ID]


def test_build_poll_payload_matches_helper_flow() -> None:
    state = QrState(qrsig="sig", ptqrtoken=42, openlogin_data="appid=1", png=b"")
    params = build_poll_payload(state)
    assert params["aid"] == APPID
    assert params["daid"] == DAID
    assert params["pt_3rd_aid"] == CLIENT_ID
    assert params["u1"] == U1
    assert params["pt_openlogin_data"] == "appid=1"
    assert params["pt_uistyle"] == "35"


def test_poll_once_parses_status() -> None:
    session, calls = _fake_session()
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    assert poll_once(session, state)[0] == "66"  # type: ignore[arg-type]
    assert "ptqrlogin" in calls[-1]


def test_collect_djc_tickets_parses_oauth() -> None:
    callback = (
        "https://connect.qq.com/#openid=abc123&access_token=token456&appid=1101958653"
    )
    session, _ = _fake_session(poll=f"ptuiCB('0','0','{callback}','0','登录成功')")
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    tickets = collect_djc_tickets(session, state)  # type: ignore[arg-type]
    assert tickets.credentials == {"openid": "abc123", "access_token": "token456"}
    assert tickets.appid == CLIENT_ID
    assert tickets.uin == ""


def test_collect_djc_tickets_rejects_wrong_appid() -> None:
    callback = "https://connect.qq.com/#openid=abc&access_token=def&appid=999"
    session, _ = _fake_session(poll=f"ptuiCB('0','0','{callback}','0','登录成功')")
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="appid"):
        collect_djc_tickets(session, state)  # type: ignore[arg-type]


def test_collect_djc_tickets_rejects_wrong_uin() -> None:
    callback = "https://connect.qq.com/#openid=abc&access_token=def&uin=999"
    session, _ = _fake_session(poll=f"ptuiCB('0','0','{callback}','0','登录成功')")
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="不一致"):
        collect_djc_tickets(session, state, expected_uin="12345")  # type: ignore[arg-type]


def test_collect_djc_tickets_fails_fast_on_unknown_state() -> None:
    session, _ = _fake_session(poll="ptuiCB('2','0','','0','账号存在异常')")
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError) as excinfo:
        collect_djc_tickets(session, state)  # type: ignore[arg-type]
    message = str(excinfo.value)
    assert "扫码状态异常（2）" in message
    assert "账号存在异常" in message


def test_run_login_prints_tickets_without_writing_db(
    monkeypatch: object, tmp_path: object, capsys: object
) -> None:
    monkeypatch.chdir(tmp_path)  # type: ignore[attr-defined]
    callback = "https://connect.qq.com/#openid=abc123&access_token=token456&uin=903467977"
    session, _ = _fake_session(poll=f"ptuiCB('0','0','{callback}','0','登录成功')")

    import app.sessions.djc_mobile_qr as module

    original = module.build_session

    def fake_build_session(*args: object, **kwargs: object) -> SimpleNamespace:
        return session

    monkeypatch.setattr(module, "build_session", fake_build_session)  # type: ignore[attr-defined]
    try:
        assert run_login() == 0
    finally:
        monkeypatch.setattr(module, "build_session", original)  # type: ignore[attr-defined]
    output = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "openid = abc123" in output
    assert "access_token = token456" in output
