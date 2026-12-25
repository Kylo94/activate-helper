"""START 云游戏 ``start_token`` 获取协议层的离线测试（不触网、不启动浏览器）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from app.sessions import start_login as sl
from app.sessions.qq_http_qr import EXPIRED, SUCCESS, QrLoginError, QrState


class _Cookies:
    """最小 Cookie 容器：支持 get / get_dict / 迭代（模拟 requests CookieJar）。"""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self._values = dict(values or {})
        self.set_items: list[dict[str, str]] = []

    def get(self, name: str, default: Any = None) -> Any:
        return self._values.get(name, default)

    def get_dict(self) -> dict[str, str]:
        return dict(self._values)

    def __iter__(self) -> Any:
        for name, value in self._values.items():
            yield SimpleNamespace(name=name, value=value)


class _FakeSession:
    def __init__(
        self,
        *,
        cookies: dict[str, str] | None = None,
        get_responses: list[Any] | None = None,
        post_responses: list[Any] | None = None,
    ) -> None:
        self.cookies = _Cookies(cookies)
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.get_calls: list[str] = []
        self.post_calls: list[dict[str, Any]] = []
        self.closed = False

    def get(self, url: str, **kwargs: Any) -> Any:
        self.get_calls.append(url)
        if self.get_responses:
            return self.get_responses.pop(0)
        return SimpleNamespace(
            status_code=200,
            url=url,
            headers={},
            history=[],
            text="",
            content=b"",
        )

    def post(self, url: str, **kwargs: Any) -> Any:
        self.post_calls.append({"url": url, **kwargs})
        if self.post_responses:
            return self.post_responses.pop(0)
        return SimpleNamespace(status_code=200, url=url, headers={}, history=[], text="")

    def close(self) -> None:
        self.closed = True


def _response(
    *,
    url: str = "",
    text: str = "",
    headers: dict[str, str] | None = None,
    history: list[Any] | None = None,
) -> Any:
    return SimpleNamespace(
        status_code=200,
        url=url,
        text=text,
        headers=headers or {},
        history=history or [],
        content=b"",
    )


def _state() -> QrState:
    return QrState(
        qrsig="qrsig-value",
        ptqrtoken=123456,
        openlogin_data="",
        png=b"\x89PNG\r\n\x1a\n",
        cookies={},
    )


# ---------- URL / 参数 / 解析 ----------


def test_build_urls_carry_start_oauth_params() -> None:
    xlogin = urlparse(sl.build_xlogin_url())
    assert xlogin.netloc == "xui.ptlogin2.qq.com"
    assert xlogin.path == "/cgi-bin/xlogin"
    xq = parse_qs(xlogin.query)
    assert xq["appid"] == ["716027609"]
    assert xq["daid"] == ["383"]
    assert xq["pt_3rd_aid"] == ["101504368"]
    assert xq["s_url"] == ["https://graph.qq.com/oauth2.0/login_jump"]

    qrshow = urlparse(sl.build_qrshow_url())
    assert qrshow.netloc == "xui.ptlogin2.qq.com"
    assert qrshow.path == "/ssl/ptqrshow"
    qq = parse_qs(qrshow.query)
    assert qq["appid"] == ["716027609"]
    assert qq["daid"] == ["383"]
    assert qq["pt_3rd_aid"] == ["101504368"]
    assert qq["l"] == ["M"]
    assert qq["u1"] == ["https://graph.qq.com/oauth2.0/login_jump"]

    show = urlparse(sl.build_graph_show_url())
    assert show.netloc == "graph.qq.com"
    sq = parse_qs(show.query)
    assert sq["client_id"] == ["101504368"]
    assert sq["response_type"] == ["code"]
    assert sq["scope"] == ["all"]
    assert sq["redirect_uri"] == ["https://my.start.qq.com/qqlogin/callback-code-v1.html"]
    assert sq["state"] == ["start_login"]

    payload = sl.build_poll_payload(_state(), login_sig="SIG")
    assert payload["ptqrtoken"] == "123456"
    assert payload["u1"] == sl.S_URL
    assert payload["aid"] == sl.APPID
    assert payload["daid"] == sl.DAID
    assert payload["pt_3rd_aid"] == sl.PT_3RD_AID
    assert payload["pt_uistyle"] == "40"
    assert payload["js_ver"] == sl.JSVER
    assert payload["pt_js_version"] == sl.PT_JS_VERSION
    assert payload["login_sig"] == "SIG"
    assert payload["action"].startswith("0-0-")
    assert len(payload["o1vId"]) == 32


def test_parse_graph_page_reads_login_state_and_api_ids() -> None:
    html = (
        "<script>Q.isNeedLogin = false; Q.isNeedLogin = true;</script>"
        '<input name="api_choose" value="1010" type="checkbox" checked disabled />'
        "<input name='api_choose' value='2002' checked>"
        "<input name='api_choose' value='3003'>"
    )
    need_login, ids = sl._parse_graph_page(html)
    assert need_login is True
    assert ids == ["1010", "2002"]
    assert sl._parse_graph_page("<script>Q.isNeedLogin = false;</script>") == (False, [])
    assert sl._parse_graph_page("") == (True, [])


def test_g_tk_matches_graph_algorithm() -> None:
    assert sl.g_tk("") == 5381
    assert sl.g_tk("@abc123") == 733459617
    assert sl.g_tk("p_skey") == 337168208


def test_code_from_url_only_accepts_start_callback() -> None:
    assert (
        sl.code_from_url(
            "https://my.start.qq.com/qqlogin/callback-code-v1.html?code=ABC123&state=x"
        )
        == "ABC123"
    )
    assert (
        sl.code_from_url(
            "https://my.start.qq.com/qqlogin/callback-code-v1.html?redirect_uri=x&code=Z%2B9"
        )
        == "Z+9"
    )
    # jump URL / 其他域上的 code 不是 START 的 OAuth code，不能被误取
    assert sl.code_from_url("https://graph.qq.com/oauth2.0/login_jump?code=NOT_OURS") == ""
    assert sl.code_from_url("") == ""


def test_code_from_response_reads_url_history_and_callback_json() -> None:
    direct = _response(url="https://my.start.qq.com/qqlogin/callback-code-v1.html?code=DIRECT")
    assert sl._code_from_response(direct) == "DIRECT"

    history = [
        SimpleNamespace(
            url="https://graph.qq.com/oauth2.0/authorize",
            headers={"Location": "https://my.start.qq.com/qqlogin/callback-code-v1.html?code=HOP"},
        )
    ]
    forwarded = _response(url="https://graph.qq.com/oauth2.0/authorize", history=history)
    assert sl._code_from_response(forwarded) == "HOP"

    html = _response(
        text=(
            "<script>parent.FormSender._pool['x'].onSuccess("
            '{"ret":0,"callback":"https://my.start.qq.com/qqlogin/callback-code-v1.html?code=JSON9"}'
            ")</script>"
        )
    )
    assert sl._code_from_response(html) == "JSON9"
    assert sl._code_from_response(_response(text="<html>nothing</html>")) == ""


# ---------- 纯 HTTP 扫码 / 换 token ----------


def test_start_qr_requires_qrsig_and_png() -> None:
    ok = _FakeSession(
        cookies={"qrsig": "qrsig-value"},
        get_responses=[
            _response(),
            SimpleNamespace(status_code=200, content=b"\x89PNG\r\n\x1a\n"),
        ],
    )
    state = sl.start_qr(ok)
    assert state.qrsig == "qrsig-value"
    assert state.png.startswith(b"\x89PNG")
    assert len(ok.get_calls) == 2
    assert "xlogin" in ok.get_calls[0]
    assert "ptqrshow" in ok.get_calls[1]

    no_sig = _FakeSession(
        get_responses=[
            _response(),
            SimpleNamespace(status_code=200, content=b"\x89PNG"),
        ]
    )
    with pytest.raises(QrLoginError, match="未拿到 qrsig"):
        sl.start_qr(no_sig)

    not_png = _FakeSession(
        cookies={"qrsig": "abc"},
        get_responses=[
            _response(),
            SimpleNamespace(status_code=200, content=b"<html>"),
        ],
    )
    with pytest.raises(QrLoginError, match="PNG"):
        sl.start_qr(not_png)


def test_poll_once_parses_ptui_cb() -> None:
    session = _FakeSession(
        get_responses=[
            SimpleNamespace(text="ptuiCB('66','0','','','')"),
            SimpleNamespace(
                text="ptuiCB('0','0','https://graph.qq.com/oauth2.0/login_jump?x=1','','')"
            ),
        ]
    )
    assert sl.poll_once(session, _state()) == ("66", "")
    code, url = sl.poll_once(session, _state())
    assert code == SUCCESS and "login_jump" in url


def test_fetch_web_header_requires_signature_and_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ok = _FakeSession(
        post_responses=[
            SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "code": 0,
                    "data": {
                        "header_sign": "SIGN",
                        "client_version": "0.10.800.2001012",
                        "device_type": "0",
                    },
                },
            )
        ]
    )
    header = sl.fetch_web_header(ok, device_id="dev1")
    assert header == {
        "header_sign": "SIGN",
        "client_version": "0.10.800.2001012",
        "device_type": "0",
    }
    call = ok.post_calls[0]
    assert call["url"] == sl.WEB_HEADER_URL
    assert call["params"] == {"version_build_number": sl.WEB_BUILD_NUMBER}
    assert call["json"]["start-device-id"] == "dev1"

    failed = _FakeSession(
        post_responses=[
            SimpleNamespace(
                status_code=200,
                json=lambda: {"code": 1001, "message": "bad header"},
            )
        ]
    )
    with pytest.raises(QrLoginError, match="获取 START 客户端签名失败：1001 bad header"):
        sl.fetch_web_header(failed, device_id="dev1")

    broken = _FakeSession(
        post_responses=[
            SimpleNamespace(
                status_code=502,
                text="<html>bad gateway</html>",
                json=lambda: (_ for _ in ()).throw(ValueError("no json")),
            )
        ]
    )
    with pytest.raises(QrLoginError, match="客户端签名异常（HTTP 502）"):
        sl.fetch_web_header(broken, device_id="dev1")


def test_exchange_start_token_success_uin_and_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sl,
        "fetch_web_header",
        lambda _session, **_kw: {
            "header_sign": "SIGN",
            "client_version": "0.10.800.2001012",
            "device_type": "0",
        },
    )
    session = _FakeSession(
        cookies={"uin": "o00903467977", "skey": "@abc"},
        post_responses=[
            SimpleNamespace(
                status_code=200,
                json=lambda: {"code": 0, "start_token": "TOKEN_1", "data": {}},
            ),
            SimpleNamespace(
                status_code=200,
                json=lambda: {"code": 0, "data": {"start_token": "TOKEN_2"}},
            ),
        ],
    )
    token = sl.exchange_start_token(session, "OAUTH_CODE")
    assert token.start_token == "TOKEN_1"
    assert token.uin == "o00903467977"
    call = session.post_calls[0]
    assert call["url"] == sl.START_OAUTH2_URL
    assert call["params"]["platform"] == "1"
    assert call["params"]["login_mode"] == "0"
    assert call["params"]["client_version"] == "0.10.800.2001012"
    assert call["params"]["device_type"] == "0"
    assert call["params"]["pay_channel"] == "web_cloudgame"
    assert call["json"] == {"appid": sl.START_APPID, "code": "OAUTH_CODE"}
    assert call["headers"]["Origin"] == "https://my.start.qq.com"
    assert call["headers"]["start-client-header"] == "SIGN"

    second = sl.exchange_start_token(session, "OAUTH_CODE_2")
    assert second.start_token == "TOKEN_2"

    rejected = _FakeSession(
        post_responses=[
            SimpleNamespace(
                status_code=200,
                json=lambda: {"code": 13101, "message": "qqtoken error", "data": {}},
            )
        ]
    )
    with pytest.raises(QrLoginError, match="START 登录失败：13101 qqtoken error"):
        sl.exchange_start_token(rejected, "BAD")

    broken = _FakeSession(
        post_responses=[
            SimpleNamespace(
                status_code=502,
                text="<html>bad gateway</html>",
                json=lambda: (_ for _ in ()).throw(ValueError("no json")),
            )
        ]
    )
    with pytest.raises(QrLoginError, match="返回异常（HTTP 502）"):
        sl.exchange_start_token(broken, "BAD")


def test_post_authorize_builds_form_and_extracts_code() -> None:
    session = _FakeSession(
        cookies={"p_skey": "p_skey"},
        post_responses=[
            _response(
                text=(
                    '<script>parent.FormSender._pool["x"].onSuccess('
                    '{"ret":0,"callback":"https://my.start.qq.com/qqlogin/'
                    'callback-code-v1.html?code=AUTH_CODE"})</script>'
                ),
                headers={"Content-Type": "text/html"},
            )
        ],
    )
    code = sl.post_authorize(session)
    assert code == "AUTH_CODE"
    call = session.post_calls[0]
    assert call["url"] == sl.GRAPH_AUTHORIZE_URL
    form = call["data"]
    assert form["response_type"] == "code"
    assert form["client_id"] == sl.START_APPID
    assert form["redirect_uri"] == sl.CALLBACK_URL
    assert form["scope"] == "all"
    assert form["state"] == sl.OAUTH_STATE
    assert form["from_ptlogin"] == "1"
    assert form["src"] == "1"
    assert form["update_auth"] == "0"
    assert form["openapi"] == "1010"
    assert form["g_tk"] == str(sl.g_tk("p_skey"))
    assert form["auth_time"].isdigit()
    assert form["ui"]

    failed = _FakeSession(
        cookies={"p_skey": "p_skey"},
        post_responses=[_response(text='<script>onSuccess({"ret":1,"msg":"拒绝授权"})</script>')],
    )
    with pytest.raises(QrLoginError, match="START 授权确认失败"):
        sl.post_authorize(failed)

    blocked = _FakeSession(
        cookies={"p_skey": "p_skey"},
        post_responses=[
            _response(
                url=(
                    "https://graph.qq.com/oauth2.0/show?which=error&display=pc&"
                    "error=100070&client_id=101504368"
                ),
                text="<html>error</html>",
            )
            for _ in range(4)
        ],
    )
    with pytest.raises(QrLoginError, match="100070"):
        sl.post_authorize(blocked)


def test_post_authorize_uses_selected_api_ids_and_retries_update_auth() -> None:
    page_html = (
        "<script>Q.isNeedLogin = false;</script>"
        '<input name="api_choose" value="1010" checked disabled />'
    )
    session = _FakeSession(
        cookies={"p_skey": "p_skey"},
        post_responses=[
            _response(url="https://graph.qq.com/oauth2.0/show?which=Login", text="<html>"),
            _response(
                text=(
                    '{"ret":0,"callback":"https://my.start.qq.com/qqlogin/'
                    'callback-code-v1.html?code=RETRY_CODE"}'
                )
            ),
        ],
    )
    assert sl.post_authorize(session, page_html=page_html) == "RETRY_CODE"
    assert [call["data"]["update_auth"] for call in session.post_calls] == ["0", "1"]
    assert all(call["data"]["openapi"] == "1010" for call in session.post_calls)


def test_fetch_oauth_code_handles_callback_and_authorize_post() -> None:
    direct = _FakeSession(
        get_responses=[
            _response(url="https://my.start.qq.com/qqlogin/callback-code-v1.html?code=DIRECT_CODE")
        ]
    )
    assert sl.fetch_oauth_code(direct, "https://graph.qq.com/oauth2.0/login_jump?x=1") == (
        "DIRECT_CODE"
    )
    assert direct.post_calls == []

    authorize_page = _FakeSession(
        get_responses=[_response(url="https://graph.qq.com/oauth2.0/login_jump")],
        post_responses=[
            _response(
                text=(
                    '{"ret":0,"callback":"https://my.start.qq.com/qqlogin/'
                    'callback-code-v1.html?code=FORM_CODE"}'
                )
            )
        ],
    )
    assert (
        sl.fetch_oauth_code(authorize_page, "https://graph.qq.com/oauth2.0/login_jump")
        == "FORM_CODE"
    )
    assert len(authorize_page.get_calls) == 1
    assert len(authorize_page.post_calls) == 1
    assert authorize_page.post_calls[0]["data"]["openapi"] == "1010"
    assert authorize_page.post_calls[0]["data"]["update_auth"] == "0"

    failed = _FakeSession(
        get_responses=[_response(url="https://graph.qq.com/oauth2.0/login_jump")],
        post_responses=[
            _response(text="<html>var Q={}; Q.isNeedLogin = true;</html>"),
            _response(text="<html>var Q={}; Q.isNeedLogin = true;</html>"),
            _response(text="<html>var Q={}; Q.isNeedLogin = true;</html>"),
            _response(text="<html>var Q={}; Q.isNeedLogin = true;</html>"),
        ],
    )
    with pytest.raises(QrLoginError, match="START 授权确认失败"):
        sl.fetch_oauth_code(failed, "https://graph.qq.com/oauth2.0/login_jump")
    assert len(failed.post_calls) == 4


def test_collect_start_token_http_full_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sl.time, "sleep", lambda _: None)
    progress: list[str] = []
    session = _FakeSession(cookies={"uin": "o12345"})
    polls = [
        ("66", ""),
        ("0", "https://graph.qq.com/oauth2.0/login_jump?x=1"),
    ]
    monkeypatch.setattr(sl, "poll_once", lambda _session, _state: polls.pop(0))
    seen_codes: list[str] = []

    def fake_fetch(_session: Any, jump_url: str, *, state: str = sl.OAUTH_STATE) -> str:
        seen_codes.append(jump_url)
        return "OAUTH_CODE"

    def fake_exchange(_session: Any, code: str) -> sl.StartToken:
        seen_codes.append(code)
        return sl.StartToken("TOKEN_OK", "o12345")

    monkeypatch.setattr(sl, "fetch_oauth_code", fake_fetch)
    monkeypatch.setattr(sl, "exchange_start_token", fake_exchange)

    token = sl.collect_start_token_http(
        session,
        _state(),
        timeout=5,
        expected_uin="12345",
        on_progress=progress.append,
    )
    assert token == sl.StartToken("TOKEN_OK", "o12345")
    assert seen_codes == ["https://graph.qq.com/oauth2.0/login_jump?x=1", "OAUTH_CODE"]
    assert any("扫码成功" in item for item in progress)

    # 扫码账号与目标账号不一致：报错且不写 token
    monkeypatch.setattr(sl, "poll_once", lambda _session, _state: ("0", "https://jump"))
    with pytest.raises(QrLoginError, match="不一致"):
        sl.collect_start_token_http(session, _state(), timeout=5, expected_uin="99999")

    # 二维码过期
    monkeypatch.setattr(sl, "poll_once", lambda _session, _state: (EXPIRED, "二维码已失效"))
    with pytest.raises(QrLoginError, match="已失效"):
        sl.collect_start_token_http(session, _state(), timeout=5)

    # 取消与超时
    with pytest.raises(QrLoginError, match="已取消"):
        sl.collect_start_token_http(session, _state(), timeout=5, is_stopped=lambda: True)
    with pytest.raises(QrLoginError, match="超时"):
        sl.collect_start_token_http(session, _state(), timeout=0)


# ---------- 会话对象 ----------


def test_start_qr_session_lifecycle() -> None:
    from app.ui import services

    session = services.StartQrSession(timeout=1)
    image, age = session.get_qr()
    assert image is None and age >= 0
    done, token, error = session.get_result()
    assert not done and token is None and error == ""
    session.stop()
    done, token, error = session.get_result()
    assert done is True and token is None and error == ""


def test_start_browser_qr_session_initial_state_and_stop() -> None:
    session = sl.StartBrowserQrSession(timeout=1, expected_uin="12345")
    image, _age = session.get_qr()
    assert image is None
    done, token, error = session.get_result()
    assert not done and token is None and error == ""
    session.stop()
    done, token, error = session.get_result()
    assert done is True and token is None and error == ""


def test_start_token_minimal_fields() -> None:
    token = sl.StartToken(start_token="T")
    assert token.uin == ""


def test_start_login_failure_is_qr_login_error_subclass() -> None:
    # 复用扫码错误类型，调用方按原有 QrLoginError 处理即可
    assert issubclass(QrLoginError, RuntimeError)


def test_do_start_token_import_checks_uin_and_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ui import services

    written: dict[str, str] = {}
    monkeypatch.setattr(services, "get_account", lambda _aid: SimpleNamespace(id=1, uin="o12345"))
    monkeypatch.setattr(
        services,
        "set_credential",
        lambda aid, key, value, settings: written.update({key: value, "_aid": str(aid)}),
    )
    settings = SimpleNamespace()
    value = services.do_start_token_import(1, sl.StartToken("TOKEN", "o12345"), settings)
    assert value == "TOKEN"
    assert written == {"start_token": "TOKEN", "_aid": "1"}

    with pytest.raises(QrLoginError, match="不一致"):
        services.do_start_token_import(1, sl.StartToken("TOKEN", "o99999"), settings)
    with pytest.raises(ValueError, match="有效的 START"):
        services.do_start_token_import(1, "  ", settings)


def test_accounts_page_start_row_offers_official_and_browser_login() -> None:
    from pathlib import Path

    from app.ui.pages import accounts_page

    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert '("QQ 官方登录", "qr_code_2", open_start_qr_dialog)' in src
    assert '("网页扫码登录", "language", open_start_browser_qr_dialog)' in src
    assert "def open_start_qr_dialog() -> None:" in src
    assert "def open_start_browser_qr_dialog() -> None:" in src
    assert "services.StartQrSession(" in src
    assert "StartBrowserQrSession(" in src
    assert "services.do_start_token_import(aid, token, settings)" in src
    assert 'elif key == "start":\n            open_start_qr_dialog()' in src
    # 保留手工导入入口（扫码弹窗内可切换到导入 Token）
    assert "def open_start_token_dialog() -> None:" in src
    assert "手工导入 Token" in src
