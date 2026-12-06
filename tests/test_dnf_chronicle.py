"""DNF 助手编年史：任务白名单、等级奖励、兑换、抽奖与绑定测试。"""

import json
from typing import Any

import pytest

import app.activities.builtin.dnf_chronicle as chronicle_mod
import app.services.role_binding as role_binding
from app.activities.base import ActivityContext
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def post_form(
        self, url: str, *, data: dict[str, str], headers: dict[str, str]
    ) -> dict[str, Any]:
        api = url.split("/yoyo/dnf/", 1)[-1]
        self.calls.append((api, data))
        return self._responses.get(api, {"returnCode": 0, "returnMsg": "", "data": {}})

    def get_json(
        self,
        url: str,
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api = url.split("/peak/", 1)[-1] if "/peak/" in url else url.split("/yoyo/dnf/", 1)[-1]
        data = {str(k): str(v) for k, v in (params or {}).items()}
        self.calls.append((api, data))
        return self._responses.get(api, {"code": 200, "msg": "success", "data": {}})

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


def _ok(data: Any = None) -> dict[str, Any]:
    return {"returnCode": 0, "returnMsg": "", "data": {} if data is None else data}


def _ctx(
    fake: FakeHttp,
    extra_credentials: dict[str, str] | None = None,
    steps: list[tuple[str, str, str]] | None = None,
) -> ActivityContext:
    def on_step(label: str, status: str, detail: str) -> None:
        if steps is not None:
            steps.append((label, status, detail))

    credentials = {
        "helper_userId": "u",
        "helper_token": "t",
        "helper_roleId": "r",
        **(extra_credentials or {}),
    }
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o123", platform="qq"),
        uin="o123",
        skey="skey",
        openid="qc-openid",
        access_token="qc-token",
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        device_id="d" * 64,
        on_step=on_step,
    )


def _apis(fake: FakeHttp, name: str) -> list[dict[str, str]]:
    return [data for api, data in fake.calls if api == name]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)
    monkeypatch.setattr(chronicle_mod.time, "sleep", lambda _: None)


def test_only_effective_weekly_tasks_are_reported() -> None:
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {"mActionId": "043", "mStatus": 0},
                        {"mActionId": "047", "mStatus": 0},
                        {"mActionId": "008", "mStatus": 2},
                    ]
                }
            ),
            "doactionincrexp": _ok(5),
        }
    )
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake))

    assert result.success is True
    reported = [data["actionId"] for data in _apis(fake, "actionreport")]
    claimed = [data["actionId"] for data in _apis(fake, "doactionincrexp")]
    assert reported == ["047"]
    assert "043" not in reported
    assert "047" in claimed and "008" in claimed
    assert any("上报有效周任务 1 项" in d for d in result.details)


def test_basic_level_rewards_are_claimed() -> None:
    fake = FakeHttp(
        {
            "list/basic": _ok(
                {
                    "basic1List": [
                        {
                            "isLock": 0,
                            "isUsed": 0,
                            "sLbCode": "basic_0001",
                            "iLbSel1": 1,
                        }
                    ],
                    "basic2List": [],
                }
            ),
            "send/basic": _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    assert len(_apis(fake, "send/basic")) == 1
    assert any("领取等级奖励 1 份" in d for d in result.details)
    assert ("领取等级奖励", "success") in [(s[0], s[1]) for s in steps]


def test_exchange_and_lottery_use_credentials() -> None:
    fake = FakeHttp(
        {
            "list/exchange": _ok(
                {
                    "level": 5,
                    "point": 30,
                    "gifts": [
                        {
                            "sLbcode": "ex_0001",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        }
                    ],
                }
            ),
            "send/exchange": _ok(),
            "getUserActivityTopInfo": _ok({"point": 10}),
            "send/lottery": {"returnCode": 0, "returnMsg": "", "giftName": "+8券"},
        }
    )
    creds = {
        "helper_exchange_items": json.dumps([{"sLbcode": "ex_0001", "count": 2}]),
        "helper_lottery": "1",
    }
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds, steps))

    assert result.success is True
    assert len(_apis(fake, "send/exchange")) == 2
    assert len(_apis(fake, "send/lottery")) == 1
    assert any("兑换道具 2 次" in d for d in result.details)
    assert any("碎片抽奖 1 次" in d for d in result.details)
    assert ("兑换道具", "success") in [(s[0], s[1]) for s in steps]


def test_fetch_exchange_items_uses_peak_get(monkeypatch: pytest.MonkeyPatch) -> None:
    """设置弹窗读取兑换列表走 peak GET，不再用会 401 的 yoyo POST。"""
    import app.db as db_module
    import app.runner as runner
    from app.config import Settings

    class DummySession:
        def __enter__(self) -> "DummySession":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    fake = FakeHttp(
        {
            "list/exchange": {
                "code": 200,
                "msg": "success",
                "data": {
                    "gifts": [
                        {
                            "sLbcode": "ex_0001",
                            "sName": "材质转换器",
                            "iCard": 10,
                            "iNum": 5,
                            "usedNum": 1,
                            "iLevel": 2,
                        }
                    ]
                },
            }
        }
    )
    ctx = _ctx(fake)
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    monkeypatch.setattr(db_module, "create_session", lambda: DummySession())
    monkeypatch.setattr(
        runner,
        "build_activity_context",
        lambda db, account_id, settings_arg, activity_code="": ctx,
    )

    options = chronicle_mod.fetch_exchange_items(1, settings)

    assert [opt.code for opt in options] == ["ex_0001"]
    assert [api for api, _ in fake.calls] == ["list/exchange"]


def test_qq_auto_bind_and_fixed_partner() -> None:
    fake = FakeHttp(
        {
            "getcheatguardbinding": _ok({"is_need_transfer": True}),
            "bindcheatguard": _ok(),
            "bindUserPartner": _ok(),
        }
    )
    creds = {"helper_partner_userId": "999", "helper_partner_name": "队友"}
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds))

    assert result.success is True
    assert len(_apis(fake, "bindcheatguard")) == 1
    partner_calls = _apis(fake, "bindUserPartner")
    assert len(partner_calls) == 1
    assert partner_calls[0]["pUserId"] == "999"
    assert any("编年史已自动绑定 QQ" in d for d in result.details)
