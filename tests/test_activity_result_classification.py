"""活动结果分类：有实际领取/完成任务=成功，没有可领取=跳过。

配置驱动的活动（HTTP/IDE 共用引擎）通过动作轨迹区分：
- 动作步骤 = op / write=true 的 query / 浏览器写动作；
- 绑定角色、获取凭证、组队等准备动作不算「本次领取到奖励」；
- 所有领取动作都跳过或只有准备动作成功 → 结果应为 skipped（跳过）。
"""

from __future__ import annotations

from typing import Any

from app.activities.configured_ide import (
    _declares_reward_action,
    _execute_steps,
    finish_activity_result,
)
from app.activities.errors import ActivityError, ErrorKind


def _run_steps(
    steps: list[dict[str, Any]], behavior: dict[str, str] | None = None
) -> tuple[dict[str, Any], list[str]]:
    details: list[str] = []
    rules = behavior or {}

    class _Client:
        def __init__(self) -> None:
            self.details = details

        def op(
            self, flow_id: str, label: str, extra: dict[str, str] | None = None
        ) -> dict[str, Any]:
            mode = rules.get(flow_id, "ok")
            if mode == "ok":
                details.append(f"{label}完成")
                return {"ret": 0}
            raise ActivityError("已领取过", kind=ErrorKind.ALREADY_DONE)

        def op_expect_done(
            self,
            flow_id: str,
            label: str,
            done_detail: str,
            already_detail: str,
            extra: dict[str, str] | None = None,
        ) -> None:
            mode = rules.get(flow_id, "ok")
            if mode == "ok":
                details.append(done_detail)
            elif mode == "already":
                details.append(already_detail)
            else:
                raise ActivityError("领取失败", kind=ErrorKind.SERVER)

    variables: dict[str, Any] = {}
    _execute_steps(steps, variables, _Client(), details, on_step=None)
    return variables, details


def _finish(name: str, steps: list[dict[str, Any]], behavior: dict[str, str] | None = None):
    variables, details = _run_steps(steps, behavior)
    trace = variables.get("__action_trace__") or []
    return finish_activity_result(
        name,
        details,
        trace,
        declared_reward_action=_declares_reward_action(steps),
    )


def test_reward_action_success_is_success() -> None:
    steps = [
        {
            "kind": "op",
            "label": "领取奖励",
            "flow_id": "claim",
            "expect_done": True,
            "done_detail": "领取成功",
            "already_detail": "已领取过，跳过",
        }
    ]
    result = _finish("测试活动", steps)
    assert result.success is True
    assert result.skipped is False
    assert result.message == "测试活动执行完成"


def test_all_reward_actions_skipped_is_skipped() -> None:
    steps = [
        {
            "kind": "op",
            "label": "领取奖励",
            "flow_id": "claim",
            "expect_done": True,
            "done_detail": "领取成功",
            "already_detail": "已领取过，跳过",
        }
    ]
    result = _finish("测试活动", steps, {"claim": "already"})
    assert result.success is True
    assert result.skipped is True
    assert "没有可领取的奖励" in result.message


def test_only_auxiliary_action_success_is_skipped() -> None:
    steps = [
        {"kind": "op", "label": "自动绑定端游角色", "flow_id": "bind"},
        {
            "kind": "op",
            "label": "领取礼包",
            "flow_id": "claim",
            "expect_done": True,
            "done_detail": "领取成功",
            "already_detail": "已领取过，跳过",
        },
    ]
    result = _finish("测试活动", steps, {"bind": "ok", "claim": "already"})
    assert result.skipped is True


def test_step_reward_flag_overrides_label_heuristic() -> None:
    steps_aux_forced_reward = [
        {"kind": "op", "label": "自动绑定端游角色", "flow_id": "bind", "reward": True}
    ]
    result = _finish("测试活动", steps_aux_forced_reward)
    assert result.skipped is False

    # reward=false 的动作成功不计入成果；真正的奖励动作已领取 → 整体跳过
    steps_reward_forced_aux = [
        {"kind": "op", "label": "领取礼包", "flow_id": "aux", "reward": False},
        {
            "kind": "op",
            "label": "领取奖励",
            "flow_id": "claim",
            "expect_done": True,
            "done_detail": "领取成功",
            "already_detail": "已领取过，跳过",
        },
    ]
    result = _finish("测试活动", steps_reward_forced_aux, {"claim": "already"})
    assert result.skipped is True


def test_write_query_counts_as_reward_action() -> None:
    steps = [
        {
            "kind": "query",
            "label": "领取-任务A",
            "flow_id": "claim_a",
            "write": True,
        }
    ]
    result = _finish("测试活动", steps)
    assert result.skipped is False


def test_declared_reward_action_not_executed_is_skipped() -> None:
    """循环未执行（如目前无可领取项）时没有任何动作成功 → 跳过而不是成功。"""
    steps = [
        {"kind": "foreach", "label": "任务领奖", "list_var": "items", "steps": [
            {"kind": "query", "label": "领取-{item.name}", "flow_id": "claim", "write": True}
        ]}
    ]
    result = _finish("START 云游戏福利", steps)
    assert result.skipped is True


def test_pure_query_activity_without_actions_stays_success() -> None:
    steps = [{"kind": "query", "label": "查询状态", "flow_id": "status"}]
    result = _finish("查询型活动", steps)
    assert result.skipped is False
    assert result.success is True


def test_hidden_write_success_does_not_count_as_reward() -> None:
    """隐藏写接口成功只是内部实现细节，不能单凭它判成功。"""
    steps = [
        {
            "kind": "query",
            "label": "累计签到奖励",
            "flow_id": "cumulative",
            "write": True,
            "hidden": True,
        },
        {
            "kind": "emit",
            "label": "签到",
            "detail": "已签到过跳过",
            "status": "skipped",
            "reward": True,
        },
    ]
    result = _finish("DNF助手编年史", steps)
    assert result.skipped is True
    assert "没有可领取的奖励" in result.message


def test_visible_reward_emit_success_counts_as_reward() -> None:
    """编年史这类全隐藏写接口的活动由可见结论行表达真实结果。"""
    steps = [
        {
            "kind": "query",
            "label": "执行签到任务",
            "flow_id": "sign_action",
            "write": True,
            "hidden": True,
        },
        {
            "kind": "emit",
            "label": "签到",
            "detail": "签到成功并领取 2 份礼物",
            "status": "success",
            "reward": True,
        },
    ]
    result = _finish("DNF助手编年史", steps)
    assert result.success is True
    assert result.skipped is False


def test_real_configs_declare_reward_actions() -> None:
    """内置与付费活动都会声明奖励动作，避免没领到还显示成功。"""
    import json
    from pathlib import Path

    files = list(Path("src/app/activities/definitions").glob("*.json"))
    assert files
    for path in files:
        config = json.loads(path.read_text(encoding="utf-8"))
        assert _declares_reward_action(config.get("steps")), path.name
