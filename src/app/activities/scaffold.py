"""活动链接 → JSON 草稿生成器（实验特性）。

目标不是"零人工全自动"，而是把能从链接/线上元数据自动拿到的部分填好，
剩下的业务逻辑（领取顺序、完成判定、时间窗、凭证）用醒目的 TODO 标出来，
再由活动编辑器的表单模式补全。

两类活动：
- IDE 活动：``comm.ams.game.qq.com/ide/page/{id}`` 会返回 flows 元数据，
  可自动生成每一步的 flow_id / label，接近完整草稿。
- 普通 HTTP 活动：只能抓页面 HTML 猜测请求地址与字段，产出带 TODO 的骨架。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

_IDE_PAGE_RE = re.compile(r"/ide/page/(\d+)")
_ID_PATH_RE = re.compile(r"/(\d{6,})")
_API_HINT_RE = re.compile(r"https?://[^\s'\"<>]*(?:api|act|legou|bean|ams)[^\s'\"<>]*")
_TODO = "【待人工确认】"


@dataclass
class ScaffoldResult:
    config: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    source: str = ""  # ide / http / url-only

    def report(self) -> str:
        lines = [f"来源识别：{self.source}", f"生成活动 code：{self.config.get('code')}"]
        lines.append("")
        if self.warnings:
            lines.append("需要在编辑器中补充 / 确认：")
            lines.extend(f"  {i}. {w}" for i, w in enumerate(self.warnings, 1))
        else:
            lines.append("无待办项（仍需用调试器验证接口行为）。")
        return "\n".join(lines)


def _extract_activity_id(url: str) -> str:
    parsed = urlparse(url)
    query = {k.lower(): v for k, v in parse_qs(parsed.query).items()}
    for key in ("activity_id", "activityid", "act_id", "actid", "iactivityid", "id"):
        if key in query and query[key]:
            return query[key][0]
    match = _IDE_PAGE_RE.search(parsed.path) or _ID_PATH_RE.search(parsed.path)
    return match.group(1) if match else ""


def _is_ide_url(url: str) -> bool:
    parsed = urlparse(url)
    return "comm.ams.game.qq.com" in parsed.netloc or "/ide/" in parsed.path


def _dedent_todo(text: str) -> str:
    return f"{_TODO} {text}"


def scaffold_ide(
    url: str,
    activity_id: str,
    desc: dict[str, Any],
) -> ScaffoldResult:
    """用线上 desc 元数据生成接近完整的 IDE 草稿。"""
    warnings: list[str] = []
    flows: dict[str, Any] | None = None
    if isinstance(desc.get("flows"), dict):
        flows = desc["flows"]
    elif isinstance(desc.get("data"), dict) and isinstance(desc["data"].get("flows"), dict):
        flows = desc["data"]["flows"]

    steps: list[dict[str, Any]] = []
    if isinstance(flows, dict) and flows:
        for flow_id, info in flows.items():
            flow_key = str(flow_id)
            name = ""
            if isinstance(info, dict):
                name = str(
                    info.get("sName") or info.get("name") or info.get("sFlowName") or ""
                )
            label = f"领取 {name}" if name else f"执行 flow {flow_key}"
            steps.append(
                {
                    "kind": "op",
                    "flow_id": flow_key,
                    "label": label,
                    "expect_done": True,
                    "done_detail": f"{label}成功",
                    "already_detail": f"{label}已领取过",
                }
            )
        warnings.append(
            f"已从 desc 识别 {len(steps)} 个 flow：请删除不需要的 flow，并调整顺序 / 完成文案"
        )
    else:
        steps.append(
            {
                "kind": "op",
                "flow_id": "REPLACE_ME",
                "label": _dedent_todo("填写 flow_id 与步骤名称"),
                "expect_done": True,
                "done_detail": "领取成功",
                "already_detail": "已领取过，跳过",
            }
        )
        warnings.append("线上未返回 flows，flow_id 需要手动填写（可在调试器里逐个试）")

    code = f"auto_ide_{activity_id}" if activity_id else "auto_ide_new"
    config: dict[str, Any] = {
        "code": code,
        "name": _dedent_todo(f"IDE 活动 {activity_id or '新活动'} 的名称"),
        "description": "由链接自动生成的草稿，请核对后启用",
        "engine": "ide",
        "activity_id": activity_id,
        "url": url,
        "time_windows": [
            {
                "start": "2000-01-01T00:00:00",
                "end": "2099-12-31T23:59:59",
                "vars": {},
            }
        ],
        "steps": steps,
    }
    warnings.append("请设置活动时间窗（start/end），避免活动结束后仍每天执行")
    warnings.append("若活动需要额外凭证（如心悦/助手），在 required_credentials 中补充")
    return ScaffoldResult(config=config, warnings=warnings, source="ide")


def scaffold_http(
    url: str,
    activity_id: str,
    html: str,
) -> ScaffoldResult:
    """普通活动页：抓 HTML 猜测请求地址，产出带 TODO 的骨架。"""
    warnings: list[str] = []
    candidates = list(dict.fromkeys(_API_HINT_RE.findall(html)))
    query_url = candidates[0] if candidates else _dedent_todo("填写查询接口 URL")
    claim_url = candidates[1] if len(candidates) > 1 else _dedent_todo("填写领取接口 URL")
    warnings.append("请求地址来自 HTML 猜测，请用浏览器 Network 抓包核对 method/params")
    if not candidates:
        warnings.append("页面中未发现候选 API 地址，需手动填入 requests")

    code = f"auto_http_{activity_id}" if activity_id else "auto_http_new"
    config: dict[str, Any] = {
        "code": code,
        "name": _dedent_todo("活动名称"),
        "description": "由链接自动生成的草稿骨架，请补全后启用",
        "engine": "http",
        "url": url,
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
                "url": query_url,
                "method": "GET",
                "params": {},
                "headers": {},
            },
            "claim": {
                "url": claim_url,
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
    warnings.append("请根据接口返回填写 extract 字段（当前默认取 iRet）")
    warnings.append("请设置活动时间窗（start/end）")
    return ScaffoldResult(config=config, warnings=warnings, source="http")


def scaffold_from_url(
    url: str,
    *,
    fetch_json: Callable[[str], Any],
    fetch_text: Callable[[str], str],
) -> ScaffoldResult:
    """入口：识别链接类型并生成草稿。fetch_* 可注入，测试完全离线。"""
    if not url.startswith(("http://", "https://")):
        raise ValueError("请输入完整的 http(s) 活动链接")
    activity_id = _extract_activity_id(url)
    if _is_ide_url(url) and activity_id:
        desc_url = f"https://comm.ams.game.qq.com/ide/page/{activity_id}"
        desc = fetch_json(desc_url)
        if not isinstance(desc, dict):
            raise ValueError("desc 接口返回的不是 JSON 对象")
        return scaffold_ide(url, activity_id, desc)
    html = fetch_text(url)
    return scaffold_http(url, activity_id, html)
