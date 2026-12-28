"""活动脚本规范测试：设置菜单、命名规则、只读/回放优化、错误分类与小号真机保护。"""

from __future__ import annotations

import base64
import copy
from types import SimpleNamespace
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities.config_loader import validate_config_data
from app.activities.config_settings import (
    exchange_advisories,
    setting_variables,
    validate_settings_config,
)
from app.activities.configured_http import ConfiguredHttpActivity
from app.activities.errors import ActivityError, ErrorKind
from app.activities.http_client import ConfiguredHttpClient
from app.activities.platform import wizard
from app.activities.platform.replay import replay_activity
from app.activities.platform.test_guard import (
    is_real_test_forbidden,
    real_test_block_reason,
    resolve_real_test_account,
)


class RecordingClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append((flow_id, dict(extra or {})))
        return {"ret": 0}

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.op(flow_id, label, extra)

    def is_readonly(self, flow_id: str) -> bool:
        return flow_id == "probe"


def _base_config(**extra: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "code": "demo_rules",
        "name": "演示活动",
        "engine": "http",
        "requests": {
            "q": {
                "url": "https://example.com/q",
                "method": "GET",
                "ok_field": "ret",
                "ok_values": [0],
            }
        },
        "steps": [
            {
                "kind": "query",
                "flow_id": "q",
                "label": "查询",
                "extract": {"ret": {"path": "ret", "type": "int"}},
            }
        ],
    }
    config.update(extra)
    return config


def _schema() -> list[dict[str, Any]]:
    return [
        {
            "key": "exchange_mode",
            "type": "select",
            "label": "兑换模式",
            "default": "off",
            "options": [
                {"value": "off", "label": "不自动兑换"},
                {"value": "picked", "label": "只兑换勾选的档位"},
            ],
        },
        {
            "key": "exchange_ids",
            "type": "checkboxes",
            "label": "可兑换档位",
            "default": [],
            "enabled_when": {"key": "exchange_mode", "equals": "picked"},
            "options": [
                {"value": "item_a", "label": "档位 A"},
                {"value": "item_b", "label": "档位 B"},
            ],
        },
        {"key": "auto_lottery", "type": "switch", "label": "自动抽奖", "default": False},
    ]


def test_settings_schema_validation_and_defaults() -> None:
    validate_config_data(_base_config(settings_schema=_schema()))
    with pytest.raises(ValueError, match="缺少 options"):
        validate_config_data(
            _base_config(
                settings_schema=[
                    {"key": "mode", "type": "select", "label": "模式", "options": []}
                ]
            )
        )
    with pytest.raises(ValueError, match="默认值不在 options"):
        validate_config_data(
            _base_config(
                settings_schema=[
                    {
                        "key": "mode",
                        "type": "select",
                        "label": "模式",
                        "default": "auto",
                        "options": [{"value": "off", "label": "关"}],
                    }
                ]
            )
        )
    with pytest.raises(ValueError, match="key 重复"):
        validate_config_data(
            _base_config(
                settings_schema=[
                    {"key": "same", "type": "switch", "label": "A"},
                    {"key": "same", "type": "switch", "label": "B"},
                ]
            )
        )
    with pytest.raises(ValueError, match="settings_meta 必须是对象"):
        validate_config_data(_base_config(settings_meta="bad"))
    validate_settings_config(_base_config(settings_schema=_schema()))


def test_setting_variables_use_stored_then_default() -> None:
    defaults = setting_variables(_schema(), {})
    assert defaults == {
        "activity_extra.exchange_mode": "off",
        "activity_extra.exchange_ids": "",
        "activity_extra.auto_lottery": "0",
    }
    stored = setting_variables(
        _schema(),
        {
            "activity_extra.exchange_mode": "picked",
            "activity_extra.exchange_ids": "item_b,item_a,unknown",
            "activity_extra.auto_lottery": "1",
        },
    )
    assert stored["activity_extra.exchange_mode"] == "picked"
    assert stored["activity_extra.exchange_ids"] == "item_b,item_a"
    assert stored["activity_extra.auto_lottery"] == "1"
    # 非法 select 值回落默认值
    bad = setting_variables(_schema(), {"activity_extra.exchange_mode": "auto"})
    assert bad["activity_extra.exchange_mode"] == "off"


