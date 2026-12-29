"""UI 全局状态测试：账号选择的值类型兼容与订阅通知。"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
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


class _FakeClient:
    def __init__(self, client_id: str) -> None:
        self.id = client_id
        self.is_deleted = False
        self.delete_handlers: list[Any] = []
        self.invoked: list[Any] = []

    def on_delete(self, handler: Any) -> None:
        self.delete_handlers.append(handler)

    def safe_invoke(self, listener: Any) -> None:
        self.invoked.append(listener)


@pytest.fixture
def isolated_listeners() -> Any:
    """订阅表按用例隔离，避免单测之间泄漏客户端回调。"""
    saved = dict(state._LISTENERS)
    state._LISTENERS.clear()
    yield state._LISTENERS
    state._LISTENERS.clear()
    state._LISTENERS.update(saved)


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


def test_notify_skips_deleted_clients(
    isolated_listeners: dict[str, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """页面重载后旧 client 残留回调不得收到通知（appid 类误报的 UI 版本）。"""
    a, b = _FakeClient("client-a"), _FakeClient("client-b")
    monkeypatch.setattr(state, "context", SimpleNamespace(client=a))
    state.subscribe(lambda: None)
    monkeypatch.setattr(state, "context", SimpleNamespace(client=b))
    state.subscribe(lambda: None)
    monkeypatch.setattr(state.Client, "instances", {a.id: a, b.id: b})

    state.notify_account_changed()
    assert len(a.invoked) == 1
    assert len(b.invoked) == 1

    b.is_deleted = True
    state.notify_account_changed()
    assert len(a.invoked) == 2
    assert len(b.invoked) == 1
    assert b.id not in isolated_listeners


def test_client_delete_removes_subscription(
    isolated_listeners: dict[str, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _FakeClient("client-gone")
    monkeypatch.setattr(state, "context", SimpleNamespace(client=client))
    state.subscribe(lambda: None)
    assert client.id in isolated_listeners
    for handler in client.delete_handlers:
        handler()
    assert client.id not in isolated_listeners


def test_reset_client_subscriptions_drops_stale_callbacks(
    isolated_listeners: dict[str, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一 client 重建页面时清掉上一轮订阅，防止旧控件被刷新。"""
    client = _FakeClient("client-rebuild")
    monkeypatch.setattr(state, "context", SimpleNamespace(client=client))
    state.subscribe(lambda: None)
    monkeypatch.setattr(state.Client, "instances", {client.id: client})

    state.reset_client_subscriptions()
    state.notify_account_changed()
    assert client.invoked == []
    assert client.id not in isolated_listeners


def test_request_focus_stores_activity_code() -> None:
    """工作台齿轮跳转：记录目标活动 code，供活动设置页 timer 消费。"""
    from app.ui.pages import activities_page

    activities_page.request_focus("dnf_chronicle")
    assert activities_page._FOCUS_REQUEST["code"] == "dnf_chronicle"
    activities_page._FOCUS_REQUEST.clear()


def test_selectable_checked_excludes_archived() -> None:
    """全选 / 勾选记忆不得把归档活动带入批量执行。"""
    from app.ui.pages.dashboard_page import selectable_checked

    selectable = ["dnf_bind_phone", "dnf_bbs_signin"]
    all_values = {
        "dnf_bind_phone": True,
        "dnf_bbs_signin": True,
        "dnf_recall_guide": True,  # 归档活动被全选置真
    }
    assert selectable_checked(selectable, all_values) == selectable
    assert selectable_checked(selectable, {"dnf_recall_guide": True}) == []


def test_activity_drawer_text_shows_counts_only() -> None:
    """活动抽屉折叠时只显示数量结论，不泄漏卡片细节。"""
    from app.ui.pages.dashboard_page import activity_drawer_text

    text = activity_drawer_text(18, 3, 2)
    assert text == "🎴 活动列表（可运行 18 · 已勾选 3 · 已归档 2）"
    assert "详情" not in text and "设置" not in text


def test_run_account_ids_defaults_to_all(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    assert state.run_account_ids() == [1, 2]


def test_run_account_ids_drops_deleted_and_invalid(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(2, "B"), _Account(3, "C")])
    user_storage["run_account_ids"] = [1, "2", "x", 2, 3, 99]
    assert state.run_account_ids() == [2, 3]


