"""Web UI「管理内核」页面：系统浏览器切换 + 独立内核下载与切换。

下载由 ``app.browser_kernel.MANAGER`` 在后台线程执行并写入共享状态文件，
关闭本弹窗（页面）不会中断下载；重新打开即可继续看到进度、速度与结果。
"""

from __future__ import annotations

from typing import Any

from nicegui import context, ui

from app import browser_kernel
from app.config import Settings
from app.ui.dialogs import root_dialog

_DIALOGS: dict[str, ui.dialog] = {}
_REFRESH: dict[str, Any] = {}
_SIGNATURES: dict[str, tuple[Any, ...]] = {}


def _select(key: str, label: str) -> None:
    try:
        browser_kernel.set_selected_key(key)
    except ValueError as exc:
        ui.notify(str(exc), type="warning")
        return
    ui.notify(f"已切换到 {label}", type="positive")
    _REFRESH.get(context.client.id, lambda: None)()


def _start_bundled() -> None:
    if not browser_kernel.start_download(browser_kernel.BUNDLED_KEY):
        ui.notify("已有下载任务进行中，请稍候", type="info")
        return
    ui.notify("已开始后台下载独立内核，关闭本页不会中断", type="info")
    _REFRESH.get(context.client.id, lambda: None)()


def _start_driver() -> None:
    if not browser_kernel.start_download(browser_kernel.DRIVER_TARGET):
        ui.notify("已有下载任务进行中，请稍候", type="info")
        return
    ui.notify("已开始后台安装 Playwright 驱动，关闭本页不会中断", type="info")
    _REFRESH.get(context.client.id, lambda: None)()


def open_kernel_dialog(settings: Settings | None = None) -> None:
    """打开「管理内核」独立页面（同客户端复用，不随局部刷新销毁）。"""
    client_id = context.client.id
    dlg = _DIALOGS.get(client_id)
    if dlg is not None:
        dlg.open()
        _REFRESH[client_id]()
        return

    with (
        root_dialog() as dlg,
        ui.card().classes("ah-card q-pa-lg").style("min-width:min(620px, 92vw); max-width:680px"),
    ):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            with ui.row().classes("items-center gap-2"):
                ui.icon("dns", size="26px").classes("text-primary")
                ui.label("管理内核").classes("ah-title")
            ui.button(icon="close", on_click=dlg.close).props("flat dense round")
        ui.label(
            "在系统已安装浏览器之间自由切换；独立内核需下载成功后才能切换。"
            "关闭本页不会中断下载，重新打开可继续查看进度。"
        ).classes("ah-muted text-caption")

        with (
            ui.column()
            .classes("w-full gap-3")
            .style("max-height:64vh; overflow-y:auto; padding-right:4px")
        ):
            ui.label("已安装内核").classes("ah-section-title q-mt-sm")
            installed_area = ui.column().classes("w-full gap-2")

            ui.separator()
            ui.label("独立内核（Playwright Chromium）").classes("ah-section-title q-mt-sm")
            bundled_area = ui.column().classes("w-full gap-2")

    def render() -> None:
        if not dlg.value:
            return
        kernels = browser_kernel.list_kernels()
        selected = browser_kernel.get_selected_key()
        state = browser_kernel.download_state()
        driver_ready = any(opt.driver_ready for opt in kernels)
        sig = (
            tuple((o.key, o.installed, o.driver_ready) for o in kernels),
            selected,
            state.stage,
            state.target,
            state.percent if state.active else None,
            state.text if state.active else "",
            state.source if state.active else "",
            state.speed_text if state.active else "",
            state.error,
        )
        if _SIGNATURES.get(client_id) == sig:
            return
        _SIGNATURES[client_id] = sig

        installed_area.clear()
        systems = [opt for opt in kernels if opt.kind == "system"]
        if not systems:
            with installed_area:
                ui.label("未检测到系统已安装浏览器，可下载下方独立内核使用").classes(
                    "ah-muted text-caption"
                )
        else:
            for opt in systems:
                with installed_area:
                    with (
                        ui.row()
                        .classes(
                            "w-full items-center justify-between gap-2 q-pa-sm rounded-borders"
                        )
                        .style("border:1px solid var(--ah-border)")
                    ):
                        with ui.column().classes("gap-0 grow"):
                            ui.label(opt.label).classes("text-body2")
                            ui.label(opt.detail).classes("ah-muted text-caption")
                        if selected == opt.key:
                            ui.label("使用中").classes("text-positive text-caption")
                        elif not driver_ready:
                            ui.button("安装驱动", icon="download", on_click=_start_driver).props(
                                "flat dense color=primary"
                            )
                        else:
                            ui.button(
                                "切换",
                                icon="swap_horiz",
                                on_click=lambda k=opt.key, n=opt.label: _select(k, n),
                            ).props("outline dense color=primary")

        bundled_area.clear()
        bundled = next((opt for opt in kernels if opt.kind == "bundled"), None)
        with bundled_area:
            with (
                ui.column()
                .classes("w-full gap-2 q-pa-sm rounded-borders")
                .style("border:1px solid var(--ah-border)")
            ):
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    with ui.column().classes("gap-0 grow"):
                        ui.label("独立内核（Playwright Chromium）").classes("text-body2")
                        status = (
                            "已安装 · 可切换"
                            if bundled is not None and bundled.installed
                            else "未下载"
                        )
                        ui.label(status).classes(
                            "text-positive text-caption"
                            if bundled is not None and bundled.installed
                            else "ah-muted text-caption"
                        )
                    if bundled is not None and bundled.installed and selected == bundled.key:
                        ui.label("使用中").classes("text-positive text-caption")

                if state.active:
                    ui.label(
                        "正在安装 Playwright 驱动…"
                        if state.target == browser_kernel.DRIVER_TARGET
                        else "正在下载独立内核…"
                    ).classes("text-body2")
                    pct = (state.percent or 0) / 100
                    ui.linear_progress(value=pct, show_value=False).props(
                        "color=primary" + ("" if state.percent is not None else " indeterminate")
                    )
                    details = [f"下载源：{state.source or '检测中…'}"]
                    if state.text:
                        details.append(f"下载进度：{state.text}")
                    if state.speed_text and state.speed_text != "—":
                        details.append(f"下载速度：{state.speed_text}")
                    ui.label(" · ".join(details)).classes("ah-muted text-caption")
                elif state.stage == "error" and state.error:
                    ui.label(state.error).classes("text-negative text-caption")
                    ui.button("重试下载", icon="refresh", on_click=_start_bundled).props(
                        "outline dense color=primary"
                    )
                elif bundled is not None and bundled.installed:
                    if selected == bundled.key:
                        ui.label("当前已使用该内核").classes("ah-muted text-caption")
                    else:
                        ui.button(
                            "切换到此内核",
                            icon="swap_horiz",
                            on_click=lambda: _select(bundled.key, bundled.label),
                        ).props("color=primary dense")
                else:
                    ui.label("未下载 · 下载成功后方可切换（约 136–184MB，国内镜像优先）").classes(
                        "ah-muted text-caption"
                    )
                    ui.button("下载独立内核", icon="download", on_click=_start_bundled).props(
                        "color=primary dense"
                    )

    ui.timer(0.8, render)
    _DIALOGS[client_id] = dlg
    _REFRESH[client_id] = render
    _SIGNATURES.pop(client_id, None)
    dlg.open()
    render()
