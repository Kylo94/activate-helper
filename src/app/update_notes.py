"""把服务端下发的更新内容压成一行短摘要，供更新弹窗与状态栏显示。"""

from __future__ import annotations

import re


def clean_notes(raw: object, *, limit: int = 600) -> str:
    """保留多行的更新内容：去 Markdown 噪声、统一项目符号、去空行、限长。"""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)
    text = text.replace("`", "").replace("**", "").replace("\r", "")
    lines: list[str] = []
    for line in text.splitlines():
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        item = item.lstrip("-*• ").strip()
        if item:
            lines.append(f"• {item}")
    body = "\n".join(lines)
    if len(body) > limit:
        return body[:limit].rstrip() + "…"
    return body


def short_notes(raw: object, *, limit: int = 70) -> str:
    """单行、去 Markdown 噪声、超长截断；无内容返回空串。"""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)
    text = text.replace("`", "").replace("**", "").replace("\r", " ")
    cleaned = " ".join(
        line.strip().lstrip("-*# ").strip()
        for line in text.splitlines()
        if line.strip()
    ).strip()
    if len(cleaned) > limit:
        return cleaned[:limit] + "…"
    return cleaned


def notes_line(notes: object, *, prefix: str = "更新内容：") -> str:
    """生成可直接放入弹窗的一行；无更新内容时返回空串。"""
    summary = short_notes(notes)
    return f"{prefix}{summary}" if summary else ""
