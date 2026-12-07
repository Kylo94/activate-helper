"""JSON 活动配置加载与校验（支持 engine=ide 与 engine=http）。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from app.paths import default_definitions_dir, is_frozen, user_data_dir

BUILTIN_DEFINITIONS_DIR = default_definitions_dir()

# DNF_DEFINITIONS_DIR 可指向挂载卷，让 UI 里编辑的活动定义在容器重建后仍保留。
# 打包版默认落到用户可写目录（_MEIPASS 只读，不能直接保存）；源码版默认就地编辑。
# 模块常量在导入时求值（与 database_url 一致），测试可直接 monkeypatch 替换。
_DEFINITIONS_OVERRIDE = os.environ.get("DNF_DEFINITIONS_DIR", "").strip()
DEFINITIONS_DIR = Path(
    _DEFINITIONS_OVERRIDE
    or (user_data_dir() / "definitions" if is_frozen() else BUILTIN_DEFINITIONS_DIR)
).resolve()

_STEP_KINDS = {"op", "query", "skip", "repeat", "foreach", "branch", "set"}


def ensure_definitions_dir() -> Path:
    """首次使用自定义目录时，复制内置定义作为可编辑基线。

    只复制目标目录里尚不存在的文件；用户删掉的活动不会被重建。
    内置目录（默认）不做任何复制。
    """
    target = DEFINITIONS_DIR
    if target != BUILTIN_DEFINITIONS_DIR:
        target.mkdir(parents=True, exist_ok=True)
        for source in sorted(BUILTIN_DEFINITIONS_DIR.glob("*.json")):
            destination = target / source.name
            if not destination.exists():
                shutil.copy2(source, destination)
    return target


def _validate_steps(steps: Any, label: str) -> None:
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"活动配置 {label} 缺少有效的 steps")
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError(f"活动配置 {label} 的步骤不是对象")
        kind = step.get("kind", "op")
        if kind not in _STEP_KINDS:
            raise ValueError(f"活动配置 {label} 含不支持的 kind: {kind}")
        if not step.get("label"):
            raise ValueError(f"活动配置 {label} 的步骤缺少 label")
        if kind == "repeat":
            if not (step.get("count_var") or "count" in step):
                raise ValueError(f"活动配置 {label} 的 repeat 步骤缺少 count/count_var")
            _validate_steps(step.get("steps"), label)
            continue
        if kind == "foreach":
            if not step.get("list_var"):
                raise ValueError(f"活动配置 {label} 的 foreach 步骤缺少 list_var")
            _validate_steps(step.get("steps"), label)
            continue
        if kind == "branch":
            if not (step.get("then") or step.get("else")):
                raise ValueError(f"活动配置 {label} 的 branch 步骤缺少 then/else")
            if step.get("then"):
                _validate_steps(step["then"], label)
            if step.get("else"):
                _validate_steps(step["else"], label)
            continue
        if kind == "set" and not isinstance(step.get("set"), dict):
            raise ValueError(f"活动配置 {label} 的 set 步骤缺少 set 映射")
        # op/query 凭 flow_id 定位（HTTP 步骤用它引用 requests 里的请求定义）；
        # skip 只做条件判断，不需要 flow_id
        if kind in {"op", "query"} and not step.get("flow_id"):
            raise ValueError(f"活动配置 {label} 的 {kind} 步骤缺少 flow_id")
        if kind == "query" and not step.get("extract"):
            raise ValueError(f"活动配置 {label} 的 query 步骤缺少 extract")
        delay = step.get("delay", 0)
        if not isinstance(delay, (int, float)) or delay < 0:
            raise ValueError(f"活动配置 {label} 的 delay 必须是非负数字")


def _validate_requests(requests: Any, label: str) -> None:
    if not isinstance(requests, dict) or not requests:
        raise ValueError(f"活动配置 {label} 缺少有效的 requests")
    for name, spec in requests.items():
        if not isinstance(spec, dict) or not spec.get("url"):
            raise ValueError(f"活动配置 {label} 的请求 {name} 缺少 url")
        method = str(spec.get("method", "GET")).upper()
        if method not in {"GET", "GET_TEXT", "POST_FORM", "POST_FORM_TEXT", "POST_JSON"}:
            raise ValueError(f"活动配置 {label} 的请求 {name} method 不支持: {method}")


def validate_config_data(data: Any, label: str = "配置") -> dict[str, Any]:
    """校验一份已解析的活动配置（UI 保存前与加载时共用同一套规则）。"""
    if not isinstance(data, dict):
        raise ValueError(f"活动配置 {label} 必须是 JSON 对象")
    for key in ("code", "name", "engine"):
        if not data.get(key):
            raise ValueError(f"活动配置 {label} 缺少字段: {key}")
    if data["engine"] not in {"ide", "http"}:
        raise ValueError(f"活动配置 {label} 暂不支持 engine={data['engine']}")
    if data["engine"] == "ide" and not (data.get("activity_id") and data.get("url")):
        raise ValueError(f"IDE 活动配置 {label} 缺少 activity_id/url")
    if data["engine"] == "http":
        _validate_requests(data.get("requests"), label)
    _validate_steps(data.get("steps"), label)
    return data


def parse_config_text(text: str, label: str = "配置") -> dict[str, Any]:
    """解析 JSON 文本并按配置规则校验；错误统一为可读的 ValueError。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"JSON 语法错误（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"
        ) from exc
    return validate_config_data(data, label)


def load_activity_configs() -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in sorted(DEFINITIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        configs.append(validate_config_data(data, path.name))
    return configs
