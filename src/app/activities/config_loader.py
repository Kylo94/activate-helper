"""JSON 活动配置加载与校验（支持 engine=ide 与 engine=http）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFINITIONS_DIR = Path(__file__).resolve().parent / "definitions"

_STEP_KINDS = {"op", "query", "skip", "repeat"}


def _validate_steps(steps: Any, path: Path) -> None:
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"活动配置 {path.name} 缺少有效的 steps")
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError(f"活动配置 {path.name} 的步骤不是对象")
        kind = step.get("kind", "op")
        if kind not in _STEP_KINDS:
            raise ValueError(f"活动配置 {path.name} 含不支持的 kind: {kind}")
        if not step.get("label"):
            raise ValueError(f"活动配置 {path.name} 的步骤缺少 label")
        if kind == "repeat":
            if not (step.get("count_var") or "count" in step):
                raise ValueError(f"活动配置 {path.name} 的 repeat 步骤缺少 count/count_var")
            _validate_steps(step.get("steps"), path)
            continue
        # op/query 凭 flow_id 定位（HTTP 步骤用它引用 requests 里的请求定义）；
        # skip 只做条件判断，不需要 flow_id
        if kind in {"op", "query"} and not step.get("flow_id"):
            raise ValueError(f"活动配置 {path.name} 的 {kind} 步骤缺少 flow_id")
        if kind == "query" and not step.get("extract"):
            raise ValueError(f"活动配置 {path.name} 的 query 步骤缺少 extract")
        delay = step.get("delay", 0)
        if not isinstance(delay, (int, float)) or delay < 0:
            raise ValueError(f"活动配置 {path.name} 的 delay 必须是非负数字")


def _validate_requests(requests: Any, path: Path) -> None:
    if not isinstance(requests, dict) or not requests:
        raise ValueError(f"活动配置 {path.name} 缺少有效的 requests")
    for name, spec in requests.items():
        if not isinstance(spec, dict) or not spec.get("url"):
            raise ValueError(f"活动配置 {path.name} 的请求 {name} 缺少 url")
        method = str(spec.get("method", "GET")).upper()
        if method not in {"GET", "GET_TEXT", "POST_FORM", "POST_FORM_TEXT", "POST_JSON"}:
            raise ValueError(f"活动配置 {path.name} 的请求 {name} method 不支持: {method}")


def load_activity_configs() -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in sorted(DEFINITIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("code", "name", "engine"):
            if not data.get(key):
                raise ValueError(f"活动配置 {path.name} 缺少字段: {key}")
        if data["engine"] not in {"ide", "http"}:
            raise ValueError(f"活动配置 {path.name} 暂不支持 engine={data['engine']}")
        if data["engine"] == "ide" and not (data.get("activity_id") and data.get("url")):
            raise ValueError(f"IDE 活动配置 {path.name} 缺少 activity_id/url")
        if data["engine"] == "http":
            _validate_requests(data.get("requests"), path)
        _validate_steps(data.get("steps"), path)
        configs.append(data)
    return configs
