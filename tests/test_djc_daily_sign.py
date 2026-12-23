"""Lv2 道聚城每日签到活动单测（mock HTTP，不触网）。"""

from typing import Any, cast
from urllib.parse import parse_qs, urlparse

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
        self.urls: list[str] = []
        self.services: list[str] = []

    def get_json(self, url: str, **_: Any) -> dict[str, Any]:
        self.urls.append(url)
        self.services.append(parse_qs(urlparse(url).query).get("_service", [""])[0])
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
        device_id="a" * 64,
        http=cast("Any", http),
    )


def _run(*responses: dict[str, Any]) -> tuple[Any, FakeHttp]:
    http = FakeHttp(list(responses))
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http))
    return result, http


# 线上真实响应片段
QUERY_OK = {"ret": "0", "modRet": {"msg": "查询成功"}}
SIGN_OK = {
    "ret": "0",
    "flowRet": {"iRet": "0", "sMsg": ""},
    "modRet": {"msg": "签到成功", "sMsg": "签到成功", "ret": "0"},
}
RECEIVE_OK = {"ret": "0", "modRet": {"msg": "领取成功"}}
RECORD_OK = {"ret": "0", "modRet": {"jData": {"monthNum": "3"}}}
ALREADY_SIGNED = {"ret": "1", "modRet": {"msg": "今日已签到~"}}
ALREADY_TAKEN = {"ret": "1", "modRet": {"msg": "该奖励已领取过哦~"}}
LOGIN_INVALID = {"ret": "-990301", "modRet": {"msg": "请先登录"}}


def test_missing_skey_returns_not_eligible() -> None:
    http = FakeHttp([])
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http, skey=""))
    assert result.success is False
    assert result.category == ErrorKind.NOT_ELIGIBLE.value
    assert "skey" in result.message


def test_no_qc_credentials_still_runs() -> None:
    """回归：无 QC 凭证时仍用 uin/skey 头执行签到流程。"""
    http = FakeHttp([QUERY_OK, SIGN_OK, RECEIVE_OK, RECORD_OK])
    activity = DjcDailySignActivity()
    result = activity.run(_ctx(http, qc=False))
    assert result.success is True
    assert http.services[1] == "app.sign.checkin"


def test_sign_full_flow_success() -> None:
    result, http = _run(QUERY_OK, SIGN_OK, RECEIVE_OK, RECORD_OK)
    assert result.success is True
    assert result.details == ["已签到", "已领取签到聚豆", "本月累计签到 3 天"]
    assert http.services == [
        "app.sign.query",
        "app.sign.checkin",
        "app.sign.receive",
        "app.sign.record",
    ]


def test_sign_request_uses_new_client_params() -> None:
    """抓包回归：appVersion/设备号/p_tk/签名/微秒时间戳都在 URL 上。"""
    _, http = _run(QUERY_OK, SIGN_OK, RECEIVE_OK, RECORD_OK)
    params = parse_qs(urlparse(http.urls[1]).query)
    assert params["appVersion"] == ["5007038"]
    assert params["sVersionName"] == ["v5.0.7.38"]
    assert params["osVersion"] == ["Android-34"]
    assert params["sDeviceID"] == ["a" * 64]
    assert params["p_tk"] and params["p_tk"][0].isdigit()
    assert len(params["sDjcSign"][0]) == 512
    request_id = params["djcRequestId"][0]
    assert request_id.startswith("a" * 64 + "-")
    # 第二段为 16 位微秒时间戳
    assert len(request_id.split("-")[1]) == 16


def test_already_signed_skips_checkin() -> None:
    result, http = _run(ALREADY_SIGNED, RECEIVE_OK, RECORD_OK)
    assert result.success is True
    assert result.details == ["今日已签到", "已领取签到聚豆", "本月累计签到 3 天"]
    assert http.services == [
        "app.sign.query",
        "app.sign.receive",
        "app.sign.record",
    ]


