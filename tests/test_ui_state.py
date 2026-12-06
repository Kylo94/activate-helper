"""UI 全局状态测试：账号选择的值类型兼容与订阅通知。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from app.ui import state


@dataclass
class _Account:
    id: int
    name: str


class _FakeUserStorage(dict[str, Any]):
    pass


class _FakeStorage:
    def __init__(self) -> None:
        self.user = _FakeUserStorage()


class _FakeApp:
    def __init__(self) -> None:
        self.storage = _FakeStorage()


@pytest.fixture
def user_storage(monkeypatch: pytest.MonkeyPatch) -> _FakeUserStorage:
    fake_app = _FakeApp()
    monkeypatch.setattr(state, "app", fake_app)
    return fake_app.storage.user


def test_selected_account_id_accepts_int(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    user_storage["selected_account_id"] = 2
    assert state.selected_account_id() == 2


def test_selected_account_id_accepts_numeric_string(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NiceGUI select 回传字符串 key 时仍能识别选中账号。"""
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    user_storage["selected_account_id"] = "2"
    assert state.selected_account_id() == 2


def test_selected_account_id_invalid_falls_back(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(7, "X")])
    user_storage["selected_account_id"] = "not-a-number"
    assert state.selected_account_id() == 7


def test_selected_account_id_missing_account_falls_back(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(7, "X"), _Account(8, "Y")])
    user_storage["selected_account_id"] = "999"
    assert state.selected_account_id() == 7


def test_selected_account_id_no_accounts(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [])
    user_storage["selected_account_id"] = "1"
    assert state.selected_account_id() is None


def test_set_selected_account_id_normalizes_string_and_notifies(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    notified: list[bool] = []
    monkeypatch.setattr(state, "notify_account_changed", lambda: notified.append(True))
    state.set_selected_account_id("3")
    assert user_storage["selected_account_id"] == 3
    assert notified == [True]


def test_set_selected_account_id_invalid_becomes_none(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "notify_account_changed", lambda: None)
    state.set_selected_account_id("bad")
    assert user_storage["selected_account_id"] is None


def test_request_focus_stores_activity_code() -> None:
    """工作台齿轮跳转：记录目标活动 code，供活动设置页 timer 消费。"""
    from app.ui.pages import activities_page

    activities_page.request_focus("dnf_chronicle")
    assert activities_page._FOCUS_REQUEST["code"] == "dnf_chronicle"
    activities_page._FOCUS_REQUEST.clear()


def test_selectable_checked_excludes_archived() -> None:
    """全选 / 勾选记忆不得把归档活动带入批量执行。"""
    from app.ui.pages.dashboard_page import selectable_checked

    selectable = ["dnf_luodiye", "dnf_bbs_signin"]
    all_values = {
        "dnf_luodiye": True,
        "dnf_bbs_signin": True,
        "dnf_lucky_coin": True,  # 归档活动被全选置真
    }
    assert selectable_checked(selectable, all_values) == selectable
    assert selectable_checked(selectable, {"dnf_lucky_coin": True}) == []
