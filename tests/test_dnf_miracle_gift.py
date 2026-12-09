"""神迹冒险家见面礼：资格判定、领取、跳过与登录态失败测试。"""

from __future__ import annotations

import json
from typing import Any

import pytest

import app.activities.builtin.dnf_miracle_gift as gift_activity
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount


def test_miracle_gift_window_matches_official_dates() -> None:
    cls = gift_activity.DnfMiracleGiftActivity
    assert cls.start_time == "2026-09-30 00:00:00"
    assert cls.end_time == "2026-12-29 23:59:59"


class FakeHttp:
    def __init__(self, responses: dict[int, dict[str, Any]]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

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
        self.calls.append((url, json or {}, dict(headers or {})))
        return self._responses.get(flow, {"ret": 0, "data": {"ret": 0}})

    def close(self) -> None:
        pass


def _response(data: dict[str, Any], *, ret: int = 0, msg: str = "") -> dict[str, Any]:
    return {"ret": ret, "msg": msg, "data": json.dumps(data, ensure_ascii=False)}


def _qualified(flows: tuple[int, ...] = gift_activity.GIFT_FLOWS) -> dict[str, Any]:
    return {
        str(flow): {"giftQualified": 1, "remain": 1, "total": 1}
        for flow in flows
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


def test_claims_all_qualified_gifts() -> None:
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": _qualified()}),
            **{flow: _response({"ret": 0, "msg": "领取成功"}) for flow in gift_activity.GIFT_FLOWS},
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "领取 4 项，跳过 0 项" in result.message
    assert [call[1]["flow_id"] for call in fake.calls[1:]] == list(gift_activity.GIFT_FLOWS)
    assert fake.calls[0][2]["T-APPID"] == "1101958653"


def test_skips_already_claimed_and_unqualified() -> None:
    holds = _qualified()
    holds["506461"] = {"giftQualified": 1, "remain": 0, "total": 1}
    holds["506464"] = {"giftQualified": 0, "remain": 1, "total": 1}
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
            506645: _response({"ret": 0}),
            506646: _response({"ret": 0}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 2 项，跳过 2 项" in result.message
    assert [call[1]["flow_id"] for call in fake.calls] == [
        gift_activity.QUALIFICATION_FLOW,
        506645,
        506646,
    ]


def test_query_login_invalid_raises() -> None:
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: {
                "ret": 7001,
                "msg": "login status verification failed: appid校验不通过",
                "data": {},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.LOGIN_INVALID
    assert "查询活动资格失败" in str(exc.value)


def test_missing_credentials_skips() -> None:
    fake = FakeHttp({})
    steps: list[tuple[str, str, str]] = []
    result = gift_activity.DnfMiracleGiftActivity().run(
        _ctx(fake, steps, xy=False, skey="")
    )

    assert result.success is True
    assert result.skipped is True
    assert not fake.calls


def test_claim_server_error_raises() -> None:
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": _qualified()}),
            506461: _response({"ret": 40006, "msg": "礼包领取失败，请稍后重试"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.SERVER
    assert "见面礼 A领取失败" in str(exc.value)
    assert any(status == "failed" for _, status, _ in steps)


def test_done_word_on_claim_is_skip() -> None:
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": _qualified()}),
            506461: _response({"ret": 1, "msg": "已领取过"}, ret=0),
            506464: _response({"ret": 0}),
            506645: _response({"ret": 0}),
            506646: _response({"ret": 0}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 3 项，跳过 1 项" in result.message


def test_qq_skey_fallback_header() -> None:
    fake = FakeHttp(
        {
            gift_activity.QUALIFICATION_FLOW: _response({"ret": 0, "holdList": _qualified()}),
            **{flow: _response({"ret": 0}) for flow in gift_activity.GIFT_FLOWS},
        }
    )
    steps: list[tuple[str, str, str]] = []
    gift_activity.DnfMiracleGiftActivity().run(_ctx(fake, steps, xy=False))

    headers = fake.calls[0][2]
    assert headers["T-ACCOUNT-TYPE"] == "qq"
    assert headers["T-OPENID"] == "903467977"
    assert headers["T-ACCESS-TOKEN"] == "test-skey"
