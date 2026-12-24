"""活动选择公共组件：账号选择 + 活动勾选 + 全选/全不选。

执行控制页直接使用本组件；活动看板复用 :meth:`ActivityPicker.options` 的数据源，
保证两页的“可用活动/默认勾选”规则一致。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from nicegui import ui

from app.accounts import default_config_account_id
from app.config import Settings
from app.models import GameAccount
from app.ui import services

_STATUS_BADGE = {
    "success": ("成功", "ah-badge-positive"),
    "skipped": ("跳过", "ah-badge-warning"),
    "failed": ("失败", "ah-badge-negative"),
    "running": ("执行中", "ah-badge-info"),
    "blocked": ("未登录", "ah-badge-warning"),
}


@dataclass
class ActivityOption:
    code: str
    name: str
    enabled: bool
    last_status: str = ""


class ActivityPicker:
    """按账号聚合的活动选择器。

    ``multiple=True`` 用于执行控制页多选账号；看板用单选账号展示卡片。
    """

    def __init__(
        self,
        settings: Settings,
        accounts: list[GameAccount],
        *,
        multiple: bool = False,
        on_account_change: Callable[[], None] | None = None,
    ) -> None:
        self.settings = settings
        self.accounts = accounts
        self.multiple = multiple
        self.on_account_change = on_account_change
        default_id = default_config_account_id(accounts)
        self.selected_ids: list[int] = [default_id] if default_id is not None else []
        self.checks: dict[str, ui.checkbox] = {}
        self.names: dict[str, str] = {}
        self.account_select: ui.select | None = None

    def options(self) -> list[ActivityOption]:
        """所有选中账号的活动并集；已归档/禁用/到期活动不返回。"""
        merged: dict[str, ActivityOption] = {}
        for aid in self.selected_ids:
            for card in services.activity_cards(aid, self.settings):
                if card.archived:
                    continue
                prev = merged.get(card.code)
                enabled = (prev.enabled if prev else False) or card.enabled
                merged[card.code] = ActivityOption(
                    card.code, card.name, enabled, card.last_status
                )
        return list(merged.values())

    def checked_codes(self) -> list[str]:
        return [code for code, chk in self.checks.items() if chk.value]

    def set_accounts(self, ids: list[int]) -> None:
        self.selected_ids = ids
        if isinstance(self.account_select, ui.select):
            self.account_select.value = ids if self.multiple else (ids[0] if ids else None)

    def set_checked(self, code: str, value: bool = True) -> None:
        chk = self.checks.get(code)
        if chk is not None:
            chk.set_value(value)

    def set_all(self, value: bool) -> None:
        for chk in self.checks.values():
            chk.set_value(value)

    def _on_account_change(self, event: object) -> None:
        value = getattr(event, "value", None)
        if isinstance(value, (list, tuple, set)):
            self.selected_ids = [int(v) for v in value]
        elif value is None:
            self.selected_ids = []
        else:
            self.selected_ids = [int(value)]
        if self.on_account_change:
            self.on_account_change()

    def render_controls(self, *, show_all_none: bool = True) -> None:
        """在当前行内渲染账号选择；需放在 ``with ui.row()`` 上下文中。"""
        initial_value: list[int] | int | None
        if self.multiple:
            initial_value = self.selected_ids
        else:
            initial_value = self.selected_ids[0] if self.selected_ids else None
        self.account_select = ui.select(
            {a.id: f"#{a.id} {a.name}" for a in self.accounts},
            value=initial_value,
            multiple=self.multiple,
            label="账号（可多选）" if self.multiple else "账号",
            on_change=self._on_account_change,
        ).classes("w-64")
        if show_all_none:
            ui.button("全选", icon="select_all", on_click=lambda: self.set_all(True)).classes(
                "ah-btn"
            ).props("flat size=sm")
            ui.button(
                "全不选", icon="check_box_outline_blank", on_click=lambda: self.set_all(False)
            ).classes("ah-btn").props("flat size=sm")

    def render_into(self, area: ui.element) -> None:
        """在指定容器内渲染紧凑活动勾选列表。"""
        area.clear()
        self.checks.clear()
        self.names.clear()
        options = self.options()
        with area:
            if not options:
                ui.label("所选账号没有可执行的活动（已禁用/到期活动已隐藏）").classes(
                    "ah-muted text-caption q-pa-sm"
                )
                return
            for opt in options:
                self.names[opt.code] = opt.name
                with ui.row().classes("w-full items-center gap-2 q-py-xs"):
                    self.checks[opt.code] = ui.checkbox(
                        opt.name, value=opt.enabled
                    ).classes("text-caption").props("dense")
                    ui.space()
                    badge = _STATUS_BADGE.get(opt.last_status)
                    if badge:
                        ui.label(badge[0]).classes(f"ah-badge {badge[1]}")
