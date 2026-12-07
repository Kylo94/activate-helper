"""微信游戏圈签到有礼：票据解析、签到、领奖与跳过测试。"""

from __future__ import annotations

from typing import Any

import pytest

import app.activities.builtin.wechat_circle_signin as sign_activity
import app.activities.wechat_acs_common as acs
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount

WECHAT_URL = (
    "https://game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/index.html"
    "?uin=MTY3Nzk5NzkwMA%3D%3D&key=test-key&pass_ticket=test-ticket"
    "&exportkey=test-export&abtest_cookie=AAACAA%3D%3D&wx_header=1"
)


class FakeHttp:
    def __init__(
        self,
        info: dict[str, Any],
        actions: dict[str, Any] | None = None,
        *,
        info_after_bind: dict[str, Any] | None = None,
    ) -> None:
        self.info = info
        self.info_after_bind = info_after_bind
        self.actions = actions or {}
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.bound = False

    def post_json(
        self,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        cookies: str = "",
    ) -> dict[str, Any]:
        assert params and params.get("key") == "test-key"
        body = json or {}
        self.calls.append((url, body, dict(headers or {})))
        if url.endswith(acs.GET_ACT_INFO_PATH):
            if self.bound and self.info_after_bind is not None:
                return self.info_after_bind
            return self.info
        comm = body["req"]["comm_action_params_map"]
        name = next(iter(comm))
        if name == "action_save_partition_info":
            self.bound = True
        return self.actions.get(name, {"errcode": 0, "data": {}})

    def close(self) -> None:
        pass


def _info(
    *,
    today_signed: bool = False,
    claimable: tuple[str, ...] = ("730001", "730002"),
    received: dict[str, int] | None = None,
    is_reg: bool = True,
    ck: str = "weixin",
    errcode: int = 0,
    errmsg: str = "ok",
) -> dict[str, Any]:
    if errcode:
        return {"errcode": errcode, "errmsg": errmsg, "data": {}}
    received = received or {}
    conf = []
    for index, rid in enumerate(claimable, start=1):
        conf.append(
            {
                "title": f"第{index}天",
                "reward_id": rid,
                "sign_in_status": sign_activity.SIGN_IN_CLAIMABLE,
                "is_sign_in": True,
            }
        )
    reward_list = [{"reward_id": rid, "received_count": received.get(rid, 0)} for rid in claimable]
    component_results = {
        "acs_act_base": {
            "component_result_list": [
                {
                    "key": "",
                    "action_data_map": {
                        "action_get_act_info": {"act_title": "签到有礼", "act_id": AID}
                    },
                }
            ]
        },
        "sign_in": {
            "component_result_list": [
                {
                    "key": sign_activity.SIGN_IN_COMPONENT,
                    "action_data_map": {
                        "action_get_sign_in_init_info": {
                            "sign_in_total_count": len(claimable),
                            "is_today_sign_in": today_signed,
                            "sign_in_conf_list": conf,
                        }
                    },
                }
            ]
        },
        "game_role": {
            "component_result_list": [
                {
                    "key": "222114",
                    "action_data_map": {
                        "action_get_init_info": {
                            "user_partition_info": {"is_reg": is_reg, "ck": ck}
                        }
                    },
                }
            ]
        },
        "reward_send": {
            "component_result_list": [
                {
                    "key": sign_activity.REWARD_COMPONENT,
                    "action_data_map": {"action_get_reward_detail": {"reward_list": reward_list}},
                }
            ]
        },
    }
    return {"errcode": 0, "errmsg": "ok", "data": {"component_results_map": component_results}}


AID = sign_activity.AID


def _ctx(
    fake: FakeHttp,
    steps: list[tuple[str, str, str]],
    *,
    with_credential: bool = True,
) -> ActivityContext:
    credentials = {acs.CREDENTIAL_KEY: WECHAT_URL} if with_credential else {}
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o0903467977", platform="qq"),
        uin="o0903467977",
        skey="test-skey",
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        on_step=lambda label, status, detail: steps.append((label, status, detail)),
    )


