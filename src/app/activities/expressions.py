"""配置活动可用的安全表达式函数白名单。

配置只能调用这里登记的函数，不能执行任意 Python 表达式；所有函数均为纯计算，
不访问网络，也不读取账号之外的状态。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import random
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from app.activities.templating import get_path
from app.chronicle_sign import make_signature
from app.http.tencent import calc_g_tk
from app.http.tencent import triple_quote as _triple_quote


def _truthy(value: Any) -> bool:
    """配置表达式里的真值判定：0/空串/false/none 为假，其余为真。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "0", "false", "none", "null")


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _find_item(items: Any, key: Any, value: Any, default: Any = None) -> Any:
    """在字典列表里找第一个 key==value 的项；找不到返回 default（默认 {}）。"""
    if not isinstance(items, list):
        items = []
    for item in items:
        if isinstance(item, dict) and str(item.get(str(key), "")) == str(value):
            return item
    return {} if default is None else default


def _list_fields(items: Any, key: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        str(item.get(str(key), "")) for item in items if isinstance(item, dict)
    ]


def _sort_by_ids(items: Any, key: Any, ids: Any) -> list[Any]:
    """按 ids 中的顺序重排字典列表（稳定）；未列出的项保持原顺序排在后面。"""
    if not isinstance(items, list):
        return []
    order: list[str] = []
    for part in str(ids or "").replace("，", ",").split(","):
        value = part.strip()
        if value and value not in order:
            order.append(value)
    rank = {value: index for index, value in enumerate(order)}
    fallback = len(order)

    def rank_of(item: Any) -> int:
        if isinstance(item, dict):
            return rank.get(str(item.get(str(key), "")), fallback)
        return fallback

    return sorted(items, key=rank_of)


def _list_append(items: Any, item: Any) -> list[Any]:
    base = list(items) if isinstance(items, list) else []
    base.append(item)
    return base


def _cookie_header(cookies: Any) -> str:
    if isinstance(cookies, str):
        try:
            cookies = json.loads(cookies)
        except (ValueError, TypeError):
            return str(cookies)
    if not isinstance(cookies, dict):
        return ""
    return "; ".join(f"{key}={value}" for key, value in cookies.items() if value is not None)


def _parse_start_token(raw: Any) -> str:
    from app.activities.start_common import parse_start_token

    return parse_start_token(str(raw or ""))


def _start_act_view(act_data: Any) -> dict[str, Any]:
    """解析 START query-act 返回的 data：提取 dnf 配置与有序任务列表。"""
    from app.activities.start_common import parse_activity_config

    data = act_data if isinstance(act_data, dict) else {}
    try:
        dnf, tasks = parse_activity_config(data)
    except Exception:  # noqa: BLE001  畸形数据按空处理，交由配置侧跳过
        return {"dnf": {}, "tasks": []}
    ordered: list[dict[str, Any]] = []
    for task_id in sorted(tasks):
        item = dict(tasks[task_id])
        item["task_id"] = str(task_id)
        ordered.append(item)
    return {"dnf": dnf, "tasks": ordered}


def _start_task_flow(task: Any) -> dict[str, int]:
    from app.activities.start_common import task_flow

    activity_id, flow_id = task_flow(task if isinstance(task, dict) else {})
    return {"activity_id": int(activity_id), "flow_id": int(flow_id)}


def _start_lottery_flows(dnf_config: Any) -> list[dict[str, Any]]:
    """提取 START DNF 的两个抽奖 flow（查询券 flow + 抽奖 flow）。"""
    from app.activities.start_common import json_object

    config = dnf_config if isinstance(dnf_config, dict) else {}
    result: list[dict[str, Any]] = []
    for label, key in (("幸运抽奖", "ams_flow_id1"), ("DNF 抽奖", "ams_flow_id2")):
        flow = json_object(config.get(key))
        try:
            activity_id = int(flow.get("activity_id") or 320) or 320
            lottery_id = int(flow.get("lottery") or 0)
            query_id = int(flow.get("query_ticket") or 0)
        except (TypeError, ValueError):
            continue
        if lottery_id and query_id:
            result.append(
                {
                    "label": label,
                    "activity_id": activity_id,
                    "query_ticket": query_id,
                    "lottery": lottery_id,
                }
            )
    return result


