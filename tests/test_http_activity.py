"""通用 HTTP 活动引擎测试：认证、渲染、响应解析、软跳过与凭证短路。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.configured_http import ConfiguredHttpActivity
from app.activities.errors import ActivityError
from app.activities.http_client import (
    ConfiguredHttpClient,
    _field_value,
    _maybe_json,
    context_variables,
)
from app.models import GameAccount


class FakeHttpClient:
    """记录请求并按 flow 返回预设响应。"""

    def __init__(self, responses: dict[str, Any], *, texts: dict[str, str] | None = None) -> None:
        self.responses = responses
        self.texts = texts or {}
        self.calls: list[dict[str, Any]] = []

    def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": "GET", "url": url, **kwargs})
        value = self.responses.get(url, {"ret": 0})
        if isinstance(value, ActivityError):
            raise value
        return value

    def get_text(self, url: str, **kwargs: Any) -> str:
        self.calls.append({"method": "GET_TEXT", "url": url, **kwargs})
        return self.texts.get(url, "")

    def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": "POST_FORM", "url": url, "data": data, **kwargs})
        value = self.responses.get(url, {"returnCode": 0})
        if isinstance(value, ActivityError):
            raise value
        return value

    def post_form_text(self, url: str, data: dict[str, str], **kwargs: Any) -> str:
        self.calls.append({"method": "POST_FORM_TEXT", "url": url, "data": data, **kwargs})
        return self.texts.get(url, "")

    def post_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": "POST_JSON", "url": url, **kwargs})
        value = self.responses.get(url, {"ret": 0})
        if isinstance(value, ActivityError):
            raise value
        return value

    def close(self) -> None:
        pass


def make_context(
    fake: FakeHttpClient, credentials: dict[str, str] | None = None
) -> ActivityContext:
    return SimpleNamespace(  # type: ignore[return-value]
        account=SimpleNamespace(id=1),
        uin="o123456",
        skey="fake_skey",
        djc_skey="",
        openid="fake_openid",
        access_token="fake_token",
        cookies="",
        credentials=credentials or {},
        device_id="test-device",
        http=fake,
        platform="qq",
        timezone="Asia/Shanghai",
    )


def test_context_variables_include_credentials() -> None:
    ctx = make_context(FakeHttpClient({}), {"helper_token": "secret"})
    variables = context_variables(ctx, "dev")  # type: ignore[arg-type]
    assert variables["qq"] == "123456"
    assert variables["helper_token"] == "secret"
    assert variables["skey"] == "fake_skey"


def test_http_client_renders_and_checks_response() -> None:
    url = "https://dzhu.qq.com/zangyi/activity/act"
    fake = FakeHttpClient({url: {"returnCode": 0, "data": {"point": 42}}})
    ctx = make_context(fake, {"helper_token": "tok"})  # type: ignore[arg-type]
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={
            "info": {
                "url": url,
                "method": "POST_FORM",
                "params": {"r": "luckyBox/getInfo", "token": "{helper_token}"},
                "ok_field": "returnCode",
            }
        },
        variables=context_variables(ctx, "dev"),  # type: ignore[arg-type]
    )
    result = client.op("info", "查询")
    assert result["data"]["point"] == 42
    assert fake.calls[0]["data"]["token"] == "tok"


def test_http_client_nonempty_check() -> None:
    url = "https://dnf.gamebbs.qq.com/home.php"
    fake = FakeHttpClient({}, texts={url: "formhash=abc123"})
    ctx = make_context(fake)  # type: ignore[arg-type]
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={
            "home": {
                "url": url,
                "method": "GET_TEXT",
                "text_mode": "regex",
                "regex": {"formhash": "formhash=([0-9a-f]+)"},
                "ok_field": "formhash",
                "ok_values": ["__nonempty__"],
            }
        },
        variables={},
    )
    result = client.op("home", "读取")
    assert result["formhash"] == "abc123"


def test_missing_credentials_short_circuits() -> None:
    activity = ConfiguredHttpActivity()
    activity.config = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "required_credentials": ["helper_token", "bbs_cookie"],
        "requests": {},
        "steps": [{"flow_id": "x", "label": "x"}],
    }
    ctx = make_context(FakeHttpClient({}), {"helper_token": "tok"})  # type: ignore[arg-type]
    result = activity.run(ctx)  # type: ignore[arg-type]
    assert result.success is True
    assert "bbs_cookie" in result.message
    assert result.details == []


def test_activity_uses_role_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """require_role 时把角色 ID 注入变量供请求渲染。"""
    fake = FakeHttpClient({"info": {"ret": 0, "data": 1}})
    ctx = make_context(fake, {"helper_token": "tok"})  # type: ignore[arg-type]

    from app.activities import configured_http

    class FakeRole:
        role_id = "R1"
        role_name = "测试角色"
        service_id = "9"
        service_name = "东北一区"
        area_id = "1"
        area_name = "东北"

    fake_service = SimpleNamespace(resolve_role=lambda: FakeRole())
    monkeypatch.setattr(configured_http, "RoleBindingService", lambda *a, **k: fake_service)

    activity = ConfiguredHttpActivity()
    activity.config = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "require_role": True,
        "url": "",
        "requests": {
            "info": {
                "url": "https://example.com/{role_id}",
                "method": "GET",
            }
        },
        "steps": [{"flow_id": "info", "label": "查询"}],
    }
    result = activity.run(ctx)  # type: ignore[arg-type]
    assert result.success is True
    assert any("东北一区" in detail for detail in result.details)


def test_post_form_text_parses_message_and_rejects_error_page() -> None:
    """论坛签到：plugin_jryq（今日已签到）算成功，plugin_groupontallow 判失败。"""
    url = "https://dnf.gamebbs.qq.com/plugin.php"
    spec = {
        "url": url,
        "method": "POST_FORM_TEXT",
        "text_mode": "regex",
        "regex": {
            "message": r"<div[^>]*messagetext[^>]*>\s*<p>(.*?)</p>",
            "error": "plugin_groupontallow",
        },
        "bad_field": "error",
        "bad_values": ["plugin_groupontallow"],
        "ok_field": "message",
        "ok_values": ["__nonempty__"],
        "done_tokens": ["plugin_jryq", "已签到"],
    }

    def run_page(page: str) -> dict[str, Any]:
        fake = FakeHttpClient({}, texts={url: page})
        client = ConfiguredHttpClient(
            ctx=make_context(fake),  # type: ignore[arg-type]
            requests={"signin": spec},
            variables={},
        )
        result = client.op("signin", "签到")
        assert fake.calls[0]["method"] == "POST_FORM_TEXT"
        return result

    # 普通成功页
    assert run_page("<div id='messagetext'><p>签到成功</p></div>")["message"] == "签到成功"
    # 今日已签到：旧正则会误杀，新配置正确识别为成功消息
    assert run_page("<div id='messagetext'><p>plugin_jryq</p></div>")["message"] == "plugin_jryq"
    # 带 JS 的真实页面形态（ messagetext 后紧跟 script，<p> 内容仍可取到 ）
    real_like = (
        '<div id="messagetext" class="alert_info">\n<p>plugin_jryq'
        '<script type="text/javascript">setTimeout("x")</script></p>'
    )
    assert "plugin_jryq" in run_page(real_like)["message"]

    # 权限不足：bad_field 命中，判失败
    error_page = "<div id='messagetext'><p>plugin_groupontallow</p></div>"
    fake2 = FakeHttpClient({}, texts={url: error_page})
    client2 = ConfiguredHttpClient(
        ctx=make_context(fake2),  # type: ignore[arg-type]
        requests={"signin": spec},
        variables={},
    )
    with pytest.raises(ActivityError, match="失败"):
        client2.op("signin", "签到")


class _SequenceHttp(FakeHttpClient):
    """按队列返回 POST_JSON 响应，用于验证心悦 appid 回退。"""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        super().__init__({})
        self.queue = list(responses)

    def post_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"method": "POST_JSON", "url": url, **kwargs})
        return self.queue.pop(0)


def test_http_client_xinyue_auth_falls_back_on_appid_error() -> None:
    """auth=xinyue 的脚本活动遇到 appid 不匹配时自动换历史 appid 重试。"""
    url = "https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
    fake = _SequenceHttp(
        [
            {"ret": 7001, "msg": "appid校验不通过"},
            {"ret": 0, "msg": "ok"},
        ]
    )
    ctx = make_context(fake, {"xy_openid": "oid", "xy_token": "tok"})  # type: ignore[arg-type]
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={
            "claim": {
                "url": url,
                "method": "POST_JSON",
                "auth": "xinyue",
                "body": {"flow_id": 1},
            }
        },
        variables=context_variables(ctx, "dev"),  # type: ignore[arg-type]
    )
    result = client.op("claim", "领取")
    assert result["ret"] == 0
    assert [call["headers"]["t-appid"] for call in fake.calls] == [
        "1101958653",
        "101478665",
    ]
    assert all(call["headers"]["t-openid"] == "oid" for call in fake.calls)


def test_http_client_xinyue_auth_does_not_retry_other_errors() -> None:
    """非 appid 错误不重试，避免把业务失败重复提交。"""
    url = "https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
    fake = _SequenceHttp([{"ret": 1, "msg": "业务失败"}])
    ctx = make_context(fake, {"xy_openid": "oid", "xy_token": "tok"})  # type: ignore[arg-type]
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={"claim": {"url": url, "method": "POST_JSON", "auth": "xinyue"}},
        variables={},
    )
    with pytest.raises(ActivityError, match="业务失败"):
        client.op("claim", "领取")
    assert len(fake.calls) == 1


def test_field_value_supports_nested_json_string() -> None:
    """WPE 双层响应：data 是 JSON 字符串，点号路径应能取到内层业务码。"""
    response = {"ret": 0, "data": '{"ret": 1, "msg": "已领取过"}'}
    assert _field_value(response, "ret") == 0  # 无点号行为不变
    assert _field_value(response, "data.ret") == 1
    assert _field_value(response, "data.msg") == "已领取过"


def test_field_value_nested_plain_dict() -> None:
    """data 是 dict 时同样支持点号路径。"""
    response = {"ret": 0, "data": {"ret": 0, "holdList": {}}}
    assert _field_value(response, "data.ret") == 0
    assert _field_value(response, "data.holdList") == {}
    assert _field_value(response, "data.missing") is None


def test_maybe_json_leaves_invalid_string_untouched() -> None:
    assert _maybe_json("not-json") == "not-json"
    assert _maybe_json('{"a": 1}') == {"a": 1}
    assert _maybe_json({"a": 1}) == {"a": 1}


def test_check_ok_uses_nested_inner_ret() -> None:
    """ok_field=data.ret 时，外层 ret=0 但内层 ret=1 应判失败。"""
    ctx = ActivityContext(
        account=GameAccount(id=1, name="x", uin="o123", platform="qq"),
        uin="o123",
        skey="s",
    )
    client = ConfiguredHttpClient(
        ctx=ctx,
        requests={
            "claim": {
                "url": "https://example.test/wpe",
                "method": "POST_JSON",
                "ok_field": "data.ret",
                "ok_values": [0],
                "code_field": "data.ret",
            }
        },
        variables={},
        details=[],
    )
    # 内层 ret=1 失败 → check_ok 为 False
    assert client._check_ok(
        {"ret": 0, "data": '{"ret": 1, "msg": "已领取过"}'},
        client.requests["claim"],
    ) is False
    # 内层 ret=0 成功
    assert client._check_ok(
        {"ret": 0, "data": '{"ret": 0}'},
        client.requests["claim"],
    ) is True
    # 错误文案从内层兜底取
    assert "已领取过" in client._error_message(
        {"ret": 0, "data": '{"ret": 1, "msg": "已领取过"}'}
    )
