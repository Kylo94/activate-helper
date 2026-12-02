"""JSON 配置的井盖杯见面礼测试。"""

import datetime
from zoneinfo import ZoneInfo

import pytest

import app.activities.configured_ide as configured_ide
from app.activities.base import ActivityContext
from app.activities.registry import get_activity
from app.models import GameAccount


class FakeHttp:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.posts: list[dict[str, str]] = []

    def get_json(self, url: str, *, headers: dict | None = None) -> dict:
        return self._responses.pop(0)

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
    ) -> dict:
        self.posts.append(dict(data))
        return self._responses.pop(0)


def _desc() -> dict:
    return {"iRet": 0, "flows": {"641383": {"sIdeToken": "tok-gift"}}}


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


def test_claims_current_week_gift(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp([_desc(), {"iRet": 0}])
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert len(http.posts) == 1
    assert http.posts[0]["rewardId"] == "2"
    assert any("见面礼-2" in detail for detail in result.details)


def test_outside_window_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 21, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp([])
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert "不在活动开放时间" in result.message
    assert http.posts == []


def test_already_claimed_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(
        monkeypatch,
        datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    http = FakeHttp([_desc(), {"iRet": 10001, "sMsg": "抱歉，您已领取过该奖励！"}])
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert any("已领取过/已结算" in detail for detail in result.details)
