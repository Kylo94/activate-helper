"""单步调试器测试：复用正式引擎语义、变量展开与脱敏展示。"""

from __future__ import annotations

from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.debugger import ActivityDebugger, public_variables
from app.activities.errors import ActivityError
from app.models import GameAccount


class FakeClient:
    """实现 StepClient 协议，可注入响应或异常。"""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.details: list[str] = []
        self.trace: list[dict[str, Any]] = []

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        value = self.responses.get(flow_id, {"iRet": 0})
        if isinstance(value, Exception):
            raise value
        self.trace.append(
            {
                "flow_id": flow_id,
                "label": label,
                "url": "https://example.com",
                "ok": True,
                "response": value,
            }
        )
        return value if isinstance(value, dict) else {"iRet": 0}

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        try:
            self.op(flow_id, label, extra)
            self.details.append(done_detail)
        except ActivityError as exc:
            if "已领取" in str(exc):
                self.details.append(already_detail)
            else:
                raise


def make_debugger(steps: list[dict[str, Any]], responses: dict[str, Any]) -> ActivityDebugger:
    config = {"code": "demo", "name": "演示", "engine": "http", "requests": {}, "steps": steps}
    ctx = ActivityContext(account=GameAccount(), uin="12345", skey="fake-skey")
    debugger = ActivityDebugger(config, ctx)
    debugger.prepare()
    debugger.client = FakeClient(responses)  # type: ignore[assignment]
    if isinstance(debugger.client, FakeClient):
        debugger.trace = debugger.client.trace
    return debugger


def test_query_extract_and_when() -> None:
    debugger = make_debugger(
        [
            {
                "kind": "query",
                "flow_id": "query",
                "label": "查询",
                "extract": {"count": {"path": "iRet", "type": "int"}},
                "detail": "数量 {count}",
            },
            {
                "flow_id": "claim",
                "label": "有资格领取",
                "when": {"var": "count", "op": "gt", "value": 0},
            },
            {
                "flow_id": "skip_it",
                "label": "不该执行",
                "when": {"var": "count", "op": "eq", "value": 0},
            },
        ],
        {"query": {"iRet": 2}, "claim": {"iRet": 0}},
    )
    steps = debugger.run_all()
    assert [step.status for step in steps] == ["success", "success", "skipped"]
    assert "条件不满足" in steps[2].message
    assert steps[0].variables["count"] == "2"
    assert "数量 2" in debugger.details
    assert debugger.finished


def test_repeat_expands_each_iteration() -> None:
    debugger = make_debugger(
        [
            {
                "kind": "repeat",
                "count": 2,
                "index_var": "i",
                "label": "循环",
                "steps": [{"flow_id": "claim", "label": "第{i}次领取"}],
            }
        ],
        {"claim": {"iRet": 0}},
    )
    steps = debugger.run_all()
    assert [step.kind for step in steps] == ["repeat", "op", "op"]
    assert steps[0].status == "info"
    assert steps[1].label == "第1次领取"
    assert steps[2].label == "第2次领取"
    assert steps[1].variables["i"] == "1"
    assert steps[2].variables["i"] == "2"
    assert steps[-1].variables["i"] == "2"


def test_skip_and_failure_are_reported() -> None:
    skipped = make_debugger(
        [{"kind": "skip", "label": "条件不满足", "message": "活动未开始"}], {}
    )
    step = skipped.next_step()
    assert step is not None and step.status == "skipped"
    assert "活动未开始" in step.message
    assert skipped.finished

    failed = make_debugger(
        [{"flow_id": "claim", "label": "领取"}],
        {"claim": ActivityError("服务端拒绝: 401")},
    )
    step = failed.next_step()
    assert step is not None and step.status == "failed"
    assert "服务端拒绝" in step.message
    assert failed.finished


def test_request_and_response_snapshot() -> None:
    debugger = make_debugger(
        [{"flow_id": "claim", "label": "领取"}], {"claim": {"iRet": 0, "msg": "ok"}}
    )
    step = debugger.next_step()
    assert step is not None
    assert step.request is not None
    assert step.request["url"] == "https://example.com"
    assert '"iRet": 0' in step.response


def test_public_variables_redacts_secrets() -> None:
    masked = public_variables(
        {"skey": "abcdefghijklmn", "bbs_cookie": "secret", "count": 3}
    )
    assert masked["skey"] == "***"
    assert masked["bbs_cookie"] == "***"
    assert masked["count"] == "3"


def test_prepare_required() -> None:
    config = {"code": "demo", "name": "演示", "engine": "http", "steps": []}
    debugger = ActivityDebugger(config, ActivityContext(account=GameAccount(), uin="1", skey="x"))
    with pytest.raises(RuntimeError, match="prepare"):
        debugger.next_step()
