"""从 DNF 助手活动分享链接解析扩展凭证。

旧版 djc_helper 的配置工具支持「填入助手生日活动链接，自动解析四个参数」。
分享链接的 query/fragment 里带有 userId、token、uniqueRoleId，不需要手机抓包。
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote

_WANTED = ("userId", "nickname", "token", "uniqueRoleId")
_REQUIRED_FOR_ACTIVITIES = ("userId", "token", "uniqueRoleId")
_PARAM_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(userId|nickname|token|uniqueRoleId)=([^&#\s\"'<>]+)",
    re.IGNORECASE,
)

_CREDENTIAL_KEYS = {
    "userId": "helper_userId",
    "token": "helper_token",
    "uniqueRoleId": "helper_roleId",
}


def _collect_from(text: str, found: dict[str, str]) -> None:
    for key, value in parse_qsl(text, keep_blank_values=False):
        if key in _WANTED and value and key not in found:
            found[key] = unquote(value)
    for match in _PARAM_PATTERN.finditer(text):
        key, value = match.group(1), match.group(2)
        if key in _WANTED and value and key not in found:
            found[key] = unquote(value)


def parse_helper_share_url(raw: str) -> dict[str, str]:
    """解析分享链接，返回直接可写入的 credential key -> value。

    支持整段 URL、只有 query 的字符串，以及被多次 URL 编码的转发链接。
    缺少活动必需的三个参数时抛 ValueError，并给出获取指引。
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("分享链接为空")

    found: dict[str, str] = {}
    for _ in range(5):
        _collect_from(text, found)
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded

    missing = [key for key in _REQUIRED_FOR_ACTIVITIES if not found.get(key)]
    if missing:
        raise ValueError(
            "分享链接中未找到参数: " + ", ".join(missing) + "。"
            "请在 DNF 助手的「三国谋定天下」活动页点分享 → 分享到微博，"
            "复制微博里的完整链接后重试（带 userId/token/uniqueRoleId 参数）；"
            "活动本身的干净短链（share=1）不带票据，无法使用。"
            "仍拿不到就只能手机抓包后用 credential-set 手动写入。"
        )

    return {_CREDENTIAL_KEYS[key]: found[key] for key in _REQUIRED_FOR_ACTIVITIES}
