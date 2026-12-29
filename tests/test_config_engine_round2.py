"""配置引擎第二轮增强测试：多平台错误分类/重试/软跳过/复杂分支/双层 JSON。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities import expressions, templating
from app.activities.errors import ActivityError, ErrorKind
from app.activities.http_client import ConfiguredHttpClient, context_variables
from app.activities.platform import replay
from app.http.tencent import calc_g_tk, triple_quote


class FakeHttp:
    """按队列返回响应的最小 HTTP 替身，记录每次调用。"""

    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    def _next(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self.responses:
            return {"ret": 0}
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self._next("GET", url, **kwargs)

    def post_form(self, url: str, data: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self._next("POST_FORM", url, data=data, **kwargs)

    def post_json(self, url: str, json: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self._next("POST_JSON", url, json=json, **kwargs)

    def close(self) -> None:
        pass


def make_ctx(http: FakeHttp, **creds: str) -> SimpleNamespace:
    return SimpleNamespace(
        uin="o123456",
        skey="skey_value",
        openid="openid_value",
        access_token="token_value",
        credentials=creds,
        cookies="",
        djc_skey="",
        device_id="device-1",
        platform="qq",
        http=http,
    )


def make_client(http: FakeHttp, requests: dict[str, Any], **creds: str) -> ConfiguredHttpClient:
    ctx = make_ctx(http, **creds)
    variables = context_variables(ctx, "device-1")  # type: ignore[arg-type]
    return ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests=requests,
        variables=variables,
    )


# --------------------------------------------------------------------------- #
# 模板 / 表达式
# --------------------------------------------------------------------------- #
def test_get_path_parses_nested_json_string() -> None:
    raw = json.dumps({"ret": 0, "holdList": {"506461": {"giftQualified": 1, "remain": 0}}})
    data = {"ret": 0, "data": raw}
    assert templating.get_path(data, "data.holdList.506461.giftQualified") == 1
    assert templating.get_path(data, "data.holdList.506461.remain") == 0
    with pytest.raises(KeyError):
        templating.get_path(data, "data.holdList.999999.remain")


def test_expression_helpers() -> None:
    assert expressions.call("bool_int", [True]) == 1
    assert expressions.call("bool_int", ["false"]) == 0
    assert expressions.call("add", [1, "2", 3]) == 6
    assert expressions.call("concat", ["a", 1, "b"]) == "a1b"
    assert expressions.call("triple_quote", ["东北一区"]) == triple_quote("东北一区")
    for _ in range(20):
        value = expressions.call("randint", [1, 19])
        assert 1 <= value <= 19
    assert expressions.call("in_list", ["3", "1,3,5"]) is True
    assert expressions.call("in_list", ["4", [str(i) for i in range(1, 5)]]) is True
    # 空/非法 JSON 按默认值兜底，不能因服务端 data="" 抛 JSONDecodeError
    assert expressions.call("json_get_default", ["", "code", "默认"]) == "默认"
    assert expressions.call("json_get_default", ["not-json", "code", "默认"]) == "默认"
    assert expressions.call("json_get_default", ['{"code":"DNF1"}', "code", ""]) == "DNF1"
    # 按优先级列表排序：列出的项按 ids 顺序在前，其余保持原顺序
    slots = [{"id": "1"}, {"id": "2"}, {"id": "3"}, {"id": "4"}]
    assert [s["id"] for s in expressions.call("sort_by_ids", [slots, "id", "4,2"])] == [
        "4",
        "2",
        "1",
        "3",
    ]
    assert expressions.call("sort_by_ids", [slots, "id", ""]) == slots
    assert expressions.call("sort_by_ids", ["bad", "id", "1"]) == []


def test_set_preserves_container_types_and_nested_funcs() -> None:
    class NoopClient:
        def op(self, *_a: Any, **_k: Any) -> dict[str, Any]:
            return {"ret": 0}

    steps = [
        {
            "kind": "set",
            "label": "计算",
            "set": {
                "slots": [{"id": "1", "cost": 2}],
                "flag": "{enabled}",
                "picked": {"func": "in_list", "args": ["1", "{ids}"]},
                "gift": {
                    "func": "coalesce",
                    "args": [
                        {"func": "json_get_default", "args": ["{item}", "dnfGift.0.giftName", ""]},
                        {"func": "json_get_default", "args": ["{item}", "milestoneName", ""]},
                        "{mid}",
                    ],
                },
                "left": {
                    "func": "sub",
                    "args": [
                        {"func": "json_get_default", "args": ["{item}", "x.0", 5]},
                        2,
                    ],
                },
            },
        }
    ]
    variables: dict[str, Any] = {
        "enabled": True,
        "ids": "1,3",
        "mid": "level1",
        "item": {"dnfGift": [{"giftName": "礼包"}]},
    }
    engine._execute_steps(steps, variables, NoopClient(), [])  # type: ignore[arg-type]
    assert variables["slots"] == [{"id": "1", "cost": 2}]
    assert variables["flag"] is True
    assert variables["picked"] is True
    assert variables["gift"] == "礼包"
    assert variables["left"] == 3


# --------------------------------------------------------------------------- #
# 步骤引擎：软错误 / 静默分支 / 循环内显式跳过
# --------------------------------------------------------------------------- #
class StepClient:
    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append((flow_id, dict(extra or {})))
        result = self.responses.get(flow_id, {"ret": 0})
        if isinstance(result, Exception):
            raise result
        return result

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.op(flow_id, label, extra)


def test_soft_error_respects_kinds_and_runs_error_set() -> None:
    client = StepClient({"claim": ActivityError("未绑定角色", kind=ErrorKind.NOT_ELIGIBLE)})
    variables: dict[str, Any] = {}
    steps = [
        {
            "kind": "op",
            "flow_id": "claim",
            "label": "领取",
            "params": {"k": "{x}"},
            "soft_error": True,
            "soft_error_exclude": ["login_invalid", "network"],
            "soft_error_detail": "跳过：{error}",
            "error_set": {"share_ok": False},
        }
    ]
    variables["x"] = "v"
    details: list[str] = []
    engine._execute_steps(steps, variables, client, details)  # type: ignore[arg-type]
    assert variables["share_ok"] is False
    assert any("跳过：未绑定角色" in text for text in details)

    # 登录失效属于排除项，不能软跳过
    client2 = StepClient({"claim": ActivityError("登录失效", kind=ErrorKind.LOGIN_INVALID)})
    with pytest.raises(ActivityError, match="登录失效"):
        engine._execute_steps(steps, {"x": "v"}, client2, [])  # type: ignore[arg-type]

    # 白名单模式：只允许 not_eligible，SERVER 仍需抛出
    steps2 = [
        {
            "kind": "op",
            "flow_id": "claim",
            "label": "领取",
            "soft_error": True,
            "soft_error_kinds": ["not_eligible"],
            "soft_error_detail": "{error}",
        }
    ]
    with pytest.raises(ActivityError, match="服务异常"):
        engine._execute_steps(
            steps2,
            {},
            StepClient({"claim": ActivityError("服务异常", kind=ErrorKind.SERVER)}),
            [],
        )  # type: ignore[arg-type]


def test_success_set_runs_after_success_only() -> None:
    client = StepClient(
        {"claim": {"ret": 0}}
    )
    variables = {"points": 10}
    steps = [
        {
            "kind": "op",
            "flow_id": "claim",
            "label": "兑换",
            "success_set": {
                "points": {"func": "sub", "args": ["{points}", 5]},
                "done": True,
            },
        }
    ]
    engine._execute_steps(steps, variables, client, [])  # type: ignore[arg-type]
    assert variables["points"] == 5
    assert variables["done"] is True

    client2 = StepClient({"claim": ActivityError("未达成", kind=ErrorKind.NOT_ELIGIBLE)})
    with pytest.raises(ActivityError):
        engine._execute_steps(steps, {"points": 10}, client2, [])  # type: ignore[arg-type]


def test_skip_step_is_silent_when_not_triggered() -> None:
    client = StepClient()
    rows: list[tuple[str, str, str]] = []
    steps = [
        {
            "kind": "skip",
            "label": "检查状态",
            "when": [{"var": "reserved", "op": "eq", "value": False}],
            "message": "未预约，跳过",
        },
        {"kind": "op", "flow_id": "after", "label": "继续执行"},
    ]
    engine._execute_steps(
        steps,
        {"reserved": True},
        client,
        [],
        on_step=lambda *row: rows.append(row),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]
    assert [call[0] for call in client.calls] == ["after"]
    assert not any(row[0] == "检查状态" and row[1] != "running" for row in rows)


def test_branch_else_detail_in_loop_is_reported_per_item() -> None:
    client = StepClient()
    rows: list[tuple[str, str, str]] = []
    steps = [
        {
            "kind": "foreach",
            "label": "遍历礼包",
            "list_var": "items",
            "item_var": "it",
            "steps": [
                {
                    "kind": "branch",
                    "label": "领取-{it.id}",
                    "when": [{"var": "it.ok", "op": "eq", "value": True}],
                    "then": [{"kind": "op", "flow_id": "claim", "label": "领取-{it.id}"}],
                    "else_detail": "{it.id} 不满足，跳过",
                },
                {
                    "kind": "branch",
                    "label": "静默-{it.id}",
                    "when": [{"var": "it.ok", "op": "eq", "value": True}],
                    "silent": True,
                    "then": [{"kind": "op", "flow_id": "claim2", "label": "静默-{it.id}"}],
                },
            ],
        }
    ]
    variables = {
        "items": [{"id": "a", "ok": True}, {"id": "b", "ok": False}],
    }
    engine._execute_steps(
        steps,
        variables,
        client,
        [],
        on_step=lambda *row: rows.append(row),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]
    assert [call[0] for call in client.calls] == ["claim", "claim2"]
    assert ("领取-b", "skipped", "b 不满足，跳过") in rows
    assert not any(
        row[0].startswith("静默-") and row[1] in ("skipped", "failed") for row in rows
    )


# --------------------------------------------------------------------------- #
# ConfiguredHttpClient：ok_checks / 错误分类 / 限频重试 / 登录态
# --------------------------------------------------------------------------- #
def test_ok_checks_requires_both_layers() -> None:
    inner_ok = json.dumps({"ret": 0})
    requests = {
        "q": {
            "url": "https://example.com/wpe",
            "method": "GET",
            "ok_checks": [
                {"field": "ret", "values": [0]},
                {"field": "data.ret", "values": [0]},
            ],
            "code_fields": ["data.ret", "ret"],
        }
    }
    http = FakeHttp([{"ret": 0, "data": inner_ok}, {"ret": 0, "data": json.dumps({"ret": 1})}])
    client = make_client(http, requests)
    assert client.op("q", "查询")["ret"] == 0
    with pytest.raises(ActivityError):
        client.op("q", "查询")


def test_error_classification_and_message() -> None:
    def run(response: dict[str, Any]) -> ErrorKind:
        requests = {
            "q": {
                "url": "https://example.com/api",
                "method": "GET",
                "code_fields": ["code"],
                "login_invalid_codes": [401],
                "login_invalid_ranges": [[7000, 7999]],
                "risk_control_words": ["请求过于频繁"],
                "not_eligible_codes": [40006],
                "not_eligible_words": ["未绑定角色"],
                "done_tokens": ["已领取"],
            }
        }
        client = make_client(FakeHttp([response]), requests)
        with pytest.raises(ActivityError) as excinfo:
            client.op("q", "领取")
        return excinfo.value.kind

    assert run({"code": 401, "message": ""}) == ErrorKind.LOGIN_INVALID
    assert (
        run({"code": 7500, "message": "ret=7500"}) == ErrorKind.LOGIN_INVALID
    )
    assert run({"code": -1, "message": "请求过于频繁"}) == ErrorKind.RISK_CONTROL
    assert run({"code": 40006, "message": "请先加入QQ群"}) == ErrorKind.NOT_ELIGIBLE
    assert run({"code": 1, "message": "该礼包已领取"}) == ErrorKind.ALREADY_DONE
    assert run({"code": 500, "message": "系统繁忙"}) == ErrorKind.SERVER


def test_error_message_walks_nested_layers() -> None:
    requests = {
        "q": {
            "url": "https://example.com/api",
            "method": "GET",
            "code_fields": ["code"],
            "not_eligible_words": ["未绑定角色"],
        }
    }
    http = FakeHttp([{"code": 1, "message": "ok", "data": {"msg": "未绑定角色"}}])
    client = make_client(http, requests)
    with pytest.raises(ActivityError) as excinfo:
        client.op("q", "查询")
    assert "未绑定角色" in str(excinfo.value)
    assert excinfo.value.kind == ErrorKind.NOT_ELIGIBLE


def test_retry_on_risk_words(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.activities import http_client as hc

    sleeps: list[float] = []
    monkeypatch.setattr(hc, "sleeper", lambda seconds: sleeps.append(float(seconds)))
    requests = {
        "q": {
            "url": "https://example.com/api",
            "method": "GET",
            "code_fields": ["code"],
            "retry_on_words": ["请求过于频繁"],
            "risk_control_words": ["请求过于频繁"],
            "retry_max": 2,
            "retry_base_delay": 1.0,
        }
    }
    http = FakeHttp(
        [
            {"code": -1, "message": "请求过于频繁"},
            {"code": 0, "message": "ok"},
        ]
    )
    client = make_client(http, requests)
    assert client.op("q", "领取")["code"] == 0
    assert sleeps == [1.0]

    # 超过重试次数仍失败，且错误分级为风控
    http2 = FakeHttp([{"code": -1, "message": "请求过于频繁"}] * 3)
    client2 = make_client(http2, requests)
    with pytest.raises(ActivityError) as excinfo:
        client2.op("q", "领取")
    assert excinfo.value.kind == ErrorKind.RISK_CONTROL
    assert len(http2.calls) == 3


def test_context_variables_qc_prefers_xy_ticket() -> None:
    ctx = make_ctx(FakeHttp(), xy_openid="xy_o", xy_token="xy_t")
    variables = context_variables(ctx, "d")
    assert variables["qc_openid"] == "xy_o"
    assert variables["qc_token"] == "xy_t"
    ctx2 = make_ctx(FakeHttp())
    variables2 = context_variables(ctx2, "d")
    assert variables2["qc_openid"] == "openid_value"
    assert variables2["qc_token"] == "token_value"


def test_milo_plugin_prefers_skey_then_falls_back_to_qc() -> None:
    requests = {
        "q": {
            "url": "https://x6m5.ams.game.qq.com/amesvr",
            "method": "POST_FORM",
            "auth": "milo",
            "page_url": "https://dnf.qq.com/cp/a20261218dxl/index.html",
            "ok_checks": [
                {"field": "flowRet.iRet", "values": [0]},
                {"fields": ["modRet.ret", "modRet.iRet"], "values": [0], "optional": True},
            ],
            "params": {"iFlowId": "1"},
            "headers": {"Content-Type": "application/x-www-form-urlencoded"},
        }
    }
    http = FakeHttp([{"flowRet": {"iRet": 0}, "modRet": {"ret": 0, "iRet": 0}}])
    client = make_client(http, requests)
    client.op("q", "查询")
    sent = http.calls[0]
    assert "skey=skey_value" in sent["headers"]["Cookie"]
    assert sent["data"]["g_tk"] == str(calc_g_tk("skey_value"))
    assert sent["headers"]["Referer"] == "https://dnf.qq.com/cp/a20261218dxl/index.html"
    assert sent["headers"]["eas_url"] == "https://dnf.qq.com/cp/a20261218dxl/index.html"
    assert sent["headers"]["Origin"] == "https://dnf.qq.com"

    # 只有 QC 登录态时走固定 appid 的兜底票据
    ctx = make_ctx(FakeHttp([{"flowRet": {"iRet": 0}, "modRet": {"ret": 0, "iRet": 0}}]))
    ctx.skey = ""
    qc_client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests=requests,
        variables=context_variables(ctx, "d"),  # type: ignore[arg-type]
    )
    qc_client.op("q", "查询")
    sent2 = ctx.http.calls[0]
    assert "acctype=qc" in sent2["headers"]["Cookie"]
    assert sent2["data"]["g_tk"] == str(calc_g_tk("a1b2c3"))


# --------------------------------------------------------------------------- #
# 回放易变参数
# --------------------------------------------------------------------------- #
def test_replay_ignores_volatile_params() -> None:
    recorded = {
        "sMiloTag": "AMS-dnf-1-a-1093835",
        "g_tk": "111",
        "itemid": "7",
        "iFlowId": "1288482",
    }
    wanted = {
        "sMiloTag": "AMS-dnf-2-b-1093835",
        "g_tk": "222",
        "itemid": "19",
        "iFlowId": "1288482",
    }
    assert replay._params_match(recorded, wanted) is True
    wanted["iFlowId"] = "9999999"
    assert replay._params_match(recorded, wanted) is False


def test_replay_http_post_json_matches_query_params_only() -> None:
    http = replay.ReplayHttp(
        [
            {
                "method": "POST_JSON",
                "url": "https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex",
                "params": {"flowId": 506314, "actId": 30404},
                "response": {"ret": 0, "data": "{}"},
            }
        ]
    )
    result = http.post_json(
        "https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex",
        json={"any": "body"},
        params={"flowId": 506314, "actId": 30404},
    )
    assert result["ret"] == 0
