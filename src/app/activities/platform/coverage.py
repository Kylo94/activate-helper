"""录制样本覆盖度检查：响应里的任务/奖励有没有被脚本照顾到。

给 AI 与人工一个「不遗漏」清单：列出录制查询响应里的列表实体
（taskList / cumRewardList / exchangeList ...），并判断定义里是否显式引用了
该实体 id，或用了 foreach 之类的循环覆盖整个列表。
"""

from __future__ import annotations

import json
from typing import Any

_TASK_STATUS = {0: "未完成", 1: "可领取", 2: "已领取", 3: "暂不可领", 9: "暂不可领"}


def _iter_containers(call: dict[str, Any]) -> list[dict[str, Any]]:
    response = call.get("response")
    if not isinstance(response, dict):
        return []
    containers = [response]
    data = response.get("data")
    if isinstance(data, str):
        # 心悦 WPE 等接口把业务数据放在 JSON 字符串里
        import json

        try:
            parsed = json.loads(data)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            data = parsed
    if isinstance(data, dict):
        containers.append(data)
    return containers


def collect_entities(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    """收集录制响应里的列表实体（带 id 的字典项，去重保序）。"""
    entities: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for call in fixture.get("calls") or []:
        if not isinstance(call, dict):
            continue
        for container in _iter_containers(call):
            for key, value in container.items():
                if not isinstance(value, list) or not value:
                    continue
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    entity_id = item.get("id") or item.get("taskId") or item.get(
                        "rewardId"
                    )
                    if entity_id in (None, ""):
                        continue
                    marker = (str(key), str(entity_id))
                    if marker in seen:
                        continue
                    seen.add(marker)
                    entry: dict[str, Any] = {
                        "list": str(key),
                        "id": str(entity_id),
                        "title": str(item.get("title") or item.get("name") or ""),
                    }
                    if "status" in item:
                        status = item.get("status")
                        entry["status"] = status
                        entry["status_text"] = (
                            _TASK_STATUS.get(status, str(status))
                            if isinstance(status, int)
                            else str(status)
                        )
                        if str(key) == "taskList" or "task" in str(key).lower():
                            entry["actionable"] = status in (0, 1)
                        else:
                            # 累计奖励/兑换档位等：只有 status=1 才是「可领取」
                            entry["actionable"] = status == 1
                    elif "canRedeem" in item:
                        can = bool(item.get("canRedeem"))
                        blocked = bool(item.get("userLimitReached")) or bool(
                            item.get("totalLimitReached")
                        )
                        entry["canRedeem"] = can
                        entry["actionable"] = can and not blocked
                    else:
                        entry["actionable"] = False
                    entities.append(entry)
    return entities


def _loop_lists(config: dict[str, Any]) -> set[str]:
    """定义里被 foreach 全量遍历的列表字段名。"""
    found: set[str] = set()

    def walk(steps: Any) -> None:
        for step in steps or []:
            if not isinstance(step, dict):
                continue
            if step.get("kind") == "foreach" and step.get("list_var"):
                found.add(str(step["list_var"]))
            for key in ("steps", "then", "else"):
                nested = step.get(key)
                if isinstance(nested, list):
                    walk(nested)

    walk(config.get("steps"))
    return found


def check_coverage(
    config: dict[str, Any], fixture: dict[str, Any]
) -> dict[str, Any]:
    """检查定义是否覆盖录制响应里的每个任务/奖励实体。"""
    text = json.dumps(config, ensure_ascii=False)
    loop_lists = _loop_lists(config)
    entities = collect_entities(fixture)
    covered: list[dict[str, Any]] = []
    uncovered: list[dict[str, Any]] = []
    for entity in entities:
        entry = dict(entity)
        if entity["id"] in text:
            entry["coverage"] = "explicit"
            covered.append(entry)
        elif entity["list"] in loop_lists:
            entry["coverage"] = "loop"
            covered.append(entry)
        else:
            entry["coverage"] = "missing"
            uncovered.append(entry)
    actionable_missing = [item for item in uncovered if item.get("actionable")]
    return {
        "ok": not actionable_missing,
        "total": len(entities),
        "covered": len(covered),
        "covered_entities": covered,
        "uncovered": uncovered,
        "actionable_missing": actionable_missing,
        "entities": entities,
        "loop_covered_lists": sorted(loop_lists),
        "fixture_calls": len(fixture.get("calls") or []),
    }
