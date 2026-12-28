"""配置引擎扩展测试：foreach / branch / set / 数组路径 / 认证插件。"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities.config_loader import validate_config_data
from app.activities.http_client import ConfiguredHttpClient


class RecordingClient:
    """记录 op 调用并按 flow 返回预设响应。"""

    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.details: list[str] = []

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append((flow_id, dict(extra or {})))
        return self.responses.get(flow_id, {"ret": 0})

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.op(flow_id, label, extra)
        self.details.append(done_detail)


def test_foreach_iterates_extracted_list() -> None:
    client = RecordingClient(
        {
            "query": {
                "data": {
                    "list": [
                        {"id": 1, "name": "alpha"},
                        {"id": 2, "name": "beta"},
                    ]
                }
            }
        }
    )
    steps = [
        {
            "kind": "query",
            "flow_id": "query",
            "label": "查询列表",
            "extract": {"rows": {"path": "data.list", "type": "list"}},
        },
        {
            "kind": "foreach",
            "list_var": "rows",
            "label": "遍历行",
            "steps": [
                {
                    "flow_id": "claim",
                    "label": "领取 {item.name}",
                    "params": {"id": "{item.id}", "seq": "{index}"},
                }
            ],
        },
    ]
    details: list[str] = []
    engine._execute_steps(steps, {}, client, details)  # type: ignore[arg-type]
    assert client.calls[1:] == [
        ("claim", {"id": "1", "seq": "1"}),
        ("claim", {"id": "2", "seq": "2"}),
    ]
    assert any("领取 alpha" in text for text in details)


def test_branch_executes_only_matching_side() -> None:
    client = RecordingClient()
    steps = [
        {
            "kind": "branch",
            "label": "分流",
            "when": {"var": "status", "op": "eq", "value": 1},
            "then": [{"flow_id": "claim", "label": "可领取"}],
            "else": [{"flow_id": "skip", "label": "跳过"}],
        }
    ]
    details: list[str] = []
    engine._execute_steps(steps, {"status": 1}, client, details)  # type: ignore[arg-type]
    assert [call[0] for call in client.calls] == ["claim"]
    client.calls.clear()
    engine._execute_steps(steps, {"status": 0}, client, details)  # type: ignore[arg-type]
    assert [call[0] for call in client.calls] == ["skip"]


def test_set_computes_whitelisted_functions() -> None:
    client = RecordingClient()
    steps = [
        {
            "kind": "set",
            "label": "计算变量",
            "set": {
                "tk": {"func": "hash33", "args": ["abc"]},
                "payload": {"func": "json_encode", "args": [{"a": 1}]},
                "copy": "{item.name}",
            },
        }
    ]
    variables: dict[str, Any] = {"item": {"name": "hello"}}
    engine._execute_steps(steps, variables, client, [])  # type: ignore[arg-type]
    assert variables["tk"] > 0
    assert variables["payload"] == '{"a":1}'
    assert variables["copy"] == "hello"


def test_set_rejects_unknown_function() -> None:
    steps = [
        {
            "kind": "set",
            "label": "错误函数",
            "set": {"x": {"func": "eval", "args": ["1+1"]}},
        }
    ]
    with pytest.raises(ValueError, match="未知表达式函数"):
        engine._execute_steps(steps, {}, RecordingClient(), [])  # type: ignore[arg-type]


def test_config_validation_accepts_new_kinds() -> None:
    config = validate_config_data(
        {
            "code": "demo",
            "name": "演示",
            "engine": "http",
            "requests": {"one": {"url": "https://example.qq.com/api"}},
            "steps": [
                {
                    "kind": "foreach",
                    "list_var": "rows",
                    "label": "遍历",
                    "steps": [{"flow_id": "one", "label": "领取"}],
                },
                {
                    "kind": "branch",
                    "label": "分流",
                    "then": [{"flow_id": "one", "label": "是"}],
                    "else": [{"flow_id": "one", "label": "否"}],
                },
                {"kind": "set", "label": "计算", "set": {"x": "1"}},
            ],
        }
    )
    assert len(config["steps"]) == 3


def test_config_validation_rejects_bad_foreach() -> None:
    with pytest.raises(ValueError, match="list_var"):
        validate_config_data(
            {
                "code": "demo",
                "name": "演示",
                "engine": "http",
                "requests": {"one": {"url": "https://example.qq.com/api"}},
                "steps": [{"kind": "foreach", "label": "遍历"}],
            }
        )


class FakeHttp:
    def __init__(self) -> None:
        self.last: dict[str, Any] = {}

    def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        self.last = {"url": url, "data": dict(data), "headers": dict(kwargs.get("headers") or {})}
        return {"ret": 0}

    def close(self) -> None:
        pass


def make_client(fake: FakeHttp, **credentials: str) -> ConfiguredHttpClient:
    ctx = SimpleNamespace(
        uin="o123456",
        skey="fake_skey",
        djc_skey="",
        openid="openid",
        access_token="token",
        credentials=credentials,
        device_id="device",
        http=fake,
    )
    return ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={},
        variables={"skey": "fake_skey"},
    )


def test_milo_auth_plugin_adds_gtk_and_referer() -> None:
    fake = FakeHttp()
    client = make_client(fake)
    spec = {
        "url": "https://s.ams.game.qq.com/amesvr/api",
        "method": "POST_FORM",
        "auth": "milo",
        "page_url": "https://dnf.qq.com/cp/a20261126covers/index.html",
        "params": {"sServiceType": "dnf"},
    }
    client.requests = {"one": spec}
    client.op("one", "查询")
    assert "g_tk" in fake.last["data"]
    assert fake.last["headers"]["Referer"].endswith("index.html")


def test_helper_hmac_plugin_signs_request() -> None:
    fake = FakeHttp()
    client = make_client(fake, helper_token="tok", helper_userId="42")
    spec = {
        "url": "https://dzhu.qq.com/yoyo/subinfocolumn",
        "method": "POST_FORM",
        "auth": "helper_hmac",
        "sign": True,
        "params": {"userId": "42", "token": "tok", "type": "1", "columnId": "676"},
    }
    client.requests = {"one": spec}
    client.op("one", "订阅")
    assert "sig" in fake.last["data"]
    assert "tghappid" in fake.last["data"]
    expected = base64.b64encode(b"tok;123456;42").decode()
    assert fake.last["headers"]["Clsq-Verify"] == expected


def test_start_auth_plugin_reads_credential() -> None:
    fake = FakeHttp()
    client = make_client(fake, start_token="start_token=abc; Path=/")
    spec = {
        "url": "https://my.start.qq.com/capi/paas/flow",
        "method": "POST_FORM",
        "auth": "start",
        "params": {},
    }
    client.requests = {"one": spec}
    client.op("one", "查询")
    assert fake.last["headers"]["start_token"] == "abc"