def _action_names(fake: FakeHttp) -> list[str]:
    names: list[str] = []
    for url, body, _ in fake.calls:
        if url.endswith(acs.ACTION_EXEC_PATH):
            names.extend(body["req"]["comm_action_params_map"].keys())
    return names


def test_signs_in_and_claims_claimable_rewards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sign_activity.time, "sleep", lambda _: None)
    fake = FakeHttp(_info())
    steps: list[tuple[str, str, str]] = []

    result = sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is False
    assert "领取 2 项" in result.message
    assert _action_names(fake) == [
        "action_sign_in",
        "action_send_reward",
        "action_send_reward",
    ]
    claim_calls = [
        call
        for call in fake.calls
        if call[0].endswith(acs.ACTION_EXEC_PATH)
        and "action_send_reward" in call[1]["req"]["comm_action_params_map"]
    ]
    import json

    params = json.loads(
        claim_calls[0][1]["req"]["comm_action_params_map"]["action_send_reward"]["param"]
    )
    assert params == {"reward_id": "730001", "ck": "weixin", "serial": "", "amount": 0}


def test_already_signed_skips_sign_in_and_claimed_rewards() -> None:
    fake = FakeHttp(
        _info(
            today_signed=True, claimable=("730001", "730002"), received={"730001": 1, "730002": 2}
        )
    )
    steps: list[tuple[str, str, str]] = []

    result = sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "没有待领取" in result.message
    assert _action_names(fake) == []


def test_unbound_role_skips_rewards_but_keeps_sign_in() -> None:
    fake = FakeHttp(_info(is_reg=False))
    steps: list[tuple[str, str, str]] = []

    result = sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "绑定 DNF" in result.message
    assert _action_names(fake) == ["action_sign_in"]


def test_missing_credential_skips_without_requests() -> None:
    fake = FakeHttp(_info())
    steps: list[tuple[str, str, str]] = []

    result = sign_activity.WechatCircleSigninActivity().run(
        _ctx(fake, steps, with_credential=False)
    )

    assert result.success is True
    assert result.skipped is True
    assert "wechat_game_url" in result.message
    assert fake.calls == []


def test_invalid_credential_skips_without_requests() -> None:
    fake = FakeHttp(_info())
    steps: list[tuple[str, str, str]] = []
    ctx = _ctx(fake, steps)
    ctx.credentials = {acs.CREDENTIAL_KEY: "https://game.weixin.qq.com/no-token"}

    result = sign_activity.WechatCircleSigninActivity().run(ctx)

    assert result.success is True
    assert result.skipped is True
    assert "缺少鉴权参数" in result.message
    assert fake.calls == []


def test_activity_ended_skips() -> None:
    fake = FakeHttp(_info(errcode=197033606, errmsg="活动已结束"))
    steps: list[tuple[str, str, str]] = []

    result = sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "活动已结束" in result.message
    assert len(fake.calls) == 1


def test_login_invalid_raises() -> None:
    fake = FakeHttp(_info(errcode=40001, errmsg="invalid credential"))
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.LOGIN_INVALID


def test_claim_server_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sign_activity.time, "sleep", lambda _: None)
    fake = FakeHttp(
        _info(),
        actions={"action_send_reward": {"errcode": 197034002, "errmsg": "System Error"}},
    )
    steps: list[tuple[str, str, str]] = []

    with pytest.raises(ActivityError) as exc:
        sign_activity.WechatCircleSigninActivity().run(_ctx(fake, steps))

    assert exc.value.kind is ErrorKind.SERVER
    assert "领取失败" in str(exc.value)
    assert any(status == "failed" for _, status, _ in steps)


def _djc_role() -> Any:
    from app.services.role_binding import DnfRole

    return DnfRole(
        role_id="123456",
        role_name="测试角色",
        service_id="13",
        service_name="东北一区",
        area_id="1",
        area_name="游戏区",
    )


