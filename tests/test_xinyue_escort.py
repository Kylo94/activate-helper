"""荣耀镖局（xinyue_escort）流程测试。

覆盖：三档运镖、抽奖、本地组队/手动组队、失败分支、频率控制。
重点验证「无需抓包密文」——所有请求都走 WPE 明文 JSON。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import app.activities.builtin.xinyue_escort as escort
import app.services.role_binding as role_binding
from app import escort_team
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
    *,
    account_id: int = 1,
) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=account_id, name="大号", uin="o123", platform="qq"),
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


@pytest.fixture
def _cache_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "escort_team_cache.json"
    monkeypatch.setattr(escort_team, "cache_path", lambda: path)
    return path


def test_local_leader_creates_team_and_writes_cache(
    _cache_path: Path,
) -> None:
    responses = _base_responses_with(
        131104,
        [
            {"ret": 50003, "msg": "网络繁忙", "data": ""},
            _ok(code="DNFLEADER"),
        ],
        131103, _ok(),
    )
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "local_leader", "xy_team_partner": "2"},
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131103 in fake.calls
    assert escort_team.read_team_cache(1) == "DNFLEADER"
    assert any("已创建队伍 DNFLEADER 并写入队伍缓存" in d for d in result.details)


def test_local_leader_reuses_existing_team(_cache_path: Path) -> None:
    responses = _base_responses_with(131104, _ok(code="DNFEXIST"))
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "local_leader", "xy_team_partner": "2"},
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131103 not in fake.calls
    assert escort_team.read_team_cache(1) == "DNFEXIST"
    assert any("已刷新队伍缓存" in d for d in result.details)


def test_local_member_joins_by_cached_team_id(_cache_path: Path) -> None:
    escort_team.write_team_cache(1, "DNFLEADER", member_account_id=2)
    responses = _base_responses_with(
        131104, {"ret": 50003, "msg": "网络繁忙", "data": ""},
        131114, {
            "ret": 0,
            "msg": "",
            "data": json.dumps(
                {"ret": 0, "teamInfo": {"teamCode": "DNFLEADER"}}
            ),
        },
        131113, {
            "ret": 0,
            "msg": "",
            "data": json.dumps({"ret": 0, "teamInfo": {"teamCode": "DNFLEADER"}}),
        },
    )
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "local_member", "xy_team_partner": "1"},
        account_id=2,
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131114 in fake.calls and 131113 in fake.calls
    assert 131103 not in fake.calls
    assert any("已按队伍缓存加入队伍 DNFLEADER" in d for d in result.details)


def test_local_member_skips_when_cache_empty(_cache_path: Path) -> None:
    responses = _base_responses_with(
        131104, {"ret": 50003, "msg": "网络繁忙", "data": ""},
    )
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "local_member", "xy_team_partner": "1"},
        account_id=2,
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131114 not in fake.calls
    assert any("等待队长建队" in d for d in result.details)


def test_local_member_skips_when_already_in_team(_cache_path: Path) -> None:
    responses = _base_responses_with(131104, _ok(code="DNFALREADY"))
    fake = FakeHttp(responses)
    ctx = _ctx(
        fake,
        [],
        {"xy_team_mode": "local_member", "xy_team_partner": "1"},
        account_id=2,
    )
    result = escort.XinyueEscortActivity().run(ctx)

    assert 131113 not in fake.calls
    assert any("已加入队伍 DNFALREADY" in d for d in result.details)


def test_real_server_messages_are_skipped_not_failed() -> None:
    """龙神实测文案：当日运镖已用完 / 加成次数不足 / 无心悦资格，均非脚本失败。"""
    daily_limit = {"ret": 0, "msg": "", "data": '{"ret":40006,"msg":"每日只能完成一个任务哦"}'}
    bonus_not_ready = {
        "ret": 0, "msg": "", "data": '{"ret":40006,"msg":"运镖任务没有完成，不能领取"}'
    }
    responses = _base_responses_with(
        131323, daily_limit,
        131322, daily_limit,
        131305, daily_limit,
        131432, bonus_not_ready,
    )
    fake = FakeHttp(responses)
    steps: list[tuple[str, str, str]] = []
    result = escort.XinyueEscortActivity().run(_ctx(fake, steps))

    assert result.success is True
    status_by_label = {label: status for label, status, _ in steps}
    assert status_by_label["高级运镖"] == "skipped"
    assert status_by_label["中级运镖"] == "skipped"
    assert status_by_label["初级运镖"] == "skipped"
    assert status_by_label["队伍幸运加成"] == "skipped"
    assert not any(status == "failed" for status in status_by_label.values())
    assert any("累计完成 3 次运镖" in d for d in result.details)


def test_no_qualification_is_skipped() -> None:
    """小号无心悦等级：服务端「仅限特邀或者心悦会员参与」按跳过处理。"""
    no_qual = {
        "ret": 0, "msg": "", "data": '{"ret":40006,"msg":"仅限特邀或者心悦会员参与"}'
    }
    fake = FakeHttp(_base_responses_with(131323, no_qual, 131432, no_qual))
    steps: list[tuple[str, str, str]] = []
    escort.XinyueEscortActivity().run(_ctx(fake, steps))

    status_by_label = {label: status for label, status, _ in steps}
    assert status_by_label["高级运镖"] == "skipped"
    assert status_by_label["队伍幸运加成"] == "skipped"


def test_build_role_dict_strips_leading_zero() -> None:
    """心悦战场绑定角色 game_open_id 无前导 0，WPE role 必须一致。"""
    role = DnfRole(
        role_id="48100914", role_name="Kylo一LS", service_id="13",
        service_name="东北一区", area_id="13", area_name="东北",
    )
    assert escort_team.build_role_dict(role, "o0903467977")["game_open_id"] == "903467977"
