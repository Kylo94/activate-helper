"""活动流程视图：把配置里的 steps 展开成带序号/层级的可读步骤列表。

界面「完整流程」与 MCP 工具共用这一份结构，保证 AI 看到的流程和用户在 UI
里看到的一致。
"""

from __future__ import annotations

from typing import Any


def _resolve(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        return {}
    if "extends" in config:
        from app.activities.platform.templates import resolve_config

        try:
            return resolve_config(config)
        except ValueError:
            return config
    return config


def _is_readonly(step: dict[str, Any], config: dict[str, Any]) -> bool:
    kind = str(step.get("kind", "op"))
    if kind not in ("op", "query"):
        # 条件、校验、循环、赋值等本地步骤不发请求
        return True
    if kind == "query":
        return True
    if isinstance(step.get("readonly"), bool):
        return bool(step["readonly"])
    requests = config.get("requests")
    if isinstance(requests, dict):
        spec = requests.get(str(step.get("flow_id") or ""))
        if isinstance(spec, dict):
            return spec.get("readonly") is True
    return False


def describe_flow(config: dict[str, Any]) -> list[dict[str, Any]]:
    """返回展平后的流程节点列表（depth=0 为顶层步骤）。

    每个节点：``order``（1、1.1、2…）、``depth``、``label``、``kind``、
    ``flow_id``、``readonly``。``order`` 只在同级内唯一用于展示，嵌套节点
    用父序号加点拼接。
    """
    data = _resolve(config)
    items: list[dict[str, Any]] = []

    def add(step: dict[str, Any], depth: int, order: str) -> None:
        kind = str(step.get("kind", "op"))
        node = {
            "order": order,
            "depth": depth,
            "label": str(step.get("label") or step.get("title") or kind),
            "kind": kind,
            "flow_id": str(step.get("flow_id") or ""),
            "readonly": _is_readonly(step, data),
        }
        items.append(node)
        children = step.get("steps")
        if isinstance(children, list):
            for index, child in enumerate(children, 1):
                if isinstance(child, dict):
                    add(child, depth + 1, f"{order}.{index}")
        for branch_key in ("then", "else"):
            branch = step.get(branch_key)
            if isinstance(branch, list):
                for index, child in enumerate(branch, 1):
                    if isinstance(child, dict):
                        add(child, depth + 1, f"{order}.{branch_key}.{index}")

    for index, step in enumerate(data.get("steps") or [], 1):
        if isinstance(step, dict):
            add(step, 0, str(index))
    return items
