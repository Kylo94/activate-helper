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
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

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
_SENSITIVE_FIELD_HINTS = (
    "token",
    "skey",
    "cookie",
    "secret",
    "password",
    "ticket",
    "session",
    "openid",
    "authorization",
)
# 未在连接器 param_placeholders 里登记映射时，这些参数直接从草稿里丢弃
_DROP_IF_UNMAPPED_FIELDS = frozenset(
    {"uin", "userid", "user_id", "openid", "token", "ticket", "getnavuastr"}
)
# 这些查询参数只用于页面登录/角色定位，不能留在 page_url 或 Referer 里
_SENSITIVE_QUERY_KEYS = _DROP_IF_UNMAPPED_FIELDS | {
    "areaid",
    "serverid",
    "originalroleid",
    "servername",
    "rolename",
    "access_token",
    "skey",
    "ticket",
    "roleid",
    "role_id",
    "uniqueroleid",
}
_ACTION_LABELS = {
    "getinfo": "查询活动状态",
    "taskcomplete": "完成任务",
    "pickuptaskreward": "领取任务奖励",
    "pickupcumreward": "领取累计奖励",
    "lottery": "抽奖",
    "exchange": "兑换奖励",
    "start": "开始挑战",
    "pick": "选择鉴宝",
    "giftlist": "查询礼包",
    "reissue": "补发奖励",
    "signin": "每日签到",
    "claim": "领取奖励",
    "receive": "领取奖励",
    "draw": "抽奖",
}
_CONNECTOR_TEMPLATES = {
    "forum": "forum_cookie",
    "start": "start_activity",
    "xinyue_wpe": "xinyue_wpe",
    "milo": "milo_activity",
    "zangyi": "zangyi_activity",
}


@dataclass
class ObservedCall:
    """一条录制下来的请求与响应样本。

    ``role`` 与 ``extract_paths`` 可由人工复核结果覆盖：自动分类不准时改
    ``role``（query/claim），想抽取哪些字段则写 ``extract_paths``（响应里的
    点分路径列表）；留空时沿用自动推断。
    """

    url: str
    method: str = "GET"
    params: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None
    response: Any = None
    label: str = ""
    role: str = ""
    # None 表示按响应自动推断字段；列表（即使为空）表示人工点选的显式结果
    extract_paths: list[str] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ObservedCall:
        raw_paths = data.get("extract_paths")
        extract_paths: list[str] | None = None
        if isinstance(raw_paths, (list, tuple)):
            extract_paths = [str(item) for item in raw_paths]
        return cls(
            url=str(data.get("url") or ""),
            method=str(data.get("method") or "GET").upper(),
            params=dict(data.get("params") or {}),
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()},
            body=data.get("body"),
            response=data.get("response"),
            label=str(data.get("label") or ""),
            role=str(data.get("role") or ""),
            extract_paths=extract_paths,
        )


def _haystack(call: ObservedCall) -> str:
    values = " ".join(str(value) for value in (call.params or {}).values())
    return " ".join([call.label, call.url, call.method, values]).lower()


def classify_role(call: ObservedCall) -> str:
    """把一条请求分成 query（只读查询）或 claim（写操作）。"""
    forced = (call.role or "").strip().lower()
    if forced in ("query", "claim"):
        return forced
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


def list_response_paths(
    response: Any, limit: int = 40
) -> list[tuple[str, str]]:
    """列出一份响应里可点选的字段路径 [(点分路径, 类型)]，供生成向导勾选。"""
    if not isinstance(response, dict):
        return []
    flat: list[tuple[str, str]] = []
    _flatten_scalars(response, "", flat, limit, 0)
    return flat


def extract_for_paths(
    response: Any, paths: list[str]
) -> dict[str, dict[str, Any]]:
    """按人工勾选的字段路径生成 ``extract`` 映射（去重，保留勾选顺序）。"""
    if not isinstance(response, dict) or not paths:
        return {}
    types: dict[str, str] = dict(list_response_paths(response, limit=400))
    result: dict[str, dict[str, Any]] = {}
    for raw in paths:
        path = str(raw or "").strip()
        if not path:
            continue
        name = _extract_name(path)
        if name in result:
            continue
        if path in types:
            result[name] = {"path": path, "type": types[path]}
            continue
        value, found = _lookup_path(response, path)
        if not found or isinstance(value, dict):
            continue
        if isinstance(value, str) and len(value) > 240:
            continue
        result[name] = {"path": path, "type": _type_name(value)}
    return result