def _start_status_label(code: Any) -> str:
    mapping = {1: "未完成", 2: "可领取", 3: "已领取", 4: "无法完成", 5: "无法领取"}
    try:
        return mapping.get(int(code), f"状态 {code}")
    except (TypeError, ValueError):
        return f"状态 {code}"


def _xjy_package(answer_result: Any) -> dict[str, str]:
    """从小酱油 ask 的 result.answer 提取礼包四元组（token/ams_id/...）。"""
    if not isinstance(answer_result, dict):
        return {}
    items = answer_result.get("answer")
    if not isinstance(items, list):
        return {}
    keys = ("token", "ams_id", "package_group_id", "tool_id")
    for item in items:
        if not isinstance(item, dict):
            continue
        content = item.get("content")
        candidate: Any = None
        if item.get("tpl_type") == "package" and isinstance(content, dict):
            candidate = content
        elif isinstance(content, str) and content.strip().startswith("{"):
            try:
                candidate = json.loads(content)
            except ValueError:
                continue
        if isinstance(candidate, dict):
            package = {
                key: str(candidate[key])
                for key in keys
                if candidate.get(key) is not None
            }
            if len(package) == len(keys):
                return package
    return {}


def _escort_cached_team(partner_account_id: Any) -> str:
    """读取本地队伍缓存中队长账号保存的队伍 ID（仅数字账号 ID 有效）。"""
    raw = str(partner_account_id or "").strip()
    if not raw.isdigit():
        return ""
    from app import escort_team

    return escort_team.read_team_cache(int(raw))


def _escort_remember_team(
    account_id: Any, team_code: Any, partner_account_id: Any = ""
) -> str:
    """把当前账号建好/已有的队伍 ID 写入本地队伍缓存，供队友账号读取。"""
    code = str(team_code or "").strip()
    raw = str(account_id or "").strip()
    if not code or not raw.isdigit():
        return code
    from app import escort_team

    partner_raw = str(partner_account_id or "").strip()
    escort_team.write_team_cache(
        int(raw),
        code,
        member_account_id=int(partner_raw) if partner_raw.isdigit() else None,
    )
    return code


