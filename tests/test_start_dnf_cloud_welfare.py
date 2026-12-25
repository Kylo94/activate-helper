"""START 云游戏 DNF 福利：配置解析、任务领取与抽奖测试。"""

from __future__ import annotations

import json
from typing import Any

import pytest

import app.activities.builtin.start_dnf_cloud_welfare as start_activity
import app.activities.start_common as sc
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount

TOKEN = "start-token-test"


def test_cloud_welfare_has_no_end_date() -> None:
    """用户确认长期有效：起止时间均为空，不再使用 2032 占位截止。"""
    assert start_activity.StartDnfCloudWelfareActivity.start_time == ""
    assert start_activity.StartDnfCloudWelfareActivity.end_time == ""


def _act_data() -> dict[str, Any]:
    dnf = {
        "ams_flow_id1": {"lottery": 617, "query_ticket": 616},
        "ams_flow_id2": {"lottery": 2548, "query_ticket": 2547},
    }
    tasks = [
        {
            "task_id": "t1",
            "name": "每日启动DNF云游戏",
            "present_type": 2,
            "ams_cfg": json.dumps({"activity_id": 320, "flow_id": 2550}),
        },
        {
            "task_id": "t2",
            "name": "每周活跃30分钟",
            "present_type": 2,
            "ams_cfg": json.dumps({"activity_id": 320, "flow_id": 2551}),
        },
        {
            "task_id": "t3",
            "name": "未完成任务",
            "present_type": 2,
            "ams_cfg": json.dumps({"activity_id": 320, "flow_id": 2552}),
        },
    ]
    return {
        "title": "会员夏日福利放送",
        "page": {
            "module_list": [
                {"element_list": [{"type": "dnf", "value": json.dumps(dnf)}]},
                {"element_list": [{"tasks": tasks}]},
            ]
        },
    }


class FakeHttp:
    def __init__(
        self,
        *,
        statuses: dict[str, Any] | None = None,
        tickets: dict[int, int] | None = None,
        claim_errors: dict[str, dict[str, Any]] | None = None,
        ticket_errors: dict[int, dict[str, Any]] | None = None,
    ) -> None:
        self.act_data = _act_data()
        self.statuses = statuses or {
            "t1": {"task_status": 2},
            "t2": {"task_status": 3},
            "t3": {"task_status": 1},
        }
        self.tickets = tickets or {616: 1, 2547: 0}
        self.claim_errors = claim_errors or {}
        self.ticket_errors = ticket_errors or {}
        self.calls: list[tuple[int, int, dict[str, Any]]] = []

    def post_json(
        self,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        cookies: str = "",
    ) -> dict[str, Any]:
        assert headers and headers.get("start_token") == TOKEN
        assert url.startswith(sc.MY_BASE_URL)
        body = json or {}
        if url.endswith(sc.QUERY_ACT_PATH):
            return {"code": 0, "data": self.act_data}
        assert url.endswith(sc.PAAS_FLOW_PATH)
        assert params and params.get("act_client_type") == sc.ACT_CLIENT_TYPE
        activity_id = int(body["activity_id"])
        flow_id = int(body["flow_id"])
        ext = body.get("ext_data") or {}
        self.calls.append((activity_id, flow_id, ext))
        if (activity_id, flow_id) == (sc.QUERY_STATUS_ACTIVITY_ID, sc.QUERY_STATUS_FLOW_ID):
            if "code" in self.statuses:
                return self.statuses
            assert ext.get("act_version") == 1
            assert set(str(ext.get("act_list", "")).split(",")) == {"t1", "t2", "t3"}
            return {"code": 0, "data": self.statuses}
        if flow_id in (616, 2547):
            if flow_id in self.ticket_errors:
                return self.ticket_errors[flow_id]
            return {"code": 0, "data": {"ticket": self.tickets.get(flow_id, 0)}}
        if flow_id in (617, 2548):
            return {"code": 0, "data": {"iPackageId": "8304076", "sPackageName": "+10增幅券"}}
        task_id = str(ext.get("act_list") or "")
        if task_id in self.claim_errors:
            return self.claim_errors[task_id]
        return {"code": 0, "data": {"iPackageId": "8304076"}}


