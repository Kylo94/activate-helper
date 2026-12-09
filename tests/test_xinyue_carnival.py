"""心悦嘉年华：专属礼、每日幸运币、抽奖、积分名次奖励与跳过逻辑测试。"""

from __future__ import annotations

import base64
import datetime as dt
import json
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import app.activities.configured_ide as configured_ide
import app.activities.expressions as expressions
from app.activities.base import ActivityContext
from app.activities.registry import get_activity
from app.models import GameAccount
from app.services.role_binding import DnfRole

QUALIFICATION_FLOW = 534981
BALANCE_FLOW = 535086
LOTTERY_FLOW = 535083
# 专属礼（单列每日幸运币/排行榜奖励之外的 total=1 礼包）
GIFT_FLOWS = (535013,)
COIN_FLOWS = (535081, 535082)
RANK_FLOW = 535678
# 非礼包 flow：报名/更新任务、幸运转盘池、积分池/排行榜
NON_GIFT_FLOWS = (535364, 535172, 535083, 535748, 535366, 535165)

# 时间窗边界（Asia/Shanghai）
RANK_OPEN_TS = 1797559200  # 2026-12-18 10:00:00
BEFORE_RANK_TS = 1797559100  # 2026-12-18 09:58:20
IN_WINDOW_TS = 1796788800  # 2026-12-09 12:00:00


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
        response = self._responses.get(
            flow, {"ret": 0, "data": json_dumps({"ret": 0, "balance": 0})}
        )
        if isinstance(response, list):
            return (
                response.pop(0)
                if response
                else {"ret": 0, "data": json_dumps({"ret": 0})}
            )
        return response

    def get_json(self, url: str, **_kwargs: Any) -> dict[str, Any]:
        return {"ret": 0, "data": []}

    def close(self) -> None:
        pass


def json_dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)


def _response(data: dict[str, Any], *, ret: int = 0, msg: str = "") -> dict[str, Any]:
    return {"ret": ret, "msg": msg, "data": json_dumps(data)}


def _realistic_holds() -> dict[str, Any]:
    """复刻真实账号实调的 holdList：礼包 total=1，池 total>=9999。"""
    holds: dict[str, Any] = {
        "534982": {"remain": 0, "total": 1, "giftQualified": 1},  # 已领完
    }
    for flow in (*GIFT_FLOWS, *COIN_FLOWS, RANK_FLOW):
        holds[str(flow)] = {"remain": 1, "total": 1, "giftQualified": 1}
    for flow in NON_GIFT_FLOWS:
        total = 9999 if flow in (535083, 535748) else 1 if flow == 535364 else 10000000
        holds[str(flow)] = {"remain": total, "total": total, "giftQualified": 1}
    holds["not-a-flow"] = {"remain": 1, "total": 1, "giftQualified": 1}
    return holds


def _responses(
    *,
    holds: dict[str, Any] | None = None,
    balance: int = 0,
    rank_open: bool = False,
) -> dict[int, Any]:
    resp: dict[int, Any] = {
        QUALIFICATION_FLOW: _response(
            {"ret": 0, "holdList": holds if holds is not None else _realistic_holds()}
        ),
        BALANCE_FLOW: _response({"ret": 0, "balance": balance}),
    }
    rank_flows = (RANK_FLOW,) if rank_open else ()
    for flow in (*GIFT_FLOWS, *COIN_FLOWS, *rank_flows):
        resp[flow] = _response({"ret": 0, "msg": "领取成功"})
    resp[LOTTERY_FLOW] = _response({"ret": 0, "msg": "恭喜您获得了礼包：测试奖励"})
    return resp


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
        openid="test-openid",  # type: ignore[arg-type]
        access_token="test-token",  # type: ignore[arg-type]
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


@pytest.fixture(autouse=True)
def _fake_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """角色解析固定为假数据，测试不依赖真实账号/道聚城。"""
    from app.services import role_binding

    fake_role = DnfRole(
        role_id="48100914",
        role_name="Kylo一LS",
        service_id="13",
        service_name="东北一区",
        area_id="32",
        area_name="东北",
    )
    monkeypatch.setattr(
        role_binding.RoleBindingService,
        "resolve_role",
        lambda *_a, **_k: fake_role,
    )


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """配置里的 2s 节流不在测试中真实等待。"""
    monkeypatch.setattr(configured_ide, "sleeper", lambda *_args: None)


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
    monkeypatch.setitem(expressions.FUNCTIONS, "ts", lambda: IN_WINDOW_TS)


