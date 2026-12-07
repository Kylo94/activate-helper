"""DNF WeGame 嘉年华：资格渲染、领取、跳过与登录态失败测试。"""

from __future__ import annotations

from typing import Any

import pytest

import app.activities.builtin.dnf_wegame_carnival as wegame
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import get_activity
from app.models import GameAccount


def _success(**jdata: Any) -> dict[str, Any]:
    return {
        "flowRet": {"iRet": "0", "sMsg": "MODULE OK"},
        "modRet": {"ret": 0, "sMsg": "成功"},
        "details": {"jData": jdata},
    }


class FakeHttp:
    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[tuple[str, dict[str, Any], dict[str, str], dict[str, Any]]] = []

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        request_headers = dict(headers or {})
        request_headers["Cookie"] = cookies
        self.calls.append((url, dict(data), request_headers, dict(params or {})))
        flow = data.get("iFlowId", "")
        response = self._responses.get(flow, _success())
        if isinstance(response, list):
            return response.pop(0) if response else _success()
        return response

    def close(self) -> None:
        pass


def _ctx(
    fake: FakeHttp,
    steps: list[tuple[str, str, str]],
    *,
    skey: str = "test-skey",
    openid: str = "",
    access_token: str = "",
) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o0903467977", platform="qq"),
        uin="o0903467977",
        skey=skey,
        openid=openid,
        access_token=access_token,
        http=fake,  # type: ignore[arg-type]
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


def _holds(**extra: Any) -> dict[str, Any]:
    holds: dict[str, Any] = {
        "hold_total_welcome": {"iUsedNum": 0},
        "hold_daily_shareFlag": {"iUsedNum": 0},
        "hold_daily_loginCoin": {"iUsedNum": 1},  # 任务1 已领取
        "hold_total_ex_reward_0": {"iUsedNum": 1},  # 兑换档位1 已领取
        "hold_daily_lottery": {"iLeftNum": 1},
    }
    holds.update(extra)
    return holds


def _bound_init(**holds: Any) -> dict[str, Any]:
    return {
        wegame.FLOW_BIND_QUERY: {
            "flowRet": {"iRet": "0"},
            "modRet": {"ret": 0},
            "jData": {"areaName": "浙江一区", "roleName": "测试角色"},
        },
        wegame.FLOW_INIT: _success(iPoints=1000, jHolds=_holds(**holds)),
    }


def _flows(fake: FakeHttp) -> list[str]:
    return [call[1]["iFlowId"] for call in fake.calls]


@pytest.fixture(autouse=True)
def _no_random(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wegame.mc, "_serial_num", lambda *_args: "AMS-TEST")


def test_registered() -> None:
    assert get_activity("dnf_wegame_carnival").code == "dnf_wegame_carnival"


def test_claims_available_rewards_and_lottery() -> None:
    fake = FakeHttp(_bound_init())
    fake._responses[wegame.FLOW_LOTTERY] = _success(iPackageId="9060723")
    steps: list[tuple[str, str, str]] = []

    result = wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "成功 11 项" in result.message
    # 绑定查询 → 初始化 → 见面礼 → 分享 → 任务2-6 → 兑换1-3 → 加倍1 → 抽奖
    assert _flows(fake) == [
        wegame.FLOW_BIND_QUERY,
        wegame.FLOW_INIT,
        wegame.FLOW_WELCOME,
        wegame.FLOW_SHARE,
        *wegame.FLOW_TASK_COIN[1:],
        *[wegame.FLOW_EXCHANGE] * 3,
        wegame.FLOW_DOUBLE,
        wegame.FLOW_LOTTERY,
    ]
    assert [call[1]["iTier"] for call in fake.calls if "iTier" in call[1]] == [
        "1",
        "2",
        "3",
        "0",
    ]
    assert fake.calls[0][1]["query"] == "true"
    assert fake.calls[0][1]["g_tk"] not in ("", "0")
    assert "skey=test-skey" in fake.calls[0][2]["Cookie"]
    assert fake.calls[0][3]["iActivityId"] == wegame.AMS_ACTIVITY_ID


def test_skips_when_role_not_bound() -> None:
    fake = FakeHttp(
        {
            wegame.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 0},
                "jData": {},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []

    result = wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert result.category == ErrorKind.NOT_ELIGIBLE.value
    assert "道聚城未绑定 DNF 角色" in result.message
    assert _flows(fake) == [wegame.FLOW_BIND_QUERY]


def test_skips_already_claimed_without_share_flow() -> None:
    used = {
        f"hold_total_ex_reward_{i}": {"iUsedNum": 1} for i in range(10)
    }
    used.update(
        {
            "hold_total_welcome": {"iUsedNum": 1},
            "hold_daily_shareFlag": {"iUsedNum": 1},
            "hold_total_double_reward_0": {"iUsedNum": 1},
            "hold_daily_lottery": {"iLeftNum": 0},
            **{key: {"iUsedNum": 1} for key in wegame.TASK_HOLD_KEYS},
        }
    )
    fake = FakeHttp(_bound_init(**used))
    steps: list[tuple[str, str, str]] = []

    result = wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "成功 0 项" in result.message
    assert wegame.FLOW_SHARE not in _flows(fake)
    assert wegame.FLOW_LOTTERY not in _flows(fake)
    assert any(status == "skipped" for _, status, _ in steps)


def test_login_invalid_raises() -> None:
    fake = FakeHttp(
        {
            wegame.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 101, "sMsg": "非常抱歉，请先登录！"},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.LOGIN_INVALID
    assert "请先登录" in str(exc.value)


def test_missing_credential_short_circuits() -> None:
    fake = FakeHttp()
    steps: list[tuple[str, str, str]] = []

    result = wegame.DnfWegameCarnivalActivity().run(
        _ctx(fake, steps, skey="", openid="", access_token="")
    )

    assert result.success is False
    assert result.category == ErrorKind.LOGIN_INVALID.value
    assert fake.calls == []


def test_soft_failure_on_one_claim_continues() -> None:
    fake = FakeHttp(_bound_init())
    fake._responses[wegame.FLOW_WELCOME] = {
        "flowRet": {"iRet": "0"},
        "modRet": {"ret": 1, "sMsg": "已领取过"},
    }
    steps: list[tuple[str, str, str]] = []

    result = wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert wegame.FLOW_WELCOME in _flows(fake)
    assert wegame.FLOW_INIT in _flows(fake)
    assert any(label == "领取见面礼" and status == "skipped" for label, status, _ in steps)


def test_risk_control_aborts_claims() -> None:
    fake = FakeHttp(_bound_init())
    fake._responses[wegame.FLOW_WELCOME] = {
        "flowRet": {"iRet": "0"},
        "modRet": {"ret": -1, "sMsg": "操作过于频繁，请稍后再试"},
    }
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        wegame.DnfWegameCarnivalActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.RISK_CONTROL
    assert wegame.FLOW_SHARE not in _flows(fake)


def test_qc_credential_fallback() -> None:
    fake = FakeHttp(_bound_init())
    steps: list[tuple[str, str, str]] = []

    wegame.DnfWegameCarnivalActivity().run(
        _ctx(fake, steps, skey="", openid="o-abc", access_token="t-abc")
    )

    assert "acctype=qc" in fake.calls[0][2]["Cookie"]
    assert "appid=101491592" in fake.calls[0][2]["Cookie"]
