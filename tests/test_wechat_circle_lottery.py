"""微信游戏圈抽奖活动：检测次数→提醒做任务→有次数抽光（不触网）。

真机验证：抽奖动作走普通 HTTP 与微信原生 webTransfer 通道服务端校验一致，
故用普通 HTTP 即可真实抽奖；任务完成由服务端行为埋点判定，脚本无法伪造，
无次数时只提醒做任务，绝不尝试伪造任务完成。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast

import pytest

from app.activities.base import ActivityContext
from app.models import GameAccount

_PLUGIN = (
    Path(__file__).resolve().parents[1] / "data" / "paid_activities" / "wechat_circle_lottery.py"
)
_spec = importlib.util.spec_from_file_location("wechat_circle_lottery_test_plugin", _PLUGIN)
assert _spec and _spec.loader
_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_plugin)


def _lottery_resp(*, remain: int, drawn: int = 0, code: str = "") -> dict[str, Any]:
    source_list = [
        {"source_id": "729823", "material_list": [{"name": "复活币礼盒 (1个)"}]},
        {"source_id": "729821", "material_list": [{"name": "工商协会硬币礼盒x50个"}]},
    ]
    task_list = [
        {"task_desc": "每日访问地下城与勇士游戏圈", "is_finished": True},
        {"task_desc": "在当前游戏圈浏览3条帖子", "is_finished": False},
        {"task_desc": "每日浏览任意帖子达30秒", "is_finished": False},
    ]
    crm = {
        "lottery": {
            "component_result_list": [
                {
                    "key": _plugin.LOTTERY_COMPONENT,
                    "action_data_map": {
                        "action_get_lottery_info": {
                            "user_lottery_info": {
                                "act_surplus_draw_num": remain,
                                "act_draw_num": drawn,
                                "code": code,
                            },
                            "source_list": source_list,
                        }
                    },
                }
            ]
        },
        "task": {
            "component_result_list": [
                {
                    "key": _plugin.TASK_COMPONENT,
                    "action_data_map": {
                        "action_get_task_result": {"task_set": [{"task_list": task_list}]}
                    },
                }
            ]
        },
    }
    return {"errcode": 0, "errmsg": "ok", "data": {"component_results_map": crm}}


class _Recorder:
    def __init__(self, infos: list[dict[str, Any]]) -> None:
        self.infos = infos
        self.info_calls = 0
        self.actions: list[dict[str, Any]] = []
        self.steps: list[tuple[str, str, str]] = []

    def get_act_info(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        resp = self.infos[min(self.info_calls, len(self.infos) - 1)]
        self.info_calls += 1
        return resp

    def action(self, ctx: Any, *, actions: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.actions.append(actions)
        # 按本次次数返回对应 source_id（交替）
        source = "729823" if len(self.actions) % 2 == 1 else "729821"
        return {"errcode": 0, "errmsg": "ok", "data": {"source_id": source}}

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
    return _plugin.WechatCircleLotteryActivity().run(_ctx(rec))


def test_no_chance_reminds_tasks_and_never_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    """无次数：列出未完成任务提醒，不发任何抽奖请求。"""
    rec = _Recorder([_lottery_resp(remain=0)])
    result = _run(monkeypatch, rec)

    assert rec.actions == []
    assert result.skipped is True
    assert "无抽奖次数" in result.message
    assert "浏览3条帖子" in result.message
    assert "30秒" in result.message
    assert "访问游戏圈" not in result.message  # 已完成的任务不提醒


def test_draws_all_chances(monkeypatch: pytest.MonkeyPatch) -> None:
    """有 2 次：连抽 2 次，解析道具名，抽光后停止。"""
    # 第一次状态：剩余2、code=c1；抽第1次后刷新：剩余1、code=c2；抽第2次后刷新：剩余0
    rec = _Recorder(
        [
            _lottery_resp(remain=2, code="c1"),
            _lottery_resp(remain=1, drawn=1, code="c2"),
            _lottery_resp(remain=0, drawn=2),
        ]
    )
    result = _run(monkeypatch, rec)

    assert len(rec.actions) == 2
    assert "自动抽奖 2 次" in result.message
    assert "复活币礼盒" in result.message
    assert "工商协会硬币礼盒" in result.message
    assert result.skipped is False
    assert result.success is True
    # 两次抽奖用了不同 code（每次重拉状态取新令牌）
    import base64

    # acs.action 收到的是 {动作名: (组件key, params)}，param 由公共层序列化
    tokens = [action["action_draw_lottery"][1]["token"] for action in rec.actions]
    assert tokens == [
        base64.b64encode(b"c1").decode(),
        base64.b64encode(b"c2").decode(),
    ]


def test_stops_when_refresh_shows_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """抽一次后服务端已抽光（次数被其它端消耗）：提前结束。"""
    rec = _Recorder(
        [
            _lottery_resp(remain=3, code="c1"),
            _lottery_resp(remain=0, drawn=3),
        ]
    )
    result = _run(monkeypatch, rec)

    assert len(rec.actions) == 1
    assert "自动抽奖 1 次" in result.message


def test_empty_code_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """有次数但 code 为空：抛业务错误，不静默成功。"""
    rec = _Recorder([_lottery_resp(remain=2, code="")])
    with pytest.raises(Exception) as ei:
        _run(monkeypatch, rec)
    assert "code 为空" in str(ei.value)
    assert rec.actions == []


def test_source_name_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知 source_id 回退显示 id 本身，不报错。"""
    rec = _Recorder([_lottery_resp(remain=1, code="c1")])
    rec.action = lambda ctx, *, actions, **kw: {"errcode": 0, "data": {"source_id": "999999"}}
    result = _run(monkeypatch, rec)
    assert "999999" in result.message
