"""编年史本地双账号搭档互绑。

编年史「绑定固定搭档」接口 ``bindUserPartner`` 需要对方的助手 ``helper_userId``。
本机已有多个账号时，可直接把两两账号互填为彼此搭档，不必手动复制 userId；
奇数个账号中最后一个不改动（保留用户原有设置）。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.accounts import (
    clear_credential,
    list_accounts,
    list_credentials,
    set_credential,
)
from app.config import Settings

HELPER_USER_KEY = "helper_userId"
PARTNER_CRED_KEY = "activity_extra.partner_user_id"


@dataclass(frozen=True)
class PartnerStatus:
    """单个账号的编年搭档状态。"""

    account_id: int
    name: str
    helper_user_id: str
    partner_user_id: str
    partner_account_id: int | None


def chronicle_partner_status(settings: Settings) -> list[PartnerStatus]:
    """读取本机所有账号的助手 userId 与当前搭档配置。"""
    accounts = list_accounts()
    creds = {
        account.id: list_credentials(account.id, settings) for account in accounts
    }
    user_ids = {
        account.id: str(creds[account.id].get(HELPER_USER_KEY) or "").strip()
        for account in accounts
    }
    by_helper_id = {
        uid: account.id
        for account in accounts
        if (uid := user_ids[account.id])
    }
    result: list[PartnerStatus] = []
    for account in accounts:
        partner_id = str(creds[account.id].get(PARTNER_CRED_KEY) or "").strip()
        result.append(
            PartnerStatus(
                account_id=account.id,
                name=account.name,
                helper_user_id=user_ids[account.id],
                partner_user_id=partner_id,
                partner_account_id=by_helper_id.get(partner_id),
            )
        )
    return result


def suggest_partner_pairs(settings: Settings) -> list[tuple[int, int]]:
    """按账号顺序把具备 helper_userId 的账号两两配对。"""
    eligible = [
        item.account_id
        for item in chronicle_partner_status(settings)
        if item.helper_user_id
    ]
    return [
        (eligible[index], eligible[index + 1])
        for index in range(0, len(eligible) - 1, 2)
    ]


def bind_local_partners(
    settings: Settings, *, apply: bool = False
) -> tuple[list[tuple[int, int]], int]:
    """互绑本机两两账号；``apply=False`` 时只预览不写入。

    返回 ``(配对列表, 实际写入条数)``。配对中若某账号已有相同搭档则不重复写。
    """
    pairs = suggest_partner_pairs(settings)
    if not apply or not pairs:
        return pairs, 0
    status = {item.account_id: item for item in chronicle_partner_status(settings)}
    written = 0
    for left_id, right_id in pairs:
        left, right = status[left_id], status[right_id]
        if left.partner_user_id != right.helper_user_id:
            set_credential(left_id, PARTNER_CRED_KEY, right.helper_user_id, settings)
            written += 1
        if right.partner_user_id != left.helper_user_id:
            set_credential(right_id, PARTNER_CRED_KEY, left.helper_user_id, settings)
            written += 1
    return pairs, written


def clear_partner_binding(account_id: int) -> bool:
    """清除某账号的固定搭档设置。"""
    return clear_credential(account_id, PARTNER_CRED_KEY)
