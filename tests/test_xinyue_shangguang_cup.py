"""心悦赏光杯：资格列表、动态领取、跳过与登录态失败测试。"""

from __future__ import annotations

import json
from typing import Any

import pytest

import app.activities.builtin.xinyue_shangguang_cup as cup_activity
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import get_activity
from app.models import GameAccount


class FakeHttp:
    def __init__(self, responses: dict[int, Any]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, Any], dict[str, str], dict[str, Any]]] = []

    def post_json(
        self,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        cookies: str = "",
    ) -> dict[str, Any]:
        flow = int((params or {}).get("flowId", 0))
        self.calls.append((url, dict(json or {}), dict(headers or {}), dict(params or {})))
        response = self._responses.get(flow, {"ret": 0, "data": {"ret": 0}})
        if isinstance(response, list):
            return response.pop(0) if response else {"ret": 0, "data": {"ret": 0}}
        return response

    def close(self) -> None:
        pass


def _response(data: dict[str, Any], *, ret: int = 0, msg: str = "") -> dict[str, Any]:
    return {"ret": ret, "msg": msg, "data": json.dumps(data, ensure_ascii=False)}


def _qualified(flows: dict[int, dict[str, Any]]) -> dict[str, Any]:
    return {
        str(flow): {"remain": 1, "total": 1, **values}
        for flow, values in flows.items()
    }


def _ctx(
    fake: FakeHttp,
    steps: list[tuple[str, str, str]],
    *,
    xy: bool = True,
    skey: str = "test-skey",
) -> ActivityContext:
    credentials: dict[str, str] = {}
    if xy:
        credentials = {"xy_openid": "openid", "xy_token": "token"}
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o0903467977", platform="qq"),
        uin="o0903467977",
        skey=skey,
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cup_activity, "sleep", lambda _seconds: None)


def test_registered() -> None:
    assert get_activity("xinyue_shangguang_cup").code == "xinyue_shangguang_cup"


def test_claims_all_hold_flows() -> None:
    holds = _qualified({540245: {}, 540246: {"remain": 2}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": 0, "msg": "领取成功"}),
            540246: _response({"ret": 0, "msg": "再次领取成功"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "领取 3 项，跳过 0 项" in result.message
    assert [call[1]["flow_id"] for call in fake.calls] == [
        cup_activity.QUALIFICATION_FLOW,
        540245,
        540246,
        540246,
    ]
    assert [call[3]["flowId"] for call in fake.calls] == [
        cup_activity.QUALIFICATION_FLOW,
        540245,
        540246,
        540246,
    ]
    headers = fake.calls[0][2]
    assert headers["T-APPID"] == "1101958653"
    assert headers["T-ACT-ENV"] == "production"
    assert headers["X-Request-Source"] == "ceiba"
    assert fake.calls[0][1]["act_id"] == 31743


def test_skips_zero_remain_and_unqualified() -> None:
    holds = {
        "540245": {"remain": 0, "total": 1},
        "540246": {"remain": 2, "total": 2, "giftQualified": 0},
        "540247": {"remain": 1, "total": 1, "giftQualified": 1},
        "not-a-flow": {"remain": 1, "total": 1},
    }
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540247: _response({"ret": 0}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert "领取 1 项，跳过 0 项" in result.message
    assert [call[1]["flow_id"] for call in fake.calls] == [
        cup_activity.QUALIFICATION_FLOW,
        540247,
    ]


def test_done_word_on_claim_is_skip() -> None:
    holds = _qualified({540245: {}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": 1, "msg": "已领取过"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "领取 0 项，跳过 1 项" in result.message
    assert any(status == "skipped" for _, status, _ in steps)


def test_query_login_invalid_raises() -> None:
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: {
                "ret": 7006,
                "msg": "tourist mode",
                "data": {},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.LOGIN_INVALID
    assert "查询活动资格失败" in str(exc.value)


def test_query_not_whitelisted_returns_skip() -> None:
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response(
                {"ret": 42001, "msg": "当前用户不在白名单内"}
            )
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "不符合参与条件" in result.message


def test_claim_server_error_raises() -> None:
    holds = _qualified({540245: {}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": 40006, "msg": "领取失败，请稍后重试"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.SERVER
    assert "flow 540245 领取失败" in str(exc.value)
    assert any(status == "failed" for _, status, _ in steps)


def test_claim_risk_control_raises() -> None:
    holds = _qualified({540245: {}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": -1, "msg": "操作过于频繁，稍后重试"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.RISK_CONTROL


def test_missing_credentials_skips() -> None:
    fake = FakeHttp({})
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(
        _ctx(fake, steps, xy=False, skey="")
    )

    assert result.success is True
    assert result.skipped is True
    assert not fake.calls


def test_qq_skey_fallback_header() -> None:
    holds = _qualified({540245: {}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": 0}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    cup_activity.XinyueShangguangCupActivity().run(
        _ctx(fake, steps, xy=False)
    )

    headers = fake.calls[0][2]
    assert headers["T-ACCOUNT-TYPE"] == "qq"
    assert headers["T-OPENID"] == "903467977"
    assert headers["T-ACCESS-TOKEN"] == "test-skey"
    assert headers["T-APPID"] == ""


def test_appid_error_retries_with_historical_appid() -> None:
    holds = _qualified({540245: {}})
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: [
                {"ret": 7001, "msg": "appid校验不通过", "data": {}},
                _response({"ret": 0, "holdList": holds}),
            ],
            540245: _response({"ret": 0}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = cup_activity.XinyueShangguangCupActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert fake.calls[0][2]["T-APPID"] == "1101958653"
    assert fake.calls[1][2]["T-APPID"] == "101478665"
    assert [call[1]["flow_id"] for call in fake.calls] == [
        cup_activity.QUALIFICATION_FLOW,
        cup_activity.QUALIFICATION_FLOW,
        540245,
    ]


def test_json_activity_claims_all_hold_flows() -> None:
    """JSON 配置已接管赏光杯：动态 holdList 与重复领取走配置引擎。"""
    holds = _qualified(
        {540245: {"giftQualified": 1}, 540246: {"remain": 2, "giftQualified": 1}}
    )
    fake = FakeHttp(
        {
            cup_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            540245: _response({"ret": 0, "msg": "领取成功"}),
            540246: _response({"ret": 0, "msg": "再次领取成功"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_shangguang_cup").run(_ctx(fake, steps))

    assert result.success is True
    assert [call[1]["flow_id"] for call in fake.calls] == [
        cup_activity.QUALIFICATION_FLOW,
        "540245",
        "540246",
        "540246",
    ]
    assert [call[3]["flowId"] for call in fake.calls] == [
        str(cup_activity.QUALIFICATION_FLOW),
        "540245",
        "540246",
        "540246",
    ]
    assert fake.calls[0][2]["t-appid"] == "1101958653"
    assert fake.calls[0][2]["T-ACT-ENV"] == "production"
    assert fake.calls[0][2]["X-Request-Source"] == "ceiba"
