"""活动通用化架构实验测试：连接器、模板继承、断言/条件循环、只读回放与生成向导。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.activities import configured_ide as engine
from app.activities.config_loader import validate_config_data
from app.activities.errors import ActivityError, ErrorKind
from app.activities.platform import connectors, templates, wizard
from app.activities.platform.replay import replay_activity

FIXTURE: dict[str, Any] = {
    "calls": [
        {
            "label": "查询活动状态",
            "url": "https://example.qq.com/activity/api/status",
            "method": "GET",
            "params": {"activity_id": "demo"},
            "headers": {
                "Referer": "https://example.qq.com/activity/demo/index.html",
                "Cookie": "session=secret",
            },
            "response": {
                "ret": 0,
                "data": {"has_claim": 1, "points": 120, "nickname": "演示"},
            },
        },
        {
            "label": "领取奖励",
            "url": "https://example.qq.com/activity/api/claim",
            "method": "POST_FORM",
            "params": {"activity_id": "demo"},
            "headers": {"Authorization": "Bearer secret"},
            "response": {"ret": 0, "msg": "领取成功"},
        },
    ]
}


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


def test_detect_maps_domains_to_platform_connectors() -> None:
    cases = {
        "https://comm.ams.game.qq.com/ide/api": "ide",
        "https://x6m5.ams.game.qq.com/ams/ame/amesvr": "milo",
        "https://dnf.qq.com/cp/a20260000demo/index.html": "milo",
        "https://my.start.qq.com/capi/paas/flow": "start",
        "https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex": "xinyue_wpe",
        "https://kazan-api.qq.com/kazan-act/api/role": "kazan",
        "https://game.weixin.qq.com/cgi-bin/gameacsplatformwap": "wechat_acs",
        "https://dnf.gamebbs.qq.com/home.php": "forum",
        "https://bbs.colg.cn/": "colg",
        "https://example.com/api": "generic",
    }
    for url, expected in cases.items():
        assert connectors.detect(url).name == expected, url
    colg = connectors.get("colg")
    assert colg is not None and colg.requires_browser is True


def test_connectors_expose_credentials_and_defaults() -> None:
    start = connectors.get("start")
    assert start is not None
    assert start.credentials == ("start_token",)
    assert start.default_auth == "start"
    assert start.request_defaults["method"] == "POST_JSON"
    forum = connectors.get("forum")
    assert forum is not None
    assert forum.request_defaults["headers"]["Cookie"] == "{bbs_cookie}"
    xinyue = connectors.get("xinyue_wpe")
    assert xinyue is not None
    assert xinyue.credentials == ("xy_openid", "xy_token")
    assert {"generic", "ide", "milo", "forum", "colg"} <= set(connectors.names())


def test_resolve_extends_deep_merges_and_applies_request_defaults(
    tmp_path: Path,
) -> None:
    (tmp_path / "base.json").write_text(
        json.dumps(
            {
                "engine": "http",
                "required_credentials": ["base_cred"],
                "request_defaults": {
                    "headers": {"User-Agent": "UA", "X-Base": "1"}
                },
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "mid.json").write_text(
        json.dumps(
            {
                "extends": "base",
                "request_defaults": {"headers": {"Referer": "https://ref"}},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "child.json").write_text(
        json.dumps(
            {
                "extends": "mid",
                "code": "demo_template",
                "name": "演示",
                "requests": {
                    "one": {"url": "https://x.test/one", "headers": {"X-One": "2"}},
                    "two": {"url": "https://x.test/two", "method": "POST"},
                },
                "steps": [{"label": "步骤", "flow_id": "one"}],
            }
        ),
        encoding="utf-8",
    )
    child = json.loads((tmp_path / "child.json").read_text(encoding="utf-8"))
    merged = templates.resolve_config(child, template_dir=tmp_path)
    assert "extends" not in merged
    assert "request_defaults" not in merged
    assert merged["engine"] == "http"
    assert merged["required_credentials"] == ["base_cred"]
    one = merged["requests"]["one"]
    two = merged["requests"]["two"]
    assert one["headers"] == {
        "User-Agent": "UA",
        "X-Base": "1",
        "Referer": "https://ref",
        "X-One": "2",
    }
    assert two["method"] == "POST"
    assert two["headers"]["Referer"] == "https://ref"
    assert two["headers"]["User-Agent"] == "UA"


def test_resolve_extends_reports_cycle_and_missing_template(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text(
        json.dumps({"extends": "b"}), encoding="utf-8"
    )
    (tmp_path / "b.json").write_text(
        json.dumps({"extends": "a"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="循环引用"):
        templates.resolve_config(
            {"extends": "a", "code": "x"}, template_dir=tmp_path
        )
    with pytest.raises(ValueError, match="模板不存在"):
        templates.resolve_config({"extends": "nope"}, template_dir=tmp_path)


def test_builtin_templates_resolve_and_validate() -> None:
    available = set(templates.list_templates())
    assert {
        "generic_http",
        "forum_cookie",
        "milo_activity",
        "start_activity",
        "xinyue_wpe",
        "ide_activity",
    } <= available
    config = validate_config_data(
        {
            "code": "demo_milo",
            "name": "演示",
            "extends": "milo_activity",
            "requests": {
                "q": {"url": "https://x6m5.ams.game.qq.com/ams/ame/amesvr"}
            },
            "steps": [
                {
                    "kind": "query",
                    "flow_id": "q",
                    "label": "查询",
                    "extract": {
                        "ret": {"path": "ret", "type": "int", "default": 0}
                    },
                }
            ],
        }
    )
    assert "extends" not in config
    assert "request_defaults" not in config
    spec = config["requests"]["q"]
    assert spec["method"] == "POST_FORM"
    assert spec["auth"] == "milo"
    assert "User-Agent" in spec["headers"]


def test_forum_template_injects_cookie_and_credential_requirement() -> None:
    config = validate_config_data(
        {
            "code": "demo_forum",
            "name": "论坛演示",
            "extends": "forum_cookie",
            "requests": {"q": {"url": "https://dnf.gamebbs.qq.com/plugin.php"}},
            "steps": [{"kind": "op", "flow_id": "q", "label": "领取"}],
        }
    )
    assert config["required_credentials"] == ["bbs_cookie"]
    headers = config["requests"]["q"]["headers"]
    assert headers["Cookie"] == "{bbs_cookie}"
    assert headers["Referer"] == "https://dnf.gamebbs.qq.com/"


def test_validation_rules_for_assert_and_while() -> None:
    base: dict[str, Any] = {
        "code": "demo_kinds",
        "name": "演示",
        "engine": "http",
        "requests": {"q": {"url": "https://example.qq.com/q"}},
    }
    with pytest.raises(ValueError, match="assert 步骤缺少 when"):
        validate_config_data(
            {**base, "steps": [{"kind": "assert", "label": "断言"}]}
        )
    with pytest.raises(ValueError, match="while 步骤缺少 steps"):
        validate_config_data(
            {
                **base,
                "steps": [
                    {"kind": "while", "label": "循环", "when": {"a": 1}}
                ],
            }
        )
    with pytest.raises(ValueError, match="max_iterations"):
        validate_config_data(
            {
                **base,
                "steps": [
                    {
                        "kind": "while",
                        "label": "循环",
                        "when": {"a": 1},
                        "max_iterations": 0,
                        "steps": [{"label": "请求", "flow_id": "q"}],
                    }
                ],
            }
        )
    config = validate_config_data(
        {
            **base,
            "steps": [
                {
                    "kind": "assert",
                    "label": "断言",
                    "when": {"a": 1},
                    "category": "not_eligible",
                },
                {
                    "kind": "while",
                    "label": "循环",
                    "when": {"a": 1},
                    "max_iterations": 3,
                    "steps": [{"label": "请求", "flow_id": "q"}],
                },
            ],
        }
    )
    assert [step["kind"] for step in config["steps"]] == ["assert", "while"]


def test_assert_step_passes_and_fails_with_category() -> None:
    client = RecordingClient()
    details: list[str] = []
    engine._execute_steps(
        [
            {
                "kind": "assert",
                "label": "检查状态",
                "when": {"status": 1},
                "detail": "状态正常",
            }
        ],
        {"status": 1},
        client,
        details,
    )
    assert "状态正常" in details
    assert client.calls == []
    with pytest.raises(ActivityError) as excinfo:
        engine._execute_steps(
            [
                {
                    "kind": "assert",
                    "label": "检查资格",
                    "when": {"status": 2},
                    "message": "状态 {status} 不可领取",
                    "category": "not_eligible",
                }
            ],
            {"status": 1},
            client,
            details,
        )
    assert excinfo.value.kind is ErrorKind.NOT_ELIGIBLE
    assert "状态 1 不可领取" in str(excinfo.value)


def test_while_loops_until_condition_false_and_respects_max() -> None:
    class PagingClient(RecordingClient):
        def __init__(self) -> None:
            super().__init__()
            self.page = 1

        def op(
            self, flow_id: str, label: str, extra: dict[str, str] | None = None
        ) -> dict[str, Any]:
            self.calls.append((flow_id, dict(extra or {})))
            self.page += 1
            return {"ret": 0, "page": self.page}

    steps = [
        {
            "kind": "while",
            "label": "翻页查询",
            "when": [{"var": "page", "op": "lt", "value": 3}],
            "max_iterations": 10,
            "steps": [
                {
                    "kind": "query",
                    "flow_id": "q",
                    "label": "查询第 {page} 页",
                    "extract": {"page": {"path": "page", "type": "int"}},
                }
            ],
        }
    ]
    client = PagingClient()
    variables: dict[str, Any] = {"page": 1}
    engine._execute_steps(steps, variables, client, [])
    assert [call[0] for call in client.calls] == ["q", "q"]
    assert variables["page"] == 3
    assert "index" not in variables

    limited_client = PagingClient()
    limited = [{**steps[0], "max_iterations": 1}]
    engine._execute_steps(limited, {"page": 1}, limited_client, [])
    assert len(limited_client.calls) == 1


def test_readonly_only_skips_op_writes_and_runs_queries() -> None:
    class ReadonlyClient(RecordingClient):
        def is_readonly(self, flow_id: str) -> bool:
            return flow_id == "probe"

    client = ReadonlyClient({"q": {"ret": 0, "x": 5}})
    details: list[str] = []
    steps = [
        {
            "kind": "query",
            "flow_id": "q",
            "label": "查询",
            "extract": {"x": {"path": "x", "type": "int"}},
        },
        {"kind": "op", "flow_id": "claim", "label": "领取"},
        {"kind": "op", "flow_id": "probe", "label": "只读接口"},
        {"kind": "op", "flow_id": "manual", "label": "手动只读", "readonly": True},
    ]
    engine._execute_steps(steps, {}, client, details, readonly_only=True)
    assert [call[0] for call in client.calls] == ["q", "probe", "manual"]
    assert any("只读试跑：跳过写操作" in item for item in details)


def test_wizard_builds_draft_from_recorded_calls() -> None:
    draft = wizard.draft_from_fixture(FIXTURE, "demo_wizard", "向导演示活动")
    assert draft["extends"] == "generic_http"
    assert set(draft["requests"]) == {"query", "claim"}
    query = draft["requests"]["query"]
    assert query["ok_field"] == "ret"
    assert query["ok_values"] == [0]
    assert query["readonly"] is True
    assert "Cookie" not in query["headers"]
    assert query["headers"]["Referer"].endswith("index.html")
    claim = draft["requests"]["claim"]
    assert claim["readonly"] is False
    assert "Authorization" not in claim["headers"]

    kinds = [step["kind"] for step in draft["steps"]]
    assert kinds == ["query", "assert", "op"]
    extract = draft["steps"][0]["extract"]
    assert extract["data_has_claim"] == {"path": "data.has_claim", "type": "int"}
    assert extract["data_points"]["type"] == "int"
    assert draft["steps"][2]["expect_done"] is True

    resolved = validate_config_data(draft)
    assert "User-Agent" in resolved["requests"]["query"]["headers"]
    assert "extends" not in resolved


def test_replay_runs_readonly_then_full_offline() -> None:
    draft = wizard.draft_from_fixture(FIXTURE, "demo_wizard", "向导演示活动")
    readonly = replay_activity(draft, FIXTURE, readonly_only=True)
    assert readonly.ok is True, readonly.message
    assert any("只读试跑" in item for item in readonly.details)
    assert [item["flow_id"] for item in readonly.trace] == ["query"]

    full = replay_activity(draft, FIXTURE)
    assert full.ok is True, full.message
    assert [item["flow_id"] for item in full.trace] == ["query", "claim"]
    assert any("领取奖励完成" in item for item in full.details)


def test_replay_reports_missing_sample_clearly() -> None:
    draft = wizard.draft_from_fixture(FIXTURE, "demo_wizard", "向导演示活动")
    missing_claim = replay_activity(draft, {"calls": FIXTURE["calls"][:1]})
    assert missing_claim.ok is False
    assert "回放样本缺少匹配响应" in missing_claim.message


def test_replay_fills_required_credentials_for_template() -> None:
    config = {
        "code": "demo_forum",
        "name": "论坛演示",
        "extends": "forum_cookie",
        "requests": {
            "q": {
                "url": "https://dnf.gamebbs.qq.com/plugin.php",
                "method": "GET_TEXT",
                "params": {"id": "demo"},
                "text_mode": "regex",
                "regex": {"token": "token=(\\w+)"},
                "ok_field": "token",
                "ok_values": ["__nonempty__"],
            }
        },
        "steps": [
            {
                "kind": "query",
                "flow_id": "q",
                "label": "读取 token",
                "extract": {"token": {"path": "token", "type": "str"}},
            }
        ],
    }
    fixture = [
        {
            "url": "https://dnf.gamebbs.qq.com/plugin.php",
            "method": "GET_TEXT",
            "params": {"id": "demo"},
            "text": "token=abc123",
        }
    ]
    result = replay_activity(config, fixture)
    assert result.ok is True, result.message
    assert result.variables["token"] == "abc123"
    assert result.variables["bbs_cookie"] == "replay-bbs_cookie"


def test_wizard_rejects_empty_sample() -> None:
    with pytest.raises(ValueError, match="至少需要一条"):
        wizard.build_draft("demo", "演示", [])


def test_experiment_demo_fixture_is_valid() -> None:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "sample_activity.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    draft = wizard.draft_from_fixture(fixture, "demo", "演示")
    readonly = replay_activity(draft, fixture, readonly_only=True)
    assert readonly.ok is True, readonly.message
    assert len(readonly.trace) == 1


def test_experiment_forum_example_uses_template_instead_of_repeating_headers() -> None:
    example_path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "example_forum_definition.json"
    )
    example = json.loads(example_path.read_text(encoding="utf-8"))
    resolved = validate_config_data(example)
    assert resolved["engine"] == "http"
    assert resolved["required_credentials"] == ["bbs_cookie"]
    for name in ("home", "signin"):
        headers = resolved["requests"][name]["headers"]
        assert headers["Cookie"] == "{bbs_cookie}"
        assert headers["Referer"] == "https://dnf.gamebbs.qq.com/"
        assert "Chrome/" in headers["User-Agent"]
    assert "Cookie" not in example["requests"]["home"].get("headers", {})
    assert example["requests"]["signin"]["params"]["formhash"] == "{formhash}"



def _har_entry(
    url: str,
    *,
    method: str = "GET",
    resource_type: str = "xhr",
    query: list[dict[str, str]] | None = None,
    headers: list[dict[str, str]] | None = None,
    post: dict[str, Any] | None = None,
    status: int = 200,
    mime: str = "application/json",
    text: str = "{}",
) -> dict[str, Any]:
    request: dict[str, Any] = {
        "method": method,
        "url": url,
        "headers": headers or [],
        "queryString": query or [],
    }
    if post is not None:
        request["postData"] = post
    return {
        "_resourceType": resource_type,
        "request": request,
        "response": {
            "status": status,
            "content": {"mimeType": mime, "text": text},
        },
    }


def test_har_import_filters_static_failed_and_duplicate_requests() -> None:
    from app.activities.platform import har as har_mod

    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "sample_har.json"
    )
    imported = har_mod.parse_har(fixture_path.read_text(encoding="utf-8"))
    assert imported.page_url == "https://example.qq.com/activity/demo/index.html"
    assert imported.total == 8
    assert len(imported.calls) == 2
    assert imported.skipped == 6
    query, claim = imported.calls
    assert query.method == "GET"
    assert query.url == "https://example.qq.com/activity/api/status"
    assert query.params == {"activity_id": "demo"}
    assert query.response["data"]["has_claim"] == 1
    assert "Cookie" in query.headers  # 敏感头在生成定义时才剔除
    assert ":authority" not in query.headers
    assert claim.method == "POST_FORM"
    assert claim.params == {"activity_id": "demo", "source": "web"}
    assert claim.body is None


def test_har_import_parses_json_body_text_and_base64_responses() -> None:
    import base64

    from app.activities.platform import har as har_mod

    encoded = base64.b64encode(
        json.dumps({"ret": 0, "data": {"ok": 1}}, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")
    data = {
        "log": {
            "entries": [
                {
                    "request": {
                        "method": "POST",
                        "url": "https://api.example.com/open/action",
                        "headers": [],
                        "queryString": [{"name": "ver", "value": "2"}],
                        "postData": {
                            "mimeType": "application/json",
                            "text": '{"roleId": 7}',
                        },
                    },
                    "response": {
                        "status": 200,
                        "content": {
                            "mimeType": "application/json",
                            "text": encoded,
                            "encoding": "base64",
                        },
                    },
                },
                _har_entry(
                    "https://api.example.com/html/page",
                    mime="text/html",
                    text="<div>请先登录</div>",
                ),
                _har_entry(
                    "https://api.example.com/form/text",
                    method="POST",
                    mime="text/plain",
                    text="ok",
                    post={
                        "mimeType": "application/x-www-form-urlencoded",
                        "text": "a=1&b=2",
                        "params": [],
                    },
                ),
            ]
        }
    }
    imported = har_mod.parse_har(json.dumps(data))
    json_call, html_call, form_call = imported.calls
    assert json_call.method == "POST_JSON"
    assert json_call.params == {"ver": "2"}
    assert json_call.body == {"roleId": 7}
    assert json_call.response == {"ret": 0, "data": {"ok": 1}}
    assert html_call.method == "GET_TEXT"
    assert html_call.response == "<div>请先登录</div>"
    assert form_call.method == "POST_FORM_TEXT"
    assert form_call.params == {"a": "1", "b": "2"}


def test_har_import_reports_invalid_input() -> None:
    from app.activities.platform import har as har_mod

    with pytest.raises(har_mod.HarError, match="不是有效 JSON"):
        har_mod.parse_har("{oops")
    with pytest.raises(har_mod.HarError, match="缺少 log"):
        har_mod.parse_har("{}")
    with pytest.raises(har_mod.HarError, match="log.entries"):
        har_mod.parse_har({"log": {}})


def test_har_role_and_extract_paths_override_auto_inference() -> None:
    from app.activities.platform import har as har_mod

    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "sample_har.json"
    )
    imported = har_mod.parse_har(fixture_path.read_text(encoding="utf-8"))
    query, claim = imported.calls
    draft = wizard.build_draft(
        "demo_override",
        "人工改写",
        [
            replace_call(
                query,
                role="claim",
                label="手动领取",
                extract_paths=None,
            ),
            replace_call(
                claim,
                role="query",
                label="手动查询",
                extract_paths=["activity_id"],
            ),
        ],
    )
    steps = draft["steps"]
    assert [step["kind"] for step in steps] == ["op", "query"]
    assert steps[0]["flow_id"] == "claim"
    assert steps[0]["expect_done"] is True
    assert steps[1]["extract"] == {}  # 人工清空字段即不抽取、也不生成 assert
    assert draft["requests"]["query"]["readonly"] is True


def replace_call(call: wizard.ObservedCall, **changes: Any) -> wizard.ObservedCall:
    from dataclasses import replace

    return replace(call, **changes)


def test_har_sample_generates_and_replays_offline() -> None:
    from app.activities.platform import har as har_mod

    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "sample_har.json"
    )
    raw = fixture_path.read_text(encoding="utf-8")
    imported = har_mod.parse_har(raw)
    draft = wizard.draft_from_har(raw, "demo_har", "HAR 演示活动")
    assert draft["extends"] == "generic_http"
    assert draft["url"] == imported.page_url
    assert set(draft["requests"]) == {"query", "claim"}
    assert "Cookie" not in draft["requests"]["query"]["headers"]
    assert "Authorization" not in draft["requests"]["claim"]["headers"]
    resolved = validate_config_data(draft)
    assert resolved["requests"]["query"]["headers"]["User-Agent"]

    readonly = replay_activity(draft, imported.to_fixture(), readonly_only=True)
    assert readonly.ok is True, readonly.message
    assert [item["flow_id"] for item in readonly.trace] == ["query"]
    full = replay_activity(draft, imported.to_fixture())
    assert full.ok is True, full.message
    assert [item["flow_id"] for item in full.trace] == ["query", "claim"]


def test_wizard_dialog_and_activity_page_are_wired() -> None:
    root = Path(__file__).resolve().parents[1]
    dialog_src = (
        root / "src" / "app" / "ui" / "activity_wizard_dialog.py"
    ).read_text(encoding="utf-8")
    page_src = (
        root / "src" / "app" / "ui" / "pages" / "activities_page.py"
    ).read_text(encoding="utf-8")
    assert "活动生成向导" in dialog_src
    assert "har_mod.parse_har" in dialog_src
    assert "replay_activity(config, fixture, readonly_only=True)" in dialog_src
    assert "store.save_definition(filename, text, create=True)" in dialog_src
    assert "root_dialog" in dialog_src
    assert "activity_wizard_dialog.open_activity_wizard_dialog" in page_src
    assert "从录制生成" in page_src


def test_har_real_world_noise_post_query_and_zangyi_pipeline() -> None:
    """复刻真实录制（dzhu 藏易活动）的关键特征：埋点过滤、POST 查询串保留、平台与模板识别。"""
    from app.activities.platform import har as har_mod

    get_info_url = "https://dzhu.qq.com/zangyi/share/act?r=treasure/getInfo"
    claim_url = "https://dzhu.qq.com/zangyi/activity/act?r=treasure/lottery"
    headers = [
        {"name": "User-Agent", "value": "Mozilla/5.0 HeadlessChrome/159.0.0.0"},
        {"name": "sec-ch-ua", "value": '"Microsoft Edge";v="159"'},
        {"name": "Referer", "value": "https://dzhu.qq.com/fe/dnf/sword-campaign/"},
    ]
    data = {
        "log": {
            "entries": [
                _har_entry(
                    "https://dzhu.qq.com/fe/dnf/sword-campaign/",
                    resource_type="document",
                    mime="text/html",
                    text="<html></html>",
                ),
                _har_entry(
                    "https://ams.game.qq.com/log?sCloudApiName=atm",
                    method="POST",
                    mime="text/html",
                    text="ok",
                ),
                _har_entry(
                    "https://dzhu.qq.com/login/analysis",
                    method="POST",
                    post={
                        "mimeType": "multipart/form-data; boundary=----B",
                        "text": "------B\r\nContent-Disposition: form-data; "
                        'name="mid"\r\n\r\n10\r\n------B--\r\n',
                    },
                    text=json.dumps({"res": 0, "msg": 1, "data": []}),
                ),
                _har_entry(
                    get_info_url,
                    method="POST",
                    headers=headers,
                    post={
                        "mimeType": "application/x-www-form-urlencoded",
                        "text": "gameId=10014&activityId=1064",
                        "params": [
                            {"name": "gameId", "value": "10014"},
                            {"name": "activityId", "value": "1064"},
                        ],
                    },
                    text=json.dumps(
                        {
                            "result": 0,
                            "returnCode": 0,
                            "returnMsg": "success",
                            "data": {"remainTimes": 2, "stone": 30},
                        }
                    ),
                ),
                _har_entry(
                    claim_url,
                    method="POST",
                    headers=headers,
                    post={
                        "mimeType": "application/x-www-form-urlencoded",
                        "text": "gameId=10014",
                        "params": [{"name": "gameId", "value": "10014"}],
                    },
                    text=json.dumps({"result": 0, "returnCode": 0, "data": {"award": 1}}),
                ),
            ]
        }
    }
    raw = json.dumps(data, ensure_ascii=False)
    imported = har_mod.parse_har(raw)
    assert imported.page_url == "https://dzhu.qq.com/fe/dnf/sword-campaign/"
    assert [call.url for call in imported.calls] == [get_info_url, claim_url]
    query, claim = imported.calls
    assert query.method == "POST_FORM"
    # ?r=... 这类路由参数必须保留在 URL，不能丢也不能混进表单 body
    assert query.params == {"gameId": "10014", "activityId": "1064"}
    assert wizard.classify_role(query) == "query"
    assert wizard.classify_role(claim) == "claim"

    assert connectors.detect(get_info_url).name == "zangyi"
    draft = wizard.draft_from_har(raw, "sword_like", "藏易实录")
    assert draft["extends"] == "zangyi_activity"
    assert set(draft["requests"]) == {"query", "claim"}
    assert draft["requests"]["query"]["ok_field"] == "returnCode"
    assert draft["requests"]["query"]["ok_values"] == [0]
    assert [step["kind"] for step in draft["steps"]] == ["query", "assert", "op"]
    assert "user-agent" not in {
        key.lower() for key in draft["requests"]["query"]["headers"]
    }
    assert not any(
        key.lower().startswith("sec-")
        for key in draft["requests"]["query"]["headers"]
    )
    assert draft["requests"]["query"]["headers"]["Referer"].endswith(
        "/sword-campaign/"
    )

    resolved = validate_config_data(draft)
    assert resolved["required_credentials"] == [
        "helper_userId",
        "helper_token",
        "helper_roleId",
    ]
    assert "GameHelper_10014" in resolved["requests"]["query"]["headers"]["User-Agent"]

    readonly = replay_activity(draft, imported.to_fixture(), readonly_only=True)
    assert readonly.ok is True, readonly.message
    assert readonly.skipped is False
    assert [item["flow_id"] for item in readonly.trace] == ["query"]
    full = replay_activity(draft, imported.to_fixture())
    assert full.ok is True, full.message
    assert [item["flow_id"] for item in full.trace] == ["query", "claim"]


def test_har_multipart_fields_parse_without_boundary_garbage() -> None:
    from app.activities.platform import har as har_mod

    entry = _har_entry(
        "https://api.example.com/form/multipart",
        method="POST",
        post={
            "mimeType": "multipart/form-data; boundary=----B",
            "text": "------B\r\nContent-Disposition: form-data; "
            'name="mid"\r\n\r\n10\r\n------B\r\n'
            'Content-Disposition: form-data; name="qid"\r\n\r\n3\r\n'
            "------B--\r\n",
        },
        text=json.dumps({"ret": 0}),
    )
    imported = har_mod.parse_har({"log": {"entries": [entry]}})
    assert len(imported.calls) == 1
    assert imported.calls[0].params == {"mid": "10", "qid": "3"}


def test_readonly_replay_reports_when_nothing_readonly_executed() -> None:
    only_claim = {"calls": [FIXTURE["calls"][1]]}
    draft = wizard.build_draft(
        "only_claim",
        "只有写操作",
        [wizard.ObservedCall.from_dict(only_claim["calls"][0])],
    )
    result = replay_activity(draft, only_claim, readonly_only=True)
    assert result.ok is True
    assert result.skipped is True
    assert result.kind == "readonly_skipped"
    assert result.trace == []
    assert "没有可执行的只读请求" in result.message


def _zangyi_login_har() -> str:
    """合成一份「带登录态」的藏易活动录制：token/角色参数在表单、URL 与 Referer 里。"""
    page = (
        "https://dzhu.qq.com/fe/dnf/sword-campaign/dz_share/dz_fmbbu0ilmg1c/"
        "?share=1&gameId=10014&token=SECRET_TOKEN&userId=SECRET_UID&uin=SECRET_UIN"
        "&areaId=13&serverId=13&originalRoleId=64523510&roleName=SECRET_ROLE"
    )
    headers = [
        {"name": "Referer", "value": page},
        {"name": "Clsq-Verify", "value": "SECRET_VERIFY"},
        {"name": "User-Agent", "value": "Mozilla/5.0 HeadlessChrome/159.0.0.0"},
        {"name": "Content-Type", "value": "application/x-www-form-urlencoded"},
    ]
    common = (
        "gameId=10014&cCurrentGameId=10014&activityId=1064&source=dz&areaId=13"
        "&serverId=13&originalRoleId=64523510&userId=SECRET_UID&token=SECRET_TOKEN"
        "&uin=SECRET_UIN"
    )
    get_info = {
        "result": 0,
        "returnCode": 0,
        "data": {
            "remainTimes": 4,
            "stone": 5290,
            "taskList": [
                {"id": "treasure_times_login", "title": "登录游戏", "status": 0},
                {"id": "treasure_times_visit", "title": "进入活动页面", "status": 2},
                {"id": "treasure_times_share", "title": "分享活动", "status": 1},
            ],
        },
    }
    entries = [
        _har_entry(page, resource_type="document", mime="text/html", text="<html></html>"),
        _har_entry(
            "https://dzhu.qq.com/zangyi/activity/act?r=treasure/getInfo",
            method="POST",
            headers=headers,
            post={
                "mimeType": "application/x-www-form-urlencoded",
                "text": common,
            },
            text=json.dumps(get_info, ensure_ascii=False),
        ),
        _har_entry(
            "https://dzhu.qq.com/zangyi/activity/act?r=treasure/taskComplete",
            method="POST",
            headers=headers,
            post={
                "mimeType": "application/x-www-form-urlencoded",
                "text": common + "&taskId=treasure_times_share",
            },
            text=json.dumps({"result": 0, "returnCode": 0, "data": {}}),
        ),
    ]
    return json.dumps({"log": {"entries": entries}}, ensure_ascii=False)


def test_zangyi_login_har_scrubs_credentials_and_resolves_auth() -> None:
    from app.activities.platform.coverage import check_coverage
    from app.activities.platform.flow import describe_flow
    from app.activities.platform.har import parse_har

    raw = _zangyi_login_har()
    draft = wizard.draft_from_har(raw, "zangyi_login", "藏易登录态实测")
    text = json.dumps(draft, ensure_ascii=False)
    for secret in ("SECRET_TOKEN", "SECRET_UID", "SECRET_UIN", "SECRET_VERIFY", "SECRET_ROLE"):
        assert secret not in text
    assert "token=" not in draft["url"]
    query = draft["requests"]["query"]
    assert query["params"]["token"] == "{helper_token}"
    assert query["params"]["userId"] == "{helper_userId}"
    assert query["params"]["areaId"] == "{service_id}"
    assert query["params"]["originalRoleId"] == "{role_id}"
    assert "getNavUaStr" not in query["params"]
    assert "clsq-verify" not in {key.lower() for key in query["headers"]}
    assert "token=" not in query["headers"]["Referer"]
    assert draft["requests"]["claim"]["params"]["taskId"] == "treasure_times_share"
    assert [step["label"] for step in draft["steps"]] == [
        "查询活动状态",
        "校验查询活动状态关键字段",
        "完成任务",
    ]

    resolved = validate_config_data(json.loads(json.dumps(draft)))
    assert resolved["require_role"] is True
    assert resolved["required_credentials"] == [
        "helper_userId",
        "helper_token",
        "helper_roleId",
    ]
    for spec in resolved["requests"].values():
        assert spec["auth"] == "helper_hmac"
        assert spec["method"] == "POST_FORM"

    imported = parse_har(raw)
    readonly = replay_activity(draft, imported.to_fixture(), readonly_only=True)
    assert readonly.ok is True, readonly.message
    assert [item["flow_id"] for item in readonly.trace] == ["query"]
    full = replay_activity(draft, imported.to_fixture())
    assert full.ok is True, full.message
    assert [item["flow_id"] for item in full.trace] == ["query", "claim"]

    flow = describe_flow(draft)
    assert [node["order"] for node in flow] == ["1", "2", "3"]
    assert flow[0]["readonly"] is True
    assert flow[2]["readonly"] is False

    coverage = check_coverage(draft, imported.to_fixture())
    assert coverage["ok"] is False
    assert [item["id"] for item in coverage["actionable_missing"]] == [
        "treasure_times_login"
    ]
    share = next(
        item for item in coverage["covered_entities"] if item["id"] == "treasure_times_share"
    )
    assert share["coverage"] == "explicit"


def test_replay_reuses_recorded_response_for_repeated_queries() -> None:
    call = wizard.ObservedCall.from_dict(FIXTURE["calls"][0])
    draft = wizard.build_draft("repeat_query", "重复查询", [call])
    draft["steps"].append(json.loads(json.dumps(draft["steps"][0])))
    result = replay_activity(draft, FIXTURE, readonly_only=True)
    assert result.ok is True, result.message
    assert [item["flow_id"] for item in result.trace] == ["query", "query"]


def test_eval_when_supports_dotted_and_indexed_paths() -> None:
    from app.activities import configured_ide as engine

    variables = {"item": {"status": 1}, "task_list": [{"status": 2}]}
    assert engine._eval_when({"var": "item.status", "op": "eq", "value": 1}, variables)
    assert engine._eval_when(
        [{"var": "task_list[0].status", "op": "eq", "value": 2}], variables
    )
    assert not engine._eval_when(
        {"var": "item.status", "op": "eq", "value": 0}, variables
    )
    assert not engine._eval_when({"var": "missing.path", "op": "exists"}, variables)


def test_sword_share_flow_example_validates_and_replays() -> None:
    import copy

    from app.activities.platform.flow import describe_flow

    path = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "activity_platform"
        / "sword_share_flow.json"
    )
    config = json.loads(path.read_text(encoding="utf-8"))
    resolved = validate_config_data(copy.deepcopy(config))
    assert resolved["require_role"] is True
    labels = [node["label"] for node in describe_flow(config)]
    assert labels == [
        "查询活动状态与鉴宝帖余额",
        "校验活动状态字段",
        "完成任务：分享活动",
        "复查任务状态",
        "领取任务奖励：分享活动",
        "确认最终鉴宝帖余额",
    ]
    base_params = {
        "gameId": "10014",
        "cCurrentGameId": "10014",
        "activityId": "1064",
        "source": "dz",
        "areaId": "13",
        "serverId": "13",
        "originalRoleId": "64523510",
        "userId": "SECRET_UID",
        "token": "SECRET_TOKEN",
        "uin": "SECRET_UIN",
    }
    fixture = {
        "calls": [
            {
                "url": "https://dzhu.qq.com/zangyi/activity/act?r=treasure/getInfo",
                "method": "POST_FORM",
                "params": base_params,
                "response": {
                    "result": 0,
                    "returnCode": 0,
                    "data": {
                        "remainTimes": 4,
                        "stone": 5290,
                        "taskList": [
                            {"id": "treasure_times_login", "status": 0},
                            {"id": "treasure_times_visit", "status": 2},
                            {"id": "treasure_times_like", "status": 0},
                            {"id": "treasure_times_share", "status": 0},
                        ],
                    },
                },
            },
            {
                "url": "https://dzhu.qq.com/zangyi/activity/act?r=treasure/taskComplete",
                "method": "POST_FORM",
                "params": {**base_params, "taskId": "treasure_times_share"},
                "response": {"result": 0, "returnCode": 0, "data": {}},
            },
            {
                "url": "https://dzhu.qq.com/zangyi/activity/act?r=treasure/pickUpTaskReward",
                "method": "POST_FORM",
                "params": {**base_params, "taskId": "treasure_times_share"},
                "response": {"result": 0, "returnCode": 0, "data": {"pickUpCount": 1}},
            },
        ]
    }
    readonly = replay_activity(config, fixture, readonly_only=True)
    assert readonly.ok is True, readonly.message
    full = replay_activity(config, fixture)
    assert full.ok is True, full.message
    assert len(full.trace) == 5
