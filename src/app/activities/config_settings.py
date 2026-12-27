"""配置活动（engine=http/ide）的专属设置：校验 schema 并注入模板变量。

配置顶层可声明的结构：

- ``settings_schema``：与客户端通用设置弹窗（``ui/activity_settings_dialog.py``）
  同一套字段格式（``select`` / ``switch`` / ``checkboxes`` / ``number`` /
  ``text``），客户端据此自动出现「设置」入口；
- ``settings_meta``：设置弹窗文案 ``{"label","description","hint"}``。

字段值在账号凭证里统一以 ``activity_extra.<key>`` 保存（checkboxes 为逗号分隔
字符串，switch 为 ``"1"``/``"0"``）。运行时由 :func:`setting_variables` 把
「已保存值或 schema 默认值」一并注入模板变量表，配置步骤直接用
``{activity_extra.<key>}`` 读取即可，不需要在步骤里手写缺省兜底。
"""

from __future__ import annotations

import re
from typing import Any

FIELD_TYPES = ("select", "switch", "checkboxes", "number", "text")
OPTION_FIELD_TYPES = ("select", "checkboxes")
_KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _clean_options(raw: Any) -> list[dict[str, str]]:
    options: list[dict[str, str]] = []
    if not isinstance(raw, (list, tuple)):
        return options
    for item in raw:
        if not isinstance(item, dict):
            continue
        value = str(item.get("value", "") or "").strip()
        if not value:
            continue
        options.append({"value": value, "label": str(item.get("label") or value)})
    return options


def validate_settings_config(data: dict[str, Any], label: str = "配置") -> None:
    """校验配置里的 ``settings_schema`` / ``settings_meta``，非法直接抛 ValueError。"""
    meta = data.get("settings_meta")
    if meta is not None and not isinstance(meta, dict):
        raise ValueError(f"活动配置 {label} 的 settings_meta 必须是对象")
    raw = data.get("settings_schema")
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ValueError(f"活动配置 {label} 的 settings_schema 必须是列表")
    seen: set[str] = set()
    for index, field in enumerate(raw, 1):
        if not isinstance(field, dict):
            raise ValueError(f"活动配置 {label} 的 settings_schema 第 {index} 项不是对象")
        key = str(field.get("key") or "").strip()
        if not key or not _KEY_RE.fullmatch(key):
            raise ValueError(
                f"活动配置 {label} 的 settings_schema 第 {index} 项 key 非法: {key!r}"
            )
        if key in seen:
            raise ValueError(f"活动配置 {label} 的 settings_schema key 重复: {key}")
        seen.add(key)
        kind = str(field.get("type") or "").strip()
        if kind not in FIELD_TYPES:
            raise ValueError(
                f"活动配置 {label} 的设置项 {key} type 不支持: {kind or '空'}"
            )
        options = _clean_options(field.get("options"))
        if kind in OPTION_FIELD_TYPES and not options:
            raise ValueError(
                f"活动配置 {label} 的设置项 {key} 缺少 options"
            )
        option_values = [item["value"] for item in options]
        default = field.get("default")
        if kind == "select" and default is not None:
            if str(default) not in option_values:
                raise ValueError(
                    f"活动配置 {label} 的设置项 {key} 默认值不在 options 中: {default}"
                )
        if kind == "checkboxes" and default is not None:
            if not isinstance(default, list) or any(
                str(item) not in option_values for item in default
            ):
                raise ValueError(
                    f"活动配置 {label} 的设置项 {key} 默认值必须是 options 值列表"
                )
        if kind == "switch" and default is not None and not isinstance(default, bool):
            raise ValueError(
                f"活动配置 {label} 的设置项 {key} 是开关，默认值必须是布尔值"
            )
        if kind == "number" and default is not None and not isinstance(
            default, (int, float)
        ):
            raise ValueError(
                f"活动配置 {label} 的设置项 {key} 是数字，默认值必须是数值"
            )
        enabled_when = field.get("enabled_when")
        if enabled_when is not None and not isinstance(enabled_when, dict):
            raise ValueError(
                f"活动配置 {label} 的设置项 {key} enabled_when 必须是对象"
            )


def _parse_ids(raw: str) -> list[str]:
    result: list[str] = []
    for part in (raw or "").replace("，", ",").split(","):
        value = part.strip()
        if value and value not in result:
            result.append(value)
    return result


def setting_variables(
    schema: list[dict[str, Any]] | None, credentials: dict[str, Any] | None
) -> dict[str, str]:
    """按 schema 计算每个设置项的生效值（已保存值优先，否则回落默认值）。"""
    if not isinstance(schema, (list, tuple)) or not schema:
        return {}
    creds = credentials if isinstance(credentials, dict) else {}
    result: dict[str, str] = {}
    for field in schema:
        if not isinstance(field, dict):
            continue
        key = str(field.get("key") or "").strip()
        kind = str(field.get("type") or "").strip()
        if not key or kind not in FIELD_TYPES:
            continue
        cred_key = f"activity_extra.{key}"
        stored = str(creds.get(cred_key, "") or "").strip()
        default = field.get("default")
        options = _clean_options(field.get("options"))
        option_values = [item["value"] for item in options]
        if kind == "select":
            if stored in option_values:
                value = stored
            elif str(default or "") in option_values:
                value = str(default)
            elif option_values:
                value = option_values[0]
            else:
                value = stored
        elif kind == "switch":
            if stored:
                value = "0" if stored.lower() in {"0", "false", "no", "off"} else "1"
            else:
                value = "1" if bool(default) else "0"
        elif kind == "checkboxes":
            selected = _parse_ids(stored)
            if not stored and isinstance(default, list):
                selected = [str(item) for item in default]
            value = ",".join(
                item for item in selected if not option_values or item in option_values
            )
        elif kind == "number":
            raw = stored or str(default if default is not None else 0)
            try:
                value = str(int(float(raw)))
            except (TypeError, ValueError):
                value = "0"
        else:  # text
            value = stored or str(default or "")
        result[cred_key] = value
    return result

def exchange_advisories(config: dict[str, Any]) -> list[str]:
    """检查含兑换接口的配置是否按规范提供「默认不自动兑换」的设置菜单。"""
    requests = config.get("requests")
    if not isinstance(requests, dict):
        return []
    has_exchange = False
    for name, spec in requests.items():
        url = str(spec.get("url") or "") if isinstance(spec, dict) else ""
        text = f"{name} {url}".lower()
        if "exchange" in text or "兑换" in text:
            has_exchange = True
            break
    if not has_exchange:
        return []
    schema = config.get("settings_schema")
    fields = schema if isinstance(schema, list) else []
    mode_field = next(
        (
            field
            for field in fields
            if isinstance(field, dict) and str(field.get("key") or "") == "exchange_mode"
        ),
        None,
    )
    if mode_field is None:
        return [
            "检测到兑换接口但未声明 settings_schema 兑换设置菜单：按规范需提供设置入口"
            "（exchange_mode 默认 off 不自动兑换 + 档位勾选），请补齐后再上线"
        ]
    if str(mode_field.get("default") or "") != "off":
        return [
            "兑换设置 exchange_mode 默认值不是 off：按规范默认不自动兑换，"
            "请把默认值改为 off"
        ]
    return []
