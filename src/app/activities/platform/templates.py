"""活动定义模板继承（实验）。

模板是放在 ``template_library/`` 下的 JSON 片段，活动定义写
``"extends": "forum_cookie"``（或模板名列表）即可继承公共字段：

- 对象字段递归合并（如 ``headers``），标量/列表由子定义覆盖；
- ``request_defaults`` 会被应用到每个请求定义（请求自身的字段优先），
  解决「公共 UA / Cookie / 默认方法」无法靠顶层 merge 分发到各个请求的问题；
- 支持多级继承与多模板（按列表顺序合并，后者覆盖前者）；
- 循环引用、缺失模板给出可读错误。

不含 ``extends`` 且未使用 ``request_defaults`` 的配置原样返回，既有行为不变。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

TEMPLATE_DIR = Path(__file__).with_name("template_library")
_TEMPLATE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


def _deep_merge(base: Any, override: Any) -> Any:
    """递归合并字典；非字典（含列表、标量）由 override 直接覆盖。"""
    if isinstance(base, dict) and isinstance(override, dict):
        merged = {key: copy.deepcopy(value) for key, value in base.items()}
        for key, value in override.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key] = _deep_merge(merged[key], value)
            else:
                merged[key] = copy.deepcopy(value)
        return merged
    return copy.deepcopy(override)


def _template_path(name: str, template_dir: Path) -> Path:
    if not isinstance(name, str) or not _TEMPLATE_NAME.fullmatch(name):
        raise ValueError(f"非法模板名: {name!r}")
    return template_dir / f"{name}.json"


def load_template(name: str, template_dir: Path | None = None) -> dict[str, Any]:
    """读取一个模板文件；找不到时给出可用模板提示。"""
    directory = template_dir or TEMPLATE_DIR
    path = _template_path(name, directory)
    if not path.is_file():
        available = sorted(p.stem for p in directory.glob("*.json"))
        hint = "、".join(available) if available else "（无）"
        raise ValueError(f"模板不存在: {name}；可用模板: {hint}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"模板 {name} JSON 语法错误（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"模板 {name} 根节点必须是 JSON 对象")
    return data


def list_templates(template_dir: Path | None = None) -> list[str]:
    directory = template_dir or TEMPLATE_DIR
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.json"))


def _chain(name: str, seen: tuple[str, ...], template_dir: Path) -> list[dict[str, Any]]:
    if name in seen:
        raise ValueError(f"模板循环引用: {' -> '.join((*seen, name))}")
    raw = load_template(name, template_dir)
    parents = raw.get("extends")
    if isinstance(parents, str):
        parent_names = [parents]
    elif isinstance(parents, list):
        parent_names = [str(item) for item in parents]
    else:
        parent_names = []
    merged: list[dict[str, Any]] = []
    for parent in parent_names:
        merged.extend(_chain(parent, (*seen, name), template_dir))
    merged.append(raw)
    return merged


def _apply_request_defaults(config: dict[str, Any]) -> None:
    defaults = config.get("request_defaults")
    if not isinstance(defaults, dict) or not defaults:
        return
    requests = config.get("requests")
    if isinstance(requests, dict):
        for name, spec in list(requests.items()):
            if isinstance(spec, dict):
                requests[name] = _deep_merge(defaults, spec)


def resolve_config(
    data: dict[str, Any],
    template_dir: Path | None = None,
) -> dict[str, Any]:
    """展开 ``extends`` 并把 ``request_defaults`` 应用到每个请求。"""
    if not isinstance(data, dict):
        return data
    has_extends = "extends" in data
    has_defaults = isinstance(data.get("request_defaults"), dict) and bool(
        data["request_defaults"]
    )
    if not has_extends and not has_defaults:
        return data

    directory = template_dir or TEMPLATE_DIR
    merged: dict[str, Any] = {}
    if has_extends:
        extends = data["extends"]
        parent_names = [extends] if isinstance(extends, str) else [str(x) for x in extends]
        for name in parent_names:
            for fragment in _chain(name, (), directory):
                # 模板里的 extends 只是引用关系，不进入合并结果
                fragment = {k: v for k, v in fragment.items() if k != "extends"}
                merged = _deep_merge(merged, fragment)
    child = {k: v for k, v in data.items() if k != "extends"}
    merged = _deep_merge(merged, child)
    merged.pop("template_description", None)
    # request_defaults 先应用到每个请求再从最终配置移除，避免被运行时当成未知字段
    defaults = merged.get("request_defaults")
    if isinstance(defaults, dict) and defaults:
        _apply_request_defaults(merged)
    merged.pop("request_defaults", None)
    return merged