def _json_value(value: Any) -> Any:
    """尽量把 JSON 字符串解析成对象；空串/非法 JSON 原样返回，绝不抛异常。

    服务端很多接口在「无数据」时会返回 ``data: ""``，直接 ``json.loads``
    会抛 ``JSONDecodeError: Expecting value: line 1 column 1`` 打穿成脚本错误；
    这里统一兜底，让 ``json_get_default`` 等表达式按默认值继续走业务判断。
    """
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def _json_get(value: Any, path: str, default: Any = None, *, has_default: bool = False) -> Any:
    try:
        return get_path(_json_value(value), path)
    except (KeyError, ValueError, TypeError):
        if has_default:
            return default
        raise ValueError(f"JSON 路径不存在: {path}") from None


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "hash33": lambda value: calc_g_tk(str(value)),
    "gtk": lambda value: calc_g_tk(str(value)),
    "hmac_sha1": lambda key, message: base64.b64encode(
        hmac.new(str(key).encode(), str(message).encode(), hashlib.sha1).digest()
    ).decode(),
    "make_signature": make_signature,
    "base64": lambda value: base64.b64encode(str(value).encode()).decode(),
    "urlencode": lambda value: quote(str(value), safe=""),
    "json_encode": lambda value: json.dumps(
        value, ensure_ascii=False, separators=(",", ":")
    ),
    "json_decode": _json_value,
    "json_get": lambda value, path: _json_get(value, str(path)),
    "json_get_default": lambda value, path, default: _json_get(
        value, str(path), default, has_default=True
    ),
    "coalesce": lambda *values: next((value for value in values if value), ""),
    "is_digit": lambda value: 1 if str(value).strip().isdigit() else 0,
    "safe_int": lambda value, default=0: (
        int(value) if str(value).strip().lstrip("-").isdigit() else int(default)
    ),
    "bool_int": lambda value: 1
    if value is True
    or str(value).strip().lower() in {"1", "true", "yes", "on"}
    else 0,
    "add": lambda *values: sum(int(item) for item in values),
    "randint": lambda start, end: random.randint(int(start), int(end)),
    "triple_quote": lambda value: _triple_quote(str(value)),
    "floor_div": lambda value, divisor: int(value) // int(divisor),
    "sub": lambda left, right: int(left) - int(right),
    "in_list": lambda value, items: str(value)
    in (
        [str(item).strip() for item in items]
        if isinstance(items, (list, tuple, set))
        else [
            part.strip()
            for part in str(items or "").replace("，", ",").split(",")
            if part.strip()
        ]
    ),
    "min": min,
    "max": max,
    "uuid": lambda: uuid.uuid4().hex,
    "concat": lambda *values: "".join(str(value) for value in values),
    "ts": lambda: int(time.time()),
    "ts_ms": lambda: int(time.time() * 1000),
    "dict_items": lambda value: [
        {"key": key, "value": item} for key, item in dict(value).items()
    ],
    "substr": lambda value, start, end=None: (
        str(value)[int(start) :] if end is None else str(value)[int(start) : int(end)]
    ),
    "split_text": lambda value, sep: str(value).split(str(sep)),
    "equals": lambda left, right: 1 if str(left) == str(right) else 0,
    "text_lte": lambda left, right: 1 if str(left) <= str(right) else 0,
    "text_gte": lambda left, right: 1 if str(left) >= str(right) else 0,
    "text_contains": lambda text, part: 1 if str(part) in str(text) else 0,
    "strip_spaces": lambda value: "".join(str(value).split()),
    "if_else": lambda cond, yes, no: yes if _truthy(cond) else no,
    "and_": lambda *values: 1 if all(_truthy(v) for v in values) else 0,
    "or_": lambda *values: 1 if any(_truthy(v) for v in values) else 0,
    "not_": lambda value: 0 if _truthy(value) else 1,
    "gt": lambda left, right: 1 if _num(left) > _num(right) else 0,
    "gte": lambda left, right: 1 if _num(left) >= _num(right) else 0,
    "lt": lambda left, right: 1 if _num(left) < _num(right) else 0,
    "lte": lambda left, right: 1 if _num(left) <= _num(right) else 0,
    "safe_floor_div": lambda value, divisor: (
        int(_num(value)) // int(_num(divisor)) if int(_num(divisor)) else 0
    ),
    "find_item": _find_item,
    "sort_by_ids": _sort_by_ids,
    "list_fields": _list_fields,
    "list_append": _list_append,
    "join_text": lambda sep, items: str(sep).join(str(item) for item in (items or [])),
    "cookie_header": _cookie_header,
    "parse_start_token": _parse_start_token,
    "start_act_view": _start_act_view,
    "start_task_flow": _start_task_flow,
    "start_lottery_flows": _start_lottery_flows,
    "start_status_label": _start_status_label,
    "xjy_package": _xjy_package,
    "escort_cached_team": _escort_cached_team,
    "escort_remember_team": _escort_remember_team,
    "len": len,
    "str": str,
    "int": int,
}


def call(name: str, args: list[Any]) -> Any:
    """调用白名单函数；未知函数名直接报错，避免静默写错配置。"""
    func = FUNCTIONS.get(name)
    if func is None:
        raise ValueError(f"未知表达式函数 {name}")
    return func(*args)
