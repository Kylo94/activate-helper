"""荣耀镖局活动专属设置弹窗：组队模式与第三方匹配开关。

配置存账号扩展凭证，执行时由 xinyue_escort 活动读取。
从活动设置页在选中镖局活动时调用，配置跟着活动走。
"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui

from app.config import Settings
from app.ui import services

_TEAM_MODES = {
    "off": "仅个人运镖（默认，不碰队伍）",
    "manual": "手动互组（填队伍 ID，纯官方接口）",
    "auto": "第三方自动匹配（需满勤门槛，服务不受控）",
}


def open_escort_dialog(
    account_id: int,
    settings: Settings,
    on_saved: Callable[[], None] | None = None,
    account_options: dict[int, str] | None = None,
) -> None:
    """打开荣耀镖局设置弹窗；保存后可选回调刷新页面。

    ``account_options`` 提供时弹窗顶部显示账号选择器，切换后按新账号重开。
    """
    creds = services.list_credential_values(account_id, settings)
    tickets_ready = all(creds.get(k) for k in ("xy_openid", "xy_token"))

    with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:620px"):
        ui.label("荣耀镖局设置").classes("ah-title q-mb-sm")
        if account_options and len(account_options) > 1:
            def switch_account(e: object) -> None:
                new_id = getattr(e, "value", None)
                if new_id is None or int(new_id) == account_id:
                    return
                dlg.close()
                open_escort_dialog(int(new_id), settings, on_saved, account_options)

            ui.select(
                account_options, value=account_id, label="配置账号",
                on_change=switch_account,
            ).classes("w-full")
        ui.label(
            "运镖/抽奖不需要抓包密文；只要心悦票据和道聚城绑定角色即可。"
        ).classes("ah-muted text-caption q-mb-md")
        tickets_text = (
            "已配置" if tickets_ready else "未配置，请先到「账号」页完成心悦扫码登录"
        )
        ui.label("心悦票据：" + tickets_text).classes(
            "ah-badge ah-badge-positive" if tickets_ready else "ah-badge ah-badge-warning"
        )

        ui.label("组队模式").classes("ah-section-title q-mt-md")
        mode = ui.select(
            {key: label for key, label in _TEAM_MODES.items()},
            value=creds.get("xy_team_mode", "off") or "off",
            label="组队模式",
        ).classes("w-full")
        ui.label(
            "推荐「手动互组」：一个账号创建队伍后把 ID 填给队友；"
            "「自动匹配」依赖第三方服务器，可能失效，请自行评估。"
        ).classes("ah-muted text-caption q-mb-sm")

        team_code = ui.input(
            "队伍 ID（手动互组时填队友创建的队伍号）",
            value=creds.get("xy_team_code", ""),
        ).classes("w-full")
        team_code.props('clearable')

        match_server = ui.input(
            "第三方匹配服务地址（可选，仅自动匹配模式使用）",
            value=creds.get("xy_match_server", ""),
            placeholder="默认 http://101.43.54.94:8439",
        ).classes("w-full")

        with ui.row().classes("w-full items-center gap-2 q-mt-lg"):
            ui.button("取消", on_click=dlg.close).props("flat")

            def save() -> None:
                try:
                    services.set_credential_value(
                        account_id, "xy_team_mode", str(mode.value), settings
                    )
                    services.set_credential_value(
                        account_id, "xy_team_code", (team_code.value or "").strip(), settings
                    )
                    services.set_credential_value(
                        account_id,
                        "xy_match_server",
                        (match_server.value or "").strip(),
                        settings,
                    )
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败: {exc}", type="negative")
                    return
                ui.notify("荣耀镖局设置已保存", type="positive")
                dlg.close()
                if on_saved:
                    on_saved()

            ui.button("保存", icon="save", on_click=save).props("color=primary")
        dlg.open()