def test_registered() -> None:
    activity = get_activity("xinyue_carnival")
    assert activity.code == "xinyue_carnival"
    assert activity.name == "心悦嘉年华"


def test_claims_gifts_and_daily_coins_but_not_rank_before_open() -> None:
    """12/9：领专属礼+每日幸运币，查余额，跳过排行榜奖励。"""
    fake = FakeHttp(_responses(balance=0, rank_open=False))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    claimed = [call[3]["flowId"] for call in fake.calls if "flowId" in call[3]]
    assert claimed == (
        [str(QUALIFICATION_FLOW)]
        + [str(f) for f in GIFT_FLOWS]
        + [str(f) for f in COIN_FLOWS]
        + [str(BALANCE_FLOW)]
    )
    assert str(RANK_FLOW) not in claimed
    assert fake.calls[0][2]["t-appid"] == "1101958653"
    assert fake.calls[0][2]["T-ACT-ENV"] == "production"
    assert fake.calls[0][2]["X-Request-Source"] == "ceiba"
    assert fake.calls[0][1]["act_id"] == 31548


def test_claim_requests_carry_resolved_role() -> None:
    """领奖请求必须带解析出的角色，game_open_id 用去前导 0 的 qq_plain。"""
    fake = FakeHttp(_responses(balance=0))
    steps: list[tuple[str, str, str]] = []
    get_activity("xinyue_carnival").run(_ctx(fake, steps))

    claim = next(
        call for call in fake.calls if call[3].get("flowId") == str(GIFT_FLOWS[0])
    )
    role = claim[1]["role"]
    assert role["game_open_id"] == "903467977"
    assert role["role_id"] == "48100914"
    assert role["partition_id"] == "13"
    assert base64.b64decode(role["partition_name"]).decode() == "东北一区"
    assert base64.b64decode(role["role_name"]).decode() == "Kylo一LS"


def test_claim_40006_soft_skips_and_continues() -> None:
    """单个礼包 40006 失败只跳过该项，后续幸运币/余额仍执行。"""
    resp = _responses(balance=0)
    resp[GIFT_FLOWS[0]] = _response({"ret": 40006, "msg": "礼包领取失败，请稍后重试"})
    fake = FakeHttp(resp)
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    claimed = [call[3]["flowId"] for call in fake.calls if "flowId" in call[3]]
    assert str(QUALIFICATION_FLOW) in claimed
    assert str(GIFT_FLOWS[0]) in claimed
    assert all(str(flow) in claimed for flow in COIN_FLOWS)
    assert str(BALANCE_FLOW) in claimed
    assert any("40006" in detail for _, _, detail in steps)
    assert any(
        status == "skipped" and "40006" in detail for _, status, detail in steps
    )


def test_ui_steps_only_show_results() -> None:
    """UI 日志结果导向：内部计算/判断静默，失败独立成行且不与父步骤重复。"""
    resp = _responses(balance=0)
    resp[GIFT_FLOWS[0]] = _response({"ret": 40006, "msg": "礼包领取失败，请稍后重试"})
    fake = FakeHttp(resp)
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    # 纯内部步骤（set / 判断分支）不刷 UI
    assert not any("变量已更新" in detail for _, _, detail in steps)
    assert not any("条件成立" in detail or "条件不成立" in detail for _, _, detail in steps)
    # 失败是独立一行，且不错位挂到「检查登录态」等父步骤上
    assert any(
        status == "skipped" and "40006" in detail for _, status, detail in steps
    )
    assert not any("登录态" in label and "40006" in detail for label, _, detail in steps)
    # 同一任务的结果只显示一次（冒泡行已从父聚合中剔除）
    rows = [(label, detail) for label, _, detail in steps if detail]
    assert len(rows) == len(set(rows))


def test_ui_shows_every_claim_task_when_nothing_claimable() -> None:
    """回归：礼包全已领完时，每个领取任务仍要有一行结论（v1.32.2 曾整行吞掉）。"""
    holds = {
        str(flow): {"remain": 0, "total": 1, "giftQualified": 1}
        for flow in (*GIFT_FLOWS, *COIN_FLOWS, RANK_FLOW)
    }
    fake = FakeHttp(_responses(holds=holds, balance=0))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    labels = [label for label, _, _ in steps]
    # 领取型任务都在，纯判断步骤（识别资格/设置 flow/标记）仍静默
    assert any("遍历专属礼资格" in label for label in labels)
    assert any("领取 535081" in label for label in labels)
    assert any("领取 535082" in label for label in labels)
    assert any("逐次抽奖" in label for label in labels)
    assert not any("识别每日幸运币" in label for label in labels)
    # 每个跳过任务都带结论，用户能看懂为何没领
    skip_details = [detail for _, status, detail in steps if status == "skipped"]
    assert skip_details
    assert all(
        any(word in detail for word in ("已领取", "无可领取", "条件不满足", "未抽奖"))
        for detail in skip_details
    )
    assert not any("变量已更新" in detail or "条件不成立" in detail
                   for _, _, detail in steps)


