"""客户端 AI 排障建议（仅付费用户）。

设计铁律（与服务端 ai_advice.py 对应）：
- 只上报枚举/布尔/计数字段，绝不上报 RunRecord.message（它是自由文本，含敏感信息）。
- 无有效 license / 无账号 / 服务端未配置 / 网络失败 → 一律返回 None，UI 不展示该入口。
- 同步请求在本地是 io_bound 调用，由 UI 层丢后台线程；本模块自带超时上限。
"""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass
from typing import Any

import requests

from app.accounts import get_account, list_accounts
from app.config import Settings
from app.http.tencent import qq_plain
from app.machine_id import get_machine_id

# 与服务端 VALID_ERROR_KINDS 保持一致
_VALID_KINDS = frozenset(
    {
        "already_done",
        "login_invalid",
        "risk_control",
        "not_eligible",
        "server",
        "network",
        "internal",
    }
)
# 渠道 → 需要的凭证键（只取布尔，不取值）
_CHANNEL_KEYS = {
    "qq": ("uin", "skey"),
    "djc": ("openid", "access_token"),
    "bbs": ("bbs_cookie",),
    "xinyue": ("xy_openid", "xy_token"),
    "helper": ("helper_userId", "helper_token", "helper_roleId"),
}

_CACHE_TTL = dt.timedelta(hours=6)
_cache: dict[tuple[str, str, str], tuple[dt.datetime, Advice]] = {}
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class Advice:
    """服务端返回的建议（已做过白名单解析）。"""

    advice_id: str
    title: str
    steps: tuple[str, ...]
    reason: str
    source: str  # ai / rule


@dataclass(frozen=True)
class Signal:
    """一次失败的结构化信号——字段与服务端 AdviceRequest 一一对应。"""

    activity_code: str
    error_kind: str
    status: str = "failed"
    step_success: int = 0
    step_skipped: int = 0
    step_failed: int = 0
    channels: tuple[tuple[str, bool], ...] = ()

    def to_payload(self) -> dict[str, Any]:
        return {
            "activity_code": self.activity_code,
            "error_kind": self.error_kind,
            "status": self.status,
            "step_success": self.step_success,
            "step_skipped": self.step_skipped,
            "step_failed": self.step_failed,
            "channels": dict(self.channels),
        }


def _cache_key(signal: Signal) -> tuple[str, str, str]:
    """同活动/错误类型/渠道就绪组合共享建议，避免重复调用烧 token。"""
    ready = ",".join(f"{k}:{'1' if v else '0'}" for k, v in sorted(signal.channels))
    return (signal.activity_code, signal.error_kind, ready)


def _find_paid_account(settings: Settings) -> tuple[str, str] | None:
    """返回 (qq, license_token)：找一个有有效拉取权的账号；没有返回 None。

    付费用户判定复用 license_status 的离线验签，不发任何网络请求；
    多账号时取第一个已授权的，避免为找授权账号反复请求服务端。
    """
    from app.license import license_status, load_license
    from app.security import decrypt_secret

    mid = get_machine_id()
    for account in list_accounts():
        qq = qq_plain(account.uin)
        if not qq:
            continue
        status = license_status(qq, settings, machine_id=mid)
        if not status.valid:
            continue
        row = load_license(qq, settings)
        if row is None:
            continue
        try:
            token = decrypt_secret(row.token_enc, settings.secret_key)
        except Exception:  # noqa: BLE001 - 解密失败视为无授权
            continue
        return qq, token
    return None


def _channel_ready(account_id: int, settings: Settings) -> tuple[tuple[str, bool], ...]:
    """只读账号凭证判断各渠道是否就绪；不取凭证值，只取布尔。"""
    from app.accounts import load_credentials_for_run, load_session_cookies

    try:
        creds = load_session_cookies(account_id, settings)
        creds.update(load_credentials_for_run(account_id, settings))
        account = get_account(account_id)
        if account is not None and account.uin:
            creds.setdefault("uin", account.uin)
    except Exception:  # noqa: BLE001 - 凭证解密失败视为未就绪，不影响建议
        return ()
    return tuple(
        (key, all(creds.get(name) for name in required))
        for key, required in _CHANNEL_KEYS.items()
    )


def fetch_advice(
    signal: Signal,
    settings: Settings,
    *,
    account_id: int | None = None,
    timeout: float | None = None,
) -> Advice | None:
    """付费用户取排障建议；任何失败返回 None（UI 静默，不影响领取）。"""
    if signal.error_kind not in _VALID_KINDS:
        return None
    if not settings.license_server_url.strip():
        return None

    key = _cache_key(signal)
    now = dt.datetime.now(dt.UTC)
    with _cache_lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return cached[1]

    paid = _find_paid_account(settings)
    if paid is None:
        return None
    qq, token = paid
    # 渠道就绪状态取调用方指定账号；无指定账号时用调用方传入的信号值，
    # 不再遍历账号表——避免为一次排障多做 DB 查询，也让无 DB 环境（测试）可用。
    channels = _channel_ready(account_id, settings) if account_id else signal.channels

    payload = Signal(
        activity_code=signal.activity_code,
        error_kind=signal.error_kind,
        status=signal.status,
        step_success=signal.step_success,
        step_skipped=signal.step_skipped,
        step_failed=signal.step_failed,
        channels=channels,
    ).to_payload()

    try:
        resp = requests.post(
            f"{settings.license_server_url.rstrip('/')}/api/v1/ai/advice",
            json=payload,
            headers={
                "X-License": token,
                "X-QQ": qq,
                "X-Machine-Id": get_machine_id(),
            },
            timeout=min(timeout or settings.http_timeout, 8.0),
        )
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
        advice = Advice(
            advice_id=str(data["advice_id"]),
            title=str(data["title"]),
            steps=tuple(str(s) for s in data.get("steps", [])),
            reason=str(data.get("reason", "")),
            source=str(data.get("source", "rule")),
        )
    except (ValueError, KeyError, TypeError):
        return None

    with _cache_lock:
        _cache[key] = (now, advice)
    return advice


def clear_cache() -> None:
    """刷新授权/账号后清缓存，避免继续展示旧建议。"""
    with _cache_lock:
        _cache.clear()