def test_auto_binds_role_then_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    """未绑定时用道聚城角色自动绑定，绑定生效后继续领奖。"""
    import json

    monkeypatch.setattr(sign_activity.time, "sleep", lambda _: None)
    bind_succeeded_info = _info(is_reg=True)
    fake = FakeHttp(_info(is_reg=False), info_after_bind=bind_succeeded_info)
    steps: list[tuple[str, str, str]] = []

    activity = sign_activity.WechatCircleSigninActivity(resolve_role=lambda _: _djc_role())
    result = activity.run(_ctx(fake, steps))

    assert result.success is True
    assert "领取 2 项" in result.message
    assert any(label == "自动绑定角色" and status == "success" for label, status, _ in steps)
    names = _action_names(fake)
    assert names == [
        "action_sign_in",
        "action_save_partition_info",
        "action_send_reward",
        "action_send_reward",
    ]

    bind_calls = [
        call
        for call in fake.calls
        if call[0].endswith(acs.ACTION_EXEC_PATH)
        and "action_save_partition_info" in call[1]["req"]["comm_action_params_map"]
    ]
    params = json.loads(
        bind_calls[0][1]["req"]["comm_action_params_map"]["action_save_partition_info"]["param"]
    )
    assert params["appid"] == sign_activity.WX_APPID
    assert params["partition_id"] == "13"
    assert params["role_id"] == "123456"
    assert params["ck"] == "qq"


def test_auto_bind_no_djc_role_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    """未绑定且道聚城无角色时跳过领奖，不提交绑定。"""
    monkeypatch.setattr(sign_activity.time, "sleep", lambda _: None)
    fake = FakeHttp(_info(is_reg=False))
    steps: list[tuple[str, str, str]] = []

    activity = sign_activity.WechatCircleSigninActivity(resolve_role=lambda _: None)
    result = activity.run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "道聚城无可用角色" in result.message
    assert "action_save_partition_info" not in _action_names(fake)


def test_auto_bind_not_effective_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    """绑定请求提交但复查 is_reg 仍为 false 时跳过领奖。"""
    monkeypatch.setattr(sign_activity.time, "sleep", lambda _: None)
    fake = FakeHttp(
        _info(is_reg=False),
        info_after_bind=_info(is_reg=False),
    )
    steps: list[tuple[str, str, str]] = []

    activity = sign_activity.WechatCircleSigninActivity(resolve_role=lambda _: _djc_role())
    result = activity.run(_ctx(fake, steps))

    assert result.success is True
    assert result.skipped is True
    assert "暂未生效" in result.message
    assert "action_save_partition_info" in _action_names(fake)
    assert "action_send_reward" not in _action_names(fake)


def test_parse_wechat_game_url_direct() -> None:
    """微信内置浏览器当前页地址可直接提取票据。"""
    auth = acs.parse_wechat_game_url(WECHAT_URL)
    assert auth["uin"] == "MTY3Nzk5NzkwMA=="
    assert auth["key"] == "test-key"
    assert auth["pass_ticket"] == "test-ticket"


def test_parse_wechat_game_url_openlink_share() -> None:
    """「发送给好友/文件传输助手」的 openlink 包装链接能提取内层票据。"""
    from urllib.parse import quote

    share = (
        "https://game.weixin.qq.com/cgi-bin/comm/openlink"
        f"?noticeid=0&appid=wx95a3a4d7c627e07d&url={quote(WECHAT_URL, safe='')}"
        "#wechat_redirect"
    )
    auth = acs.parse_wechat_game_url(share)
    assert auth["key"] == "test-key"
    assert auth["uin"] == "MTY3Nzk5NzkwMA=="
    assert auth["pass_ticket"] == "test-ticket"


def test_parse_wechat_game_url_missing_ticket_raises() -> None:
    """票据不全时报明确错误，避免发出半套凭证请求。"""
    with pytest.raises(ValueError, match="pass_ticket"):
        acs.parse_wechat_game_url(
            "https://game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/index.html"
            "?uin=MTY3Nzk5NzkwMA%3D%3D&key=test-key"
        )
