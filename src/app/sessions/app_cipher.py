"""心悦 app 抓包密文的格式整理。

加密在 App 端完成，工具只能回放用户抓到的 body，无法自动获取。
这里把 Fiddler 的 `Copy as 0x##`、HxD 的十六进制视图等常见格式
统一成适配器需要的连续十六进制字符串，减少手工整理出错。
"""

from __future__ import annotations

import re

_MAGIC = "58590100"  # 58 59 01 00，旧版抓包文档中的密文起始字节


def normalize_app_cipher(raw: str) -> str:
    """把抓包得到的 body 转成连续大写十六进制，并校验密文特征。"""
    text = (raw or "").strip()
    if not text:
        raise ValueError("密文为空")

    cleaned = re.sub(r"0x", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[^0-9A-Fa-f]", "", cleaned)
    if len(cleaned) < 16 or len(cleaned) % 2:
        raise ValueError("密文长度不合法：应为至少 8 字节的偶数位十六进制")

    value = cleaned.upper()
    if not value.startswith(_MAGIC):
        raise ValueError(
            "密文应以 58 59 01 00 开头；请从请求 body 的该字节开始复制，"
            "直到末尾，再粘贴进来"
        )
    return value
