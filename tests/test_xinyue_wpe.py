"""心悦特权专区（WPE）等级映射与领取结果判定测试。"""

import json
from typing import Any

import pytest

import app.activities.builtin.xinyue_wpe as xinyue_wpe
import app.services.role_binding as role_binding
from app.activities.base import ActivityContext
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(
        self,
        responses: dict[int, dict[str, Any] | list[dict[str, Any]]],
        *,
        appid_failures: set[str] | None = None,
    ) -> None:
        self._responses = responses
        self.calls: list[int] = []
        self.appids: list[str] = []
        self.payloads: list[dict[str, Any]] = []
        self._appid_failures = appid_failures or set()

    def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
    ) -> dict:
        appid = headers.get("t-appid", "")
        self.appids.append(appid)
        if appid in self._appid_failures:
            return {
                "ret": 7001,
                "msg": "login status verification failed: appid校验不通过",
                "data": {},
            }
        flow = int(json["flow_id"])
        self.calls.append(flow)
        self.payloads.append(json)
        response = self._responses.get(flow, {"ret": 0, "msg": "", "data": '{"ret":0}'})
        if isinstance(response, list):
            return response.pop(0) if response else {"ret": 0, "msg": "", "data": '{"ret":0}'}
        return response

    def close(self) -> None:
        pass


class FakeRoleBindingService:
    def __init__(self, ctx: ActivityContext, client: Any) -> None:
        pass

    def resolve_role(self) -> DnfRole:
        return DnfRole(
            role_id="12345",
            role_name="Kylo",
            service_id="1",
            service_name="东北一区",
            area_id="1",
            area_name="东北",
        )


def _ok(value: int | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"ret": 0}
    if value is not None:
        data["value"] = value
    return {"ret": 0, "msg": "", "data": json.dumps(data)}


def _ctx(fake: FakeHttp, steps: list[tuple[str, str, str]]) -> ActivityContext:
    def on_step(label: str, status: str, detail: str) -> None:
        steps.append((label, status, detail))

    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o123", platform="qq"),
        uin="o123",
        skey="skey",
        openid="qc-openid",
        access_token="qc-token",
        credentials={"xy_openid": "oid", "xy_token": "tok"},
        http=fake,  # type: ignore[arg-type]
        device_id="d" * 64,
        on_step=on_step,
    )


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)
    monkeypatch.setattr(xinyue_wpe.time, "sleep", lambda _: None)


def test_game_open_id_strips_leading_zero() -> None:
    """uin 形如 o0999 时，role.game_open_id 必须是去前导 0 的 999。

    带 0 的 openid 会让服务端无法匹配角色，回模糊的
    「礼包领取失败，请稍后重试」，误判成限频（v1.32.1 同类坑在 Python 适配器的漏改）。
    """
    fake = FakeHttp({131053: _ok(3), 131143: _ok(), 130742: _ok(), 130746: _ok()})
    ctx = _ctx(fake, [])
    ctx.uin = "o0999"
    xinyue_wpe.XinyueBattleGroundActivity().run(ctx)
    assert fake.payloads, "应发出 WPE 请求"
    for payload in fake.payloads:
        assert payload["role"]["game_open_id"] == "999"


def test_vip1_xytype_selects_vip1_gifts(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttp({131053: _ok(3), 131143: _ok(), 130742: _ok(), 130746: _ok()})
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert any("心悦会员类型=3（心悦VIP1）" in d for d in result.details)
    assert 130742 in fake.calls and 130746 in fake.calls
    assert 130718 not in fake.calls
    assert ("周礼包-心悦VIP1", "success") in [(s[0], s[1]) for s in steps]


def test_special_member_xytype_selects_special_gifts() -> None:
    fake = FakeHttp({131053: _ok(10), 131143: _ok(), 130718: _ok(), 130745: _ok()})
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, []))

    assert result.success is True
    assert any("特邀会员" in d for d in result.details)
    assert 130718 in fake.calls and 130745 in fake.calls
    assert 130742 not in fake.calls


def test_inner_ret_failure_is_not_reported_as_claimed() -> None:
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: _ok(),
            130742: {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"参数错误"}'},
            130746: _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert not any("周礼包-心悦VIP1已领取" in d for d in result.details)
    assert any("周礼包-心悦VIP1未领取成功" in d and "参数错误" in d for d in result.details)
    assert ("周礼包-心悦VIP1", "failed") in [(s[0], s[1]) for s in steps]


