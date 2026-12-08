"""DNF 井盖杯挑战赛：资格领取、经验累计、战令解锁与失败分支测试。"""

from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import app.activities.builtin.dnf_cover_challenge as covers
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
        response = self._responses.get(data.get("iFlowId", ""), _success())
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


def _used_holds() -> dict[str, Any]:
    holds: dict[str, Any] = {
        "week_wtask_dedup": {"iLeftNum": 0},
    }
    for week in range(1, 5):
        holds[f"total_all_reward_{week}"] = {"iUsedNum": 1}
    for index in range(1, 5):
        holds[f"daily_task{index}"] = {"iUsedNum": 1}
    for index in range(1, 5):
        holds[f"week_wtask{index}"] = {"iUsedNum": 1, "iLeftNum": 0}
    for level in range(1, 31):
        holds[f"total_lv_{level}"] = {"iUsedNum": 1}
    return holds


def _bound_init(**jdata: Any) -> dict[str, Any]:
    init_data: dict[str, Any] = {"jHolds": _used_holds(), "totalUexp": 0}
    init_data.update(jdata)
    return {
        covers.FLOW_BIND_QUERY: {
            "flowRet": {"iRet": "0"},
            "modRet": {"ret": 0},
            "jData": {"areaName": "浙江一区", "roleName": "测试角色"},
        },
        covers.FLOW_INIT: _success(**init_data),
    }


def _flows(fake: FakeHttp) -> list[str]:
    return [call[1]["iFlowId"] for call in fake.calls]


@pytest.fixture(autouse=True)
def _no_random(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(covers.mc, "_serial_num", lambda *_args: "AMS-TEST")


@pytest.fixture(autouse=True)
def _fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """固定业务时区时间：第1-3周已开放，第4周（12/14）未开放。"""
    fixed = datetime.datetime(2026, 12, 8, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(covers, "_now", lambda _ctx: fixed)


def _realstyle_success(**jdata: Any) -> dict[str, Any]:
    """真实网关返回形态：业务数据在 modRet.jData 下，没有 details。"""
    return {
        "flowRet": {"iRet": "0", "sMsg": "MODULE OK"},
        "modRet": {"ret": 0, "sMsg": "成功", "jData": jdata},
        "ret": 0,
        "msg": "ok",
    }


def test_registered() -> None:
    assert get_activity("dnf_cover_challenge").code == "dnf_cover_challenge"


def test_claims_available_items_and_exp() -> None:
    holds = _used_holds()
    holds["total_all_reward_1"] = {"iUsedNum": 0}
    holds["daily_task1"] = {"iUsedNum": 0}
    holds["week_wtask1"] = {"iUsedNum": 0}
    holds["week_wtask_dedup"] = {"iLeftNum": 2}
    holds["week_wtask3"] = {"iUsedNum": 0, "iLeftNum": 2}
    holds["week_wtask4"] = {"iUsedNum": 0, "iLeftNum": 1}
    holds["total_team"] = {"iUsedNum": 1}
    holds["total_lv_1"] = {"iUsedNum": 0}
    fake = FakeHttp(
        _bound_init(
            jHolds=holds,
            totalUexp=1000,
            teamList=[{"iRoleName": "a"}, {"iRoleName": "b"}],
        )
    )
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "成功 6 项" in result.message
    assert "战令经验 +450" in result.message
    assert _flows(fake) == [
        covers.FLOW_BIND_QUERY,
        covers.FLOW_INIT,
        covers.FLOW_ALL_REWARD,
        covers.FLOW_DAY_TASK[0],
        covers.FLOW_WEEK_TASK[0],
        covers.FLOW_WEEK_REPEAT[0],
        covers.FLOW_WEEK_REPEAT[0],
        covers.FLOW_LV_1_10,
    ]
    reward_ids = [call[1]["rewardId"] for call in fake.calls if "rewardId" in call[1]]
    assert reward_ids == ["1", "1"]  # 第1周见面礼、战令1级
    assert fake.calls[0][1]["query"] == "true"
    assert fake.calls[0][3]["iActivityId"] == covers.AMS_ACTIVITY_ID
    assert fake.calls[0][1]["eas_url"] == covers.ACT_URL
    assert fake.calls[0][2]["Referer"] == covers.ACT_URL
    assert "skey=test-skey" in fake.calls[0][2]["Cookie"]


def test_skips_when_role_not_bound() -> None:
    fake = FakeHttp(
        {
            covers.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 0},
                "jData": {},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert result.category == ErrorKind.NOT_ELIGIBLE.value
    assert "道聚城未绑定 DNF 角色" in result.message
    assert _flows(fake) == [covers.FLOW_BIND_QUERY]


def test_auto_binds_role_with_ams_proof(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttp(
        {
            covers.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 0},
                "jData": {},
            },
            covers.FLOW_BIND_COMMIT: _success(),
            covers.FLOW_INIT: _success(jHolds=_used_holds(), totalUexp=0),
        }
    )

    from app.services.role_binding import DnfRole

    proof = DnfRole(
        role_id="48100914",
        role_name="Kylo一LS",
        service_id="13",
        service_name="东北一区",
        area_id="32",
        area_name="东北",
        force_id="12",
        checkparam="dnf|yes|903467977|13|48100914*48336964",
        md5str="F8660B2FCE6D31973BDDEEB1F69F8846",
    )
    monkeypatch.setattr(
        "app.services.role_binding.RoleBindingService.resolve_role_with_proof",
        lambda self, details=None: proof,
    )
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert any(label == "自动绑定活动角色" and status == "success" for label, status, _ in steps)
    commit = next(c for c in fake.calls if c[1]["iFlowId"] == covers.FLOW_BIND_COMMIT)
    assert commit[1]["sRoleId"] == "48100914"
    assert commit[1]["sArea"] == "13"
    assert commit[1]["sPartition"] == "32"
    assert "%7C" in commit[1]["ams_checkparam"]
    assert commit[1]["ams_md5str"] == "F8660B2FCE6D31973BDDEEB1F69F8846"


def test_skips_when_all_already_claimed() -> None:
    fake = FakeHttp(_bound_init())
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "成功 0 项" in result.message
    assert _flows(fake) == [covers.FLOW_BIND_QUERY, covers.FLOW_INIT]
    assert any(status == "skipped" for _, status, _ in steps)


def test_login_invalid_raises() -> None:
    fake = FakeHttp(
        {
            covers.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 101, "sMsg": "非常抱歉，请先登录！"},
            }
        }
    )
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.LOGIN_INVALID
    assert "请先登录" in str(exc.value)


