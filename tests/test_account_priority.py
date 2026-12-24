"""配置账号默认选择：大号/主号优先，无主次关系按创建先后顺序。"""

from __future__ import annotations

from typing import Any

from app.accounts import default_config_account_id, sort_accounts_by_priority
from app.models import GameAccount
from app.ui import state
from app.ui.pages import activities_page


def _acc(account_id: int, name: str) -> GameAccount:
    return GameAccount(id=account_id, name=name, uin=f"o{account_id}")


def test_no_hierarchy_uses_creation_order() -> None:
    accounts = [_acc(1, "龙神"), _acc(2, "剑帝"), _acc(3, "奶爸")]
    assert [a.id for a in sort_accounts_by_priority(accounts)] == [1, 2, 3]
    assert default_config_account_id(accounts) == 1


def test_main_account_wins_regardless_of_order() -> None:
    accounts = [_acc(1, "小号"), _acc(2, "大号"), _acc(3, "小号2")]
    assert [a.id for a in sort_accounts_by_priority(accounts)] == [2, 1, 3]
    assert default_config_account_id(accounts) == 2


def test_main_account_synonyms_and_sub_accounts() -> None:
    accounts = [_acc(1, "副号A"), _acc(2, "主力"), _acc(3, "小号B")]
    assert [a.id for a in sort_accounts_by_priority(accounts)] == [2, 1, 3]
    assert default_config_account_id(accounts) == 2


def test_allowed_ids_filter_keeps_priority() -> None:
    accounts = [_acc(1, "小号"), _acc(2, "大号"), _acc(3, "主号")]
    assert default_config_account_id(accounts, allowed_ids=[1, 3]) == 3
    assert default_config_account_id(accounts, allowed_ids=[1]) == 1
    assert default_config_account_id(accounts, allowed_ids=[99]) is None


def test_account_options_follows_priority(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        state, "list_accounts", lambda: [_acc(1, "小号"), _acc(2, "大号")]
    )
    assert list(state.account_options().keys()) == [2, 1]
    assert list(state.account_options(allowed_ids=[1]).keys()) == [1]


def test_open_own_settings_ignores_run_selection_order(monkeypatch: Any) -> None:
    """即使运行账号多选顺序是 [2, 1]，设置弹窗仍默认大号且选项按大号在前。"""
    captured: dict[str, Any] = {}

    def fake_opener(
        account_id: int,
        settings: Any,
        on_saved: Any = None,
        account_options: dict[int, str] | None = None,
    ) -> None:
        captured["account_id"] = account_id
        captured["options"] = account_options

    monkeypatch.setattr(
        activities_page, "list_accounts", lambda: [_acc(1, "小号"), _acc(2, "大号")]
    )
    monkeypatch.setattr(activities_page, "_opener_for", lambda code: fake_opener)

    assert activities_page.open_own_settings(
        "dnf_sword_campaign", None, None, run_account_ids=[2, 1]
    )
    assert captured["account_id"] == 2
    assert list(captured["options"].keys()) == [2, 1]
