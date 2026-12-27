"""HAR 导入（实验）：把浏览器「另存为 HAR」的录制整理成向导样本。

浏览器 F12 →「网络」→ 操作一遍活动 → 右键「全部另存为 HAR」，导入后：

- 自动记录活动页面地址（第一条 document 请求）；
- 只保留 XHR/fetch 等业务请求，过滤图片/样式/脚本/字体/媒体等静态资源、
  HTTP 失败响应、重复请求；
- 把表单或 JSON 请求体还原成 ``params`` / ``body``，并按响应类型选择
  ``GET/GET_TEXT/POST_FORM/POST_FORM_TEXT/POST_JSON``；
- 响应优先解析为 JSON 字典，文本响应保留原文供 ``text_mode=regex`` 使用。

输出的 ``HarImport`` 可直接交给 ``wizard.build_draft`` 生成活动定义，也可用
``to_fixture()`` 转成离线回放样本（敏感请求头在生成定义时由向导统一剔除）。
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from app.activities.platform.wizard import ObservedCall

# 这些资源类型不可能是活动接口，直接跳过
_STATIC_TYPES = frozenset(
    {
        "image",
        "stylesheet",
        "script",
        "font",
        "media",
        "manifest",
        "websocket",
        "ping",
        "preflight",
        "signedexchange",
        "csp_report",
        "other",
    }
)
_SKIP_MIME_PREFIXES = (
    "image/",
    "font/",
    "audio/",
    "video/",
    "text/css",
    "text/javascript",
    "application/javascript",
    "application/x-javascript",
)
_STATIC_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".bmp",
    ".css",
    ".js",
    ".mjs",
    ".map",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".otf",
    ".mp3",
    ".mp4",
    ".webm",
    ".avi",
)

# 埋点/日志/登录分析/前端配置等非业务请求：真实录制里数量多，直接过滤
_NOISE_URL_PARTS = (
    "ams.game.qq.com/log",
    "v.qq.com/cache/wuji_public",
    "/login/analysis",
    "rumt-zh.com",
    "galileotelemetry.tencent.com",
    "otheve.beacon.qq.com",
    "h.trace.qq.com/kv",
    "localhost.weixin.qq.com",
    "api.start.qq.com/cfg/get",
    "ui.ptlogin2.qq.com",
    "xui.ptlogin2.qq.com",
    "graph.qq.com/oauth2.0",
    "open.weixin.qq.com/connect",
    "cross_proxy.html",
)


def _is_noise_url(url: str) -> bool:
    lowered = url.lower()
    return any(part in lowered for part in _NOISE_URL_PARTS)


class HarError(ValueError):
    """HAR 内容无法解析。"""


@dataclass
class HarImport:
    """一次 HAR 导入的结果。"""

    page_url: str
    calls: list[ObservedCall] = field(default_factory=list)
    skipped: int = 0
    total: int = 0

    def to_fixture(self) -> dict[str, Any]:
        """转成离线回放样本结构（``{"page_url": ..., "calls": [...]}``）。"""
        calls: list[dict[str, Any]] = []
        for call in self.calls:
            item: dict[str, Any] = {
                "url": call.url,
                "method": call.method,
                "params": dict(call.params),
                "headers": dict(call.headers),
                "response": call.response,
            }
            if call.body is not None:
                item["body"] = call.body
            if call.label:
                item["label"] = call.label
            if call.role:
                item["role"] = call.role
            if call.extract_paths is not None:
                item["extract_paths"] = list(call.extract_paths)
            calls.append(item)
        return {"page_url": self.page_url, "calls": calls}


def _strip_query(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _query_params(url: str, request: dict[str, Any]) -> dict[str, str]:
    pairs = request.get("queryString")
    if isinstance(pairs, list):
        result: dict[str, str] = {}
        for item in pairs:
            if isinstance(item, dict) and "name" in item:
                result[str(item["name"])] = str(item.get("value", ""))
        if result:
            return result
    query = urlsplit(url).query
    if not query:
        return {}
    return {
        str(key): str(value)
        for key, value in parse_qsl(query, keep_blank_values=True)
    }


def _request_headers(request: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    raw = request.get("headers")
    if not isinstance(raw, list):
        return headers
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name or name.startswith(":"):
            continue
        headers[name] = str(item.get("value") or "")
    return headers


def _parse_form_text(text: str) -> dict[str, str]:
    if "=" not in text or text.lstrip().startswith("--"):
        return {}
    return {
        str(key): str(value)
        for key, value in parse_qsl(text, keep_blank_values=True)
    }


def _parse_multipart_fields(text: str) -> dict[str, str]:
    """从 multipart/form-data 文本里提取普通文本字段；文件字段忽略。"""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("--"):
        return {}
    boundary = lines[0].strip()
    fields: dict[str, str] = {}
    for part in text.split(boundary)[1:]:
        if "name=" not in part or "\r\n\r\n" not in part and "\n\n" not in part:
            continue
        head, sep, body = part.partition("\r\n\r\n")
        if not sep:
            head, sep, body = part.partition("\n\n")
        if not sep or "filename=" in head:
            continue
        match = re.search(r'name="([^"]+)"', head)
        if not match:
            continue
        fields[match.group(1)] = body.rstrip("\r\n")
    return fields


def _request_body(
    raw_method: str, request: dict[str, Any]
) -> tuple[str, dict[str, Any], Any]:
    """返回 (方法, params, body)；不支持的请求体退回 ``params`` 为空。"""
    post = request.get("postData")
    if not isinstance(post, dict):
        return raw_method, {}, None
    mime = str(post.get("mimeType") or "").lower()
    text = post.get("text")
    if not isinstance(text, str):
        text = ""

    if raw_method == "GET":
        # 极少数 GET 带请求体，不还原，按普通 GET 处理
        return "GET", {}, None

    if "multipart/form-data" in mime:
        # 纯文本字段可还原；带文件的表单不强行塞进 params，避免出现边界垃圾键
        fields = _parse_multipart_fields(text)
        return "POST_FORM", fields, None

    if "json" in mime or text.lstrip().startswith(("{", "[")):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return "POST_JSON", {}, parsed

    pairs = post.get("params")
    if isinstance(pairs, list):
        form: dict[str, str] = {}
        for item in pairs:
            if isinstance(item, dict) and item.get("name") is not None:
                form[str(item["name"])] = str(item.get("value", ""))
        if form:
            return "POST_FORM", form, None

    if text:
        form = _parse_form_text(text)
        if form:
            return "POST_FORM", form, None
    return "POST_FORM", {}, None


def _response_payload(
    response: dict[str, Any]
) -> tuple[Any, bool] | None:
    """解析响应内容，返回 (响应值, 是否为 JSON)；无法还原时返回 None。"""
    content = response.get("content")
    if not isinstance(content, dict):
        return None
    text = content.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    encoding = str(content.get("encoding") or "").lower()
    if encoding == "base64":
        try:
            text = base64.b64decode(text).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            return None
    mime = str(content.get("mimeType") or "").lower()
    looks_json = "json" in mime or text.lstrip().startswith(("{", "["))
    if not looks_json:
        return text, False
    try:
        parsed = json.loads(text)
    except ValueError:
        return text, False
    if isinstance(parsed, dict):
        return parsed, True
    # JSON 数组/标量：按原始文本处理，便于 text_mode=regex 或 raw 校验
    return text, False


def _call_from_entry(entry: dict[str, Any], url: str) -> ObservedCall | None:
    request = entry.get("request")
    response = entry.get("response")
    if not isinstance(request, dict) or not isinstance(response, dict):
        return None
    parsed = _response_payload(response)
    if parsed is None:
        return None
    payload, is_json = parsed
    raw_method = str(request.get("method") or "GET").upper()
    method, params, body = _request_body(raw_method, request)
    query = _query_params(url, request)
    final_url = _strip_query(url)
    # GET/GET_TEXT 的参数来自 queryString；POST_JSON 的 queryString 单独作为 params。
    # POST 表单带 query 时保留原始 query（?r=xxx 这类路由参数不能被塞进 body 或丢掉）。
    if method in ("GET", "POST_JSON"):
        merged = query
    else:
        merged = params
        if query:
            final_url = url

    if not is_json and method in ("GET", "POST_FORM"):
        method = f"{method}_TEXT"
    if method in ("GET", "GET_TEXT"):
        body = None
    elif method == "POST_FORM_TEXT":
        body = None

    return ObservedCall(
        url=final_url,
        method=method,
        params=merged,
        headers=_request_headers(request),
        body=body,
        response=payload,
    )


def parse_har(source: str | dict[str, Any]) -> HarImport:
    """解析 HAR 文本或字典，返回筛选后的候选请求与活动页面地址。"""
    if isinstance(source, str):
        try:
            data = json.loads(source)
        except ValueError as exc:
            raise HarError(f"HAR 不是有效 JSON：{exc}") from exc
    else:
        data = source
    if not isinstance(data, dict):
        raise HarError("HAR 根节点必须是 JSON 对象")
    log = data.get("log")
    if not isinstance(log, dict):
        raise HarError("不是有效的 HAR：缺少 log 字段")
    entries = log.get("entries")
    if not isinstance(entries, list):
        raise HarError("不是有效的 HAR：缺少 log.entries 列表")

    page_url = ""
    calls: list[ObservedCall] = []
    fingerprint_seen: set[str] = set()
    total = len(entries)
    skipped = 0
    for entry in entries:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        url = str(request.get("url") or "") if isinstance(request, dict) else ""
        if not url:
            skipped += 1
            continue
        content = response.get("content") if isinstance(response, dict) else {}
        mime = str((content or {}).get("mimeType") or "").lower()
        resource_type = str(entry.get("_resourceType") or "").lower()
        status = 0
        try:
            status = int((response or {}).get("status") or 0)
        except (TypeError, ValueError):
            status = 0
        if resource_type == "document" or (
            not resource_type and "text/html" in mime
        ):
            if not page_url:
                page_url = url
            skipped += 1
            continue
        if _is_noise_url(url):
            skipped += 1
            continue
        if resource_type in _STATIC_TYPES:
            skipped += 1
            continue
        if _strip_query(url).lower().endswith(_STATIC_SUFFIXES):
            skipped += 1
            continue
        if mime.startswith(_SKIP_MIME_PREFIXES):
            skipped += 1
            continue
        if status < 200 or status >= 300:
            skipped += 1
            continue
        call = _call_from_entry(entry, url)
        if call is None:
            skipped += 1
            continue
        fingerprint = json.dumps(
            [call.method, call.url, call.params, call.body],
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        if fingerprint in fingerprint_seen:
            skipped += 1
            continue
        fingerprint_seen.add(fingerprint)
        calls.append(call)
    return HarImport(page_url=page_url, calls=calls, skipped=skipped, total=total)