def _ctx(http: FakeHttp, token: str = TOKEN) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o100", platform="qq"),
        uin="o100",
        skey="skey",
        credentials={"start_token": token},
        http=http,  # type: ignore[arg-type]
    )


def test_parse_start_token_accepts_raw_cookie_and_url() -> None:
    assert sc.parse_start_token(TOKEN) == TOKEN
    assert sc.parse_start_token(f"uid=1; start_token={TOKEN}; x=2") == TOKEN
    assert sc.parse_start_token(f"https://my.start.qq.com/?start_token={TOKEN}") == TOKEN
    assert sc.parse_start_token("uid=1; x=2") == ""


def test_parse_activity_config_extracts_dnf_flows_and_tasks() -> None:
    config, tasks = sc.parse_activity_config(_act_data())
    assert config["ams_flow_id1"]["lottery"] == 617
    assert set(tasks) == {"t1", "t2", "t3"}
    assert sc.task_flow(tasks["t1"]) == (320, 2550)
    assert sc.task_ids(tasks) == ["t1", "t2", "t3"]


def test_run_claims_claimable_task_and_draws_ticket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(start_activity.time, "sleep", lambda _: None)
    http = FakeHttp()
    steps: list[tuple[str, str]] = []
    ctx = _ctx(http)
    ctx.on_step = lambda label, status, detail: steps.append((label, status))

    result = start_activity.StartDnfCloudWelfareActivity().run(ctx)

    assert result.success and not result.skipped
    assert "领取 1 项，跳过 2 项" in result.message
    assert (320, 2550, {"act_list": "t1"}) in http.calls
    assert (1, 559, {"act_version": 1, "act_list": "t1,t2,t3"}) in http.calls
    assert (320, 616, {}) in http.calls
    assert (320, 617, {}) in http.calls
    assert any("中奖 1 次" in detail for detail in result.details)
    assert "每日启动DNF云游戏：可领取" in result.details
    assert "每周活跃30分钟：已领取" in result.details
    assert "未完成任务：未完成" in result.details
    assert ("领取-每日启动DNF云游戏", "success") in steps


def test_run_skips_when_token_missing() -> None:
    ctx = _ctx(FakeHttp(), token="")
    result = start_activity.StartDnfCloudWelfareActivity().run(ctx)
    assert result.skipped
    assert "start_token" in result.message


def test_run_skips_not_eligible_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(start_activity.time, "sleep", lambda _: None)
    http = FakeHttp(claim_errors={"t1": {"code": 22076, "message": "need+bind+role"}})
    result = start_activity.StartDnfCloudWelfareActivity().run(_ctx(http))
    assert result.success and not result.skipped
    assert "跳过 3 项" in result.message  # t1 未绑定 + t2 已领取 + t3 未完成
    assert "领取 0 项" in result.message


def test_run_raises_login_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(start_activity.time, "sleep", lambda _: None)
    http = FakeHttp(statuses={"code": 22001, "message": "login+expired", "data": None})
    with pytest.raises(ActivityError) as exc:
        start_activity.StartDnfCloudWelfareActivity().run(_ctx(http))
    assert exc.value.kind is ErrorKind.LOGIN_INVALID


def test_run_skips_lottery_when_game_account_unbound(monkeypatch: pytest.MonkeyPatch) -> None:
    """未绑定游戏账号时抽奖券查询应逐项跳过，而不是把整个活动判为失败。"""
    monkeypatch.setattr(start_activity.time, "sleep", lambda _: None)
    http = FakeHttp(
        tickets={616: 1, 2547: 0},
        ticket_errors={616: {"code": 22069, "message": "not+bind+account"}},
    )
    steps: list[tuple[str, str]] = []
    ctx = _ctx(http)
    ctx.on_step = lambda label, status, detail: steps.append((label, status))
    result = start_activity.StartDnfCloudWelfareActivity().run(ctx)
    assert result.success and not result.skipped
    assert any("跳过" in detail and "not bind account" in detail for detail in result.details)
    assert ("幸运抽奖查询抽奖券", "skipped") in steps
    assert not any("失败" in detail for detail in result.details)
    assert "幸运抽奖跳过：not bind account" in result.details
