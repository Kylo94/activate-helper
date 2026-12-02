"""账号与凭证管理：账号列表、登录态验证、凭证增删改、扫码/二维码投屏登录。"""

from __future__ import annotations

import base64
import os
from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import services


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or bool(os.environ.get("DNF_IN_DOCKER"))


def render(settings: Settings) -> None:
    selected: dict[str, int | None] = {"id": None}
    qr_session: dict[str, services.QrSession | None] = {"obj": None}

    ui.label("账号与凭证管理").classes("text-h6 font-bold q-pa-md")
    if _in_container():
        ui.label("容器模式：有头浏览器不可用，扫码采用二维码投屏 + 手动导入").classes(
            "text-caption bg-orange text-white q-pa-sm"
        )

    # ---------- 账号列表 ----------
    with ui.card().classes("w-full q-mb-md"):
        ui.label("账号列表").classes("text-subtitle1 font-bold")
        account_area = ui.column().classes("w-full gap-1")
        cred_area = ui.column().classes("w-full gap-1")

        def refresh_credentials() -> None:
            cred_area.clear()
            aid = selected["id"]
            if not aid:
                return
            creds = services.list_credential_values(aid, settings)
            if not creds:
                with cred_area:
                    ui.label("该账号暂无扩展凭证").classes("text-caption opacity-60")
                return
            for key, value in sorted(creds.items()):
                with cred_area:
                    with ui.row().classes("w-full items-center gap-3"):
                        ui.label(key).classes("font-mono text-caption flex-1")
                        ui.label(services.mask(value)).classes("text-caption opacity-70")

                        def delete_cred(k: str) -> None:
                            if selected["id"]:
                                services.clear_credential_value(selected["id"], k)
                            refresh_credentials()

                        ui.button(
                            icon="delete", on_click=lambda k=key: delete_cred(k)
                        ).props("flat dense round color=negative").tooltip("删除凭证")

        def confirm_delete(aid: int) -> None:
            def do_delete() -> None:
                services.delete_account(aid)
                dialog.close()
                refresh_accounts()
                refresh_credentials()

            with ui.dialog() as dialog, ui.card():
                ui.label(
                    f"确认删除账号 #{aid}？该账号的登录态、凭证、运行记录都会一并删除。"
                )
                with ui.row().classes("w-full justify-end"):
                    ui.button("取消", on_click=dialog.close)
                    ui.button("删除", color="negative", on_click=do_delete)
            dialog.open()

        def refresh_accounts() -> None:
            account_area.clear()
            rows = list_accounts()
            if not rows:
                with account_area:
                    ui.label("暂无账号。请在下方「添加账号」导入登录态。").classes("text-caption")
                return
            with account_area:
                for a in rows:
                    with ui.row().classes("w-full items-center gap-3"):
                        ui.label(f"#{a.id}").classes("text-caption opacity-60")
                        ui.label(a.name).classes("font-bold")
                        ui.label(f"QQ {a.uin}").classes("text-caption opacity-70")
                        ui.label(a.platform).classes("text-caption")
                        ui.button(
                            icon="delete", on_click=lambda aid=a.id: confirm_delete(aid)
                        ).props("flat dense round color=negative").tooltip("删除账号")

        refresh_accounts()

    # ---------- 添加账号 ----------
    with ui.card().classes("w-full q-mb-md"):
        ui.label("添加账号 / 导入登录态").classes("text-subtitle1 font-bold")
        ui.label(
            "扫码登录需要在你的浏览器中完成；容器内请使用二维码投屏或手动粘贴 cookie。"
        ).classes("text-caption opacity-70")
        with ui.row().classes("w-full gap-4 items-start"):
            with ui.column().classes("gap-2 flex-1"):
                new_name = ui.input("账号名").classes("w-full")
                new_cookie = ui.textarea("Cookie 字符串（手动导入）").classes("w-full")
                new_uin = ui.input("QQ 号（可留空，自动从 cookie 读取）").classes("w-full")

                def do_import() -> None:
                    if not new_name.value or not new_cookie.value:
                        ui.notify("请填写账号名和 cookie", type="warning")
                        return
                    try:
                        aid = services.do_import_cookie(
                            new_name.value, new_cookie.value, new_uin.value or "", settings
                        )
                        ui.notify(f"账号「{new_name.value}」已导入（#{aid}）", type="positive")
                        refresh_accounts()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"导入失败：{exc}", type="negative")

                ui.button(
                    "手动导入 cookie", icon="login", on_click=do_import
                ).props("color=primary")

            with ui.column().classes("gap-2"):
                ui.label("扫码登录").classes("text-subtitle2 font-bold")

                async def do_qr() -> None:
                    name = new_name.value or f"账号{len(list_accounts()) + 1}"
                    ui.notify("即将打开浏览器，请在页面中扫码登录…")
                    try:
                        aid = await run.io_bound(
                            services.do_qr_login, name, 300.0, settings
                        )
                        ui.notify(f"扫码成功，账号 #{aid} 已保存", type="positive")
                        refresh_accounts()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"扫码失败：{exc}", type="negative")

                ui.button("打开浏览器扫码", icon="qr_code", on_click=do_qr).props(
                    "color=secondary"
                )

                if _in_container():
                    ui.button(
                        "二维码投屏", icon="qr_code", on_click=lambda: open_qr_dialog()
                    ).props("color=orange")

    # ---------- 二维码投屏对话框 ----------
    def open_qr_dialog() -> None:
        name = new_name.value or f"账号{len(list_accounts()) + 1}"
        timer_holder: dict[str, ui.timer | None] = {"obj": None}

        def on_close() -> None:
            t = timer_holder["obj"]
            if t:
                t.deactivate()
            session = qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(
                    f"data:image/png;base64,{base64.b64encode(image).decode()}"
                )
                status_label.text = f"二维码已加载（{age:.0f} 秒前刷新）"
            done, cookies, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                t = timer_holder["obj"]
                if t:
                    t.deactivate()
            elif done and cookies:
                uin = cookies.get("uin") or cookies.get("p_uin", "")
                if uin:
                    try:
                        aid = services.save_account_cookies(name, uin, cookies, settings)
                        ui.notify(
                            f"扫码成功，账号「{name}」已保存（#{aid}）", type="positive"
                        )
                        refresh_accounts()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"保存失败：{exc}", type="negative")
                else:
                    ui.notify("扫码完成但未获取到 uin", type="warning")
                t = timer_holder["obj"]
                if t:
                    t.deactivate()
                dialog.close()

        with ui.dialog() as dialog, ui.card().classes("p-6"):
            ui.label("扫码登录（二维码投屏）").classes("text-h6")
            ui.label("用手机 QQ 扫描下方二维码；二维码会自动刷新。").classes("text-caption")
            qr_image = ui.image().classes("w-64 h-64 border rounded")
            status_label = ui.label("正在加载二维码…").classes("text-caption")
            ui.button("取消", on_click=on_close)

        dialog.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.QrSession(timeout=300)
        qr_session["obj"] = session
        session.start()
        dialog.open()

    # ---------- 凭证管理 ----------
    with ui.card().classes("w-full q-mb-md"):
        ui.label("扩展凭证").classes("text-subtitle1 font-bold")
        ui.label("选择账号后可查看/写入/删除凭证").classes("text-caption opacity-70")

        def on_cred_account_change(event: Any) -> None:
            selected["id"] = event.value
            refresh_credentials()

        ui.select(
            {a.id: f"#{a.id} {a.name}" for a in list_accounts()},
            value=None,
            on_change=on_cred_account_change,
        ).classes("w-64")

        with ui.expansion("写入凭证", icon="add").classes("w-full"):
            with ui.row().classes("w-full gap-4 items-end"):
                cred_key = ui.input("凭证名（如 helper_token / bbs_cookie）").classes("w-64")
                cred_value = ui.input("凭证值").classes("flex-1")

                def do_set() -> None:
                    if not selected["id"]:
                        ui.notify("请先选择账号", type="warning")
                        return
                    if not cred_key.value or not cred_value.value:
                        ui.notify("请填写凭证名和值", type="warning")
                        return
                    try:
                        services.set_credential_value(
                            selected["id"], cred_key.value, cred_value.value, settings
                        )
                        ui.notify(f"凭证 {cred_key.value} 已保存", type="positive")
                        refresh_credentials()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"写入失败：{exc}", type="negative")

                ui.button("保存", icon="save", on_click=do_set).props("color=primary")

    # ---------- 快捷登录与链接导入 ----------
    with ui.card().classes("w-full q-mb-md"):
        ui.label("快捷登录 / 链接导入").classes("text-subtitle1 font-bold")
        accounts_now = list_accounts()
        quick_account = ui.select(
            {a.id: f"#{a.id} {a.name}" for a in accounts_now},
            value=accounts_now[0].id if accounts_now else None,
            label="账号",
        ).classes("w-48")

        async def with_account(fn: Callable[[int, float, Settings], None]) -> None:
            if not quick_account.value:
                ui.notify("请先选择账号", type="warning")
                return
            ui.notify("已在后台启动，请按浏览器提示完成登录…")
            try:
                await run.io_bound(fn, quick_account.value, 300.0, settings)
                ui.notify("登录态已更新", type="positive")
                refresh_credentials()
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"登录失败：{exc}", type="negative")

        with ui.row().classes("w-full gap-3 items-end flex-wrap"):
            ui.button(
                "道聚城登录",
                icon="login",
                on_click=lambda: with_account(services.do_qc_login),
            ).props("outline")
            ui.button(
                "论坛登录",
                icon="login",
                on_click=lambda: with_account(services.do_bbs_login),
            ).props("outline")
            ui.button(
                "心悦扫码",
                icon="login",
                on_click=lambda: with_account(services.do_xinyue_login),
            ).props("outline")

            link_input = ui.input("助手分享链接").classes("flex-1")
            ui.button(
                "导入助手凭证",
                icon="link",
                on_click=lambda: do_helper_link(quick_account.value, link_input.value),
            )

        def do_helper_link(aid: int | None, url: str) -> None:
            if not aid or not url:
                ui.notify("请选择账号并粘贴链接", type="warning")
                return
            try:
                keys = services.do_helper_link_import(aid, url, settings)
                ui.notify(f"已导入凭证：{', '.join(keys)}", type="positive")
                refresh_credentials()
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"导入失败：{exc}", type="negative")

        with ui.expansion("心悦 app 密文导入", icon="content_paste").classes("w-full"):
            with ui.row().classes("w-full gap-3 items-end flex-wrap"):
                cipher_key = ui.input("凭证名", value="xyapp_body_复活币").classes("w-48")
                cipher_body = ui.textarea("抓包 body（0x## 或十六进制）").classes("flex-1")

                def do_cipher() -> None:
                    if not quick_account.value:
                        ui.notify("请先选择账号", type="warning")
                        return
                    try:
                        n = services.import_cipher(
                            quick_account.value,
                            cipher_key.value or "",
                            cipher_body.value or "",
                            settings,
                        )
                        ui.notify(f"已导入 {n} 字节密文", type="positive")
                        refresh_credentials()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"导入失败：{exc}", type="negative")

                ui.button("导入密文", icon="save", on_click=do_cipher)

    # ---------- 登录态验证 ----------
    with ui.card().classes("w-full"):
        ui.label("登录态验证").classes("text-subtitle1 font-bold")
        verify_account = ui.select(
            {a.id: f"#{a.id} {a.name}" for a in accounts_now},
            value=accounts_now[0].id if accounts_now else None,
            label="账号",
        ).classes("w-64")
        verify_result = ui.label("").classes("text-caption")

        async def do_verify() -> None:
            if not verify_account.value:
                ui.notify("请先选择账号", type="warning")
                return
            try:
                result = await run.io_bound(
                    services.verify_session, verify_account.value, settings
                )
                verify_result.text = result.summary()
                verify_result.classes(
                    "text-positive" if result.overall_ok else "text-negative"
                )
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"验证失败：{exc}", type="negative")

        ui.button("验证登录态", icon="verified_user", on_click=do_verify)

    refresh_credentials()
