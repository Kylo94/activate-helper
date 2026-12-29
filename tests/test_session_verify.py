"""登录态验证测试（注入假 HTTP 客户端，不触网）。"""

from typing import Any

from app.http.client import HttpError
from app.models import LoginSession
from app.session_verify import (
    LOGIN_STATE_ORDER,
    STATUS_ABSENT,
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
    relogin_hint,
    verify_login_session,
)

Response = dict[str, Any]
QC_OK: Response = {"ret": 0, "msg": "ok"}
QC_EXPIRED: Response = {"ret": "-990301", "msg": "对不起，您的登录态无效！"}
QC_QC_FAILED: Response = {"ret": "-9908", "msg": "对不起，手Q互联登录态校验失败！"}
# AMS 探针真实响应：有效 skey → ret=0/MODULE OK；无效 skey → ret=101/请先登录
AMS_OK: Response = {"ret": "0", "flowRet": {"iRet": "0", "sMsg": "MODULE OK"}}
AMS_REJECTED: Response = {"ret": "101", "flowRet": {"iRet": "101", "sMsg": "非常抱歉，请先登录！"}}
LOGIN_EVENT: Response = {"ret": -50930, "msg": "nil"}
# 助手 /game/chatroles：有效返回角色列表；真实失效样本是 returnCode=0 但带 returnMsg
HELPER_OK: Response = {"returnCode": 0, "data": {"roles": [{"roleId": "r-1"}]}}
HELPER_EXPIRED: Response = {"returnCode": 0, "returnMsg": "登录态失效，请重新登录"}
HELPER_REJECTED: Response = {"returnCode": 1001, "returnMsg": "token 无效"}


class FakeHttp:
    """按 URL 关键字返回响应的假客户端；值为异常实例时抛出。"""

    def __init__(self, by_keyword: dict[str, Response | Exception]) -> None:
        self.by_keyword = by_keyword
        self.urls: list[str] = []
        self.cookies: list[str] = []
        self.post_data: list[dict[str, str]] = []

    def _reply(self, url: str, method: str) -> Any:
        self.urls.append(f"{method} {url}")
        for keyword, response in self.by_keyword.items():
            if keyword in url:
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"未配置的 URL: {url}")

    def get_json(self, url: str, **_: Any) -> Response:
        return self._reply(url, "GET")

    def get_text(self, url: str, **_: Any) -> str:
        return str(self._reply(url, "GET"))

    def post_json(self, url: str, **_: Any) -> Response:
        return self._reply(url, "POST")

    def post_form(self, url: str, data: dict[str, str], **_: Any) -> Response:
        self.post_data.append(data)
        return self._reply(url, "POST")

    def cookie_names(self) -> list[str]:
        return self.cookies

    def close(self) -> None:
        pass


def _session() -> LoginSession:
    return LoginSession(game_account_id=1, skey_enc="enc", device_id="a" * 64)


def _responses(**overrides: Response | Exception) -> dict[str, Response | Exception]:
    """默认全部成功；用例只覆盖关心的那一项。"""
    base: dict[str, Response | Exception] = {
        "app.bean.balance": QC_OK,
        "comm.ams.game.qq.com/ide/": AMS_OK,
    }
    base.update(overrides)
    return base


def _verify(**kwargs: Any) -> SessionCheckResult:
    params: dict[str, Any] = {
        "login_session": _session(),
        "uin": "o10001",
        "skey": "@skey",
        "openid": "openid-1",
        "access_token": "token-1",
        "http_client": FakeHttp(_responses()),
    }
    params.update(kwargs)
    return verify_login_session(**params)


def test_both_valid() -> None:
    session = _session()
    result = _verify(login_session=session)
    assert result.qc_status == STATUS_OK
    assert result.skey_status == STATUS_OK
    assert result.overall_ok is True
    # 结果写回会话，供页面展示
    assert session.status == STATUS_OK
    assert session.last_check_at is not None
    assert "道聚城：登录态有效" in (session.status_message or "")


