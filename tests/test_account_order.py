"""账号展示顺序（拖拽排序）持久化与工作台排序测试。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app import accounts
from app.ui import navigation


@dataclass
class _Acc:
    id: int
    name: str


def test_save_load_and_order_accounts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    pool = [_Acc(1, "一"), _Acc(2, "二"), _Acc(3, "三")]
    assert accounts.order_accounts(pool) == pool  # 无记录时保持原顺序

    saved = accounts.save_account_order([3, 1, 3, -2, "x", 999])
    assert saved == [3, 1, 999]  # 去重、过滤非法值
    assert accounts.load_account_order() == [3, 1, 999]
    # 已删除的 999 被忽略，未记录的新账号 2 排在已记录账号之后
    assert [a.id for a in accounts.order_accounts(pool)] == [3, 1, 2]
    assert (tmp_path / accounts.ACCOUNT_ORDER_FILENAME).is_file()


def test_corrupted_order_file_falls_back(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    (tmp_path / accounts.ACCOUNT_ORDER_FILENAME).write_text("{not-json", encoding="utf-8")
    assert accounts.load_account_order() == []
    pool = [_Acc(1, "一"), _Acc(2, "二")]
    assert accounts.order_accounts(pool) == pool


def test_navigation_go_uses_tab_name_not_tab_object(monkeypatch) -> None:
    """go() 必须把页签 name 传给 tabs.set_value，否则「去处理」点了不跳转。"""
    from app.ui import navigation as nav

    calls: list[object] = []

    class _Tabs:
        def set_value(self, value: object) -> None:
            calls.append(value)

    class _Tab:
        _props = {"name": "账号"}

    monkeypatch.setattr(nav, "_tabs", _Tabs())
    monkeypatch.setattr(nav, "_tab_values", {"accounts": _Tab()})
    navigation.go("accounts")
    assert calls == ["账号"]
    navigation.go("unknown")
    assert calls == ["账号"]