def _lookup_path(data: Any, path: str) -> tuple[Any, bool]:
    current = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None, False
        current = current[part]
    return current, True


def _extract_name(path: str) -> str:
    name = re.sub(r"[^0-9A-Za-z_]+", "_", path).strip("_").lower()
    return name or "value"


_DROP_HEADERS = frozenset(
    {
        "content-length",
        "host",
        "accept-encoding",
        "accept-language",
        "connection",
        "priority",
        "cache-control",
        "pragma",
        "dnt",
        "te",
        "upgrade-insecure-requests",
        # 录制里是 HeadlessChrome 的 UA，不能带进活动定义；由模板/连接器补正确 UA
        "user-agent",
        # 助手活动的会话校验头，由 auth=helper_hmac 插件按账号凭证现算
        "clsq-verify",
    }
)


def sanitize_page_url(url: str) -> str:
    """去掉页面 URL 里只用于登录/角色定位的查询参数（token/userId/角色等）。"""
    parts = urlsplit(url or "")
    if not parts.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _SENSITIVE_QUERY_KEYS
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment))


def _clean_headers(headers: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if any(hint in lower for hint in _SENSITIVE_HEADER_HINTS):
            continue
        if lower in _DROP_HEADERS or lower.startswith(("sec-", ":")):
            continue
        if lower == "referer":
            value = sanitize_page_url(str(value))
        cleaned[key] = value
    return cleaned


def action_name(url: str) -> str:
    """从 URL 里提取业务动作名（?r=treasure/getInfo -> getInfo）。"""
    query = parse_qs(urlparse(url).query)
    raw = str((query.get("r") or [""])[0])
    return raw.rsplit("/", 1)[-1] if raw else ""


def clean_params(
    params: dict[str, Any], connector: Connector
) -> dict[str, Any]:
    """把录制参数里的凭证替换成占位符，避免真实 token/角色信息写进定义。"""
    mapping = connector.param_placeholders
    cleaned: dict[str, Any] = {}
    for key, value in params.items():
        text_key = str(key)
        if text_key in mapping:
            cleaned[text_key] = mapping[text_key]
            continue
        lower = text_key.lower()
        if lower in _DROP_IF_UNMAPPED_FIELDS or any(
            hint in lower for hint in _SENSITIVE_FIELD_HINTS
        ):
            continue
        cleaned[text_key] = value
    return cleaned


def label_for(call: ObservedCall, role: str) -> str:
    """生成可读的步骤名：优先录制标签，其次按动作名映射，最后按角色兜底。"""
    if call.label:
        return call.label
    action = action_name(call.url)
    mapped = _ACTION_LABELS.get(action.lower())
    if mapped:
        if role == "query" and mapped.startswith(("领取", "完成", "抽奖", "兑换")):
            return f"查询{mapped}"
        return mapped
    return "查询活动状态" if role == "query" else "领取奖励"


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
            "params": clean_params(call.params, connector),
            "headers": {**_clean_headers(call.headers), **(extra_headers or {})},
            "readonly": role == "query",
        }
        if call.body is not None:
            spec["body"] = call.body
        spec.update(infer_success(call.response))
        requests[request_name] = spec
        label = label_for(call, role)
        if role == "query":
            extract = (
                extract_for_paths(call.response, call.extract_paths)
                if call.extract_paths is not None
                else infer_extract(call.response)
            )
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
        "description": description or f"AI 生成：由录制样本自动整理（平台：{connector.label}）",
        "engine": "http",
        "extends": template_name,
        "url": sanitize_page_url(page_url or calls[0].url),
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


def draft_from_har(
    source: str | dict[str, Any], code: str, name: str, **kwargs: Any
) -> dict[str, Any]:
    """直接由 HAR（文本或字典）生成草稿；尚未选择接口时默认包含全部候选。"""
    from app.activities.platform.har import parse_har

    imported = parse_har(source)
    if not imported.calls:
        raise ValueError("HAR 中没有可用的接口请求（静态资源、失败响应与重复请求已过滤）")
    return build_draft(
        code,
        name,
        imported.calls,
        page_url=str(kwargs.pop("page_url", "") or imported.page_url),
        **kwargs,
    )
