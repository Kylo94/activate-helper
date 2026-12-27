"""首次使用引导：同意须知后无账号时只展示「添加账号」（仅填备注称呼）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.ui.pages import onboarding_page


class _FakeUserStorage(dict[str, Any]):
    pass


@pytest.fixture
def user_storage(monkeypatch: pytest.MonkeyPatch) -> _FakeUserStorage:
    storage = _FakeUserStorage()
    fake_app = SimpleNamespace(storage=SimpleNamespace(user=storage))
    monkeypatch.setattr(onboarding_page, "app", fake_app)
    return storage


def test_onboarding_hint_only_requires_remark() -> None:
    """引导文案明确：只需备注称呼，QQ 号 / Cookie 等下一步扫码自动写入。"""
    hint = onboarding_page.ONBOARDING_HINT
    assert "备注称呼" in hint
    assert "QQ 号" in hint
    assert "扫码" in hint


def test_needs_onboarding_depends_on_account_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(onboarding_page, "list_accounts", lambda: [])
    assert onboarding_page.needs_onboarding() is True
    monkeypatch.setattr(onboarding_page, "list_accounts", lambda: [SimpleNamespace(id=1)])
    assert onboarding_page.needs_onboarding() is False


def test_mark_and_consume_pending_tab_is_one_shot(user_storage: _FakeUserStorage) -> None:
    assert onboarding_page.consume_pending_tab() is None
    onboarding_page.mark_accounts_tab()
    assert user_storage["onboarding_pending_tab"] == "accounts"
    assert onboarding_page.consume_pending_tab() == "accounts"
    assert onboarding_page.consume_pending_tab() is None
    assert "onboarding_pending_tab" not in user_storage


def test_mark_and_consume_welcome_name_is_one_shot(user_storage: _FakeUserStorage) -> None:
    assert onboarding_page.consume_welcome_name() is None
    onboarding_page.mark_welcome_name("大号")
    assert onboarding_page.consume_welcome_name() == "大号"
    assert onboarding_page.consume_welcome_name() is None


def test_create_first_account_only_needs_name(
    monkeypatch: pytest.MonkeyPatch, user_storage: _FakeUserStorage
) -> None:
    """首次创建只接收备注称呼，并记录跳账号页与扫码引导标记。"""
    calls: list[str] = []
    selected: list[int] = []
    monkeypatch.setattr(
        onboarding_page.services,
        "create_empty_account",
        lambda name, settings: (calls.append(name), 7)[1],
    )
    monkeypatch.setattr(
        onboarding_page.state,
        "set_selected_account_id",
        lambda aid: selected.append(aid),
    )

    aid = onboarding_page.create_first_account("  大号  ", SimpleNamespace())
    assert aid == 7
    assert calls == ["大号"]
    assert selected == [7]
    assert user_storage["onboarding_pending_tab"] == "accounts"
    assert user_storage["onboarding_welcome_name"] == "大号"


def test_create_first_account_rejects_empty_name() -> None:
    with pytest.raises(ValueError, match="备注称呼"):
        onboarding_page.create_first_account("   ", SimpleNamespace())


def test_onboarding_page_only_renders_name_field() -> None:
    """首次页面只展示一个「账号备注」输入框，不要求 QQ 号 / Cookie。"""
    src = Path(onboarding_page.__file__).read_text(encoding="utf-8")
    assert src.count("ui.input(") == 1
    assert 'ui.input("账号备注"' in src
    assert "QQ 号" in src  # 只在说明文案中提及无需填写
    assert 'ui.input("QQ' not in src
    assert "Cookie" in src
    assert "ui.tabs(" not in src
    assert "ui.tab_panels(" not in src


def test_accounts_page_add_dialog_only_has_remark_field() -> None:
    """账号页「添加账号」弹窗同样只需备注称呼，不再有 QQ 号 / Cookie 输入框。"""
    src = (
        Path(__file__).parents[1] / "src/app/ui/pages/accounts_page.py"
    ).read_text(encoding="utf-8")
    start = src.index("def open_add_dialog")
    end = src.index("def open_login_guide_dialog")
    block = src[start:end]
    assert block.count("ui.input(") == 1
    assert 'ui.input("账号备注"' in block
    assert 'ui.input("QQ' not in block
    assert 'ui.input("Cookie' not in block


def test_app_gates_usage_notice_then_onboarding() -> None:
    """首页顺序：未同意须知 → 须知门槛；没有任何账号 → 只渲染添加账号页。"""
    src = (
        Path(__file__).parents[1] / "src/app/ui/app.py"
    ).read_text(encoding="utf-8")
    assert "usage_notice.has_agreed()" in src
    assert "usage_notice.render_gate(on_accepted=" in src
    assert "onboarding_page.needs_onboarding()" in src
    assert "onboarding_page.render(settings)" in src
    # 同意须知后重新加载进入首次建号页
    assert "ui.navigate.reload()" in src
    # 首次建号后默认落到账号页签
    assert "consume_pending_tab" in src
    assert 'initial_tab == "accounts"' in src


def test_accounts_page_consumes_onboarding_without_three_code_guide() -> None:
    """首次建号后账号页只给简短提示；不再有「扫三个码」独立引导条。"""
    src = (
        Path(__file__).parents[1] / "src/app/ui/pages/accounts_page.py"
    ).read_text(encoding="utf-8")
    assert "onboarding_page.consume_welcome_name()" in src
    assert "QQ 主态" in src and "道聚城" in src and "助手" in src
    assert "refresh_guide" not in src
    assert "扫三个码" not in src
    assert "接下来按顺序扫码" not in src
    # 首次引导页文案也不再承诺固定扫码顺序
    onboarding_src = Path(onboarding_page.__file__).read_text(encoding="utf-8")
    assert "按账号页引导扫码" not in onboarding_src
