"""Lv2 道聚城每日签到活动单测（mock HTTP，不触网）。"""

from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.builtin.djc_daily_sign import (
    DjcDailySignActivity,
    _classify_error,
    _message_of,
)
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount


class FakeHttp:
    """记录请求序列的 HTTP 假实现。"""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = responses
        self.flow_ids: list[str] = []
        self.bodies: list[dict[str, str]] = []

    def get_json(self, url: str, **_: Any) -> dict[str, Any]:
        return self._responses.pop(0)

    def post_form(self, url: str, data: dict[str, str], **_: Any) -> dict[str, Any]:
        self.flow_ids.append(data["iFlowId"])
        self.bodies.append(dict(data))
        return self._responses.pop(0)


def _account() -> GameAccount:
    return GameAccount(id=1, name="大号", uin="o10001", platform="qq")


def _ctx(http: FakeHttp, *, qc: bool = True, skey: str = "@skey123") -> ActivityContext:
    return ActivityContext(
        account=_account(),
        uin="o10001",
        skey=skey,
        openid="OPENID1" if qc else "",
        access_token="TOKEN1" if qc else "",
        device_id="device-1",
        http=http,
    )


def _run(*responses: dict[str, Any]) -> tuple[Any, FakeHttp]:
    http = FakeHttp(list(responses))
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http))
    return result, http


# 常见响应片段
LOGIN_OK = {"ret": "0"}
SIGN_OK = {"ret": "0", "flowRet": {"sMsg": ""}}
QUERY_OK = {"ret": "0", "modRet": {"jData": {"monthNum": "3"}}}
NOT_ENOUGH = {"ret": "1", "flowRet": {"sMsg": "签到次数不够，请多多签到哦~"}}
ALREADY_SIGNED = {"ret": "1", "flowRet": {"sMsg": "今日已签到~"}}
ALREADY_TAKEN = {"ret": "1", "flowRet": {"sMsg": "该奖励已领取过哦~"}}
LOGIN_INVALID = {"ret": "-990301", "flowRet": {"sMsg": "请先登录"}}

SIGN_FLOW = "96939"
POINT_FLOW = "324410"
QUERY_FLOW = "321961"
FIRST_CUMULATIVE_FLOW = "322021"


def test_missing_skey_returns_not_eligible() -> None:
    """签到走 uin/skey 头，不再需要 QC 凭证；缺 skey 才短路。"""
    http = FakeHttp([])
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http, skey=""))
    assert result.success is False
    assert result.category == ErrorKind.NOT_ELIGIBLE.value
    assert "skey" in result.message


def test_no_qc_credentials_still_runs() -> None:
    """回归：无 QC 凭证时仍用 skey 头执行签到流程。"""
    http = FakeHttp([LOGIN_OK, SIGN_OK, SIGN_OK, QUERY_OK, NOT_ENOUGH])
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http, qc=False))
    assert result.success is True
    assert http.flow_ids[0] == SIGN_FLOW


def test_sign_full_flow_success() -> None:
    result, http = _run(LOGIN_OK, SIGN_OK, SIGN_OK, QUERY_OK, NOT_ENOUGH)
    assert result.success is True
    assert result.details == [
        "已上报 app 登录事件",
        "已签到",
        "已领取签到聚豆",
        "本月累计签到 3 天",
        "累计 3 天领取 5 聚豆：签到次数不够，请多多签到哦~",
    ]
    # 第一个累计档位返回“次数不够”后应停止尝试
    assert http.flow_ids == [SIGN_FLOW, POINT_FLOW, QUERY_FLOW, FIRST_CUMULATIVE_FLOW]


def test_already_signed_is_done_not_failed() -> None:
    result, _ = _run(LOGIN_OK, ALREADY_SIGNED, SIGN_OK, QUERY_OK, ALREADY_TAKEN, NOT_ENOUGH)
    assert result.success is True
    assert any("已签到" in d for d in result.details)
    assert any("已领取过" in d for d in result.details)


