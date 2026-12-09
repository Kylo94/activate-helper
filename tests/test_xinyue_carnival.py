"""心悦嘉年华：资格列表过滤、动态领取、跳过与登录态失败测试。"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import app.activities.configured_ide as configured_ide
from app.activities.base import ActivityContext
from app.activities.registry import get_activity
from app.models import GameAccount

QUALIFICATION_FLOW = 534981
# 真实 holdList 里出现的 5 个 c-button-reward 礼包 flow（total=1/remain=1）
GIFT_FLOWS = (535013, 535081, 535082, 535678)
# 非礼包 flow：报名/更新任务、幸运转盘池、积分池/排行榜
NON_GIFT_FLOWS = (535364, 535172, 535083, 535748, 535366, 535165)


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


def _realistic_holds() -> dict[str, Any]:
    """复刻真实账号实调的 holdList：礼包 total=1，池 total>=9999。"""
    holds: dict[str, Any] = {
        "534982": {"remain": 0, "total": 1, "giftQualified": 1},  # 已领完
    }
    for flow in GIFT_FLOWS:
        holds[str(flow)] = {"remain": 1, "total": 1, "giftQualified": 1}
    for flow in NON_GIFT_FLOWS:
        total = 9999 if flow in (535083, 535748) else 1 if flow == 535364 else 10000000
        holds[str(flow)] = {"remain": total, "total": total, "giftQualified": 1}
    holds["not-a-flow"] = {"remain": 1, "total": 1, "giftQualified": 1}
    return holds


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
def _in_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认固定在中途（2026-12-09），窗口边界测试单独覆盖。"""
    monkeypatch.setattr(
        configured_ide,
        "now_in_tz",
        lambda *_args, **_kwargs: dt.datetime(
            2026, 12, 9, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai")
        ),
    )


def test_registered() -> None:
    activity = get_activity("xinyue_carnival")
    assert activity.code == "xinyue_carnival"
    assert activity.name == "心悦嘉年华"


def test_claims_only_real_gift_flows() -> None:
    """真实 holdList 下只领 4 个 total=1 礼包，跳过已领完/抽奖池/积分池/报名。"""
    responses: dict[int, Any] = {
        QUALIFICATION_FLOW: _response({"ret": 0, "holdList": _realistic_holds()})
    }
    for flow in GIFT_FLOWS:
        responses[flow] = _response({"ret": 0, "msg": "领取成功"})
    fake = FakeHttp(responses)
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    claimed_flows = [call[3]["flowId"] for call in fake.calls if "flowId" in call[3]]
    # 首调是资格查询，之后只有 4 个真礼包
    assert claimed_flows == [str(QUALIFICATION_FLOW)] + [str(f) for f in GIFT_FLOWS]
    assert all(str(flow) not in claimed_flows for flow in NON_GIFT_FLOWS)
    assert "not-a-flow" not in claimed_flows
    assert fake.calls[0][2]["t-appid"] == "1101958653"
    assert fake.calls[0][2]["T-ACT-ENV"] == "production"
    assert fake.calls[0][2]["X-Request-Source"] == "ceiba"
    assert fake.calls[0][1]["act_id"] == 31548


def test_skips_pools_and_signup_even_if_qualified() -> None:
    """即便所有 flow 都 giftQualified=1，池和报名任务也不能被领取。"""
    holds = {
        str(flow): {"remain": 1, "total": 1, "giftQualified": 1}
        for flow in NON_GIFT_FLOWS
    }
    # 把这些 flow 的 total 也伪装成 1，验证黑名单兜底
    fake = FakeHttp(
        {
            QUALIFICATION_FLOW: _response({"ret": 0, "holdList": holds}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    # 除资格查询外没有任何领取请求
    assert len(fake.calls) == 1
    assert [call[3]["flowId"] for call in fake.calls] == [str(QUALIFICATION_FLOW)]


def test_done_word_on_claim_is_skip() -> None:
    fake = FakeHttp(
        {
            QUALIFICATION_FLOW: _response(
                {"ret": 0, "holdList": {"535013": {"remain": 1, "total": 1, "giftQualified": 1}}}
            ),
            535013: _response({"ret": 1, "msg": "已领取过"}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    assert any("跳过" in detail or "已领取" in detail for _, _, detail in steps)


def test_query_login_invalid_raises() -> None:
    fake = FakeHttp(
        {
            QUALIFICATION_FLOW: {
                "ret": 7006,
                "msg": "tourist mode",
                "data": {},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(Exception) as exc:
        get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert "tourist mode" in str(exc.value) or "登录" in str(exc.value)


def test_missing_credentials_skips() -> None:
    fake = FakeHttp({})
    steps: list[tuple[str, str, str]] = []
    ctx = _ctx(fake, steps, xy=False, skey="")
    ctx.credentials = {"xy_openid": "", "xy_token": ""}
    result = get_activity("xinyue_carnival").run(ctx)

    assert result.success is True
    assert not fake.calls


def test_qq_skey_fallback_header() -> None:
    fake = FakeHttp(
        {
            QUALIFICATION_FLOW: _response({"ret": 0, "holdList": {}}),
        }
    )
    steps: list[tuple[str, str, str]] = []
    get_activity("xinyue_carnival").run(_ctx(fake, steps, xy=False))

    headers = fake.calls[0][2]
    assert headers["T-ACCOUNT-TYPE"] == "qq"
    assert headers["T-OPENID"] == "903467977"
    assert headers["T-ACCESS-TOKEN"] == "test-skey"


@pytest.mark.parametrize(
    "now",
    [
        dt.datetime(2026, 11, 26, 9, 59),  # 开始前
        dt.datetime(2026, 12, 24, 0, 1),  # 结束后
    ],
)
def test_outside_window_skips_without_request(
    now: dt.datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        configured_ide,
        "now_in_tz",
        lambda *_args, **_kwargs: now.replace(tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    fake = FakeHttp({})
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    assert "不在活动开放时间" in result.message
    assert not fake.calls