def test_verify_does_not_call_login_event() -> None:
    """只读探测不再调用 app.login.user.first，避免改变服务端会话。"""
    http = FakeHttp(_responses())
    _verify(http_client=http)
    assert not any("app.login.user.first" in url for url in http.urls)
    assert len(http.urls) == 2  # 只调余额查询 + IDE 长期探测桩


def test_only_channels_inherits_baseline_without_extra_probes() -> None:
    """增量复检只探测指定渠道，其余渠道沿用 baseline，不发多余网络请求。"""
    baseline = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="旧道聚城结论",
        skey_status=STATUS_INVALID,
        skey_detail="旧主态结论",
        helper_status=STATUS_OK,
        helper_detail="旧助手结论",
        bbs_status=STATUS_OK,
        bbs_detail="旧论坛结论",
    )
    http = FakeHttp(_responses())
    result = _verify(
        http_client=http,
        only_channels=["skey"],
        baseline=baseline,
    )
    assert result.skey_status == STATUS_OK
    assert result.qc_status == STATUS_OK
    assert result.qc_detail == "旧道聚城结论"
    assert result.helper_status == STATUS_OK
    assert result.helper_detail == "旧助手结论"
    assert result.bbs_status == STATUS_OK
    assert result.bbs_detail == "旧论坛结论"
    assert len(http.urls) == 1
    assert "comm.ams.game.qq.com/ide/" in http.urls[0]


def test_skey_probe_uses_long_lived_ide_template() -> None:
    """skey 探测走长期 IDE 桩（414203/HL2qNl），预置 token 不查 desc。"""
    from app.activities.ide import (
        SKEY_PROBE_FLOW_ID,
        SKEY_PROBE_IDE_TOKEN,
        probe_skey,
    )

    http = FakeHttp({})
    http.post_form = lambda url, data, **kwargs: (  # type: ignore[method-assign]
        http.urls.append(f"POST {url}") or data
    )
    data = probe_skey(http, "o10001", "@skey", "a" * 64)
    assert data["iChartId"] == SKEY_PROBE_FLOW_ID == "414203"
    assert data["sIdeToken"] == SKEY_PROBE_IDE_TOKEN == "HL2qNl"
    assert data["e_code"] == "0" and data["g_code"] == "0"


def test_verify_uses_djc_skey_for_p_tk() -> None:
    """道域 skey 传入时用于 QC 余额查询的 p_tk（而非 QQ 域 skey）。"""
    http = FakeHttp(_responses())
    from app.http.tencent import calc_g_tk

    _verify(http_client=http, djc_skey="djc-skey", skey="qq-skey")
    balance_url = next(url for url in http.urls if "app.bean.balance" in url)
    assert f"p_tk={calc_g_tk('djc-skey')}" in balance_url
    assert f"p_tk={calc_g_tk('qq-skey')}" not in balance_url


def test_qc_expired_is_invalid_with_actionable_hint() -> None:
    session = _session()
    http = FakeHttp(_responses(**{"app.bean.balance": QC_EXPIRED}))
    result = _verify(login_session=session, http_client=http)
    assert result.qc_status == STATUS_INVALID
    assert "请重新登录道聚城后更新" in result.qc_detail
    assert session.status == STATUS_INVALID
    assert session.status_message is not None and "重新登录" in session.status_message


def test_qc_qc_login_failure_code_also_invalid() -> None:
    http = FakeHttp(_responses(**{"app.bean.balance": QC_QC_FAILED}))
    result = _verify(http_client=http)
    assert result.qc_status == STATUS_INVALID


def test_skey_rejected_is_invalid() -> None:
    http = FakeHttp(_responses(**{"comm.ams.game.qq.com/ide/": AMS_REJECTED}))
    result = _verify(http_client=http)
    assert result.skey_status == STATUS_INVALID
    # QQ 主态是可选登录态：单独失效不再判整体异常
    assert result.overall_ok is True


SKEY_PROBE_BIND_REQUIRED = {
    "ret": "99998",
    "iRet": 99998,
    "sMsg": "请刷新页面，先绑定大区！谢谢！",
}
ACI_PROBE_OK = "var query_role_result={retCode:0,msg:'ok',data:'result=0&msg='};"
ACI_PROBE_NOT_LOGIN = (
    "var query_role_result={retCode:-1001,msg:'查询失败或未登录，请稍后重试',data:''};"
)