def test_skips_pools_and_signup_even_if_qualified() -> None:
    """即便所有 flow 都 giftQualified=1，池和报名任务也不能被领取。"""
    holds = {
        str(flow): {"remain": 1, "total": 1, "giftQualified": 1}
        for flow in NON_GIFT_FLOWS
    }
    fake = FakeHttp(_responses(holds=holds, balance=0))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    claimed = [call[3]["flowId"] for call in fake.calls if "flowId" in call[3]]
    assert claimed == [str(QUALIFICATION_FLOW), str(BALANCE_FLOW)]


def test_done_word_on_claim_is_skip() -> None:
    resp = _responses(holds={"535013": {"remain": 1, "total": 1, "giftQualified": 1}})
    resp[535013] = _response({"ret": 1, "msg": "已领取过"})
    fake = FakeHttp(resp)
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    assert any("已领取" in detail for _, _, detail in steps)


def test_query_login_invalid_raises() -> None:
    fake = FakeHttp(
        {QUALIFICATION_FLOW: {"ret": 7006, "msg": "tourist mode", "data": {}}}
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
    fake = FakeHttp(_responses(balance=0))
    steps: list[tuple[str, str, str]] = []
    get_activity("xinyue_carnival").run(_ctx(fake, steps, xy=False))

    headers = fake.calls[0][2]
    assert headers["T-ACCOUNT-TYPE"] == "qq"
    assert headers["T-OPENID"] == "903467977"
    assert headers["T-ACCESS-TOKEN"] == "test-skey"


def test_draws_by_balance() -> None:
    """25 币 → 抽 2 次（每次10币，剩余5币保留）。"""
    fake = FakeHttp(_responses(balance=25))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    lottery_calls = [
        call for call in fake.calls if call[3].get("flowId") == str(LOTTERY_FLOW)
    ]
    assert len(lottery_calls) == 2


def test_no_draw_without_balance() -> None:
    """不足 10 币不抽奖。"""
    fake = FakeHttp(_responses(balance=9))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))
    assert result.success is True
    assert not any(call[3].get("flowId") == str(LOTTERY_FLOW) for call in fake.calls)


def test_lottery_role_error_soft_skips() -> None:
    """未绑定角色时抽奖错误软跳，不影响活动整体成功。"""
    resp = _responses(balance=30)
    resp[LOTTERY_FLOW] = _response({"ret": 40006, "msg": "请绑定角色后再来"})
    fake = FakeHttp(resp)
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    assert any("40006" in detail for _, _, detail in steps)
    # 循环子步骤的跳过必须作为独立事件冒泡到 UI，否则用户看不出失败在哪一步
    assert any(
        status == "skipped" and "40006" in detail for _, status, detail in steps
    )


def test_rank_reward_at_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """12/18 10:00 起领取积分名次奖励。"""
    monkeypatch.setitem(expressions.FUNCTIONS, "ts", lambda: RANK_OPEN_TS)
    fake = FakeHttp(_responses(balance=0, rank_open=True))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    claimed = [call[3]["flowId"] for call in fake.calls if "flowId" in call[3]]
    assert str(RANK_FLOW) in claimed
    assert any("积分名次奖励领取成功" in detail for _, _, detail in steps)


def test_rank_reward_not_ready_before_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """未到 12/18 10:00 时即使有资格也不请求。"""
    monkeypatch.setitem(expressions.FUNCTIONS, "ts", lambda: BEFORE_RANK_TS)
    fake = FakeHttp(_responses(balance=0, rank_open=True))
    steps: list[tuple[str, str, str]] = []
    result = get_activity("xinyue_carnival").run(_ctx(fake, steps))

    assert result.success is True
    assert not any(call[3].get("flowId") == str(RANK_FLOW) for call in fake.calls)
    assert any(
        "积分名次奖励" in label and "未到时间或无资格" in detail
        for label, _, detail in steps
    )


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
