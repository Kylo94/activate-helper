"""荣耀镖局（xinyue_escort）流程测试。

覆盖：三档运镖、抽奖、组队三种模式、失败分支、满勤门槛、频率控制。
重点验证「无需抓包密文」——所有请求都走 WPE 明文 JSON。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

import app.activities.builtin.xinyue_escort as escort
import app.services.role_binding as role_binding
from app.activities.base import ActivityContext
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(
        self,
        responses: dict[int, dict[str, Any] | list[dict[str, Any]]],
        *,
        extra_urls: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self._responses = responses
        self._extra_urls = extra_urls or {}
        self.calls: list[int] = []
        self.calls_by_url: list[str] = []
        self.payloads: list[dict[str, Any]] = []
        self.appids: list[str] = []

    def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls_by_url.append(url)
        self.payloads.append(json)
        self.appids.append(headers.get("t-appid", ""))
        if url != escort.WPE_URL:
            return (self._extra_urls.get(url) or [{}]).pop(0)
        flow = int(json["flow_id"])
        self.calls.append(flow)
        value = self._responses.get(flow, {"ret": 0, "msg": "", "data": '{"ret":0}'})
        if isinstance(value, list):
            return value.pop(0) if len(value) > 1 else value[0]
        return value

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


def _ok(value: int | None = None, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"ret": 0}
    if value is not None:
        data["value"] = value
    data.update(extra)
    return {"ret": 0, "msg": "", "data": json.dumps(data)}


def _ctx(
    fake: FakeHttp,
    steps: list[tuple[str, str, str]],
    credentials: dict[str, str] | None = None,
) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o123", platform="qq"),
        uin="o123",
        skey="skey",
        openid="qc-openid",
        access_token="qc-token",
        credentials={"xy_openid": "oid", "xy_token": "tok", **(credentials or {})},
        http=fake,  # type: ignore[arg-type]
        device_id="d" * 64,
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


def _base_responses(**overrides: Any) -> dict[int, dict[str, Any]]:
    responses: dict[int, dict[str, Any]] = {
        131143: _ok(),
        131323: _ok(),
        131322: _ok(),
        131305: _ok(),
        131432: _ok(),
        131051: _ok(remain=0),
        131664: _ok(remain=1),
        131665: _ok(remain=0),
        131666: _ok(remain=1),
        131667: _ok(remain=1),
        131669: _ok(remain=0),
        131670: _ok(remain=1),
    }
    responses.update(overrides)
    return responses


def _base_responses_with(*pairs: Any) -> dict[int, dict[str, Any]]:
    responses = _base_responses()
    for flow, response in zip(pairs[::2], pairs[1::2], strict=True):
        responses[int(flow)] = response
    return responses


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)
    monkeypatch.setattr(escort.time, "sleep", lambda _: None)


def test_escort_runs_all_flows_without_cipher() -> None:
    """三档运镖/加成/抽奖查询都走 WPE 明文 JSON，不需要任何抓包密文。"""
    fake = FakeHttp(_base_responses())
    result = escort.XinyueEscortActivity().run(_ctx(fake, []))

    assert result.success is True
    assert all(flow in fake.calls for flow in (131323, 131322, 131305, 131432))
    assert all(escort.WPE_URL == url for url in fake.calls_by_url)
    assert fake.appids and set(fake.appids) == {"1101958653"}
    for payload in fake.payloads:
        assert payload["biz_id"] == "tgclub"
        assert payload["act_id"] == "15488"
        json.loads(payload["data"])


def test_task_summary_shows_both_mine_and_teammate() -> None:
    fake = FakeHttp(_base_responses())
    result = escort.XinyueEscortActivity().run(_ctx(fake, []))

    assert any("初高(自己)|初高(队友)" in d for d in result.details)


def test_already_done_escort_is_skipped_not_failed() -> None:
    done = {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"今日已完成"}'}
    fake = FakeHttp(_base_responses_with(131323, done))
    steps: list[tuple[str, str, str]] = []
    result = escort.XinyueEscortActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert any("高级运镖今日已完成" in d for d in result.details)
    assert ("高级运镖", "skipped") in [(s[0], s[1]) for s in steps]


def test_no_team_escort_is_skipped() -> None:
    no_team = {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"请先组队再来参与"}'}
    fake = FakeHttp(_base_responses_with(131323, no_team))
    steps: list[tuple[str, str, str]] = []
    escort.XinyueEscortActivity().run(_ctx(fake, steps))

    assert ("高级运镖", "skipped") in [(s[0], s[1]) for s in steps]


def test_maintenance_skips_whole_activity() -> None:
    maintaining = {
        "ret": 0,
        "msg": "正在维护，详情请查看官网公告",
        "data": '{"ret":40006,"msg":"正在维护"}',
    }
    fake = FakeHttp(_base_responses_with(131143, maintaining))
    result = escort.XinyueEscortActivity().run(_ctx(fake, []))

    assert result.skipped is True
    assert "维护" in result.message
    assert 131323 not in fake.calls


def test_lottery_repeats_by_remaining_tickets() -> None:
    fake = FakeHttp(_base_responses_with(131051, _ok(remain=2)))
    steps: list[tuple[str, str, str]] = []
    result = escort.XinyueEscortActivity().run(_ctx(fake, steps))

    assert fake.calls.count(131324) == 2
    assert any("第1次抽奖" in d for d in result.details)
    assert any("第2次抽奖" in d for d in result.details)


def test_lottery_stops_when_no_team() -> None:
    no_team = {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"请先组队再来参与"}'}
    fake = FakeHttp(_base_responses_with(131051, _ok(remain=3), 131324, no_team))
    escort.XinyueEscortActivity().run(_ctx(fake, []))

    assert fake.calls.count(131324) == 1


def test_missing_tickets_short_circuits() -> None:
    ctx = _ctx(FakeHttp(_base_responses()), [])
    ctx.credentials = {}
    result = escort.XinyueEscortActivity().run(ctx)

    assert result.success is False
    assert result.category == "login_invalid"


def test_default_team_mode_does_not_touch_team_flows() -> None:
    fake = FakeHttp(_base_responses())
    escort.XinyueEscortActivity().run(_ctx(fake, []))

    assert not any(flow in fake.calls for flow in (131104, 131114, 131113, 131103))


def test_manual_team_joins_configured_code() -> None:
    responses = _base_responses_with(
        131104, {"ret": 50003, "msg": "网络繁忙", "data": ""},
        131114, {
            "ret": 0,
            "msg": "",
            "data": json.dumps(
                {"ret": 0, "teamInfo": {"teamCode": "DNF123", "teamMemberNum": 1}}
            ),
        },
        131113, {
            "ret": 0,
            "msg": "",
            "data": json.dumps({"ret": 0, "teamInfo": {"teamCode": "DNF123"}}),
        },
    )
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "manual", "xy_team_code": "DNF123"},
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert any("已加入队伍 DNF123" in d for d in result.details)
    assert 131114 in fake.calls and 131113 in fake.calls
    assert 131103 not in fake.calls


def test_manual_team_reuses_existing_team() -> None:
    responses = _base_responses_with(
        131104, {
            "ret": 0,
            "msg": "",
            "data": json.dumps({"ret": 0, "code": "DNFNEW"}),
        },
    )
    fake = FakeHttp(responses)
    ctx = _ctx(fake, [], {"xy_team_mode": "manual"})
    result = escort.XinyueEscortActivity().run(ctx)

    assert any("当前已有队伍 DNFNEW" in d for d in result.details)
    assert 131103 not in fake.calls


def test_manual_team_creates_when_not_existing() -> None:
    responses = _base_responses_with(
        131104,
        [
            {"ret": 50003, "msg": "网络繁忙", "data": ""},
            _ok(code="DNFNEW"),
        ],
    )
    fake = FakeHttp(responses)
    ctx = _ctx(fake, [], {"xy_team_mode": "manual"})
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131103 in fake.calls
    assert any("已创建队伍 DNFNEW" in d for d in result.details)


def test_count_recent_escort_awards() -> None:
    now = datetime(2026, 12, 7, 12, 0, 0)
    records = [
        {"gift_id": "4748214", "gift_time": "2026-12-01 10:00:00"},
        {"gift_id": "4748279", "gift_time": "2026-11-24 10:00:00"},
        {"gift_id": "999", "gift_name": "高级运镖令奖励", "gift_time": "2026-11-23 10:00:00"},
        {"gift_id": "4748280", "gift_time": "2026-12-07 10:00:00"},
        {"gift_id": "4748280", "gift_time": "2026-11-01 10:00:00"},
    ]
    assert escort.count_recent_escort_awards(records, now) == 3


def test_auto_match_requires_six_awards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(escort, "now_in_tz", lambda _: datetime(2026, 12, 7, 12, 0, 0))
    records = [
        {"gift_id": "4748214", "gift_time": "2026-12-01 10:00:00"}
        for _ in range(3)
    ]
    fake = FakeHttp(
        _base_responses(),
        extra_urls={escort.WPE_GIFT_RECORD_URL: [{"ret": 0, "records": records}]},
    )
    ctx = _ctx(fake, [], {"xy_team_mode": "auto"})
    result = escort.XinyueEscortActivity().run(ctx)

    assert any("3/6 次" in d for d in result.details)
    assert 131104 not in fake.calls


def test_auto_match_calls_third_party_when_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(escort, "now_in_tz", lambda _: datetime(2026, 12, 7, 12, 0, 0))

    class FakeResp:
        def json(self) -> dict[str, Any]:
            return {"code": 0, "data": {"team_id": "DNFMATCH"}}

    def fake_post(url: str, *, json: Any, timeout: float) -> FakeResp:
        assert url.endswith("/req_team")
        return FakeResp()

    import requests

    monkeypatch.setattr(requests, "post", fake_post)
    records = [
        {"gift_id": "4748214", "gift_time": "2026-12-01 10:00:00"}
        for _ in range(6)
    ]
    responses = _base_responses_with(
        131114, {
            "ret": 0,
            "msg": "",
            "data": json.dumps(
                {"ret": 0, "teamInfo": {"teamCode": "DNFMATCH"}}
            ),
        },
        131113, {"ret": 0, "msg": "", "data": json.dumps({"ret": 0})},
    )
    fake = FakeHttp(
        responses,
        extra_urls={escort.WPE_GIFT_RECORD_URL: [{"ret": 0, "records": records}]},
    )
    ctx = _ctx(fake, [], {"xy_team_mode": "auto"})
    result = escort.XinyueEscortActivity().run(ctx)

    assert any("已通过匹配服务加入队伍 DNFMATCH" in d for d in result.details)
    assert 131113 in fake.calls
