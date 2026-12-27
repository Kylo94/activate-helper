"""活动定义文件的增删改查与热重载。

所有写操作都先经过与加载时相同的校验规则（``config_loader.parse_config_text``），
避免把坏配置写进磁盘导致下次启动整个 UI 起不来。文件写入使用临时文件 +
``replace``，保证中途失败不会留下半截 JSON。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.activities import config_loader, registry
from app.activities.configured_http import register_configured_http_activities
from app.activities.configured_ide import register_configured_activities

_FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\.json")


@dataclass
class DefinitionInfo:
    filename: str
    code: str
    name: str
    engine: str
    description: str
    step_count: int
    request_count: int
    error: str = ""
    disabled: bool = False  # disabled=true 或 unavailable_reason 非空 → 收纳区
    unavailable_reason: str = ""


def definitions_dir() -> Path:
    """当前生效的定义目录（测试可替换 config_loader.DEFINITIONS_DIR）。"""
    return config_loader.DEFINITIONS_DIR


def _path(filename: str) -> Path:
    if not _FILENAME_RE.fullmatch(filename):
        raise ValueError("文件名只能包含字母、数字、下划线、连字符，并以 .json 结尾")
    return definitions_dir() / filename


def _read_data(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("配置根节点必须是 JSON 对象")
    return data


def _safe_int(value: Any) -> int:
    return value if isinstance(value, int) else 0


def list_definitions() -> list[DefinitionInfo]:
    """列出全部定义；解析失败的文件也会列出并带上 error，方便在 UI 里修。"""
    directory = definitions_dir()
    if not directory.exists():
        return []
    result: list[DefinitionInfo] = []
    for path in sorted(directory.glob("*.json")):
        error = ""
        try:
            data = config_loader.parse_config_text(
                path.read_text(encoding="utf-8"), path.name
            )
        except (OSError, ValueError) as exc:
            error = str(exc)
            # 即使校验失败也尽量展示文件里已有的名字，便于在界面里定位修复
            try:
                data = _read_data(path)
            except (OSError, ValueError):
                data = {}
        steps = data.get("steps")
        requests = data.get("requests")
        result.append(
            DefinitionInfo(
                filename=path.name,
                code=str(data.get("code", "")),
                name=str(data.get("name") or path.stem),
                engine=str(data.get("engine", "")),
                description=str(data.get("description", "")),
                step_count=len(steps) if isinstance(steps, list) else 0,
                request_count=len(requests) if isinstance(requests, dict) else 0,
                error=error,
                disabled=data.get("disabled") is True,
                unavailable_reason=str(data.get("unavailable_reason") or ""),
            )
        )
    return result


def get_definition_info(filename: str) -> DefinitionInfo | None:
    for item in list_definitions():
        if item.filename == filename:
            return item
    return None


def read_definition(filename: str) -> str:
    return _path(filename).read_text(encoding="utf-8")


def validate_text(text: str, filename: str = "配置") -> str:
    """返回错误说明；空串表示校验通过。"""
    try:
        config_loader.parse_config_text(text, filename)
    except ValueError as exc:
        return str(exc)
    return ""


def _other_codes(exclude_filename: str) -> set[str]:
    codes: set[str] = set()
    directory = definitions_dir()
    for path in directory.glob("*.json"):
        if path.name == exclude_filename:
            continue
        try:
            data = _read_data(path)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(data.get("code"), str):
            codes.add(data["code"])
    return codes


def _builtin_codes() -> set[str]:
    """Python 内置活动（不可通过配置覆盖）。"""
    return {cls.code for cls in registry.all_activities()} - registry.configured_codes()


def check_code_conflicts(code: str, exclude_filename: str = "") -> list[str]:
    conflicts: list[str] = []
    if code in _other_codes(exclude_filename):
        conflicts.append(f"活动 code 与其他定义重复: {code}")
    if code in _builtin_codes():
        conflicts.append(f"活动 code 与内置 Python 活动冲突: {code}")
    return conflicts


def save_definition(filename: str, text: str, *, create: bool = False) -> DefinitionInfo:
    """校验并写入定义文件；create=True 时目标文件必须不存在。"""
    path = _path(filename)
    if create and path.exists():
        raise ValueError(f"文件已存在: {filename}")
    if not create and not path.exists():
        raise ValueError(f"文件不存在: {filename}")
    data = config_loader.parse_config_text(text, filename)
    code = str(data["code"])
    conflicts = check_code_conflicts(code, exclude_filename=filename)
    if conflicts:
        raise ValueError("；".join(conflicts))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    info = get_definition_info(filename)
    if info is None:
        raise ValueError(f"保存后读取失败: {filename}")
    return info


def delete_definition(filename: str) -> None:
    """删除定义文件（UI 侧需二次确认；内置定义可通过重新安装恢复）。"""
    _path(filename).unlink()


def template(code: str, name: str) -> str:
    """生成一个最小可运行的 HTTP 活动模板，供新建时预填。"""
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "description": "自定义活动（请按实际接口修改请求与步骤）",
        "engine": "http",
        "url": "https://example.com/activity",
        "time_windows": [
            {
                "start": "2000-01-01T00:00:00",
                "end": "2099-12-31T23:59:59",
                "vars": {},
            }
        ],
        "required_credentials": [],
        "requests": {
            "query": {
                "url": "https://example.com/api/query",
                "method": "GET",
                "params": {},
                "headers": {},
            },
            "claim": {
                "url": "https://example.com/api/claim",
                "method": "POST_FORM",
                "params": {},
                "headers": {},
            },
        },
        "steps": [
            {
                "kind": "query",
                "flow_id": "query",
                "label": "查询活动状态",
                "extract": {"status": {"path": "iRet", "type": "int"}},
                "detail": "查询完成",
            },
            {
                "flow_id": "claim",
                "label": "领取奖励",
                "expect_done": True,
                "done_detail": "奖励已领取",
                "already_detail": "奖励已领取过，跳过",
            },
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def reload_activities() -> list[str]:
    """重新读取全部定义并注册；返回当前可用活动 code 列表。"""
    for path in sorted(definitions_dir().glob("*.json")):
        config_loader.parse_config_text(
            path.read_text(encoding="utf-8"), path.name
        )
    # 先触发内置活动首次加载（它内部会注册一遍配置定义），再统一卸载重注册；
    # 否则新进程首次直接 reload 时，随后的 all_activities() 会再注册一次导致 code 重复。
    registry.all_activities()
    registry.unregister_configured()
    register_configured_activities()
    register_configured_http_activities()
    return sorted(cls.code for cls in registry.all_activities())
