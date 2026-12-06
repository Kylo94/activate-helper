"""JSON 配置的井盖杯决斗场测试。"""

import datetime
from zoneinfo import ZoneInfo

import pytest

import app.activities.configured_ide as configured_ide
from app.activities.base import ActivityContext
from app.activities.registry import get_activity
from app.models import GameAccount

ALL_FLOWS = [
    "641383",
    "641385",
    "641388",
    "641389",
    "641390",
    "641391",
    "641400",
    "641404",
    "641407",
    "641445",
    "641815",
    "645858",
    "645861",
]


class FakeHttp:
    """按 iChartId 返回预设响应，未预设的 flow 默认成功。"""

    def __init__(self, overrides: dict[str, dict] | None = None) -> None:
        self._overrides = overrides or {}
        self.posts: list[dict[str, str]] = []

    def get_json(self, url: str, *, headers: dict | None = None) -> dict:
        return {
            "iRet": 0,
            "flows": {flow: {"sIdeToken": f"tok-{flow}"} for flow in ALL_FLOWS},
        }

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
    ) -> dict:
        self.posts.append(dict(data))
        return self._overrides.get(data.get("iChartId", ""), {"iRet": 0})


def _ctx(http: FakeHttp) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001", platform="qq"),
        uin="o10001",
        skey="skey",
        http=http,
        device_id="device-1",
    )


def _activity():
    activity = get_activity("dnf_jinggai_pk_gift")
    activity.config = {**activity.config, "role_binding": False}
    return activity


def _freeze(monkeypatch: pytest.MonkeyPatch, when: datetime.datetime) -> None:
    monkeypatch.setattr(configured_ide, "now_in_tz", lambda tz: when)
    monkeypatch.setattr(configured_ide, "sleeper", lambda seconds: None)


def _flow_ids(http: FakeHttp) -> list[str]:
    return [data["iChartId"] for data in http.posts]


def test_claims_current_week_gift(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp()
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    gift = next(d for d in http.posts if d["iChartId"] == "641383")
    assert gift["rewardId"] == "2"
    assert any("见面礼-2" in detail for detail in result.details)


def test_runs_daily_weekly_and_all_30_rewards(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp()
    _activity().run(_ctx(http))
    ids = _flow_ids(http)
    # 见面礼 + 8 个任务 + 30 档累计奖励
    for flow in ["641388", "641389", "641390", "641391", "641400", "641404", "641407", "641445"]:
        assert ids.count(flow) == 1
    assert ids.count("641815") == 10
    assert ids.count("645858") == 10
    assert ids.count("645861") == 10
    # 排名奖励未开放
    assert "641385" not in ids
    # 奖励档位按循环序号递增
    reward_ids = [d["rewardId"] for d in http.posts if d["iChartId"] == "641815"]
    assert reward_ids == [str(i) for i in range(1, 11)]


def test_rank_reward_only_after_unlock(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 22, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp()
    _activity().run(_ctx(http))
    ids = _flow_ids(http)
    assert ids.count("641385") == 1
    # 见面礼窗口已结束
    assert "641383" not in ids


def test_outside_window_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 28, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp()
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert "不在活动开放时间" in result.message
    assert http.posts == []


def test_already_claimed_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp({"641383": {"iRet": 10001, "sMsg": "抱歉，您已领取过该奖励！"}})
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert any("已领取过/已结算" in detail for detail in result.details)


def test_condition_unmet_soft_skips_and_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    """玩家任务条件未达成时记友好 detail 并继续后续步骤，不中断活动。"""
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp(
        {"641389": {"iRet": 1101, "sMsg": "抱歉，您今天累计登录时长尚未达到30分钟！"}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    # 在线任务只请求一次，但后续任务与全部奖励照常执行
    assert ids.count("641389") == 1
    for flow in ["641390", "641391", "641400", "641404", "641407", "641445"]:
        assert ids.count(flow) == 1
    assert ids.count("641815") == 10
    assert any("在线时长不足30分钟" in detail for detail in result.details)


def test_login_task_condition_unmet_soft_skips_and_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """登录游戏每日任务条件未达成时也要软跳过，不能中断后续任务与奖励。"""
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp({"641388": {"iRet": 2003, "sMsg": "抱歉，参与条件尚未达成"}})
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    assert ids.count("641388") == 1
    for flow in ["641389", "641390", "641391", "641400", "641404", "641407", "641445"]:
        assert ids.count(flow) == 1
    assert ids.count("641815") == 10
    assert any("登录游戏" in d and "本次跳过" in d for d in result.details)


def test_8001_breaks_reward_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """服务端提示未满足领取条件时，后续档位不再尝试。"""
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp(
        {"641815": {"iRet": 8001, "sMsg": "抱歉，未满足领取条件！"}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True
    ids = _flow_ids(http)
    # 第 1 档就中断，不应再请求其余 29 档
    assert ids.count("641815") == 1
    assert "645858" not in ids
    assert any("提前结束" in detail for detail in result.details)
