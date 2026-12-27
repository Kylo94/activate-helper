"""配置活动共用的变量渲染与路径抽取。

支持 ``{name}`` 与 ``{name.field}`` / ``{name[0]}`` 形式，避免配置引擎与
HTTP 客户端各自维护一套字符串替换逻辑。
"""

from __future__ import annotations

import json
import re
from typing import Any

_TOKEN = re.compile(r"\{([^{}]+)\}")


def get_path(data: Any, path: str) -> Any:
    """按点号/数组下标路径取值；任一层缺失抛 KeyError。"""
    parts = [part for part in re.split(r"\.|\[|\]", path) if part]
    current = data
    for part in parts:
        # 双层 JSON 响应（如心悦 WPE 的 data 是 JSON 字符串）：继续向下取值前
        # 自动解一层，避免查询抽取/条件判断必须写 Python 预处理。
        if isinstance(current, str):
            stripped = current.lstrip()
            if stripped[:1] in ("{", "["):
                try:
                    current = json.loads(current)
                except ValueError:
                    pass
        if isinstance(current, dict) and part in current:
            current = current[part]
            continue
        if isinstance(current, list) and part.isdigit():
            index = int(part)
            if 0 <= index < len(current):
                current = current[index]
                continue
        raise KeyError(path)
    return current


def render_text(value: str, variables: dict[str, Any]) -> str:
    """渲染一个字符串；未知变量原样保留，便于在日志里发现拼写错误。"""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables:
            return str(variables[key])
        try:
            return str(get_path(variables, key))
        except (KeyError, ValueError, TypeError):
            return match.group(0)

    return _TOKEN.sub(replace, value)


def render_tree(value: Any, variables: dict[str, Any]) -> Any:
    """递归渲染字符串、字典与列表中的变量占位符。"""
    if isinstance(value, str):
        return render_text(value, variables)
    if isinstance(value, dict):
        return {str(key): render_tree(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [render_tree(item, variables) for item in value]
    return value
