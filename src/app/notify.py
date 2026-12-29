"""执行结果通知：把一次批量执行的汇总推送到 Webhook。

支持的平台（通过 ``DNF_WEBHOOK_TYPE`` 选择，auto 时按 URL 推断）：

- ``wecom`` 企业微信群机器人：markdown 消息
- ``dingtalk`` 钉钉群机器人：markdown 消息（支持加签则填 DNF_WEBHOOK_SECRET）
- ``telegram`` Telegram Bot：sendMessage（URL 形如 https://api.telegram.org/bot<token>/sendMessage?chat_id=...）
- ``generic`` 通用 JSON：POST {"title":..., "text":...}，适配自建服务

设计原则：
- **通知失败绝不影响主流程**：所有异常在 notify_summary 内吞掉并返回 False。
- 只在配置了 URL 且启用时才发送，默认关闭。
- 用标准库 urllib，不引入新依赖。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from app.config import Settings


@dataclass
class NotifyItem:
    """一条执行结果（一个「账号 × 活动」）。"""

    account: str
    activity: str
    status: str  # success / skipped / failed / blocked / error / stopped
    message: str = ""


def detect_webhook_type(url: str, configured: str) -> str:
    """按配置或 URL 推断平台类型。"""
    if configured and configured != "auto":
        return configured
    low = url.lower()
    if "qyapi.weixin.qq.com" in low:
        return "wecom"
    if "oapi.dingtalk.com" in low:
        return "dingtalk"
    if "api.telegram.org" in low:
        return "telegram"
    return "generic"


def build_summary(items: list[NotifyItem]) -> tuple[str, str]:
    """返回 (标题, 正文)。正文为各平台通用的 markdown/纯文本。"""
    ok = sum(1 for i in items if i.status == "success")
    skip = sum(1 for i in items if i.status == "skipped")
    warn = sum(1 for i in items if i.status == "blocked")
    fail = sum(1 for i in items if i.status in ("failed", "error"))
    title = f"DNF 领取：成功 {ok} / 跳过 {skip} / 警告 {warn} / 失败 {fail}"
    lines = [title]
    for item in items:
        icon = {
            "success": "✅",
            "skipped": "⏭",
            "failed": "❌",
            "error": "⚠️",
            "blocked": "⚠️",
            "stopped": "⏹",
        }.get(item.status, "•")
        msg = item.message.replace("\n", " ")[:120]
        lines.append(f"{icon} {item.account} · {item.activity}" + (f"：{msg}" if msg else ""))
    return title, "\n".join(lines)


def _build_payload(
    kind: str, title: str, text: str, url: str, secret: str
) -> tuple[str, bytes, dict[str, str]]:
    """返回 (最终 URL, body, headers)。"""
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if kind == "wecom":
        body = {"msgtype": "markdown", "markdown": {"content": text}}
        return url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers
    if kind == "dingtalk":
        final_url = url
        if secret:
            timestamp = str(round(time.time() * 1000))
            sign = urllib.parse.quote(
                hmac.new(
                    secret.encode("utf-8"),
                    f"{timestamp}\n{secret}".encode(),
                    hashlib.sha256,
                ).digest(),
                safe="",
            )
            sep = "&" if "?" in url else "?"
            final_url = f"{url}{sep}timestamp={timestamp}&sign={sign}"
        body = {"msgtype": "markdown", "markdown": {"title": title, "text": text}}
        return final_url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers
    if kind == "telegram":
        # Telegram URL 里可能已带 chat_id；把 text 作为查询参数追加
        sep = "&" if "?" in url else "?"
        final_url = f"{url}{sep}parse_mode=HTML&text={urllib.parse.quote(text)}"
        return final_url, b"", headers
    # generic
    body = {"title": title, "text": text}
    return url, json.dumps(body, ensure_ascii=False).encode("utf-8"), headers


def send_webhook(
    url: str,
    kind: str,
    title: str,
    text: str,
    *,
    secret: str = "",
    timeout: float = 10.0,
) -> bool:
    """发送一次 Webhook，成功返回 True；任何异常返回 False（不影响主流程）。"""
    try:
        final_url, body, headers = _build_payload(kind, title, text, url, secret)
        req = urllib.request.Request(final_url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            status = int(getattr(resp, "status", 0))
            return 200 <= status < 300
    except Exception:  # noqa: BLE001  通知失败不应影响领取
        return False


def notify_summary(settings: Settings, items: list[NotifyItem]) -> bool:
    """按配置推送汇总；未启用或未配置 URL 时直接返回 False。"""
    # getattr 容错：部分调用方（如测试或占位对象）可能传入非 Settings 实例
    if not getattr(settings, "webhook_enabled", False) or not getattr(settings, "webhook_url", ""):
        return False
    if not items:
        return False
    kind = detect_webhook_type(settings.webhook_url, settings.webhook_type)
    title, text = build_summary(items)
    return send_webhook(
        settings.webhook_url,
        kind,
        title,
        text,
        secret=settings.webhook_secret,
        timeout=settings.webhook_timeout,
    )