def test_login_invalid_raises_classified_error() -> None:
    http = FakeHttp([LOGIN_OK, LOGIN_INVALID])
    activity = DjcDailySignActivity()
    with pytest.raises(ActivityError) as exc_info:
        activity.run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.LOGIN_INVALID


def test_month_comes_from_context_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    """签到按自然月查询：month 必须取业务时区，而不是写死 UTC。"""
    monkeypatch.setattr(
        "app.activities.builtin.djc_daily_sign.local_month", lambda tz: f"M-{tz}"
    )
    result, http = _run(LOGIN_OK, SIGN_OK, SIGN_OK, QUERY_OK, NOT_ENOUGH)
    assert result.success is True
    # FakeHttp 的 post_form 只记签到类请求，第一个即每日签到
    assert http.bodies[0]["month"] == "M-Asia/Shanghai"


# 线上真实响应：QC 登录态过期时 flowRet 只会返回泛化文案，真实原因在 modRet
QC_EXPIRED = {
    "ret": "88888",
    "flowRet": {
        "iRet": "0",
        "sMsg": "系统繁忙,请稍后再试",
        "sLogSerialNum": "AMS-DJ-0920142250-zZ0J7H-11117-321961",
    },
    "modRet": {
        "iRet": "88888",
        "sMsg": (
            "您的登录信息已失效，请在app内点击“全局设置”-\"退出当前账号\"，"
            "并重新登录qq账号后重试"
        ),
        "jData": {"ret": "88888", "msg": "系统繁忙,请稍后再试"},
    },
}


def test_message_prefers_modret_real_reason() -> None:
    """flowRet 的「系统繁忙」不能盖住 modRet 里的真实原因。"""
    msg = _message_of(QC_EXPIRED)
    assert "登录信息已失效" in msg
    assert "系统繁忙" not in msg


def test_qc_expired_classified_as_login_invalid() -> None:
    assert _classify_error(QC_EXPIRED) == ErrorKind.LOGIN_INVALID


def test_message_falls_back_when_modret_missing() -> None:
    assert _message_of({"ret": "1", "flowRet": {"sMsg": "签到次数不够"}}) == "签到次数不够"
    assert _message_of({"msg": "顶层消息"}) == "顶层消息"


TOO_MANY = {"ret": "-1", "flowRet": {"sMsg": "目前访问人数过多！请稍后再试！谢谢！"}}


def test_too_many_is_definite_failure_not_risk_control() -> None:
    """官方说明：该文案是签名参数变更，不是风控或临时限流。"""
    assert _classify_error(TOO_MANY) == ErrorKind.SERVER


def test_too_many_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.activities.builtin import djc_daily_sign

    monkeypatch.setattr(djc_daily_sign.time, "sleep", lambda _: None)
    calls: list[int] = []

    def post() -> dict[str, Any]:
        calls.append(1)
        return TOO_MANY

    assert djc_daily_sign._post_with_busy_retry(post) == TOO_MANY
    assert len(calls) == 1


def test_too_many_surfaces_signature_hint() -> None:
    http = FakeHttp([LOGIN_OK, TOO_MANY])
    with pytest.raises(ActivityError) as exc_info:
        DjcDailySignActivity().run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.SERVER
    assert "签名" in str(exc_info.value)
    assert "换时间重试无效" in str(exc_info.value)


def test_qc_expired_surfaces_actionable_message() -> None:
    """登录态过期时，用户应看到「重新登录」而不是无意义的「系统繁忙」。"""
    http = FakeHttp([LOGIN_OK, QC_EXPIRED])
    with pytest.raises(ActivityError) as exc_info:
        DjcDailySignActivity().run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.LOGIN_INVALID
    assert "登录信息已失效" in str(exc_info.value)
    assert "重新登录" in str(exc_info.value)
    assert exc_info.value.details == ["已上报 app 登录事件"]