def test_missing_credential_short_circuits() -> None:
    fake = FakeHttp()
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(
        _ctx(fake, steps, skey="", openid="", access_token="")
    )

    assert result.success is False
    assert result.category == ErrorKind.LOGIN_INVALID.value
    assert fake.calls == []


def test_soft_failure_on_unmet_condition_continues() -> None:
    holds = _used_holds()
    holds["total_all_reward_1"] = {"iUsedNum": 0}
    holds["daily_task1"] = {"iUsedNum": 0}
    fake = FakeHttp(_bound_init(jHolds=holds))
    fake._responses[covers.FLOW_ALL_REWARD] = {
        "flowRet": {"iRet": "0"},
        "modRet": {"ret": 1, "sMsg": "未完成任务，无法领取"},
    }
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert covers.FLOW_ALL_REWARD in _flows(fake)
    assert covers.FLOW_DAY_TASK[0] in _flows(fake)
    assert any(
        label == "第1周见面礼" and status == "skipped" for label, status, _ in steps
    )


def test_risk_control_aborts_claims() -> None:
    holds = _used_holds()
    holds["total_all_reward_1"] = {"iUsedNum": 0}
    fake = FakeHttp(_bound_init(jHolds=holds))
    fake._responses[covers.FLOW_ALL_REWARD] = {
        "flowRet": {"iRet": "0"},
        "modRet": {"ret": -1, "sMsg": "操作过于频繁，请稍后再试"},
    }
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.RISK_CONTROL
    assert covers.FLOW_DAY_TASK[0] not in _flows(fake)


def test_level_rewards_limited_by_team_size() -> None:
    holds = _used_holds()
    for level in range(1, 31):
        holds[f"total_lv_{level}"] = {"iUsedNum": 0}
    holds["total_team"] = {"iUsedNum": 1}
    fake = FakeHttp(
        _bound_init(
            jHolds=holds,
            totalUexp=25000,
            teamList=[{"iRoleName": "a"}, {"iRoleName": "b"}],
        )
    )
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    level_calls = [call[1]["iFlowId"] for call in fake.calls if "rewardId" in call[1]]
    assert level_calls.count(covers.FLOW_LV_1_10) == 10
    assert level_calls.count(covers.FLOW_LV_11_20) == 10
    assert covers.FLOW_LV_21_30 not in level_calls
    assert any("3 人队伍解锁" in detail for _, _, detail in steps)


