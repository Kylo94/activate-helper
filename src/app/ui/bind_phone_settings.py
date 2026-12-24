"""绑定手机活动专属设置：百宝库自动兑换道具与次数。

配置按账号存进 activity_extra.* 凭证，JSON 活动在运行时注入变量表；
不自动兑换时清空凭证，由 JSON 里的 safe_int 默认值兜底（显式 -1 关闭）。
"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui

from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog

# 与前端 packConfig.js 的 exchangePackMap2 下标一致：0..6 对应七个兑换按钮。
EXCHANGE_ITEMS: tuple[tuple[int, str, int], ...] = (
    (0, "纯净的增幅书", 4),
    (1, "+7装备增幅券", 4),
    (2, "装备提升礼盒", 2),
    (3, "灵魂武器自选礼盒", 2),
    (4, "华丽的徽章神秘礼盒", 1),
    (5, "王者契约礼包（1天）*3", 1),
    (6, "抗疲劳秘药(1点)", 1),
)
ACTIVITY_URL = "https://dnf.qq.com/cp/a20230817info/"
INDEX_KEY = "activity_extra.bind_phone_exchange_index"
COUNT_KEY = "activity_extra.bind_phone_exchange_count"


def open_bind_phone_dialog(
    account_id: int,
    settings: Settings,
    on_saved: Callable[[], None] | None = None,
    account_options: dict[int, str] | None = None,
) -> None:
    """打开百宝库兑换设置弹窗；保存后可选回调刷新页面。

    ``account_options`` 提供时弹窗顶部显示账号选择器，切换后按新账号重开。
    """
    creds = services.list_credential_values(account_id, settings)
    saved_index = creds.get(INDEX_KEY, "2").strip() or "2"
    try:
        saved_count = max(1, min(6, int(creds.get(COUNT_KEY, "1") or "1")))
    except ValueError:
        saved_count = 1

    options: dict[str, str] = {"-1": "不自动兑换（仅手动前往网页兑换）"}
    options.update(
        {str(index): f"{name}（{req} 积分）" for index, name, req in EXCHANGE_ITEMS}
    )

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:520px"):
        ui.label("绑定手机百宝库兑换设置").classes("ah-title q-mb-sm")
        if account_options and len(account_options) > 1:
            def switch_account(e: object) -> None:
                new_id = getattr(e, "value", None)
                if new_id is None or int(new_id) == account_id:
                    return
                dlg.close()
                open_bind_phone_dialog(int(new_id), settings, on_saved, account_options)

            ui.select(
                account_options, value=account_id, label="配置账号",
                on_change=switch_account,
            ).classes("w-full")
        ui.label(
            "本期百宝库兑换时间：2025/7/1 - 2029/3/31 23:59。"
            "积分不足会自动跳过；奖励通过游戏内邮件发放。"
        ).classes("ah-muted text-caption q-mb-md")
        index_select = ui.select(options, label="自动兑换道具", value=saved_index).classes(
            "w-full"
        )
        count_input = ui.number(
            "最多兑换次数", value=saved_count, min=1, max=6, precision=0
        ).classes("w-full")
        ui.link("打开活动页自行兑换", ACTIVITY_URL, new_tab=True).classes("ah-home-link")

        def do_save() -> None:
            index = str(index_select.value)
            try:
                if index == "-1":
                    services.clear_credential_value(account_id, INDEX_KEY)
                    services.clear_credential_value(account_id, COUNT_KEY)
                else:
                    count = max(1, min(6, int(count_input.value or 1)))
                    services.set_credential_value(account_id, INDEX_KEY, index, settings)
                    services.set_credential_value(account_id, COUNT_KEY, str(count), settings)
                ui.notify("百宝库兑换设置已保存", type="positive")
                dlg.close()
                if on_saved is not None:
                    on_saved()
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"保存失败：{exc}", type="negative")

        with ui.row().classes("w-full justify-end q-mt-md gap-2"):
            ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
            ui.button("保存", icon="save", on_click=do_save).classes("ah-btn").props(
                "color=primary"
            )
    dlg.open()