def test_exchange_advisories_require_default_off_settings_menu() -> None:
    exchange_cfg = _base_config(
        requests={
            "q": {"url": "https://example.com/q", "method": "GET"},
            "exchange": {"url": "https://example.com/exchange", "method": "POST_FORM"},
        }
    )
    assert exchange_advisories(exchange_cfg)
    with_default_off = {**exchange_cfg, "settings_schema": _schema()}
    assert exchange_advisories(with_default_off) == []
    with_default_auto = {
        **exchange_cfg,
        "settings_schema": [
            {**_schema()[0], "default": "picked"},
            _schema()[1],
        ],
    }
    assert any("默认值不是 off" in item for item in exchange_advisories(with_default_auto))


def test_config_name_must_not_contain_ai_generated_words() -> None:
    for bad_name in ("演示活动（AI 自动生成）", "演示活动 AI生成", "AI生成演示"):
        with pytest.raises(ValueError, match="AI生成"):
            validate_config_data(_base_config(name=bad_name))
    config = validate_config_data(
        _base_config(name="演示活动", description="AI 生成：自动脚本")
    )
    assert config["name"] == "演示活动"
    assert "AI 生成" in config["description"]


def test_wizard_default_description_marks_ai_generated() -> None:
    fixture = {
        "calls": [
            {
                "label": "查询",
                "url": "https://example.com/q",
                "method": "GET",
                "params": {},
                "response": {"ret": 0},
            }
        ]
    }
    draft = wizard.draft_from_fixture(fixture, "demo_wiz", "演示活动")
    assert draft["name"] == "演示活动"
    assert "AI 生成" in draft["description"]


def test_expressions_in_list_and_sub() -> None:
    steps = [
        {
            "kind": "set",
            "label": "计算",
            "set": {
                "selected": {
                    "func": "in_list",
                    "args": ["item_b", "item_a,item_b"],
                },
                "not_selected": {
                    "func": "in_list",
                    "args": ["item_c", "item_a,item_b"],
                },
                "also_selected": {
                    "func": "in_list",
                    "args": ["item_a", ["item_a", "item_b"]],
                },
                "remain": {"func": "sub", "args": ["{limit}", "{used}"]},
            },
        }
    ]
    local: dict[str, Any] = {"limit": 10, "used": 3}
    engine._execute_steps(steps, local, RecordingClient(), [])  # type: ignore[arg-type]
    assert local["selected"] is True
    assert local["not_selected"] is False
    assert local["also_selected"] is True
    assert local["remain"] == 7


def test_branch_without_detail_does_not_add_condition_noise() -> None:
    client = RecordingClient()
    steps = [
        {
            "kind": "branch",
            "label": "判断",
            "when": {"var": "status", "op": "eq", "value": 1},
            "then": [{"flow_id": "claim", "label": "领取"}],
        }
    ]
    details: list[str] = []
    engine._execute_steps(steps, {"status": 0}, client, details)  # type: ignore[arg-type]
    assert client.calls == []
    assert not any("条件不成立" in item for item in details)

    explicit = [
        {
            "kind": "branch",
            "label": "判断",
            "detail": "显式说明",
            "when": {"var": "status", "op": "eq", "value": 1},
            "then": [{"flow_id": "claim", "label": "领取"}],
        }
    ]
    engine._execute_steps(explicit, {"status": 0}, client, details)  # type: ignore[arg-type]
    assert "显式说明" in details