def test_run_account_ids_empty_falls_back_to_all(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    user_storage["run_account_ids"] = [99]
    assert state.run_account_ids() == [1, 2]


def test_set_run_account_ids_normalizes_and_notifies(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    notified: list[bool] = []
    monkeypatch.setattr(state, "notify_account_changed", lambda: notified.append(True))
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    state.set_run_account_ids(["2", 1, 2, "x", 99])
    assert user_storage["run_account_ids"] == [2, 1]
    assert notified == [True]


def test_shared_activities_roundtrip(user_storage: _FakeUserStorage) -> None:
    assert state.remembered_activities_shared() == []
    state.remember_activities_shared(["a", "b"])
    assert state.remembered_activities_shared() == ["a", "b"]
    user_storage["helper_ui_activities_shared"] = "not-json"
    assert state.remembered_activities_shared() == []


def test_records_account_filter_defaults_to_all(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    assert state.records_account_filter() is None


def test_records_account_filter_remembers_choice_and_all(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """运行记录页记忆最后一次筛选：账号停留该账号，「全部」停留全部。"""
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    monkeypatch.setattr(state, "notify_account_changed", lambda: None)
    state.set_selected_account_id(1)
    state.set_records_account_filter("2")
    assert user_storage["records_account_filter"] == 2
    assert state.records_account_filter() == 2
    # 全局配置账号切换不影响运行记录页的筛选记忆
    state.set_selected_account_id(1)
    assert state.records_account_filter() == 2
    state.set_records_account_filter(None)
    assert user_storage["records_account_filter"] is None
    assert state.records_account_filter() is None


def test_records_account_filter_drops_deleted_account(
    user_storage: _FakeUserStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "list_accounts", lambda: [_Account(1, "A")])
    user_storage["records_account_filter"] = 9
    assert state.records_account_filter() is None
    user_storage["records_account_filter"] = "bad"
    assert state.records_account_filter() is None


def test_records_page_uses_independent_filter_memory() -> None:
    """运行记录页不得再跟随全局账号 selected_account_id。"""
    from pathlib import Path

    from app.ui.pages import records_page

    src = Path(records_page.__file__).read_text(encoding="utf-8")
    assert "ui_state.records_account_filter()" in src
    assert "ui_state.set_records_account_filter" in src
    assert "selected_account_id" not in src


def test_has_shared_selection_distinguishes_empty_from_never(
    user_storage: _FakeUserStorage,
) -> None:
    """「从未保存」与「主动全不选」必须可区分，否则全不选会被回退成全选。"""
    assert state.has_shared_selection() is False  # 从没保存过
    state.remember_activities_shared([])  # 用户主动全不选
    assert state.has_shared_selection() is True
    assert state.remembered_activities_shared() == []
    state.remember_activities_shared(["a"])
    assert state.has_shared_selection() is True


def test_dashboard_honors_empty_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    """工作台勾选恢复：保存过空清单时不得回退到活动默认启用（全选）。"""
    import inspect

    from app.ui.pages import dashboard_page

    src = inspect.getsource(dashboard_page.render)
    assert "state.has_shared_selection()" in src
    # 勾选（即启用分组）必须以「是否保存过」为条件，而非以 remembered 列表真假为条件
    assert "(c.code in remembered) if has_selection else c.enabled" in src
    assert "if remembered else card.enabled" not in src


def test_notify_relay_submitted_respects_nicegui_safe_invoke_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """safe_invoke 会给「单形参回调」传 client；零参包装后仍需正确收到账号 id。"""
    import inspect

    class _StrictClient:
        is_deleted = False
        request = None

        def safe_invoke(self, func: Any) -> None:
            if len(inspect.signature(func).parameters) == 1:
                func(self)
            else:
                func()

    received: list[int] = []
    monkeypatch.setattr(state, "_UI_LOOP", None)
    monkeypatch.setattr(state.Client, "instances", {"cid": _StrictClient()})
    monkeypatch.setattr(state, "_RELAY_LISTENERS", {"cid": [received.append]})
    state.notify_relay_submitted(7)
    assert received == [7]
