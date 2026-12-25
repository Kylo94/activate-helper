"""桌面授权视图的纯逻辑（不依赖 tkinter / NiceGUI，便于测试与复用）。

授权语义：license 管「拉取权」不管「使用权」——过期只影响拉新活动，
已下载的活动可用到活动结束。授权模型 v2：一码最多激活 2 台机器、
QQ 数不限、无兑换截止期。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.accounts import get_account, list_accounts, sort_accounts_by_priority
from app.core.timeutil import resolve_tz
from app.machine_id import get_machine_id

if TYPE_CHECKING:
    from app.config import Settings
    from app.models import GameAccount

__all__ = [
    "LicenseViewState",
    "account_options",
    "account_qq",
    "format_expiry",
    "format_remaining",
    "license_state",
    "pick_default_account",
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


def account_qq(account: GameAccount | None) -> str:
    """账号 uin → 可激活的 QQ；空/纯前缀/全 0 一律返回空串。

    不能用 ``qq_plain`` 的结果直接判定：它对空串会兜底成 ``"0"``，
    拿去激活会被服务端判「QQ 号格式不正确」。这里先自己判干净再归一化。
    """
    if account is None:
        return ""
    cleaned = (account.uin or "").strip().lstrip("oOdD").lstrip("0")
    return cleaned


def format_expiry(expires_at: str, timezone: str) -> str:
    """把 ISO UTC 到期时间转成用户时区的 ``YYYY-MM-DD HH:MM``。"""
    try:
        exp = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    try:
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


def account_options(accounts: list[GameAccount]) -> dict[int, str]:
    """账号下拉选项：可读名称 + QQ 或「未填 QQ」提示。"""
    from app.http.tencent import qq_plain

    return {
        a.id: f"#{a.id} {a.name}"
        + (f"（QQ {qq_plain(a.uin)}）" if account_qq(a) else "（未填 QQ）")
        for a in accounts
    }


def pick_default_account(settings: Settings) -> int | None:
    """默认选中「有 QQ 且已授权」的账号，让已有授权立刻可见。

    同级按「大号优先、否则创建顺序」排序；没有已授权账号时退到第一个
    有 QQ 的账号；全都没 QQ 才退到第一个账号。
    """
    from app.license import license_status

    accounts = sort_accounts_by_priority(list_accounts())
    if not accounts:
        return None
    mid = get_machine_id()
    with_qq = [(a, account_qq(a)) for a in accounts]
    for account, qq in with_qq:
        if qq and license_status(qq, settings, machine_id=mid).valid:
            return account.id
    for account, qq in with_qq:
        if qq:
            return account.id
    return accounts[0].id


def license_state(settings: Settings, account_id: int | None) -> LicenseViewState:
    """查询某账号的授权状态并生成可直接展示的文案。"""
    from app.license import license_status

    account = get_account(account_id) if account_id else None
    qq = account_qq(account)
    if not qq:
        if account_id is None:
            return LicenseViewState(
                account_id=None,
                qq="",
                valid=False,
                status_text="请先到 Web「账号」页添加账号",
                hint_text="添加账号并扫码登录后，回到启动器「授权」页即可激活。",
            )
        return LicenseViewState(
            account_id=account_id,
            qq="",
            valid=False,
            status_text="该账号未填写 QQ 号，无法查询授权",
            hint_text="请到 Web「账号」页为该账号补录 QQ 号或重新扫码登录，再回来激活。",
        )

    status = license_status(qq, settings, machine_id=get_machine_id())
    if status.valid:
        expires = format_expiry(status.expires_at, settings.timezone)
        remaining = format_remaining(status.expires_at, status.remaining_text)
        return LicenseViewState(
            account_id=account_id,
            qq=qq,
            valid=True,
            status_text=f"✅ 已授权 · 到期 {expires}（剩余 {remaining}）",
            hint_text="可拉取新活动；到期后已下载活动仍可用到活动结束。",
            expires_at=status.expires_at,
            remaining_text=status.remaining_text,
        )
    return LicenseViewState(
        account_id=account_id,
        qq=qq,
        valid=False,
        status_text=f"未授权：{status.reason}",
        hint_text=(
            "输入激活码后点「激活」；一码最多可用于 2 台机器、QQ 数不限、无兑换截止期。"
            "已激活的 QQ 用同一张码续期会叠加剩余时长，换用其他码会覆盖当前授权。"
        ),
    )


def submit_activation(code: str, qq: str, settings: Settings) -> tuple[bool, str]:
    """提交激活并落库，返回 (是否成功, 提示文案)。"""
    from app.license import activate

    result = activate(code.strip(), qq, settings, machine_id=get_machine_id())
    if result.valid:
        return True, "激活成功，授权已保存"
    return False, result.reason or "激活失败"
