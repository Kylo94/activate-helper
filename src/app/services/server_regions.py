"""解析腾讯官方 DNF 区服选择脚本，提供「大区组 → 服务器」树。

官方脚本地址（UTF8 优先，GBK 兜底）：
``https://gameact.qq.com/comm-htdocs/js/game_area/utf8verson/dnf_server_select_utf8.js``

只做静态文本解析，不执行任何 JS，不引入浏览器内核。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.http.client import HttpClient

DNF_SERVER_SELECT_UTF8_URL = (
    "https://gameact.qq.com/comm-htdocs/js/game_area/utf8verson/dnf_server_select_utf8.js"
)
DNF_SERVER_SELECT_GBK_URL = (
    "https://gameact.qq.com/comm-htdocs/js/game_area/dnf_server_select.js"
)
_STD_DATA_RE = re.compile(r"DNFServerSelect\.STD_DATA\s*=\s*\[")
_UNQUOTED_KEY_RE = re.compile(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:)")
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")

_CACHE: list[RegionGroup] | None = None


@dataclass(frozen=True)
class ServerItem:
    id: str
    name: str
    status: str = "1"


@dataclass(frozen=True)
class RegionGroup:
    id: str
    name: str
    servers: list[ServerItem] = field(default_factory=list)


def all_servers(regions: list[RegionGroup] | None = None) -> list[tuple[RegionGroup, ServerItem]]:
    """展平成 (大区组, 服务器) 列表，供全服扫描使用。"""
    source = regions if regions is not None else (_CACHE or [])
    return [(group, server) for group in source for server in group.servers]


def _extract_bracket(text: str, start: int) -> str:
    """从 ``start`` 处的 '[' 起做引号感知的括号配对，返回完整数组文本。"""
    depth = 0
    in_string: str | None = None
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_string:
                in_string = None
            continue
        if ch in ("'", '"'):
            in_string = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return ""


def _single_to_double_quoted(raw: str) -> str:
    """把 JS 单引号字符串安全转换为 JSON 双引号字符串。"""
    out: list[str] = []
    idx = 0
    while idx < len(raw):
        ch = raw[idx]
        if ch == "'":
            out.append('"')
            idx += 1
            while idx < len(raw):
                cur = raw[idx]
                if cur == "\\" and idx + 1 < len(raw):
                    nxt = raw[idx + 1]
                    if nxt == "'":
                        out.append("'")
                    elif nxt == '"':
                        out.append('\\"')
                    else:
                        out.append(cur + nxt)
                    idx += 2
                    continue
                if cur == "'":
                    out.append('"')
                    idx += 1
                    break
                if cur == '"':
                    out.append('\\"')
                else:
                    out.append(cur)
                idx += 1
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _json_candidate(raw: str) -> str:
    candidate = _UNQUOTED_KEY_RE.sub(r'\1"\2"\3', raw)
    candidate = _TRAILING_COMMA_RE.sub(r"\1", candidate)
    return _single_to_double_quoted(candidate)


def parse_server_select_js(js_text: str) -> list[RegionGroup]:
    """解析 ``DNFServerSelect.STD_DATA``；无法识别时返回空列表。"""
    match = _STD_DATA_RE.search(js_text or "")
    if match is None:
        return []
    raw = _extract_bracket(js_text, match.end() - 1)
    if not raw:
        return []
    try:
        decoded = json.loads(_json_candidate(raw))
    except (ValueError, TypeError):
        try:
            decoded = json.loads(_TRAILING_COMMA_RE.sub(r"\1", raw))
        except (ValueError, TypeError):
            return []
    if not isinstance(decoded, list):
        return []
    regions: list[RegionGroup] = []
    for item in decoded:
        if not isinstance(item, dict):
            continue
        group_name = str(item.get("t") or "").strip()
        group_id = str(item.get("v") or "").strip()
        sub = item.get("opt_data_array")
        servers: list[ServerItem] = []
        if isinstance(sub, list):
            for entry in sub:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("t") or "").strip()
                sid = str(entry.get("v") or "").strip()
                display = str(entry.get("display") or "1").strip()
                if name and sid and display != "0":
                    servers.append(
                        ServerItem(
                            id=sid,
                            name=name,
                            status=str(entry.get("status") or "1").strip(),
                        )
                    )
        if group_name and servers:
            regions.append(
                RegionGroup(
                    id=group_id or group_name,
                    name=group_name,
                    servers=servers,
                )
            )
    return regions


def load_regions(
    http: HttpClient, *, force_refresh: bool = False
) -> list[RegionGroup]:
    """拉取并缓存区服树；UTF8 版失败时回退 GBK 版。"""
    global _CACHE
    if _CACHE is not None and not force_refresh:
        return _CACHE
    for url, encoding in (
        (DNF_SERVER_SELECT_UTF8_URL, None),
        (DNF_SERVER_SELECT_GBK_URL, "gbk"),
    ):
        try:
            text = http.get_text(
                url,
                headers={"Referer": "https://dnf.qq.com/"},
                encoding=encoding,
            )
        except Exception:  # noqa: BLE001  单源失败尝试兜底源
            continue
        regions = parse_server_select_js(text)
        if regions:
            _CACHE = regions
            return regions
    return _CACHE or []
