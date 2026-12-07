"""卡赞预约里程碑：登录、状态/角色判断、自动绑定、领取限流与跳过测试。"""

from __future__ import annotations

from typing import Any

import pytest

import app.activities.builtin.kazan_milestone as act
from app.activities import kazan_common as kc
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(self) -> None:
        self.responses: dict[str, Any] = {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []  # (method, path, kwargs)

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        path = url.replace(act.ACT_BASE, "").replace(kc.LOGIN_URL, "/login")
        self.calls.append(("POST", path, {"data": dict(data), "headers": dict(headers or {})}))
        # 领取/绑定按 milestoneId 或 roleId 区分响应
        key = data.get("milestoneId") or data.get("roleId") or ""
        return self.responses.get(
            "POST " + path + "#" + key, self.responses.get("POST " + path, {})
        )

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        path = url.replace(act.ACT_BASE, "")
        self.calls.append(
            ("GET", path, {"headers": dict(headers or {}), "params": dict(params or {})})
        )
        return self.responses.get("GET " + path, {})

    def close(self) -> None:
        pass


def _status(reserved: bool = True, code: int = 0) -> dict[str, Any]:
    return {
        "code": code,
        "message": "" if code == 0 else "未登录",
        "data": {"isReserved": reserved},
    }


def _milestones(
    *,
    claimed: tuple[str, ...] = (),
    unreachable: tuple[str, ...] = (),
) -> dict[str, Any]:
    def build(levels: tuple[str, ...], key: str) -> list[dict[str, Any]]:
        out = []
        for level in levels:
            out.append(
                {
                    "milestoneId": level,
                    "milestoneName": level,
                    key: [{"giftName": f"礼包-{level}"}],
                    "receiveable": level not in unreachable,
                    "isMilestoneComplete": True,
                    "claimed": level in claimed,
                }
            )
        return out

    return {
        "code": 0,
        "message": "",
        "data": {
            "progress": "3.00",
            "milestoneList": build(act.DNF_LEVELS, "dnfGift"),
            "mdnfMiletoneList": build(act.MDNF_LEVELS, "mdnfGift"),
        },
    }


def _role() -> DnfRole:
    return DnfRole(
        role_id="48100914",
        role_name="Kylo一LS",
        service_id="13",
        service_name="东北一区",
        area_id="32",
        area_name="东北",
    )


def _ctx(fake: FakeHttp, steps: list[tuple[str, str, str]], *, xy: bool = True) -> ActivityContext:
    credentials = {"xy_openid": "openid", "xy_token": "token"} if xy else {}
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o0903467977", platform="qq"),
        uin="o0903467977",
        skey="test-skey",
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


def _setup(
    fake: FakeHttp,
    *,
    reserved: bool = True,
    claimed: tuple[str, ...] = (),
    unreachable: tuple[str, ...] = (),
    dnf_role_id: str = "48100914",
    mdnf_role_id: str = "456",
) -> None:
    fake.responses["POST /login"] = {"code": 0, "message": "", "data": {"token": "jwt-token"}}
    fake.responses["GET " + act.STATUS_PATH] = _status(reserved)
    fake.responses["GET " + act.USER_LIST_PATH] = _milestones(
        claimed=claimed, unreachable=unreachable
    )
    fake.responses["GET " + kc.BIND_ROLE_PATH] = {
        "code": 0,
        "data": {"roleId": dnf_role_id, "roleName": "Kylo一LS"} if dnf_role_id else None,
    }
    fake.responses["GET " + kc.BIND_ROLE_M_PATH] = {
        "code": 0,
        "data": {"roleId": mdnf_role_id} if mdnf_role_id else None,
    }
    fake.responses["GET " + kc.ROLE_LIST_PATH] = {
        "code": 0,
        "data": {"roleList": [{"roleId": "48100914", "roleName": "Kylo一LS"}]},
    }
    for level in (*act.DNF_LEVELS, *act.MDNF_LEVELS):
        fake.responses["POST " + act.CLAIM_PATH + "#" + level] = {"code": 0, "message": "领取成功"}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kc.time, "sleep", lambda _: None)


def _inject_role(monkeypatch: pytest.MonkeyPatch, role: DnfRole | None) -> None:
    """注入道聚城角色解析结果，避免真实网络查询。"""
    import app.services.role_binding as role_binding

    class FakeRoleBindingService:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def resolve_role(self, details: list[str] | None = None) -> DnfRole | None:
            return role

    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)


def test_claims_all_twelve_gifts() -> None:
    fake = FakeHttp()
    _setup(fake)
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "领取 12 项，跳过 0 项" in result.message
    claimed_ids = [
        call[2]["data"]["milestoneId"] for call in fake.calls if call[1] == act.CLAIM_PATH
    ]
    assert claimed_ids == list(act.DNF_LEVELS) + list(act.MDNF_LEVELS)
    login_call = next(call for call in fake.calls if call[1] == "/login")
    assert login_call[2]["data"]["appid"] == "1101958653"
    assert all(
        call[2]["headers"].get("x-auth-token") == "jwt-token"
        for call in fake.calls
        if call[1] != "/login"
    )