def test_readonly_skips_write_loop_once_but_keeps_pure_calculation() -> None:
    client = RecordingClient()
    steps = [
        {
            "kind": "foreach",
            "label": "识别",
            "list_var": "rows",
            "item_var": "row",
            "steps": [
                {
                    "kind": "set",
                    "label": "记录",
                    "set": {"picked": "{row.id}"},
                }
            ],
        },
        {
            "kind": "repeat",
            "label": "领奖循环",
            "count": 5,
            "steps": [{"flow_id": "claim", "label": "领取"}],
        },
    ]
    details: list[str] = []
    emitted: list[tuple[str, str, str]] = []
    variables: dict[str, Any] = {"rows": [{"id": "a"}, {"id": "b"}]}
    engine._execute_steps(
        steps,
        variables,
        client,  # type: ignore[arg-type]
        details,
        on_step=lambda *args: emitted.append(args),
        readonly_only=True,
    )
    assert variables["picked"] == "b"
    assert client.calls == []
    skips = [item for item in details if "只读试跑：跳过写操作" in item]
    assert len(skips) == 1
    assert any(label == "领奖循环" and status == "skipped" for label, status, _ in emitted)


def test_replay_ignores_runtime_volatile_params_and_uses_setting_defaults() -> None:
    config = _base_config(
        settings_schema=_schema(),
        requests={
            "q": {
                "url": "https://example.com/q",
                "method": "POST_FORM",
                "params": {"cRand": "{c_rand}", "mode": "{activity_extra.exchange_mode}"},
                "ok_field": "ret",
                "ok_values": [0],
            }
        },
        steps=[
            {
                "kind": "set",
                "label": "生成时间戳",
                "set": {"c_rand": {"func": "ts_ms"}},
            },
            {
                "kind": "query",
                "flow_id": "q",
                "label": "查询",
                "extract": {"ret": {"path": "ret", "type": "int"}},
                "detail": "模式 {activity_extra.exchange_mode}",
            },
        ],
    )
    fixture = {
        "calls": [
            {
                "url": "https://example.com/q",
                "method": "POST_FORM",
                "params": {"cRand": "1700000000000", "mode": "off"},
                "response": {"ret": 0},
            }
        ]
    }
    default = replay_activity(copy.deepcopy(config), fixture)
    assert default.ok is True, default.message
    assert default.trace[0]["flow_id"] == "q"

    picked_fixture = {
        "variables": {
            "activity_extra.exchange_mode": "picked",
            "activity_extra.exchange_ids": "item_a",
        },
        "calls": [
            {
                "url": "https://example.com/q",
                "method": "POST_FORM",
                "params": {"cRand": "1700000000000", "mode": "picked"},
                "response": {"ret": 0},
            }
        ],
    }
    picked = replay_activity(copy.deepcopy(config), picked_fixture)
    assert picked.ok is True, picked.message


class FakeHttp:
    def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        self.last = {"url": url, "data": dict(data), "headers": dict(kwargs.get("headers") or {})}
        return {"ret": 0}

    def close(self) -> None:
        pass


def test_helper_hmac_uses_normalized_qq_number() -> None:
    fake = FakeHttp()
    ctx = SimpleNamespace(
        uin="o123456",
        skey="skey",
        djc_skey="",
        openid="openid",
        access_token="token",
        credentials={"helper_token": "tok", "helper_userId": "42"},
        device_id="device",
        http=fake,
    )
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={
            "one": {
                "url": "https://dzhu.qq.com/yoyo/subinfocolumn",
                "method": "POST_FORM",
                "auth": "helper_hmac",
                "params": {"userId": "42"},
            }
        },
        variables={"helper_token": "tok"},
    )
    client.op("one", "订阅")
    expected = base64.b64encode(b"tok;123456;42").decode()
    assert fake.last["headers"]["Clsq-Verify"] == expected


