"""浏览器传输层与 browser 配置块测试（不启动真实浏览器）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities.browser_client import (
    BrowserTransport,
    BrowserUnavailableError,
    append_query,
    browser_cookies_from_credentials,
    cookie_domain_for,
    credential_cookie_domain,
    default_cookie_credentials,
    parse_cookie_string,
)
from app.activities.config_loader import validate_config_data
from app.activities.configured_http import ConfiguredHttpActivity
from app.activities.errors import ActivityError, ErrorKind
from app.activities.http_client import ConfiguredHttpClient

QUERY_STEP = {
    "kind": "query",
    "flow_id": "q",
    "label": "查询",
    "extract": {"v": {"path": "data.v", "type": "int", "default": 0}},
}


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("GET", url, kwargs))
        return {"source": "http"}

    def get_text(self, url: str, **kwargs: Any) -> str:
        self.calls.append(("GET_TEXT", url, kwargs))
        return ""

    def post_form(self, url: str, data: Any = None, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("POST_FORM", url, {"data": data, **kwargs}))
        return {"source": "http"}

    def post_form_text(self, url: str, data: Any = None, **kwargs: Any) -> str:
        self.calls.append(("POST_FORM_TEXT", url, {"data": data, **kwargs}))
        return ""

    def post_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("POST_JSON", url, kwargs))
        return {"source": "http"}

    def close(self) -> None:
        pass


class FakeBrowserTransport:
    """BrowserTransport 的最小替身：记录请求与页面动作。"""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        self.actions: list[tuple[str, dict[str, Any]]] = []
        self.started = False
        self.closed = False
        self.fail_start = ""

    def start(self) -> FakeBrowserTransport:
        if self.fail_start:
            raise BrowserUnavailableError(self.fail_start)
        self.started = True
        return self

    def close(self) -> None:
        self.closed = True

    def _respond(self, method: str, url: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        self.requests.append((method, url, kwargs))
        for key, value in self.responses.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                return value
        return {"code": "OK", "data": {"v": 1}}

    def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self._respond("GET", url, kwargs)

    def get_text(self, url: str, **kwargs: Any) -> str:
        return str(self._respond("GET_TEXT", url, kwargs))

    def post_form(self, url: str, data: Any = None, **kwargs: Any) -> dict[str, Any]:
        return self._respond("POST_FORM", url, {"data": data, **kwargs})

    def post_form_text(self, url: str, data: Any = None, **kwargs: Any) -> str:
        return str(self._respond("POST_FORM_TEXT", url, {"data": data, **kwargs}))

    def post_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        return self._respond("POST_JSON", url, kwargs)

    def page_action(self, action: str, params: dict[str, Any] | None = None) -> Any:
        params = params or {}
        self.actions.append((action, params))
        if action == "title":
            return "页面标题"
        if action == "goto":
            return {"url": params.get("url", "")}
        if action == "click":
            return {"selector": params.get("selector", ""), "clicked": True}
        if action == "eval":
            return {"value": 42}
        return {"action": action}


def make_ctx(http: FakeHttp | None = None, **creds: str) -> SimpleNamespace:
    return SimpleNamespace(
        account=SimpleNamespace(id=1, name="小号"),
        uin="o123456",
        skey="skey_value",
        openid="openid_value",
        access_token="token_value",
        cookies="",
        djc_skey="",
        credentials=creds,
        device_id="device-1",
        http=http or FakeHttp(),
        platform="qq",
        timezone="Asia/Shanghai",
    )


# --------------------------------------------------------------------------- #
# 纯函数：Cookie / URL / 配置校验
# --------------------------------------------------------------------------- #
def test_cookie_string_parsing_and_domain_helpers() -> None:
    assert parse_cookie_string("a=1; b=2=3; ; c=") == {"a": "1", "b": "2=3", "c": ""}
    assert parse_cookie_string('{"a": "1", "b": 2}') == {"a": "1", "b": "2"}
    assert parse_cookie_string("") == {}
    assert cookie_domain_for("https://bbs.colg.cn/x", "") == ".colg.cn"
    assert cookie_domain_for("https://bbs.colg.cn/x", "colg.cn") == ".colg.cn"
    assert cookie_domain_for("https://bbs.colg.cn/x", ".colg.cn") == ".colg.cn"
    assert cookie_domain_for("http://localhost:8080/a", "") == "localhost"
    assert credential_cookie_domain("colg_cookie") == "colg.cn"
    assert credential_cookie_domain("unknown") == ""
    creds = {"colg_cookie": "a=1; b=2", "bbs_cookie": "c=3"}
    assert default_cookie_credentials("https://bbs.colg.cn/x", creds) == ["colg_cookie"]
    assert default_cookie_credentials("https://dnf.gamebbs.qq.com/x", creds) == ["bbs_cookie"]
    assert default_cookie_credentials("https://example.com/x", creds) == []
    entries = browser_cookies_from_credentials(creds, ["colg_cookie", "missing"])
    assert entries == [{"name": "a", "value": "1"}, {"name": "b", "value": "2"}]


def test_append_query_merges_existing_params() -> None:
    merged = append_query("https://x.test/api?a=1", {"b": "2", "c": ""})
    assert merged == "https://x.test/api?a=1&b=2&c="
    assert append_query("https://x.test/api", None) == "https://x.test/api"
    assert append_query("https://x.test/api", "b=2") == "https://x.test/api?b=2"


def test_validate_browser_block_and_step_rules() -> None:
    base = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "browser": {
            "page_url": "https://bbs.colg.cn/x",
            "cookie_credentials": ["colg_cookie"],
        },
        "requests": {"q": {"url": "https://bbs.colg.cn/api", "method": "GET"}},
        "steps": [{"kind": "browser", "label": "取标题", "action": "title"}],
    }
    assert validate_config_data(dict(base))["browser"]["cookie_credentials"] == ["colg_cookie"]

    bad = {**base, "browser": "not-a-dict"}
    with pytest.raises(ValueError, match="browser 必须是对象"):
        validate_config_data(bad)
    bad2 = {**base, "browser": {"cookie_credentials": "colg_cookie"}}
    with pytest.raises(ValueError, match="cookie_credentials"):
        validate_config_data(bad2)
    bad3 = {**base, "browser": {"wait_after_load_ms": -1}}
    with pytest.raises(ValueError, match="wait_after_load_ms"):
        validate_config_data(bad3)
    bad4 = {**base, "steps": [{"kind": "browser", "label": "x", "action": "nope"}]}
    with pytest.raises(ValueError, match="browser 步骤 action 不支持"):
        validate_config_data(bad4)
    bad5 = {
        **base,
        "requests": {"q": {"url": "https://x", "method": "GET", "transport": "ftp"}},
    }
    with pytest.raises(ValueError, match="transport 不支持"):
        validate_config_data(bad5)
    bad6 = {**base}
    bad6.pop("browser")
    bad6["requests"] = {"q": {"url": "https://x", "method": "GET", "transport": "browser"}}
    with pytest.raises(ValueError, match="缺少顶层 browser"):
        validate_config_data(bad6)


# --------------------------------------------------------------------------- #
# ConfiguredHttpClient：传输路由与浏览器页面动作
# --------------------------------------------------------------------------- #
def test_client_routes_requests_to_browser_and_can_fall_back_to_http() -> None:
    http = FakeHttp()
    browser = FakeBrowserTransport({"browser": {"code": "OK", "data": {"v": 1}}})
    ctx = make_ctx(http)
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={
            "b": {
                "url": "https://x.test/browser",
                "method": "GET",
                "ok_field": "code",
                "ok_values": ["OK"],
            },
            "h": {
                "url": "https://x.test/http",
                "method": "GET",
                "transport": "http",
                "ok_field": "source",
                "ok_values": ["http"],
            },
        },
        transport=browser,
    )
    assert client.op("b", "浏览器查询")["data"]["v"] == 1
    assert browser.requests and not http.calls
    assert client.op("h", "普通 HTTP")["source"] == "http"
    assert http.calls and http.calls[0][1] == "https://x.test/http"


def test_client_browser_transport_required_when_explicit() -> None:
    client = ConfiguredHttpClient(
        ctx=make_ctx(),  # type: ignore[arg-type]
        requests={"b": {"url": "https://x.test/b", "method": "GET", "transport": "browser"}},
    )
    with pytest.raises(ActivityError, match="缺少 browser 块"):
        client.op("b", "查询")


def test_browser_action_delegates_to_transport() -> None:
    browser = FakeBrowserTransport()
    client = ConfiguredHttpClient(
        ctx=make_ctx(),  # type: ignore[arg-type]
        requests={},
        transport=browser,
    )
    assert client.browser_action("title", {}) == "页面标题"
    assert browser.actions == [("title", {})]
    no_browser = ConfiguredHttpClient(ctx=make_ctx(), requests={})  # type: ignore[arg-type]
    with pytest.raises(ActivityError, match="未启用浏览器页面能力"):
        no_browser.browser_action("title", {})


# --------------------------------------------------------------------------- #
# 步骤引擎：kind=browser
# --------------------------------------------------------------------------- #
def test_browser_steps_render_extract_and_soft_error() -> None:
    browser = FakeBrowserTransport()
    ctx = make_ctx()
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={},
        transport=browser,
    )
    variables: dict[str, Any] = {"base": "https://x.test"}
    details: list[str] = []
    rows: list[tuple[str, str, str]] = []
    steps = [
        {
            "kind": "browser",
            "label": "读取标题",
            "action": "title",
            "var": "title",
            "detail": "标题：{title}",
        },
        {
            "kind": "browser",
            "label": "跳转页面",
            "action": "goto",
            "url": "{base}/page",
            "extract": {"landed": {"path": "url", "type": "str", "default": ""}},
            "success_set": {"done": True},
        },
        {
            "kind": "browser",
            "label": "点击按钮",
            "action": "click",
            "selector": "#btn",
            "soft_error": True,
            "soft_error_kinds": ["not_eligible"],
            "soft_error_detail": "点击未成功：{error}",
        },
    ]
    # 第三次页面动作抛业务错误，验证软跳过不中断
    original = browser.page_action

    def flaky(action: str, params: dict[str, Any] | None = None) -> Any:
        if action == "click":
            raise ActivityError("条件未满足", kind=ErrorKind.NOT_ELIGIBLE)
        return original(action, params)

    browser.page_action = flaky  # type: ignore[method-assign]
    engine._execute_steps(
        steps,
        variables,
        client,
        details,
        on_step=lambda *row: rows.append(row),  # type: ignore[arg-type]
    )  # type: ignore[arg-type]
    assert variables["title"] == "页面标题"
    assert variables["landed"] == "https://x.test/page"
    assert variables["done"] is True
    assert any("点击未成功：条件未满足" in text for text in details)
    assert ("点击按钮", "skipped", "点击未成功：条件未满足") in rows


def test_browser_step_skipped_in_replay_and_readonly_modes() -> None:
    browser = FakeBrowserTransport()
    ctx = make_ctx()
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={},
        transport=browser,
        replay_mode=True,
    )
    details: list[str] = []
    steps = [{"kind": "browser", "label": "打开页面", "action": "goto", "url": "https://x.test"}]
    engine._execute_steps(steps, {}, client, details)  # type: ignore[arg-type]
    assert any("回放环境跳过浏览器页面操作" in text for text in details)
    assert browser.actions == []

    # 只读试跑：写类页面动作跳过、只读动作执行
    live = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests={},
        transport=browser,
    )
    details2: list[str] = []
    rows: list[tuple[str, str, str]] = []
    engine._execute_steps(
        [
            {"kind": "browser", "label": "点击", "action": "click", "selector": "#a"},
            {"kind": "browser", "label": "取标题", "action": "title", "var": "t"},
        ],
        {},
        live,  # type: ignore[arg-type]
        details2,
        on_step=lambda *row: rows.append(row),  # type: ignore[arg-type]
        readonly_only=True,
    )
    assert browser.actions == [("title", {})]
    assert ("点击", "skipped", "只读试跑：跳过浏览器操作") in rows


# --------------------------------------------------------------------------- #
# ConfiguredHttpActivity：browser 块生命周期
# --------------------------------------------------------------------------- #
def _browser_activity(config: dict[str, Any]) -> ConfiguredHttpActivity:
    return type(
        "T",
        (ConfiguredHttpActivity,),
        {"code": "t", "name": "测试", "config": config},
    )()


def test_activity_starts_and_closes_browser_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = FakeBrowserTransport()
    monkeypatch.setattr(
        "app.activities.browser_client.build_transport_from_config",
        lambda config, ctx: browser,
    )
    config = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "browser": {
            "page_url": "https://bbs.colg.cn/x",
            "cookie_credentials": ["colg_cookie"],
        },
        "requests": {
            "q": {
                "url": "https://bbs.colg.cn/api",
                "method": "GET",
                "ok_field": "code",
                "ok_values": ["OK"],
            }
        },
        "steps": [
            QUERY_STEP,
            {"kind": "browser", "label": "取标题", "action": "title", "var": "t"},
        ],
    }
    fake_http = FakeHttp()
    ctx = make_ctx(fake_http, colg_cookie="a=1")
    result = _browser_activity(config).run(ctx)  # type: ignore[arg-type]
    assert result.success, result.message
    assert browser.started and browser.closed
    assert browser.requests[0][1] == "https://bbs.colg.cn/api"
    assert browser.actions == [("title", {})]


def test_activity_returns_failure_when_browser_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    browser = FakeBrowserTransport()
    browser.fail_start = "未检测到浏览器内核"
    monkeypatch.setattr(
        "app.activities.browser_client.build_transport_from_config",
        lambda config, ctx: browser,
    )
    config = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "browser": {"page_url": "https://bbs.colg.cn/x"},
        "requests": {
            "q": {
                "url": "https://x/api",
                "method": "GET",
                "ok_field": "code",
                "ok_values": ["OK"],
            }
        },
        "steps": [QUERY_STEP],
    }
    result = _browser_activity(config).run(make_ctx())  # type: ignore[arg-type]
    assert not result.success
    assert "未检测到浏览器内核" in result.message
    assert browser.closed


def test_activity_value_error_on_missing_browser_block() -> None:
    config = {
        "code": "t",
        "name": "测试",
        "engine": "http",
        "requests": {
            "q": {
                "url": "https://x/api",
                "method": "GET",
                "ok_field": "source",
                "ok_values": ["http"],
            }
        },
        "steps": [
            {
                "kind": "query",
                "flow_id": "q",
                "label": "查询",
                "extract": {"v": {"path": "source", "type": "str", "default": ""}},
            }
        ],
    }
    # 没有 browser 块时使用普通 HTTP 传输，不触发浏览器
    fake_http = FakeHttp()
    result = _browser_activity(config).run(make_ctx(fake_http))  # type: ignore[arg-type]
    assert result.success
    assert fake_http.calls


def test_transport_fetch_retries_blocked_response() -> None:
    """BrowserTransport 在页面返回 567 时刷新页面重试（用假 page 替身）。"""
    transport = BrowserTransport(
        page_url="https://bbs.colg.cn/x", goto_page=False, blocked_retries=1
    )

    class FakePage:
        def __init__(self) -> None:
            self.responses = [
                {"status": 567, "text": "<html>blocked</html>", "url": "https://bbs.colg.cn/x"},
                {"status": 200, "text": '{"code": "OK"}', "url": "https://bbs.colg.cn/x"},
            ]
            self.calls = 0

        def evaluate(self, script: str, arg: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            return self.responses.pop(0)

        def goto(self, *args: Any, **kwargs: Any) -> None:
            pass

        def wait_for_timeout(self, ms: int) -> None:
            pass

    page = FakePage()
    transport._page = page
    assert transport.get_json("https://bbs.colg.cn/api")["code"] == "OK"
    assert page.calls == 2
