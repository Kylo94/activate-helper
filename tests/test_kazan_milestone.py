"""卡赞预约里程碑：登录换 token、状态/角色判断、领取与跳过测试。"""

from __future__ import annotations

from typing import Any

import pytest

import app.activities.builtin.kazan_milestone as act
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount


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
        path = url.replace(act.ACT_BASE, "").replace(act.LOGIN_URL, "/login")
        self.calls.append(("POST", path, {"data": dict(data), "headers": dict(headers or {})}))
        return self.responses.get(
            "POST " + path, self.responses.get("POST " + data.get("milestoneId", ""), {})
        )

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        path = url.replace(act.ACT_BASE, "")
        self.calls.append(("GET", path, {"headers": dict(headers or {})}))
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
    dnf_role: bool = True,
    mdnf_role: bool = True,
) -> None:
    fake.responses["POST /login"] = {"code": 0, "message": "", "data": {"token": "jwt-token"}}
    fake.responses["GET " + act.STATUS_PATH] = _status(reserved)
    fake.responses["GET " + act.USER_LIST_PATH] = _milestones(
        claimed=claimed, unreachable=unreachable
    )
    fake.responses["GET " + act.BIND_ROLE_PATH] = {
        "code": 0,
        "data": {"roleId": "123"} if dnf_role else None,
    }
    fake.responses["GET " + act.BIND_ROLE_M_PATH] = {
        "code": 0,
        "data": {"roleId": "456"} if mdnf_role else None,
    }
    for level in (*act.DNF_LEVELS, *act.MDNF_LEVELS):
        fake.responses["POST " + act.CLAIM_PATH + "#" + level] = {"code": 0, "message": "领取成功"}
    # FakeHttp.post_form 用 milestoneId 作为回退 key
    for level in (*act.DNF_LEVELS, *act.MDNF_LEVELS):
        fake.responses["POST " + level] = {"code": 0, "message": "领取成功"}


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


def test_skips_claimed_unreachable_and_unbound() -> None:
    fake = FakeHttp()
    _setup(fake, claimed=("level1",), unreachable=("level2",), dnf_role=False, mdnf_role=True)
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    # 端游 6 档里：level1 已领、level2 未达成、其余 4 档因未绑端游角色跳过；手游 6 档全领
    assert "领取 6 项，跳过 6 项" in result.message
    claimed_ids = [
        call[2]["data"]["milestoneId"] for call in fake.calls if call[1] == act.CLAIM_PATH
    ]
    assert claimed_ids == list(act.MDNF_LEVELS)
    assert any("未绑定端游角色" in d for d in result.details)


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
    fake.responses["POST " + act.DNF_LEVELS[0]] = {"code": -1, "message": "该礼包已领取过"}
    steps: list[tuple[str, str, str]] = []
    result = act.KazanMilestoneActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 11 项，跳过 1 项" in result.message
    assert any("已领取过" in d for d in result.details)


def test_claim_server_error_raises() -> None:
    fake = FakeHttp()
    _setup(fake)
    fake.responses["POST " + act.MDNF_LEVELS[0]] = {"code": -1, "message": "领取失败，请稍后重试"}
    steps: list[tuple[str, str, str]] = []
    with pytest.raises(ActivityError) as exc:
        act.KazanMilestoneActivity().run(_ctx(fake, steps))
    assert exc.value.kind == ErrorKind.SERVER