def test_http_error_classification() -> None:
    def classify(response: dict[str, Any], **spec_extra: Any) -> ErrorKind:
        class ErrHttp(FakeHttp):
            def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
                return response

        ctx = SimpleNamespace(
            uin="o123456",
            skey="skey",
            djc_skey="",
            openid="openid",
            access_token="token",
            credentials={},
            device_id="device",
            http=ErrHttp(),
        )
        client = ConfiguredHttpClient(
            ctx=ctx,  # type: ignore[arg-type]
            requests={
                "one": {
                    "url": "https://dzhu.qq.com/zangyi/activity/act",
                    "method": "POST_FORM",
                    "ok_field": "returnCode",
                    "ok_values": [0],
                    **spec_extra,
                }
            },
            variables={},
        )
        with pytest.raises(ActivityError) as excinfo:
            client.op("one", "领取")
        return excinfo.value.kind

    base = {"returnMsg": "失败"}
    assert (
        classify(
            {**base, "returnCode": -30003},
            code_field="returnCode",
            login_invalid_codes=[-30003],
            negative_risk_control=True,
        )
        == ErrorKind.LOGIN_INVALID
    )
    assert (
        classify(
            {**base, "returnCode": -1},
            code_field="returnCode",
            negative_risk_control=True,
        )
        == ErrorKind.RISK_CONTROL
    )
    assert (
        classify(
            {**base, "returnCode": 40121},
            code_field="returnCode",
            negative_risk_control=True,
        )
        == ErrorKind.SERVER
    )


def test_configured_http_injects_settings_defaults_and_stored_values() -> None:
    class OkHttp(FakeHttp):
        def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
            self.last = {"url": url, "data": dict(data)}
            return {"ret": 0}

    def run(credentials: dict[str, str]) -> dict[str, str]:
        fake = OkHttp()
        ctx = SimpleNamespace(
            account=SimpleNamespace(id=1, name="小号"),
            uin="o123456",
            skey="skey",
            openid="",
            access_token="",
            cookies="",
            djc_skey="",
            credentials=credentials,
            device_id="dev",
            http=fake,
            platform="qq",
            timezone="Asia/Shanghai",
            on_step=None,
        )
        activity = ConfiguredHttpActivity()
        activity.config = _base_config(
            settings_schema=_schema(),
            requests={
                "q": {
                    "url": "https://example.com/q",
                    "method": "POST_FORM",
                    "params": {
                        "mode": "{activity_extra.exchange_mode}",
                        "ids": "{activity_extra.exchange_ids}",
                    },
                    "ok_field": "ret",
                    "ok_values": [0],
                    "readonly": True,
                }
            },
        )
        result = activity.run(ctx)  # type: ignore[arg-type]
        assert result.success is True
        return fake.last["data"]

    assert run({}) == {"mode": "off", "ids": ""}
    assert run(
        {
            "activity_extra.exchange_mode": "picked",
            "activity_extra.exchange_ids": "item_a,item_b",
        }
    ) == {"mode": "picked", "ids": "item_a,item_b"}


def test_real_test_guard_only_allows_sub_accounts() -> None:
    class Acc:
        def __init__(self, account_id: int, name: str) -> None:
            self.id = account_id
            self.name = name

    main = Acc(1, "龙神")
    sub = Acc(2, "小号")
    named_main = Acc(3, "大号")
    assert is_real_test_forbidden(main) is True
    assert is_real_test_forbidden(named_main) is True
    assert is_real_test_forbidden(sub) is False
    assert "只能使用小号" in real_test_block_reason(main)

    chosen, error = resolve_real_test_account([main, sub], 0)
    assert error == "" and chosen is sub
    blocked, error = resolve_real_test_account([main, sub], 1)
    assert blocked is None and "龙神" in error and "小号" in error
    picked, error = resolve_real_test_account([main, sub], 2)
    assert error == "" and picked is sub
    none, error = resolve_real_test_account([main], 0)
    assert none is None and "没有" in error
