"""活动生成向导（实验）：把录制的请求样本自动填成一份可校验的活动定义。

用户不需要写 JSON：给出「查询 → 领取」的录制样本（url/method/params/response），
向导负责：

1. 按 URL 识别平台，选择对应的模板（模板负责公共 headers、认证方式、凭证要求）；
2. 按关键词把请求分成查询 ``query`` 与领取 ``claim``；
3. 从响应样本里推断成功判定（``ok_field`` / ``ok_values``）与可抽取的标量字段；
4. 自动生成步骤：``query(extract)`` → ``assert`` 校验关键字段 → ``op(expect_done)``。

生成的草稿仍是标准活动配置（``extends`` + ``requests`` + ``steps``），可交给
``config_loader.validate_config_data`` 校验，并用 ``platform.replay`` 离线回放。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.activities.platform.connectors import Connector, detect

_METHODS = {"GET", "GET_TEXT", "POST_FORM", "POST_FORM_TEXT", "POST_JSON"}
_QUERY_WORDS = (
    "query",
    "info",
    "status",
    "list",
    "detail",
    "check",
    "record",
    "config",
    "balance",
    "point",
    "state",
)
_CLAIM_WORDS = (
    "claim",
    "receive",
    "exchange",
    "draw",
    "lottery",
    "signin",
    "sign_in",
    "reward",
    "provide",
    "submit",
    "commit",
    "bind",
    "send",
    "action",
    "exec",
)
_SUCCESS_CODE_KEYS = ("ret", "iRet", "code", "returnCode", "errcode", "errCode")
_SENSITIVE_HEADER_HINTS = (
    "cookie",
    "authorization",
    "token",
    "skey",
    "openid",
    "pass_ticket",
    "secret",
    "sign",
)
_SENSITIVE_FIELD_HINTS = ("token", "skey", "cookie", "secret", "password", "ticket")
_CONNECTOR_TEMPLATES = {
    "forum": "forum_cookie",
    "start": "start_activity",
    "xinyue_wpe": "xinyue_wpe",
    "milo": "milo_activity",
}


@dataclass
class ObservedCall:
    """一条录制下来的请求与响应样本。"""

    url: str
    method: str = "GET"
    params: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None
    response: Any = None
    label: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ObservedCall:
        return cls(
            url=str(data.get("url") or ""),
            method=str(data.get("method") or "GET").upper(),
            params=dict(data.get("params") or {}),
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()},
            body=data.get("body"),
            response=data.get("response"),
            label=str(data.get("label") or ""),
        )


def _haystack(call: ObservedCall) -> str:
    values = " ".join(str(value) for value in (call.params or {}).values())
    return " ".join([call.label, call.url, call.method, values]).lower()


def classify_role(call: ObservedCall) -> str:
    """把一条请求分成 query（只读查询）或 claim（写操作）。"""
    text = _haystack(call)
    claim_score = sum(1 for word in _CLAIM_WORDS if word in text)
    query_score = sum(1 for word in _QUERY_WORDS if word in text)
    label = call.label.lower()
    if label:
        claim_score += sum(1 for word in _CLAIM_WORDS if word in label)
        query_score += sum(1 for word in _QUERY_WORDS if word in label)
    if claim_score > query_score:
        return "claim"
    if query_score > claim_score:
        return "query"
    return "query" if call.method.upper() in ("GET", "GET_TEXT") else "claim"


def _find_success(response: Any, prefix: str = "") -> dict[str, Any] | None:
    if not isinstance(response, dict):
        return None
    for key in _SUCCESS_CODE_KEYS:
        if key in response:
            value = response[key]
            path = f"{prefix}.{key}" if prefix else key
            if value in (0, "0", True):
                return {"ok_field": path, "ok_values": [0 if value is not True else True]}
            if isinstance(value, str) and value.isdigit():
                return {"ok_field": path, "ok_values": [int(value)]}
            return None
    if "success" in response and isinstance(response["success"], bool):
        path = f"{prefix}.success" if prefix else "success"
        return {"ok_field": path, "ok_values": [True]}
    inner = response.get("data")
    if isinstance(inner, dict) and not prefix:
        nested = _find_success(inner, "data")
        if nested:
            return nested
    return None


def infer_success(response: Any) -> dict[str, Any]:
    """从响应样本推断 ``ok_field`` / ``ok_values``；推断不出时返回空字典。"""
    if not isinstance(response, dict):
        if isinstance(response, str) and response:
            return {"ok_field": "raw", "ok_values": ["__nonempty__"]}
        return {}
    found = _find_success(response)
    return found or {}


def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return "any"


def _flatten_scalars(
    data: Any,
    prefix: str,
    out: list[tuple[str, str]],
    limit: int,
    depth: int,
) -> None:
    if len(out) >= limit or not isinstance(data, dict):
        return
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        lower = str(key).lower()
        if isinstance(value, dict):
            if depth < 2 and not any(hint in lower for hint in _SENSITIVE_FIELD_HINTS):
                _flatten_scalars(value, path, out, limit, depth + 1)
            continue
        if any(hint in lower for hint in _SENSITIVE_FIELD_HINTS):
            continue
        if isinstance(value, str) and len(value) > 160:
            continue
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool, list)):
            out.append((path, _type_name(value)))


def infer_extract(response: Any, max_fields: int = 8) -> dict[str, dict[str, Any]]:
    """从响应样本推断可抽取的标量/列表字段（最多 ``max_fields`` 个）。"""
    if not isinstance(response, dict):
        return {}
    flat: list[tuple[str, str]] = []
    _flatten_scalars(response, "", flat, max_fields, 0)
    return {_extract_name(path): {"path": path, "type": kind} for path, kind in flat}


def _extract_name(path: str) -> str:
    name = re.sub(r"[^0-9A-Za-z_]+", "_", path).strip("_").lower()
    return name or "value"


def _clean_headers(headers: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if any(hint in lower for hint in _SENSITIVE_HEADER_HINTS):
            continue
        if lower in ("content-length", "host"):
            continue
        cleaned[key] = value
    return cleaned


def template_for(connector: Connector) -> str:
    """按平台选择模板名；未登记特殊模板时退回通用 HTTP 模板。"""
    return _CONNECTOR_TEMPLATES.get(connector.name, "generic_http")


def _next_request_name(base: str, used: set[str], index: int) -> str:
    candidate = base if base not in used else f"{base}{index}"
    while candidate in used:
        index += 1
        candidate = f"{base}{index}"
    used.add(candidate)
    return candidate


def build_draft(
    code: str,
    name: str,
    calls: list[ObservedCall],
    *,
    template: str | None = None,
    description: str = "",
    page_url: str = "",
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """由录制样本生成活动定义草稿（未展开模板，供预览/编辑/校验）。"""
    if not calls:
        raise ValueError("至少需要一条录制请求样本")
    connector = detect(calls[0].url)
    template_name = template or template_for(connector)
    requests: dict[str, dict[str, Any]] = {}
    steps: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for index, call in enumerate(calls, 1):
        role = classify_role(call)
        request_name = _next_request_name(role, used_names, index)
        method = call.method.upper()
        spec: dict[str, Any] = {
            "url": call.url,
            "method": method if method in _METHODS else "POST_FORM",
            "params": dict(call.params),
            "headers": {**_clean_headers(call.headers), **(extra_headers or {})},
            "readonly": role == "query",
        }
        if call.body is not None:
            spec["body"] = call.body
        spec.update(infer_success(call.response))
        requests[request_name] = spec
        label = call.label or ("查询活动状态" if role == "query" else "领取奖励")
        if role == "query":
            extract = infer_extract(call.response)
            steps.append(
                {
                    "kind": "query",
                    "flow_id": request_name,
                    "label": label,
                    "extract": extract,
                    "detail": f"{label}完成",
                }
            )
            if extract:
                steps.append(
                    {
                        "kind": "assert",
                        "label": f"校验{label}关键字段",
                        "when": [
                            {"var": key, "op": "exists"} for key in extract
                        ],
                        "message": f"{label}响应缺少关键字段，接口可能已变更",
                    }
                )
        else:
            steps.append(
                {
                    "kind": "op",
                    "flow_id": request_name,
                    "label": label,
                    "expect_done": True,
                    "done_detail": f"{label}完成",
                    "already_detail": f"{label}已完成过，跳过",
                }
            )
    return {
        "code": code,
        "name": name,
        "description": description or f"由录制样本自动生成（平台：{connector.label}）",
        "engine": "http",
        "extends": template_name,
        "url": page_url or calls[0].url,
        "requests": requests,
        "steps": steps,
    }


def draft_from_fixture(
    fixture: dict[str, Any], code: str, name: str, **kwargs: Any
) -> dict[str, Any]:
    """从录制文件结构（``{"calls": [...], "page_url": ...}``）生成草稿。"""
    raw_calls = fixture.get("calls") or []
    calls = [
        call if isinstance(call, ObservedCall) else ObservedCall.from_dict(call)
        for call in raw_calls
    ]
    page_url = kwargs.pop("page_url", "") or str(fixture.get("page_url") or "")
    return build_draft(code, name, calls, page_url=page_url, **kwargs)
