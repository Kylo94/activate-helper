"""QQ 主态纯 HTTP 扫码实验的协议层测试（全部离线，不发真实请求）。"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions.qq_http_qr import QrState, hash33
from app.sessions.qq_main_qr import (
    APPID,
    DAID,
    KEY_COOKIES,
    PT_UISTYLE,
    S_URL,
    QrLoginError,
    build_main_session,
    build_poll_payload,
    build_qrshow_url,
    check_main_uin_matches,
    collect_main_cookies,
    extract_uin,
    poll_once_main,
    start_main_qr,
)


def test_build_qrshow_url_uses_main_appid() -> None:
    url = build_qrshow_url()
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert parsed.path.endswith("/ptqrshow")
    assert params["appid"] == [APPID] == ["21000127"]
    assert params["daid"] == [DAID] == ["8"]
    assert params["pt_uistyle"] == [PT_UISTYLE] == ["34"]
    assert "pt_3rd_aid" not in params


def test_build_main_session_uses_desktop_ua() -> None:
    session = build_main_session()
    assert "Chrome" in session.headers["User-Agent"]
    assert session.trust_env is False
    session.close()


def _fake_session(*, png: bytes = b"\x89PNG\r\nfake") -> tuple[SimpleNamespace, list[str]]:
    calls: list[str] = []

    def fake_get(url: str, timeout: int, **_: object) -> SimpleNamespace:
        calls.append(url)
        if "ptqrshow" in url:
            return SimpleNamespace(content=png, status_code=200)
        return SimpleNamespace(text="ok")

    cookie = SimpleNamespace(get=lambda name: "sig-value" if name == "qrsig" else None)
    cookie.get_dict = lambda: {"qrsig": "sig-value"}  # type: ignore[attr-defined]
    session = SimpleNamespace(get=fake_get, cookies=cookie, headers={})
    return session, calls


def test_start_main_qr_returns_state() -> None:
    session, calls = _fake_session()
    state = start_main_qr(session)  # type: ignore[arg-type]
    assert state.qrsig == "sig-value"
    assert state.ptqrtoken == hash33("sig-value")
    assert state.png.startswith(b"\x89PNG")
    assert len(calls) == 2
    assert "xlogin" in calls[0] and "ptqrshow" in calls[1]


def test_start_main_qr_rejects_non_png() -> None:
    session, _ = _fake_session(png=b"<html>blocked</html>")
    with pytest.raises(QrLoginError, match="PNG"):
        start_main_qr(session)  # type: ignore[arg-type]


def test_build_poll_payload_omits_oauth_fields() -> None:
    state = QrState(qrsig="sig", ptqrtoken=42, openlogin_data="", png=b"")
    params = build_poll_payload(state)
    assert params["aid"] == APPID
    assert params["u1"] == S_URL
    assert params["ptqrtoken"] == "42"
    assert "pt_3rd_aid" not in params
    assert "pt_openlogin_data" not in params


def test_poll_once_main_calls_ptqrlogin() -> None:
    calls: list[str] = []
    session = SimpleNamespace(
        get=lambda url, timeout: (
            calls.append(url) or SimpleNamespace(text="ptuiCB('66','0','','0','未扫码')")
        )
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    assert poll_once_main(session, state)[0] == "66"  # type: ignore[arg-type]
    assert calls and "ptqrlogin" in calls[0]


def test_collect_main_cookies_follows_jump_url() -> None:
    calls: list[str] = []
    jump = "https://xui.ptlogin2.qq.com/cgi-bin/jump?ticket=abc"

    def fake_get(url: str, timeout: int, **kwargs: object) -> SimpleNamespace:
        calls.append(url)
        if "ptqrlogin" in url:
            return SimpleNamespace(text=f"ptuiCB('0','0','{jump}','0','登录成功')")
        return SimpleNamespace(text="ok")

    cookie = SimpleNamespace(
        get_dict=lambda: {"uin": "o12345", "skey": "@abc", "qrsig": "sig"}
    )
    session = SimpleNamespace(get=fake_get, cookies=cookie)
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    progress: list[str] = []
    cookies = collect_main_cookies(session, state, on_progress=progress.append)  # type: ignore[arg-type]
    assert cookies["skey"] == "@abc"
    assert calls[-1] == jump
    assert any("回调" in msg for msg in progress)


def test_collect_main_cookies_rejects_success_without_jump_url() -> None:
    session = SimpleNamespace(
        get=lambda url, timeout, **kwargs: SimpleNamespace(
            text="ptuiCB('0','0','','0','登录成功')"
        )
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="jump URL"):
        collect_main_cookies(session, state)  # type: ignore[arg-type]


def test_collect_main_cookies_stops_on_cancel() -> None:
    session = SimpleNamespace(
        get=lambda url, timeout, **kwargs: SimpleNamespace(text="ptuiCB('66','0','','0','未扫码')")
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="取消"):
        collect_main_cookies(session, state, is_stopped=lambda: True)  # type: ignore[arg-type]


def test_key_cookies_cover_main_login_state() -> None:
    assert "uin" in KEY_COOKIES
    assert "skey" in KEY_COOKIES
    assert "p_skey" in KEY_COOKIES


def test_check_main_uin_matches_ignores_prefix_and_leading_zeros() -> None:
    check_main_uin_matches({"uin": "o0903467977"}, "903467977")  # 不抛异常即通过
    check_main_uin_matches({"p_uin": "o903467977"}, "o0903467977")


def test_check_main_uin_matches_rejects_wrong_account() -> None:
    with pytest.raises(QrLoginError, match="不一致"):
        check_main_uin_matches({"uin": "o999"}, "12345")


def test_check_main_uin_matches_skips_when_missing() -> None:
    check_main_uin_matches({}, "12345")
    check_main_uin_matches({"uin": "o12345"}, "")


def test_extract_uin_prefers_uin_then_p_uin() -> None:
    assert extract_uin({"uin": "o12345", "p_uin": "o999"}) == "o12345"
    assert extract_uin({"p_uin": "o999"}) == "o999"


def test_extract_uin_raises_when_missing() -> None:
    with pytest.raises(QrLoginError, match="未获取到 uin"):
        extract_uin({})


def test_collect_main_cookies_rejects_wrong_account() -> None:
    def fake_get(url: str, timeout: int, **kwargs: object) -> SimpleNamespace:
        if "ptqrlogin" in url:
            return SimpleNamespace(
                text="ptuiCB('0','0','https://xui.ptlogin2.qq.com/cgi-bin/jump','0','成功')"
            )
        return SimpleNamespace(text="ok")

    cookie = SimpleNamespace(get_dict=lambda: {"uin": "o999", "skey": "@abc"})
    session = SimpleNamespace(get=fake_get, cookies=cookie)
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError, match="不一致"):
        collect_main_cookies(session, state, expected_uin="12345")  # type: ignore[arg-type]


def test_collect_main_cookies_fails_fast_on_unknown_state() -> None:
    session = SimpleNamespace(
        get=lambda url, timeout, **kwargs: SimpleNamespace(
            text="ptuiCB('2','0','','0','账号存在异常')"
        )
    )
    state = QrState(qrsig="sig", ptqrtoken=1, openlogin_data="", png=b"")
    with pytest.raises(QrLoginError) as excinfo:
        collect_main_cookies(session, state)  # type: ignore[arg-type]
    message = str(excinfo.value)
    assert "扫码状态异常（2）" in message
    assert "账号存在异常" in message