def test_skey_probe_bind_required_falls_back_to_aci_ok() -> None:
    """探测桩要求绑定大区（99998）时，用 ACI 查角确认 skey 实际有效。"""
    http = FakeHttp(
        _responses(
            **{
                "comm.ams.game.qq.com/ide/": SKEY_PROBE_BIND_REQUIRED,
                "comm.aci.game.qq.com": ACI_PROBE_OK,
            }
        )
    )
    result = _verify(http_client=http)
    assert result.skey_status == STATUS_OK
    assert "ACI" in result.skey_detail
    assert any("comm.aci.game.qq.com" in url for url in http.urls)


def test_skey_probe_bind_required_falls_back_to_aci_invalid() -> None:
    """探测桩要求绑定大区且 ACI 查角提示未登录时，判定 skey 失效。"""
    http = FakeHttp(
        _responses(
            **{
                "comm.ams.game.qq.com/ide/": SKEY_PROBE_BIND_REQUIRED,
                "comm.aci.game.qq.com": ACI_PROBE_NOT_LOGIN,
            }
        )
    )
    result = _verify(http_client=http)
    assert result.skey_status == STATUS_INVALID
    assert "ACI" in result.skey_detail


def test_skey_probe_bind_required_with_aci_unknown_stays_unknown() -> None:
    """ACI 响应无法解析时保留「无法判定」，不误报失效。"""
    http = FakeHttp(
        _responses(
            **{
                "comm.ams.game.qq.com/ide/": SKEY_PROBE_BIND_REQUIRED,
                "comm.aci.game.qq.com": "unexpected",
            }
        )
    )
    result = _verify(http_client=http)
    assert result.skey_status == STATUS_UNKNOWN
    assert "99998" in result.skey_detail


def test_network_error_is_unknown_not_invalid() -> None:
    """网络异常不能判定为登录态失效，否则会误导用户重新导入。"""
    timeout = HttpError("连接超时")
    http = FakeHttp(
        _responses(
            **{
                "app.bean.balance": timeout,
                "comm.ams.game.qq.com/ide/": timeout,
            }
        )
    )
    session = _session()
    result = _verify(login_session=session, http_client=http)
    assert result.qc_status == STATUS_UNKNOWN
    assert result.skey_status == STATUS_UNKNOWN
    assert result.overall_ok is True
    assert session.status == STATUS_UNKNOWN
    assert "网络异常" in result.qc_detail


def test_unknown_ret_is_not_treated_as_invalid() -> None:
    """服务端 88888 这类泛化响应只报「未通过」，不武断判定失效。"""
    busy = {"ret": "88888", "msg": "系统繁忙,请稍后再试"}
    http = FakeHttp(_responses(**{"app.bean.balance": busy}))
    result = _verify(http_client=http)
    assert result.qc_status == STATUS_UNKNOWN
    assert "88888" in result.qc_detail


def test_missing_qc_credentials_reported_as_unknown() -> None:
    session = _session()
    result = _verify(login_session=session, openid="", access_token="")
    assert result.qc_status == STATUS_UNKNOWN
    assert "未导入" in result.qc_detail
    # 缺 QC 不影响 skey 侧结论
    assert result.skey_status == STATUS_OK


def test_missing_skey_reported_as_unknown() -> None:
    result = _verify(skey="")
    assert result.skey_status == STATUS_UNKNOWN
    assert "未导入" in result.skey_detail


def test_device_id_is_reused_and_persisted() -> None:
    session = _session()
    result = _verify(login_session=session)
    assert result.device_id == "a" * 64
    assert session.device_id == "a" * 64


def test_device_id_generated_when_absent() -> None:
    session = LoginSession(game_account_id=1, skey_enc="enc", device_id=None)
    result = _verify(login_session=session)
    assert result.device_id
    assert session.device_id == result.device_id