def test_receive_already_taken_is_success_without_raw_error() -> None:
    """重复领取返回「礼包单版本new异常」是幂等响应，不展示原始异常文案。"""
    already_taken = {"ret": "-1", "modRet": {"msg": "获取每日签到礼包单版本new异常"}}
    result, _ = _run(QUERY_OK, SIGN_OK, already_taken, RECORD_OK)
    assert result.success is True
    assert result.details == ["已签到", "已领取签到聚豆", "本月累计签到 3 天"]
    assert not any("礼包单版本" in d or "异常" in d for d in result.details)


def test_record_soft_failure_does_not_fail_sign() -> None:
    """查询签到记录是诊断步骤，「非法请求」不应污染正常签到结果。"""
    illegal = {"ret": "-1", "modRet": {"msg": "非法请求"}}
    result, _ = _run(QUERY_OK, SIGN_OK, RECEIVE_OK, illegal)
    assert result.success is True
    assert result.details == ["已签到", "已领取签到聚豆"]
    assert not any("非法请求" in d or "诊断" in d or "查询失败" in d for d in result.details)


def test_already_signed_and_already_taken_and_illegal_record_stay_clean() -> None:
    """线上常见组合：已签到 + 礼包单版本幂等 + 签到记录非法请求，只留一句结论。"""
    already_taken = {"ret": "-1", "modRet": {"msg": "获取每日签到礼包单版本new异常"}}
    illegal = {"ret": "-1", "modRet": {"msg": "非法请求"}}
    result, _ = _run(ALREADY_SIGNED, already_taken, illegal)
    assert result.success is True
    assert result.details == ["今日已签到", "已领取签到聚豆"]


def test_login_invalid_raises_classified_error() -> None:
    http = FakeHttp([LOGIN_INVALID])
    activity = DjcDailySignActivity()
    with pytest.raises(ActivityError) as exc_info:
        activity.run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.LOGIN_INVALID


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


def test_activity_expired_is_not_login_invalid() -> None:
    """活动结束/过期是业务状态，不能被泛化关键词误判为登录态失效。"""
    assert _classify_error({"ret": "301", "msg": "非常抱歉，该活动已经结束！"}) == ErrorKind.SERVER
    assert _classify_error({"ret": "301", "msg": "活动已过期"}) == ErrorKind.SERVER


def test_message_falls_back_when_modret_missing() -> None:
    assert _message_of({"ret": "1", "flowRet": {"sMsg": "签到次数不够"}}) == "签到次数不够"
    assert _message_of({"msg": "顶层消息"}) == "顶层消息"


TOO_MANY = {"ret": "-1", "modRet": {"msg": "目前访问人数过多！请稍后再试！谢谢！"}}


def test_too_many_is_definite_failure_not_risk_control() -> None:
    """官方说明：该文案是签名参数变更，不是风控或临时限流。"""
    assert _classify_error(TOO_MANY) == ErrorKind.SERVER


def test_too_many_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.activities.builtin import djc_daily_sign

    monkeypatch.setattr(cast("Any", djc_daily_sign).time, "sleep", lambda _: None)
    calls: list[int] = []

    def get() -> dict[str, Any]:
        calls.append(1)
        return TOO_MANY

    assert djc_daily_sign._post_with_busy_retry(get) == TOO_MANY
    assert len(calls) == 1


def test_too_many_surfaces_signature_hint() -> None:
    http = FakeHttp([TOO_MANY])
    with pytest.raises(ActivityError) as exc_info:
        DjcDailySignActivity().run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.SERVER
    assert "签名" in str(exc_info.value)
    assert "换时间重试无效" in str(exc_info.value)


def test_qc_expired_surfaces_actionable_message() -> None:
    """登录态过期时，用户应看到「重新登录」而不是无意义的「系统繁忙」。"""
    http = FakeHttp([QC_EXPIRED])
    with pytest.raises(ActivityError) as exc_info:
        DjcDailySignActivity().run(_ctx(http))
    assert exc_info.value.kind == ErrorKind.LOGIN_INVALID
    assert "登录信息已失效" in str(exc_info.value)
    assert "重新登录" in str(exc_info.value)
    assert exc_info.value.details == []
