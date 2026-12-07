"""sDjcSign 签名失效的公共识别与提示。

旧版 djc_helper 的 CHANGELOG 记录过「更新 aes_key / rsa 公钥才能签到」，
说明这是会重复出现的外部契约变更。新项目虽然把签名参数集中在
``crypto.py`` 与 ``http/tencent.py``，但识别逻辑不应只写在单个活动里。
"""

from __future__ import annotations

SIGNATURE_KEYWORDS = (
    "访问人数过多",
    "签名校验未通过",
    "签名校验失败",
    "签名错误",
    "sDjcSign",
)
SIGNATURE_HINT = (
    "按官方项目说明，这通常是 sDjcSign 签名参数已变更"
    "（aes_key / djc_rsa_public_key_new.der / appVersion），不是临时限流；"
    "换时间重试无效，需要更新签名密钥或客户端版本参数。"
)


def is_signature_error(message: object) -> bool:
    """响应文案是否指向签名参数失效，而非普通限流。"""
    text = str(message)
    return any(keyword in text for keyword in SIGNATURE_KEYWORDS)


def signature_message(label: str, message: str) -> str:
    """给用户可读的签名失效失败信息，带统一处理建议。"""
    return f"{label}失败: {message}｜{SIGNATURE_HINT}"
