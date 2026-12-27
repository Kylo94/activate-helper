"""真机测试账号保护：真机测试只允许使用小号，禁止大号/主号。

大号（默认名单里的「龙神」，或名称含大号/主号/主力/主账号）不能用于
``activity_record_page`` / ``activity_run`` 的任何真机测试（含只读试跑），
避免开发阶段的重复试跑、写操作把主号资源或状态弄乱。环境变量
``DNF_MCP_FORBIDDEN_TEST_ACCOUNTS`` 可覆盖默认名单（逗号分隔）。
"""

from __future__ import annotations

import os
from typing import Any

_MAIN_NAME_WORDS = ("大号", "主号", "主力", "主账号")
_SUB_NAME_WORDS = ("小号", "副号", "副账号", "马甲")
_DEFAULT_FORBIDDEN_NAMES = ("龙神",)


def forbidden_test_names() -> set[str]:
    raw = os.environ.get("DNF_MCP_FORBIDDEN_TEST_ACCOUNTS", "")
    items = {part.strip() for part in raw.split(",") if part.strip()}
    return items or set(_DEFAULT_FORBIDDEN_NAMES)


def is_real_test_forbidden(account: Any, forbidden_names: set[str] | None = None) -> bool:
    """该账号是否禁止用于真机测试（大号/主号或配置的禁用名单）。"""
    name = str(getattr(account, "name", "") or "").strip()
    forbidden = (
        forbidden_names if forbidden_names is not None else forbidden_test_names()
    )
    if name in forbidden:
        return True
    return any(word in name for word in _MAIN_NAME_WORDS)


def real_test_block_reason(account: Any) -> str:
    """被禁止时返回可读原因；允许时返回空串。"""
    if not is_real_test_forbidden(account):
        return ""
    name = str(getattr(account, "name", "") or "").strip()
    return (
        f"真机测试只能使用小号，禁止使用大号「{name}」；"
        "请改用小号账号（不传 account_id 时自动选择小号）"
    )


def resolve_real_test_account(
    accounts: list[Any], requested_id: int = 0
) -> tuple[Any | None, str]:
    """选出可用于真机测试的账号，返回 ``(account, error)``。

    ``requested_id=0`` 自动选择：优先名称含小号/副号的账号，否则第一个非大号。
    """
    pool = list(accounts or [])
    if requested_id:
        account = next(
            (item for item in pool if int(getattr(item, "id", 0) or 0) == int(requested_id)),
            None,
        )
        if account is None:
            return None, f"账号 {requested_id} 不存在"
        reason = real_test_block_reason(account)
        if reason:
            return None, reason
        return account, ""
    candidates = [item for item in pool if not is_real_test_forbidden(item)]
    if not candidates:
        return None, "没有可用于真机测试的小号账号，请先添加小号后再试"
    preferred = next(
        (
            item
            for item in candidates
            if any(
                word in str(getattr(item, "name", "") or "")
                for word in _SUB_NAME_WORDS
            )
        ),
        candidates[0],
    )
    return preferred, ""
