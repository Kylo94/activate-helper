"""桌面授权视图的纯逻辑（不依赖 tkinter / NiceGUI，便于测试与复用）。

授权语义：license 管「拉取权」不管「使用权」——过期只影响拉新活动，
已下载的活动可用到活动结束。激活模型：激活码直接绑定当前机器码，
不依赖/不校验本地账号 QQ；一码最多激活 2 台机器、无兑换截止期。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.machine_id import get_machine_id

if TYPE_CHECKING:
    from app.config import Settings

__all__ = [
    "LicenseViewState",
    "format_expiry",
    "format_remaining",
    "license_state",
    "submit_activation",
]


@dataclass(frozen=True)
class LicenseViewState:
    """一次授权查询的展示结果。"""

    account_id: int | None
    qq: str
    valid: bool
    status_text: str
    hint_text: str
    expires_at: str = ""
    remaining_text: str = ""


def format_expiry(expires_at: str, timezone: str) -> str:
    """把 ISO UTC 到期时间转成用户时区的 ``YYYY-MM-DD HH:MM``。"""
    try:
        exp = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    try:
        from app.core.timeutil import resolve_tz

        return exp.astimezone(resolve_tz(timezone)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return exp.astimezone().strftime("%Y-%m-%d %H:%M")


def format_remaining(expires_at: str, remaining_text: str) -> str:
    """剩余超过一年时改按「约 N 年」显示，避免「剩余 36496 天」这种读数。"""
    try:
        exp = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return remaining_text
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    days = (exp - dt.datetime.now(dt.UTC)).days
    if days > 365:
        return f"约 {days / 365:.1f} 年"
    return remaining_text


def _failure_status(settings: Settings, machine_id: str) -> str:
    """无有效授权时尽量给出更具体的原因（如机器码不一致/已过期）。"""
    from app import license as license_mod

    status = license_mod.machine_license_status(settings, machine_id=machine_id)
    if status.valid or status.reason not in ("", "未激活"):
        return status.reason or "未激活"
    for qq in license_mod.candidate_license_keys():
        if qq == license_mod.MACHINE_LICENSE_KEY:
            continue
        other = license_mod.license_status(qq, settings, machine_id=machine_id)
        if not other.valid and other.reason and other.reason != "未激活":
            return other.reason
    return status.reason or "未激活"


def license_state(settings: Settings) -> LicenseViewState:
    """查询本机授权状态并生成可直接展示的文案（不依赖账号 QQ）。"""
    from app import license as license_mod

    mid = get_machine_id()
    active = license_mod.resolve_active_license(settings, machine_id=mid)
    if active is not None:
        qq, _token, status = active
        expires = format_expiry(status.expires_at, settings.timezone)
        remaining = format_remaining(status.expires_at, status.remaining_text)
        return LicenseViewState(
            account_id=None,
            qq=qq,
            valid=True,
            status_text=f"✅ 已授权 · 到期 {expires}（剩余 {remaining}）",
            hint_text="可拉取新活动；到期后已下载活动仍可用到活动结束。",
            expires_at=status.expires_at,
            remaining_text=status.remaining_text,
        )
    reason = _failure_status(settings, mid)
    if reason == "未激活":
        hint = (
            "输入激活码后点「激活」即可（无需选择账号或填写 QQ），"
            "服务端会记录并绑定当前机器码。一码最多可用于 2 台机器、无兑换截止期；"
            "同一码重复激活叠加剩余时长，换码覆盖当前授权。"
        )
    else:
        hint = "当前授权无效，请输入有效激活码重新激活（无需选择账号或填写 QQ）。"
    return LicenseViewState(
        account_id=None,
        qq="",
        valid=False,
        status_text=f"未授权：{reason}",
        hint_text=hint,
    )


def submit_activation(code: str, settings: Settings) -> tuple[bool, str]:
    """提交激活并落库（只提交激活码 + 机器码，不校验本地 QQ），返回 (是否成功, 提示)。"""
    from app import license as license_mod

    result = license_mod.activate(
        code.strip(),
        license_mod.MACHINE_LICENSE_KEY,
        settings,
        machine_id=get_machine_id(),
    )
    if result.valid:
        return True, "激活成功，本机授权已保存"
    return False, result.reason or "激活失败"