def test_progress_callback_reports_each_stage() -> None:
    """on_progress 应在探测 QC / skey / 汇总三个阶段各回调一次。"""
    stages: list[str] = []
    result = _verify(on_progress=stages.append)
    assert result.overall_ok is True
    assert len(stages) == 3
    assert "道聚城" in stages[0]
    assert "skey" in stages[1]
    assert "汇总" in stages[2]


def test_progress_callback_absent_is_noop() -> None:
    """不传 on_progress 时行为不变（CLI 路径）。"""
    assert _verify().overall_ok is True


def test_relogin_hint_skey_only() -> None:
    """仅 QQ 主态失效时默认不提示重登；只有明确需要主态的活动才提示。"""
    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="失效",
    )
    assert relogin_hint(result) == ""
    hint = relogin_hint(result, skey_required=True)
    assert "qr-login" in hint
    assert "小酱油" in hint
    assert "qc-login" not in hint


def test_relogin_hint_qc_only() -> None:
    """仅 QC 失效时只提示道聚城重导，不混入 QQ 重扫。"""
    result = SessionCheckResult(
        qc_status=STATUS_INVALID,
        qc_detail="失效",
        skey_status=STATUS_OK,
        skey_detail="有效",
    )
    hint = relogin_hint(result)
    assert "qc-login" in hint
    assert "qr-login" not in hint


def test_relogin_hint_both() -> None:
    """两侧都失效时默认只提示道聚城；需要主态的活动才追加主态提示。"""
    result = SessionCheckResult(
        qc_status=STATUS_INVALID,
        qc_detail="失效",
        skey_status=STATUS_INVALID,
        skey_detail="失效",
    )
    hint = relogin_hint(result)
    assert "qc-login" in hint
    assert "qr-login" not in hint
    required = relogin_hint(result, skey_required=True)
    assert "qc-login" in required and "qr-login" in required


def _verify_helper(responses: dict[str, Response | Exception], **kwargs: Any) -> SessionCheckResult:
    return _verify(
        http_client=FakeHttp(responses),
        helper_user_id="u-1",
        helper_token="tk-1",
        **kwargs,
    )


def test_helper_valid_is_reported_separately() -> None:
    """助手票据通过角色查询验证，结论单独出现在汇总里。"""
    result = _verify_helper(_responses(**{"game/chatroles": HELPER_OK}))
    assert result.helper_status == STATUS_OK
    assert "1 个角色" in result.helper_detail
    assert result.overall_ok is True
    assert "助手：登录态有效" in result.summary()


def test_helper_expired_with_zero_return_code_is_invalid() -> None:
    """真实失效样本：returnCode=0 但 returnMsg 明确说登录态失效。"""
    result = _verify_helper(_responses(**{"game/chatroles": HELPER_EXPIRED}))
    assert result.helper_status == STATUS_INVALID
    assert result.overall_ok is False
    hint = relogin_hint(result)
    assert "助手凭证" in hint and "扫码" in hint
    assert "qr-login" not in hint  # 不能误导用户去重扫 QQ


def test_helper_nonzero_return_code_is_invalid() -> None:
    result = _verify_helper(_responses(**{"game/chatroles": HELPER_REJECTED}))
    assert result.helper_status == STATUS_INVALID


def test_helper_missing_credentials_is_unknown() -> None:
    """未导入助手三件套时只标 unknown，不影响其他两侧结论。"""
    result = _verify()
    assert result.helper_status == STATUS_UNKNOWN
    assert "未导入" in result.helper_detail
    assert result.overall_ok is True


def test_helper_network_error_is_unknown() -> None:
    result = _verify_helper(
        _responses(**{"game/chatroles": HttpError("连接超时")})
    )
    assert result.helper_status == STATUS_UNKNOWN
    assert "网络异常" in result.helper_detail


def test_helper_probe_sends_token_and_game_id() -> None:
    """探测必须带 userId/token 与端游 gameId，且是只读角色查询。"""
    http = FakeHttp(_responses(**{"game/chatroles": HELPER_OK}))
    _verify(http_client=http, helper_user_id="u-1", helper_token="tk-1")
    assert any("game/chatroles" in url for url in http.urls)
    sent = next(d for d in http.post_data if d.get("gameId") == "10014")
    assert sent["userId"] == "u-1" and sent["token"] == "tk-1"


