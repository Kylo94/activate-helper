"""专栏订阅有礼：订阅、里程碑判定与登录态失败测试。"""

from __future__ import annotations

from typing import Any

import pytest

import app.activities.builtin.dnf_column_subscribe as column_activity
import app.services.role_binding as role_binding
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(self, responses: dict[str, dict[str, Any]]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, str]]] = []

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        cookies: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls.append((url, data))
        if "share/subcolumn" in url:
            key = "info"
        elif "yoyo/subinfocolumn" in url:
            key = "subscribe"
        else:
            key = str(data.get("r", ""))
        return self._responses.get(key, {"result": 0, "returnCode": 0, "data": {}})

    def close(self) -> None:
        pass


class FakeRoleBindingService:
    def __init__(self, ctx: ActivityContext, client: Any) -> None:
        pass

    def resolve_role(self) -> DnfRole:
        return DnfRole(
            role_id="48100914",
            role_name="Kylo",
            service_id="13",
            service_name="东北一区",
            area_id="32",
            area_name="东北",
        )


def _info(
    columns: list[dict[str, Any]] | None = None,
    tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    columns = columns if columns is not None else [
        {"columnId": 676, "name": "阿拉德茶水间", "isSub": 0, "subCount": 217172},
        {"columnId": 679, "name": "欧皇时刻", "isSub": 0, "subCount": 214766},
    ]
    tasks = tasks if tasks is not None else [
        {
            "id": 211,
            "title": "订阅1个专栏",
            "tags": "user_sub_count",
            "conditionVal": 1,
            "status": 1,
        },
        {
            "id": 216,
            "title": "订阅6个专栏",
            "tags": "user_sub_count",
            "conditionVal": 6,
            "status": 1,
        },
    ]
    return {
        "result": 0,
        "returnCode": 0,
        "data": {"userinfo": columns, "tasklist": tasks, "activityInfo": {"activityId": 1049}},
    }


def _ctx(
    fake: FakeHttp,
    steps: list[tuple[str, str, str]],
    *,
    helper: bool = True,
) -> ActivityContext:
    credentials = {
        "bbs_cookie": "unused",
    }
    if helper:
        credentials.update({"helper_userId": "123456789", "helper_token": "abcdefgh"})
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o0903467977", platform="qq"),
        uin="o0903467977",
        skey="skey",
        openid="qc-openid",
        access_token="qc-token",
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        device_id="d" * 64,
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)
    monkeypatch.setattr(column_activity.time, "sleep", lambda _: None)


def test_subscribes_and_claims_available_tasks() -> None:
    fake = FakeHttp(
        {
            "info": _info(),
            "getUserInfo": {
                "result": 0,
                "returnCode": 0,
                "data": {
                    "tasklist": [
                        {"id": 211, "status": 1},
                        {"id": 216, "status": 1},
                    ]
                },
            },
            "subscribe": {"result": 0, "returnCode": 0},
            "pickUp": {"result": 0, "returnCode": 0, "returnMsg": "领取成功"},
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = column_activity.DnfColumnSubscribeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert any("订阅成功" in d for d in result.details)
    assert any("订阅1个专栏领取成功" in d for d in result.details)
    assert sum(1 for url, _ in fake.calls if "subinfocolumn" in url) == 2
    assert sum(1 for _, data in fake.calls if data.get("r") == "pickUp") == 2
    assert ("订阅1个专栏", "success") in [(s[0], s[1]) for s in steps]


def test_already_subscribed_and_claimed_are_skipped() -> None:
    fake = FakeHttp(
        {
            "info": _info(
                columns=[
                    {"columnId": 676, "name": "A", "isSub": 1, "subCount": 1},
                    {"columnId": 679, "name": "B", "isSub": 1, "subCount": 1},
                ],
                tasks=[{"id": 211, "title": "订阅1个专栏", "conditionVal": 1, "status": 2}],
            ),
            "getUserInfo": {
                "result": 0,
                "returnCode": 0,
                "data": {"tasklist": [{"id": 211, "status": 2}]},
            },
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = column_activity.DnfColumnSubscribeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert not any("subinfocolumn" in url for url, _ in fake.calls)
    assert not any(data.get("r") == "pickUp" for _, data in fake.calls)
    assert any("已领取，跳过" in d for d in result.details)


def test_unreached_milestone_is_skipped() -> None:
    fake = FakeHttp(
        {
            "info": _info(),
            "getUserInfo": {
                "result": 0,
                "returnCode": 0,
                "data": {"tasklist": [{"id": 211, "status": 0}, {"id": 216, "status": 0}]},
            },
            "subscribe": {"result": 0, "returnCode": 0},
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = column_activity.DnfColumnSubscribeActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert any("里程碑未达成" in d for d in result.details)
    assert not any(data.get("r") == "pickUp" for _, data in fake.calls)


def test_login_invalid_on_claim_raises() -> None:
    fake = FakeHttp(
        {
            "info": _info(tasks=[{"id": 211, "title": "订阅1个专栏", "conditionVal": 1}]),
            "getUserInfo": {"result": -30003, "returnMsg": "auth verification failed"},
            "subscribe": {"result": 0, "returnCode": 0},
            "pickUp": {"result": 0, "returnCode": -30003, "returnMsg": "登录态失效，请重新登录"},
        }
    )
    with pytest.raises(ActivityError) as exc:
        column_activity.DnfColumnSubscribeActivity().run(_ctx(fake, []))
    assert exc.value.kind is ErrorKind.LOGIN_INVALID


def test_missing_helper_credentials_skips_without_requests() -> None:
    fake = FakeHttp({"info": _info()})
    result = column_activity.DnfColumnSubscribeActivity().run(_ctx(fake, [], helper=False))

    assert result.skipped is True
    assert not fake.calls
