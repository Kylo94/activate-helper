"""通用 HTTP 活动引擎测试：认证、渲染、响应解析、软跳过与凭证短路。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.configured_http import ConfiguredHttpActivity
from app.activities.errors import ActivityError
from app.activities.http_client import ConfiguredHttpClient, context_variables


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
    url = "https://dnf.gamebbs.qq.com/plugin.php"
    spec = {
        "url": url,
        "method": "POST_FORM_TEXT",
        "text_mode": "regex",
        "regex": {"message": r"<div[^>]*messagetext[^>]*>\s*<p>(?!plugin_)(.*?)</p>"},
        "ok_field": "message",
        "ok_values": ["__nonempty__"],
    }
    # 成功页
    fake = FakeHttpClient({}, texts={url: "<div id='messagetext'><p>签到成功</p></div>"})
    client = ConfiguredHttpClient(
        ctx=make_context(fake),  # type: ignore[arg-type]
        requests={"signin": spec},
        variables={},
    )
    result = client.op("signin", "签到")
    assert result["message"] == "签到成功"
    assert fake.calls[0]["method"] == "POST_FORM_TEXT"

    # 错误页：plugin_groupontallow 不该被当成成功消息
    error_page = "<div id='messagetext'><p>plugin_groupontallow</p></div>"
    fake2 = FakeHttpClient({}, texts={url: error_page})
    client2 = ConfiguredHttpClient(
        ctx=make_context(fake2),  # type: ignore[arg-type]
        requests={"signin": spec},
        variables={},
    )
    with pytest.raises(ActivityError, match="失败"):
        client2.op("signin", "签到")