def test_level_flow_selection() -> None:
    assert covers._level_flow(1) == covers.FLOW_LV_1_10
    assert covers._level_flow(10) == covers.FLOW_LV_1_10
    assert covers._level_flow(11) == covers.FLOW_LV_11_20
    assert covers._level_flow(20) == covers.FLOW_LV_11_20
    assert covers._level_flow(21) == covers.FLOW_LV_21_30
    assert covers._level_flow(30) == covers.FLOW_LV_21_30


def test_qc_credential_fallback() -> None:
    fake = FakeHttp(_bound_init())
    steps: list[tuple[str, str, str]] = []

    covers.DnfCoverChallengeActivity().run(
        _ctx(fake, steps, skey="", openid="o-abc", access_token="t-abc")
    )

    assert "acctype=qc" in fake.calls[0][2]["Cookie"]
    assert "appid=101491592" in fake.calls[0][2]["Cookie"]


def test_init_reads_modret_jdata() -> None:
    """根因回归：真实网关把 jHolds/totalUexp 放在 modRet.jData 下。"""
    holds = _used_holds()
    holds["total_all_reward_1"] = {"iUsedNum": 0}
    holds["total_lv_1"] = {"iUsedNum": 0}  # 1级可领（经验1000刚好达标）
    fake = FakeHttp(
        {
            covers.FLOW_BIND_QUERY: {
                "flowRet": {"iRet": "0"},
                "modRet": {"ret": 0, "jData": {"areaName": "浙江一区"}},
            },
            covers.FLOW_INIT: _realstyle_success(
                jHolds=holds, totalUexp=1000, teamList=[{"iRoleName": "a"}]
            ),
        }
    )
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    # 能读到累计经验，才会按经验去领战令1级
    assert any("战令累计经验 1000" in d for d in result.details)
    assert covers.FLOW_ALL_REWARD in _flows(fake)
    assert covers.FLOW_LV_1_10 in _flows(fake)


def test_week4_not_open_is_soft_skipped_not_abort() -> None:
    """根因回归：第4周未开放时软跳过，不能中断后续任务与领取列表。"""
    holds = _used_holds()
    # 前3周已领取，第4周未开放且服务端会回「暂未开放领取」（这里连请求都不应发）
    holds["total_all_reward_4"] = {"iUsedNum": 0}
    holds["daily_task1"] = {"iUsedNum": 0}
    holds["week_wtask1"] = {"iUsedNum": 0}
    fake = FakeHttp(_bound_init(jHolds=holds, totalUexp=1000))
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True, result.message
    flows = _flows(fake)
    # 第4周见面礼未开放，不发请求；后续每日/每周任务照常执行
    assert flows.count(covers.FLOW_ALL_REWARD) == 0
    assert covers.FLOW_DAY_TASK[0] in flows
    assert covers.FLOW_WEEK_TASK[0] in flows
    assert any("第4周见面礼：尚未开放" in d for d in result.details)
    assert any(label == "第4周见面礼" and status == "skipped" for label, status, _ in steps)


def test_not_open_message_classified_soft() -> None:
    """「暂未开放领取」应归为可预期跳过，而非硬失败。"""
    from app.activities.milo_common import classify_error

    kind = classify_error(
        {
            "flowRet": {"iRet": "0"},
            "modRet": {"ret": 1, "sMsg": "抱歉，该奖励暂未开放领取！"},
        }
    )
    assert kind is ErrorKind.NOT_ELIGIBLE


def test_insufficient_exp_still_emits_battlepass_log() -> None:
    """经验不足不发领取请求，但必须输出战令检查日志，不能静默无痕。"""
    holds = _used_holds()
    for level in range(1, 31):
        holds[f"total_lv_{level}"] = {"iUsedNum": 0}
    fake = FakeHttp(_bound_init(jHolds=holds, totalUexp=250, uexp=250))
    steps: list[tuple[str, str, str]] = []

    result = covers.DnfCoverChallengeActivity().run(_ctx(fake, steps))

    assert result.success is True
    flows = _flows(fake)
    assert covers.FLOW_LV_1_10 not in flows
    assert covers.FLOW_LV_11_20 not in flows
    assert covers.FLOW_LV_21_30 not in flows
    battlepass_steps = [
        detail for label, status, detail in steps if label == "战令奖励" and status == "skipped"
    ]
    assert len(battlepass_steps) == 1
    assert "累计经验 250" in battlepass_steps[0]
    assert "距 1 级还差 750" in battlepass_steps[0]
    assert "30 级未达标" in battlepass_steps[0]
    assert any("战令奖励：领取 0 级" in d for d in result.details)

