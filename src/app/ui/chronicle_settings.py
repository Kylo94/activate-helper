"""编年史活动专属设置弹窗：固定搭档、兑换清单、抽奖开关。

从账号页抽出，供「活动设置」页在选中编年史活动时调用——配置跟着活动走，
而不是散落在账号凭证页的通用按钮里。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog


def open_chronicle_dialog(
    account_id: int,
    settings: Settings,
    on_saved: Callable[[], None] | None = None,
    account_options: dict[int, str] | None = None,
) -> None:
    """打开编年史设置弹窗；保存后可选回调刷新页面。

    ``account_options`` 提供时，弹窗顶部显示账号选择器；切换账号会关闭
    当前弹窗并以新账号重新打开，配置仍按账号独立保存。
    """
    creds = services.list_credential_values(account_id, settings)
    trio_ready = all(creds.get(k) for k in ("helper_userId", "helper_token", "helper_roleId"))

    # 只需要记住勾选项；旧配置里的 count 一律忽略（兑换改为尽量换到受限）。
    saved_codes: set[str] = set()
    try:
        saved_items = json.loads(creds.get("helper_exchange_items", "") or "[]")
        if isinstance(saved_items, list):
            for item in saved_items:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("sLbcode", "")).strip()
                if code:
                    saved_codes.add(code)
    except (ValueError, TypeError):
        pass

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:620px"):
        ui.label("DNF 助手编年史设置").classes("ah-title q-mb-sm")
        if account_options and len(account_options) > 1:
            def switch_account(e: object) -> None:
                new_id = getattr(e, "value", None)
                if new_id is None or int(new_id) == account_id:
                    return
                dlg.close()
                open_chronicle_dialog(int(new_id), settings, on_saved, account_options)

            ui.select(
                account_options, value=account_id, label="配置账号",
                on_change=switch_account,
            ).classes("w-full")
        ui.label(
            "固定搭档、兑换清单与抽奖开关；助手三件套请先到「账号」页导入。"
        ).classes("ah-muted text-caption q-mb-md")
        ui.label(
            "助手三件套：" + ("已配置" if trio_ready else "未配置，请先到「账号」页导入")
        ).classes(
            "ah-badge ah-badge-positive" if trio_ready else "ah-badge ah-badge-warning"
        )

        partner_id = ui.input(
            "固定搭档 userId", value=creds.get("helper_partner_userId", "")
        ).classes("w-full")
        partner_name = ui.input(
            "搭档昵称（可选，仅用于日志）", value=creds.get("helper_partner_name", "")
        ).classes("w-full")

        ui.label("可兑换道具（勾选后尽量兑换到碎片不足或道具售罄，按列表从上到下优先）").classes(
            "ah-muted text-caption q-mt-sm"
        )
        exchange_area = ui.column().classes("w-full ah-scroll-area").style("max-height:260px")
        exchange_rows: list[tuple[str, ui.checkbox]] = []
        with exchange_area:
            spinner = ui.spinner(size="sm")
            loading_label = ui.label("正在读取兑换列表…").classes("ah-muted text-caption")

        def fill_exchange(options: list[Any]) -> None:
            spinner.delete()
            loading_label.delete()
            for opt in options:
                remaining = max(0, opt.limit - opt.used)
                chk = ui.checkbox(
                    f"{opt.name} · {opt.card} 碎片/次 · 剩 {remaining} 次"
                    + (f" · 需 LV{opt.level}" if opt.level else ""),
                    value=opt.code in saved_codes and remaining > 0,
                ).classes("text-caption w-full")
                if remaining <= 0:
                    chk.disable()
                exchange_rows.append((opt.code, chk))
            if not options:
                ui.label("没有可兑换道具（或读取失败），可稍后重试").classes(
                    "ah-muted text-caption"
                )

        async def load_exchange() -> None:
            try:
                options = await run.io_bound(
                    services.fetch_chronicle_exchange_items, account_id, settings
                )
            except Exception as exc:  # noqa: BLE001
                spinner.delete()
                loading_label.set_text(f"读取兑换列表失败：{exc}")
                loading_label.classes("ah-badge ah-badge-warning text-caption")
                return
            fill_exchange(list(options))

        lottery_on = str(creds.get("helper_lottery", "")).strip().lower() in {
            "1", "true", "yes", "on"
        }
        lottery = ui.switch("碎片抽奖", value=lottery_on).classes("q-mt-sm")

        def save_field(key: str, value: str) -> None:
            if value.strip():
                services.set_credential_value(account_id, key, value.strip(), settings)
            else:
                services.clear_credential_value(account_id, key)

        def do_save() -> None:
            normalized: list[dict[str, object]] = []
            for code, chk in exchange_rows:
                if not chk.value:
                    continue
                # 不再存 count，兑换数量由活动执行时按余额/额度最大化。
                normalized.append({"sLbcode": code})

            try:
                save_field("helper_partner_userId", partner_id.value or "")
                save_field("helper_partner_name", partner_name.value or "")
                exchange_json = (
                    json.dumps(normalized, ensure_ascii=False) if normalized else ""
                )
                save_field("helper_exchange_items", exchange_json)
                save_field("helper_lottery", "1" if lottery.value else "")
                ui.notify("编年史设置已保存", type="positive")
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
        ui.timer(0, load_exchange, once=True)
    dlg.open()
