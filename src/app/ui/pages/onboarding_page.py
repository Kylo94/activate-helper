"""首次使用引导：同意须知后还没有账号时，只展示「添加账号」。

用户要求：

- 第一次使用的流程是：弹出用户须知 → 关闭后若还没有账号，页面只展示
  添加账号页 → 提交后自动跳到账号页并引导扫码。
- 添加账号只需填写账号的备注称呼；QQ 号、Cookie 等都不要在此时要求填写，
  登录态在下一步扫码时自动写入。

本模块不依赖业务页面，只负责首次建号与跨刷新的一次性标记。
"""

from __future__ import annotations

from nicegui import app, ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import services, state

__all__ = [
    "ONBOARDING_HINT",
    "consume_pending_tab",
    "consume_welcome_name",
    "create_first_account",
    "mark_accounts_tab",
    "mark_welcome_name",
    "needs_onboarding",
    "render",
]

ONBOARDING_HINT = (
    "只需填写账号的备注称呼（如：大号、小号），"
    "QQ 号、Cookie 等登录信息在下一步扫码时自动写入，无需现在填写。"
)

_PENDING_TAB_KEY = "onboarding_pending_tab"
_WELCOME_NAME_KEY = "onboarding_welcome_name"


def mark_accounts_tab() -> None:
    """记录「重新加载后直接进入账号页」的一次性标记。"""
    app.storage.user[_PENDING_TAB_KEY] = "accounts"


def consume_pending_tab() -> str | None:
    """读取并清除一次性跳转标记（用于首次建号后自动打开账号页）。"""
    value = app.storage.user.get(_PENDING_TAB_KEY)
    if value is None:
        return None
    try:
        del app.storage.user[_PENDING_TAB_KEY]
    except (KeyError, TypeError):
        pass
    text = str(value or "").strip()
    return text or None


def mark_welcome_name(name: str) -> None:
    """记录刚创建的账号称呼，账号页会展示一条扫码引导横幅。"""
    app.storage.user[_WELCOME_NAME_KEY] = name


def consume_welcome_name() -> str | None:
    """读取并清除刚创建账号的欢迎引导信息。"""
    value = app.storage.user.get(_WELCOME_NAME_KEY)
    if value is None:
        return None
    try:
        del app.storage.user[_WELCOME_NAME_KEY]
    except (KeyError, TypeError):
        pass
    text = str(value or "").strip()
    return text or None


def needs_onboarding() -> bool:
    """是否应展示首次添加账号页（当前没有任何账号）。"""
    return not list_accounts()


def create_first_account(name: str, settings: Settings) -> int:
    """首次引导创建账号：只接收备注称呼，返回新账号 id。"""
    account_name = (name or "").strip()
    if not account_name:
        raise ValueError("请填写账号备注称呼")
    aid = services.create_empty_account(account_name, settings)
    state.set_selected_account_id(aid)
    mark_accounts_tab()
    mark_welcome_name(account_name)
    return aid


def render(settings: Settings) -> None:
    """渲染只包含「添加账号」的首次使用页面（不展示页签与其他业务内容）。"""
    with ui.column().classes("w-full items-center justify-center").style(
        "min-height:100vh; padding:24px 16px"
    ):
        with ui.column().classes("items-center q-mb-lg gap-1"):
            ui.icon("auto_awesome", size="44px", color="primary")
            ui.label("DNF 蚊子腿助手").classes("ah-title")
            ui.label("首次使用 · 先给账号起个备注称呼").classes("ah-muted text-caption")

        with ui.card().classes("ah-card q-pa-lg").style("width:440px; max-width:100%"):
            ui.label("添加账号").classes("ah-title q-mb-xs")
            ui.label(ONBOARDING_HINT).classes("ah-muted text-caption q-mb-md")
            name_input = (
                ui.input("账号备注", placeholder="如：大号")
                .classes("w-full")
                .props("autofocus")
            )
            error_label = ui.label("").classes("text-negative text-caption q-mt-xs")
            error_label.set_visibility(False)

            def submit() -> None:
                raw = (name_input.value or "").strip()
                if not raw:
                    error_label.text = "请填写账号备注称呼"
                    error_label.set_visibility(True)
                    return
                try:
                    create_first_account(raw, settings)
                except Exception as exc:  # noqa: BLE001 - 重名/落库失败给出可读原因
                    error_label.text = f"创建失败：{exc}"
                    error_label.set_visibility(True)
                    return
                error_label.set_visibility(False)
                ui.notify(
                    f"账号「{raw}」已创建，接下来按账号页引导扫码即可",
                    type="positive",
                )
                # 重新加载后进入主页面，一次性标记会让它直接停在「账号」页签并展示扫码引导。
                ui.navigate.reload()

            with ui.row().classes("w-full justify-end q-mt-md"):
                ui.button("创建并继续", icon="arrow_forward", on_click=submit).classes(
                    "ah-btn"
                ).props("color=primary")
