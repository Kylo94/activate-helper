"""编年史活动测试：签名算法锁定 + 新版 yoyo 接口迁移验证。

签名样本来自 2025-06 版助手 H5（calculation4.0）的真实抓包，
用于锁定 HMAC 算法、密钥与编码方式不被误改。
"""

from __future__ import annotations

from urllib.parse import parse_qsl

from app.chronicle_sign import make_signature, sign_params, signature_data

# 抓包样本：真实 POST body（游客态），sig 由 H5 前端生成
_REAL_BODY = (
    "gameId=20014&game_code=mdnf&sArea=0&sPartition=&sPlatId=1&sRoleId=&uniqueRoleId="
    "&cClientVersionCode=&getNavUaStr=Chrome/120.0.0.0 Mobile Safari/537.36"
    "&cRand=1796227071319&tghappid=1000045&sig=X7y/zXNAhQG+Tmj92X7r7rr0HII="
)
_REAL_PATH = "/yoyo/dnf/getcheatguardbinding"
_REAL_SIG = "X7y/zXNAhQG+Tmj92X7r7rr0HII="


def test_signature_matches_real_h5_capture() -> None:
    """当前签名算法必须能复现最新 H5 的真实 sig（防止算法/密钥被误改）。"""
    params = dict(parse_qsl(_REAL_BODY, keep_blank_values=True))
    params.pop("sig", None)
    sig = make_signature("POST", _REAL_PATH, signature_data(params))
    assert sig == _REAL_SIG


def test_sign_params_adds_required_fields() -> None:
    signed = sign_params("POST", "/yoyo/dnf/getusersigninrecord", {"userId": "1"})
    assert signed["tghappid"] == "1000045"
    assert signed["cRand"].isdigit()
    assert "sig" in signed
    assert signed["userId"] == "1"


def test_chronicle_uses_yoyo_endpoints_not_peak() -> None:
    """活动基址必须指向 yoyo，而非已废弃的 peak。"""
    from app.activities.builtin import dnf_chronicle as mod

    assert mod._YOYO == "https://dzhu.qq.com/yoyo/dnf/"
    assert "/peak" not in mod._YOYO