def test_unlogged_optional_channels_are_absent_and_not_probed() -> None:
    """未登录过的渠道（论坛/心悦/COLG/云游戏）不探测，直接记未登录。"""
    http = FakeHttp(_responses())
    result = _verify(http_client=http)
    assert result.skey_status == STATUS_OK and result.qc_status == STATUS_OK
    for key in ("xinyue", "colg", "bbs", "start"):
        assert result.status_for(key) == STATUS_ABSENT
    # 只发了道聚城余额查询与 skey 探测桩，未请求论坛/心悦/START
    assert len(http.urls) == 2
    assert all(
        "gamebbs" not in url and "colg" not in url and "start" not in url
        for url in http.urls
    )


def test_logged_in_optional_channels_are_probed() -> None:
    """已登录过的心悦/论坛/COLG/云游戏参与整体检测，分别给出绿/红结论。"""
    http = FakeHttp(
        _responses(
            **{
                "dnf.gamebbs.qq.com": "<a href='member.php?mod=logging&action=logout'>退出</a>",
                "my.start.qq.com": {"code": 0, "data": {"iRet": 0}},
            }
        )
    )
    colg_calls: list[str] = []

    def fake_colg(cookie: str) -> tuple[bool | None, str]:
        colg_calls.append(cookie)
        return False, ""

    result = _verify(
        http_client=http,
        xy_openid="openid-1",
        xy_token="token-1",
        bbs_cookie="bbs_auth=ok",
        colg_cookie="colg_auth=old",
        start_token="start-token-1",
        colg_probe=fake_colg,
    )
    assert result.status_for("xinyue") == STATUS_OK  # 与道聚城共用票据
    assert result.status_for("bbs") == STATUS_OK
    assert result.status_for("colg") == STATUS_INVALID
    assert result.status_for("start") == STATUS_OK
    assert result.overall_ok is False
    assert "COLG" in relogin_hint(result)
    assert colg_calls == ["colg_auth=old"]
    assert all("colg" not in url for url in http.urls)  # COLG 走浏览器探测，不发纯 HTTP
    assert all(key in LOGIN_STATE_ORDER for key in ("xinyue", "colg", "bbs", "start"))


def test_colg_probe_success_and_unknown_reasons() -> None:
    """COLG 浏览器探测：已登录为绿，无法判定保留原因且不判失效。"""
    ok = _verify(colg_cookie="colg_auth=ok", colg_probe=lambda _c: (True, ""))
    assert ok.status_for("colg") == STATUS_OK
    unknown = _verify(
        colg_cookie="colg_auth=ok", colg_probe=lambda _c: (None, "无法判定（缺少浏览器内核）")
    )
    assert unknown.status_for("colg") == STATUS_UNKNOWN
    assert "浏览器内核" in unknown.detail_for("colg")
    assert unknown.overall_ok is True


def test_colg_probe_exception_is_unknown_not_invalid() -> None:
    def boom(_cookie: str) -> tuple[bool | None, str]:
        raise RuntimeError("浏览器启动失败")

    result = _verify(colg_cookie="colg_auth=ok", colg_probe=boom)
    assert result.status_for("colg") == STATUS_UNKNOWN
    assert "RuntimeError" in result.detail_for("colg")


def test_optional_channel_network_error_is_unknown_not_invalid() -> None:
    http = FakeHttp(
        _responses(
            **{
                "dnf.gamebbs.qq.com": HttpError("连接超时"),
                "my.start.qq.com": {"code": 22001, "message": "登录态已失效"},
            }
        )
    )
    result = _verify(
        http_client=http,
        bbs_cookie="bbs_auth=1",
        start_token="bad-token",
    )
    assert result.status_for("bbs") == STATUS_UNKNOWN
    assert result.status_for("start") == STATUS_INVALID
    assert result.status_for("colg") == STATUS_ABSENT
