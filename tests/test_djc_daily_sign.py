"""道聚城每日签到（已合并原「道聚城聚豆余额」）回归测试。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities.free_list import FREE_CODES
from app.activities.registry import all_activities, get_activity


class FakeDjcHttp:
    """按 _service 返回道聚城 IGW 响应并记录调用顺序。"""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.services: list[str] = []

    def get_json(
        self, url: str, *, params: dict[str, Any] | None = None, headers: Any = None, **_: Any
    ) -> dict[str, Any]:
        service = str((params or {}).get("_service", ""))
        self.services.append(service)
        value = self.responses.get(service, {"ret": 0})
        if isinstance(value, Exception):
            raise value
        return value

    def close(self) -> None:
        pass


def _ctx(fake: FakeDjcHttp) -> Any:
    return SimpleNamespace(
        account=SimpleNamespace(id=1),
        uin="o123456",
        skey="skey",
        djc_skey="",
        openid="fake_openid",
        access_token="fake_token",
        cookies="",
        credentials={},
        device_id="dev",
        http=fake,
        platform="qq",
        timezone="Asia/Shanghai",
        on_step=None,
    )


def _run(
    monkeypatch: pytest.MonkeyPatch, responses: dict[str, Any]
) -> tuple[Any, FakeDjcHttp]:
    monkeypatch.setattr(engine, "sleeper", lambda _seconds: None)
    fake = FakeDjcHttp(responses)
    result = get_activity("djc_daily_sign").run(_ctx(fake))
    return result, fake


STATUS_EMPTY = {"ret": "0", "modRet": {"data": [], "total": 4}}
CHECKIN_OK = {"ret": "0", "modRet": {"msg": "签到成功", "sMsg": "签到成功"}}
RECEIVE_OK = {"ret": "0", "modRet": {"msg": "领取成功"}}
BALANCE_OK = {"ret": 0, "data": {"balance": 242, "allin": 530}}


def test_balance_activity_removed_after_merge() -> None:
    assert "djc_balance" not in FREE_CODES
    assert "djc_balance" not in {cls.code for cls in all_activities()}


def test_daily_sign_queries_balance_after_claiming(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _run(
        monkeypatch,
        {
            "app.sign.query": STATUS_EMPTY,
            "app.sign.checkin": CHECKIN_OK,
            "app.sign.receive": RECEIVE_OK,
            "app.bean.balance": BALANCE_OK,
        },
    )
    assert result.success is True, result.message
    assert fake.services == [
        "app.sign.query",
        "app.sign.checkin",
        "app.sign.receive",
        "app.bean.balance",
    ]
    joined = "｜".join(result.details)
    assert "累计签到 4 天" in joined
    assert "每日签到成功" in joined
    assert "已领取签到聚豆" in joined
    assert "当前聚豆余额：242；历史累计获取：530" in joined


def test_balance_failure_does_not_fail_sign(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _run(
        monkeypatch,
        {
            "app.sign.query": STATUS_EMPTY,
            "app.sign.checkin": CHECKIN_OK,
            "app.sign.receive": RECEIVE_OK,
            "app.bean.balance": {"ret": -1, "msg": "系统繁忙"},
        },
    )
    assert result.success is True, result.message
    assert fake.services[-1] == "app.bean.balance"
    assert any("聚豆余额查询失败" in detail for detail in result.details)
