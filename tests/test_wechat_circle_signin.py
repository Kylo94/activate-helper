"""微信游戏圈签到活动：自动签到 + 领奖改为手动提醒（不触网）。

真机验证：领奖动作走微信原生 webTransfer 通道，脚本复现的普通 HTTP 请求
会被服务端以 197033706 拒绝。因此本活动只自动签到，奖励改为提醒手动领取，
绝不发送 action_send_reward 请求，避免误报「已领取」。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast

import pytest

from app.activities.base import ActivityContext
from app.models import GameAccount

_PLUGIN = (
    Path(__file__).resolve().parents[1] / "data" / "paid_activities" / "wechat_circle_signin.py"
)
_spec = importlib.util.spec_from_file_location("wechat_circle_signin_test_plugin", _PLUGIN)
assert _spec and _spec.loader
_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_plugin)


def _act_info_resp(*, today_signed: bool, claimable: bool, is_reg: bool = True) -> dict[str, Any]:
    """构造 getacsactinfo 的返回，只填活动用到的组件。"""
    sign_conf: list[dict[str, Any]] = (
        [{"sign_in_count_day": 1, "title": "第1天", "reward_id": "730001", "sign_in_status": 2}]
        if claimable
        else []
    )
    reward_list: list[dict[str, Any]] = (
        [{"reward_id": "730001", "received_count": 0}] if claimable else []
    )
    crm = {
        "sign_in": {
            "component_result_list": [
                {
                    "key": _plugin.SIGN_IN_COMPONENT,
                    "action_data_map": {
                        "action_get_sign_in_init_info": {
                            "sign_in_total_count": 2,
                            "is_today_sign_in": today_signed,
                            "sign_in_conf_list": sign_conf,
                        }
                    },
                }
            ]
        },
        "game_role": {
            "component_result_list": [
                {
                    "key": _plugin.ROLE_COMPONENT,
                    "action_data_map": {
                        "action_get_init_info": {
                            "user_partition_info": {"is_reg": is_reg, "ck": "qq"}
                        }
                    },
                }
            ]
        },
        "reward_send": {
            "component_result_list": [
                {
                    "key": _plugin.REWARD_COMPONENT,
                    "action_data_map": {"action_get_reward_detail": {"reward_list": reward_list}},
                }
            ]
        },
        "acs_act_base": {
            "component_result_list": [
                {
                    "key": "1",
                    "action_data_map": {"action_get_act_info": {"act_title": "签到有礼"}},
                }
            ]
        },
    }
    return {"errcode": 0, "errmsg": "ok", "data": {"component_results_map": crm}}


class _Recorder:
    def __init__(self) -> None:
        self.actions: list[dict[str, Any]] = []
        self.steps: list[tuple[str, str, str]] = []

    def get_act_info(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self.info_resp

    def action(self, ctx: Any, *, actions: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.actions.append(actions)
        return {"errcode": 0, "errmsg": "ok"}

    def emit(self, label: str, status: str, detail: str = "") -> None:
        self.steps.append((label, status, detail))


def _ctx(rec: _Recorder) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001", platform="qq"),
        uin="o10001",
        skey="@skey",
        credentials={"wechat_game_url": "https://game.weixin.qq.com/x?key=k&uin=u&pass_ticket=p"},
        http=cast("Any", object()),
        on_step=rec.emit,
    )


def _run(monkeypatch: pytest.MonkeyPatch, rec: _Recorder) -> Any:
    monkeypatch.setattr(_plugin.acs, "parse_wechat_game_url", lambda raw: {"key": "k"})
    monkeypatch.setattr(_plugin.acs, "get_act_info", rec.get_act_info)
    monkeypatch.setattr(_plugin.acs, "action", rec.action)
    activity = _plugin.WechatCircleSigninActivity(resolve_role=lambda *_: None)
    return activity.run(_ctx(rec))


def test_signs_in_and_reminds_claim_without_http_reward(monkeypatch: pytest.MonkeyPatch) -> None:
    """今日未签到：自动签到，奖励只提醒手动领取，不发 action_send_reward。"""
    rec = _Recorder()
    rec.info_resp = _act_info_resp(today_signed=False, claimable=True)
    result = _run(monkeypatch, rec)

    # 只发出了签到动作，没有任何领奖请求
    assert len(rec.actions) == 1
    assert "action_sign_in" in rec.actions[0]
    assert all("action_send_reward" not in a for a in rec.actions)
    # 结果是可预期跳过（手动领取），且文案明确
    assert result.skipped is True
    assert "手动领取" in result.message
    assert "第1天" in result.message
    assert any("签到档位奖励" in label and "手动" in detail for label, status, detail in rec.steps)


def test_no_claimable_reward_does_not_remind(monkeypatch: pytest.MonkeyPatch) -> None:
    """无可领奖励：不提醒、不领奖，仍为跳过。"""
    rec = _Recorder()
    rec.info_resp = _act_info_resp(today_signed=True, claimable=False)
    result = _run(monkeypatch, rec)

    assert rec.actions == []
    assert result.skipped is True
    assert "手动领取" not in result.message
    assert "没有待领取" in result.message


def test_already_signed_still_reminds_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    """今日已签到但有可领奖励：不重复签到，仍提醒手动领奖。"""
    rec = _Recorder()
    rec.info_resp = _act_info_resp(today_signed=True, claimable=True)
    result = _run(monkeypatch, rec)

    assert rec.actions == []
    assert result.skipped is True
    assert "手动领取" in result.message