def test_no_rebate_does_not_break_maintenance_check() -> None:
    """131143 同时用于维护检测与返利领取，暂无返利是正常跳过。"""
    no_rebate = {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"暂无可领取的返利"}'}
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: no_rebate,
            130742: _ok(),
            130746: _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert not any("维护检测异常" in d for d in result.details)
    assert any("暂无可领取的返利，跳过" in d for d in result.details)
    assert ("维护检测", "success") in [(s[0], s[1]) for s in steps]


def test_already_claimed_gift_is_skipped_not_failed() -> None:
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: _ok(),
            130742: {
                "ret": 0,
                "msg": "",
                "data": '{"ret":40006,"msg":"你本周已经取过一次了，好东西要大家一起分享。"}',
            },
            130746: _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert not any("周礼包-心悦VIP1未领取成功" in d for d in result.details)
    assert any("周礼包-心悦VIP1已领取过，跳过" in d for d in result.details)
    assert ("周礼包-心悦VIP1", "skipped") in [(s[0], s[1]) for s in steps]


def test_maintenance_outer_msg_skips() -> None:
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: {
                "ret": 0,
                "msg": "正在维护，详情请查看官网公告",
                "data": '{"ret":40006,"msg":"正在维护"}',
            },
        }
    )
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, []))

    assert result.skipped is True
    assert "维护" in result.message


def test_wpe_appid_falls_back_to_historical_after_mismatch() -> None:
    """道聚城 appid 优先；服务端明确报 appid 不匹配时才重试历史心悦 appid。"""
    responses = {131053: _ok(10), 131143: _ok(), 130718: _ok(), 130745: _ok()}
    normal = FakeHttp(responses)
    xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(normal, []))
    assert set(normal.appids) == {"1101958653"}

    fallback = FakeHttp(responses, appid_failures={"1101958653"})
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fallback, []))
    assert result.success is True
    assert fallback.appids[:2] == ["1101958653", "101478665"]
    assert set(fallback.appids) <= {"1101958653", "101478665"}


def test_rate_limited_weekly_gift_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """服务端用「请稍后重试」挡周礼包时退避重试，不能误报失败。"""
    sleeps: list[float] = []
    monkeypatch.setattr(xinyue_wpe.time, "sleep", lambda seconds: sleeps.append(seconds))
    rate_limited = {
        "ret": 0,
        "msg": "",
        "data": json.dumps({"ret": 40006, "msg": "礼包领取失败，请稍后重试"}),
    }
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: _ok(),
            130742: [rate_limited, _ok()],
            130746: _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert fake.calls.count(130742) == 2
    assert ("周礼包-心悦VIP1", "success") in [(s[0], s[1]) for s in steps]
    assert any(seconds >= 2.0 for seconds in sleeps)


def test_maintenance_check_retries_inner_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """131143 内层限频也要退避，不能当作维护检测通过。"""
    sleeps: list[float] = []
    monkeypatch.setattr(xinyue_wpe.time, "sleep", lambda seconds: sleeps.append(seconds))
    rate_limited = {
        "ret": 0,
        "msg": "",
        "data": json.dumps({"ret": 40006, "msg": "操作过于频繁，请稍后再试"}),
    }
    fake = FakeHttp(
        {
            131053: _ok(3),
            131143: [rate_limited, _ok()],
            130742: _ok(),
            130746: _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert fake.calls.count(131143) >= 2
    assert ("维护检测", "success") in [(s[0], s[1]) for s in steps]
    assert any(seconds >= 2.0 for seconds in sleeps)


def test_all_wpe_calls_are_throttled(monkeypatch: pytest.MonkeyPatch) -> None:
    """连续 WPE 请求之间保留最小间隔，避免再次触发服务端限频。"""
    sleeps: list[float] = []
    monkeypatch.setattr(xinyue_wpe.time, "sleep", lambda seconds: sleeps.append(seconds))
    fake = FakeHttp({131053: _ok(3), 131143: _ok(), 130742: _ok(), 130746: _ok()})
    xinyue_wpe.XinyueBattleGroundActivity().run(_ctx(fake, []))

    assert len(fake.calls) == 5
    assert len(sleeps) >= len(fake.calls) - 1
    assert all(seconds <= xinyue_wpe._WPE_MIN_INTERVAL for seconds in sleeps)