def test_claims_with_expected_throttle_params() -> None:
    """领取节流与退避参数符合服务端限频要求。"""
    assert kc.CLAIM_INTERVAL == 1.5
    assert kc.RETRY_BASE_DELAY == 2.0
    assert kc.RETRY_MAX == 3
    fake = FakeHttp()
    _setup(fake)
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))
    assert result.success is True


def test_auto_binds_dnf_role(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttp()
    _setup(fake, dnf_role_id="")
    _inject_role(monkeypatch, _role())
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 12 项" in result.message
    bind_calls = [call for call in fake.calls if call[1] == kc.ROLE_BIND_PATH]
    assert len(bind_calls) == 1
    assert bind_calls[0][2]["data"] == {"roleId": "48100914", "area": "13"}
    assert any("已自动绑定端游角色" in d for d in result.details)
    role_list_calls = [call for call in fake.calls if call[1] == kc.ROLE_LIST_PATH]
    assert role_list_calls[0][2]["params"] == {"area": "13"}


def test_auto_bind_skips_when_role_not_in_list(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttp()
    _setup(fake, dnf_role_id="")
    fake.responses["GET " + kc.ROLE_LIST_PATH] = {"code": 0, "data": {"roleList": []}}
    _inject_role(monkeypatch, _role())
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    # 端游 6 档因未绑角色跳过，手游 6 档领取成功
    assert "领取 6 项，跳过 6 项" in result.message
    assert not any(call[1] == kc.ROLE_BIND_PATH for call in fake.calls)
    assert any("未找到道聚城角色" in d for d in result.details)


def test_frequent_error_retries_then_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeHttp()
    _setup(fake)
    # level1 第一次限频，第二次成功
    fake.responses["POST " + act.CLAIM_PATH + "#level1"] = {
        "code": -1,
        "message": "请求过于频繁，请稍后重试",
    }
    calls = {"n": 0}
    original = fake.post_form

    def post_form(url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        if url.endswith(act.CLAIM_PATH) and data.get("milestoneId") == "level1":
            calls["n"] += 1
            if calls["n"] == 2:
                return {"code": 0, "message": "领取成功"}
        return original(url, data, **kwargs)

    monkeypatch.setattr(fake, "post_form", post_form)
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 12 项" in result.message
    assert calls["n"] == 2


def test_persistent_frequent_raises_risk_control() -> None:
    fake = FakeHttp()
    _setup(fake)
    for level in (*act.DNF_LEVELS, *act.MDNF_LEVELS):
        fake.responses["POST " + act.CLAIM_PATH + "#" + level] = {
            "code": -1,
            "message": "请求过于频繁，请稍后重试",
        }
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        act.KazanMilestoneActivity().run(_ctx(fake, steps))
    assert exc.value.kind == ErrorKind.RISK_CONTROL


def test_skips_claimed_unreachable_and_unbound() -> None:
    fake = FakeHttp()
    _setup(fake, claimed=("level1",), unreachable=("level2",), mdnf_role_id="")
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    # 端游 6 档：level1 已领、level2 未达成、其余 4 档领取成功；手游 6 档未绑角色跳过
    assert "领取 4 项，跳过 8 项" in result.message
    claimed_ids = [
        call[2]["data"]["milestoneId"] for call in fake.calls if call[1] == act.CLAIM_PATH
    ]
    assert claimed_ids == list(act.DNF_LEVELS)[2:]
    assert any("未绑定手游角色" in d for d in result.details)


def test_missing_credentials_skips() -> None:
    fake = FakeHttp()
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps, xy=False))

    assert result.skipped is True
    assert "xy_openid" in result.message
    assert not fake.calls


def test_not_reserved_skips() -> None:
    fake = FakeHttp()
    _setup(fake, reserved=False)
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.skipped is True
    assert "尚未预约" in result.message
    assert all(call[1] != act.CLAIM_PATH for call in fake.calls)


def test_login_invalid_raises() -> None:
    fake = FakeHttp()
    fake.responses["POST /login"] = {"code": 401, "message": "登录态无效", "data": None}
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        act.KazanMilestoneActivity().run(_ctx(fake, steps))
    assert exc.value.kind == ErrorKind.LOGIN_INVALID


def test_claim_already_word_is_skipped() -> None:
    fake = FakeHttp()
    _setup(fake)
    fake.responses["POST " + act.CLAIM_PATH + "#" + act.DNF_LEVELS[0]] = {
        "code": -1,
        "message": "该礼包已领取过",
    }
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 11 项，跳过 1 项" in result.message
    assert any("已领取过" in d for d in result.details)


def test_claim_server_error_raises() -> None:
    fake = FakeHttp()
    _setup(fake)
    fake.responses["POST " + act.CLAIM_PATH + "#" + act.MDNF_LEVELS[0]] = {
        "code": -1,
        "message": "发奖失败，系统错误",
    }
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        act.KazanMilestoneActivity().run(_ctx(fake, steps))
    assert exc.value.kind == ErrorKind.SERVER
