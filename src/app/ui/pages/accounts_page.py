"""账号与凭证管理：左右分栏的紧凑布局。

左栏：账号列表（一行一个，点击切换）+ 添加账号入口（弹窗）。
右栏：当前账号的凭证表格、登录/导入操作、登录态验证。
扫码登录在宿主机弹有头浏览器，容器内改用二维码投屏。

所有函数先行定义，UI 元素用 holder 承载，避免回调前向引用。
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from app.accounts import list_accounts
from app.config import Settings
from app.session_verify import relogin_hint
from app.ui import services


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or bool(os.environ.get("DNF_IN_DOCKER"))


def _header(text: str, icon: str = "") -> None:
    ui.label(f"{icon} {text}" if icon else text).classes("ah-section-title q-mb-sm")


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, int | None] = {"id": accounts[0].id if accounts else None}
    qr_session: dict[str, services.QrSession | None] = {"obj": None}
    holder: dict[str, object] = {}
    # 验证进度：后台线程只入队，UI 线程由 timer 消费（控件更新必须在事件循环线程）
    verify_queue: list[str] = []
    verifying = {"active": False}

    # ---------- 凭证列表 ----------
    def refresh_credentials() -> None:
        area = holder.get("cred_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        aid = selected["id"]
        if not aid:
            with area:
                ui.label("请先在左侧选择账号").classes("ah-muted text-caption")
            return
        creds = services.list_credential_values(aid, settings)
        if not creds:
            with area:
                ui.label("该账号暂无扩展凭证，用下方操作导入").classes("ah-muted text-caption")
            return
        with area:
            with (
                ui.row()
                .classes("w-full text-caption ah-muted q-px-sm q-py-xs")
                .style("border-bottom:1px solid var(--ah-border)")
            ):
                ui.label("凭证名").classes("flex-1 font-bold")
                ui.label("值（脱敏）").classes("w-40 font-bold")
                ui.label("操作").classes("w-16 text-center font-bold")
            for key, value in sorted(creds.items()):
                with ui.row().classes("w-full items-center q-px-sm q-py-xs"):
                    ui.label(key).classes("flex-1 font-mono text-caption")
                    ui.label(services.mask(value)).classes("w-40 text-caption ah-muted")

                    def delete_cred(k: str) -> None:
                        if selected["id"]:
                            services.clear_credential_value(selected["id"], k)
                        refresh_credentials()

                    ui.button(
                        icon="delete_outline",
                        on_click=lambda k=key: delete_cred(k),
                    ).props("flat dense round color=negative size=sm").tooltip("删除")

    # ---------- 账号列表 ----------
    def confirm_delete(aid: int) -> None:
        def do_delete() -> None:
            services.delete_account(aid)
            dlg.close()
            if selected["id"] == aid:
                remaining = list_accounts()
                selected["id"] = remaining[0].id if remaining else None
            refresh_accounts()
            refresh_credentials()

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg"):
            ui.label("删除账号？").classes("ah-title q-mb-sm")
            ui.label("该账号的登录态、凭证、运行记录都会一并删除，且不可恢复。").classes(
                "ah-muted text-caption"
            )
            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("确认删除", color="negative", on_click=do_delete).classes("ah-btn")
        dlg.open()

    def refresh_accounts() -> None:
        area = holder.get("account_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        rows = list_accounts()
        if not rows:
            with area:
                ui.label("暂无账号，点下方添加").classes("ah-muted text-caption q-pa-sm")
            return

        def on_pick(aid: int) -> None:
            selected["id"] = aid
            refresh_accounts()
            refresh_credentials()
            refresh_role_area()
            verify_queue.clear()
            verifying["active"] = False
            verify_result = holder.get("verify_result")
            if isinstance(verify_result, ui.label):
                verify_result.text = ""
                verify_result.classes(remove="text-positive text-negative")
            relogin_btn = holder.get("relogin_btn")
            if isinstance(relogin_btn, ui.button):
                relogin_btn.set_visibility(False)
            verify_btn = holder.get("verify_btn")
            if isinstance(verify_btn, ui.button):
                verify_btn.props(remove="loading")

        with area:
            for a in rows:
                is_sel = a.id == selected["id"]
                with ui.element("div").classes(
                    f"ah-account-row{' is-selected' if is_sel else ''}"
                ) as row:
                    ui.label(a.name[:1].upper()).classes(
                        "ah-avatar text-white font-bold justify-center"
                    )
                    with ui.column().classes("gap-0 flex-1"):
                        ui.label(a.name).classes("font-bold text-sm")
                        uin_text = f"QQ {a.uin}" if a.uin else "未登录"
                        ui.label(f"#{a.id} · {uin_text} · {a.platform}").classes(
                            "ah-muted text-caption"
                        )
                    ui.button(icon="delete", on_click=lambda aid=a.id: confirm_delete(aid)).props(
                        "flat dense round color=negative size=sm"
                    ).tooltip("删除账号")
                row.on("click", lambda _, aid=a.id: on_pick(aid))

    # ---------- 弹窗：添加账号 ----------
    def open_add_dialog() -> None:
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:420px"):
            ui.label("添加账号").classes("ah-title q-mb-sm")
            ui.label("只需账号名即可创建，登录态可稍后通过「扫码登录(QQ)」补充。").classes(
                "ah-muted text-caption q-mb-md"
            )
            name = ui.input("账号名", placeholder="如：大号").classes("w-full")
            uin = ui.input("QQ 号（选填）", placeholder="仅导入 cookie 时可填写").classes("w-full")
            cookie = ui.textarea("Cookie 字符串（选填）").classes("w-full").props("rows=4")

            def do_add() -> None:
                account_name = (name.value or "").strip()
                if not account_name:
                    ui.notify("请填写账号名", type="warning")
                    return
                try:
                    if (cookie.value or "").strip():
                        aid = services.do_import_cookie(
                            account_name, cookie.value or "", (uin.value or "").strip(), settings
                        )
                        message = f"账号「{account_name}」已导入（#{aid}）"
                    else:
                        aid = services.create_empty_account(account_name, settings)
                        message = (
                            f"账号「{account_name}」已创建（#{aid}），"
                            "可点「扫码登录(QQ)」补充登录态"
                        )
                    ui.notify(message, type="positive")
                    selected["id"] = aid
                    dlg.close()
                    refresh_accounts()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"添加失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("添加", icon="add", on_click=do_add).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：一次性账密登录（统一入口） ----------
    def open_password_dialog() -> None:
        mode_labels = {
            "normal": "QQ（写入 uin / skey）",
            "djc": "道聚城 QC（写入 openid / access_token）",
            "xinyue": "心悦（写入 xy_openid / xy_token）",
        }
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
            "min-width:430px"
        ):
            ui.label("一次性账密登录").classes("ah-title q-mb-sm")
            ui.label(
                "密码只用于本次登录，不会保存；如需 skey 失效后自动重登，"
                "请在「登录方式」中保存密码。"
            ).classes("ah-muted text-caption q-mb-md")
            if _in_container():
                ui.label(
                    "⚠ 当前运行在容器中，无图形界面，账密登录需要有头浏览器无法使用；"
                    "请改用「扫码登录」（投屏模式）。"
                ).classes("ah-badge ah-badge-warning q-mb-sm")
            ui.label("登录目标").classes("ah-muted text-caption")
            mode_select = ui.select(mode_labels, value="normal").classes("w-full")
            qq = ui.input("QQ 号", placeholder="纯数字").classes("w-full")
            password = ui.input("密码").classes("w-full").props("type=password")

            async def do_login() -> None:
                aid = selected["id"]
                qq_value = (qq.value or "").strip()
                if aid is None:
                    ui.notify("请先在左侧选择账号", type="warning")
                    return
                if not qq_value or not password.value:
                    ui.notify("请填写 QQ 号和密码", type="warning")
                    return
                if _in_container():
                    ui.notify("容器内不支持账密登录，请改用扫码登录", type="warning")
                    return
                dlg.close()
                ui.notify("即将打开浏览器，请按页面提示完成登录…")
                try:
                    await run.io_bound(
                        services.do_password_login,
                        aid, qq_value, password.value, str(mode_select.value), settings,
                    )
                    ui.notify("登录态已更新", type="positive")
                    refresh_accounts()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"登录失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                login_btn = ui.button(
                    "登录", icon="login", on_click=do_login
                ).classes("ah-btn").props("color=primary")
                if _in_container():
                    login_btn.disable()
        dlg.open()

    # ---------- 弹窗：登录方式与自动重登密码 ----------
    def open_login_mode_dialog() -> None:
        from app.sessions.relogin import (
            MODES,
            clear_login_password,
            get_login_mode,
            has_login_password,
            set_login_mode,
            set_login_password,
        )

        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        mode_labels = {
            "qr_login": "扫码重登（默认，不存密码）",
            "auto_login": "账密自动重登（需保存密码）",
            "by_hand": "手动导入（只提示，不自动重登）",
        }
        current_mode = get_login_mode(aid, settings)
        has_pwd = has_login_password(aid, settings)
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
            "min-width:480px"
        ):
            ui.label("登录方式与自动重登").classes("ah-title q-mb-sm")
            ui.label(
                "与原工程 djc_helper 的 login_mode 对齐：skey 失效时按此方式重登。"
            ).classes("ah-muted text-caption q-mb-md")
            mode_select = ui.select(
                {m: mode_labels[m] for m in MODES}, value=current_mode
            ).classes("w-full")
            ui.label("QQ 密码（仅 auto_login 使用，加密存储）").classes(
                "ah-muted text-caption q-mt-sm"
            )
            password = ui.input("密码").classes("w-full").props("type=password")
            ui.label(
                "⚠ 风险：密码经 DNF_SECRET_KEY 加密后存本地数据库，但本机可解密；"
                "泄露密钥/数据库即泄露密码。自动重登仍需有头浏览器，容器内不可用。"
            ).classes("ah-badge ah-badge-warning q-mt-sm")
            ui.label(
                f"当前状态：{'已保存密码' if has_pwd else '未保存密码'}"
            ).classes("ah-muted text-caption q-mt-xs")

            def do_save() -> None:
                if not selected["id"]:
                    ui.notify("请先选择账号", type="warning")
                    return
                try:
                    set_login_mode(selected["id"], str(mode_select.value), settings)
                    if password.value:
                        set_login_password(selected["id"], password.value, settings)
                    ui.notify("登录方式已保存", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")

            def do_delete_password() -> None:
                clear_login_password(aid, settings)
                ui.notify("已删除密码", type="positive")
                dlg.close()

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                if has_pwd:
                    ui.button(
                        "删除已存密码",
                        icon="delete_outline",
                        on_click=do_delete_password,
                    ).classes("ah-btn").props("flat color=negative")
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_save).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：写入凭证 ----------
    def open_set_cred_dialog() -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:440px"):
            ui.label("写入凭证").classes("ah-title q-mb-md")
            key = ui.input("凭证名", placeholder="如 helper_token / bbs_cookie").classes("w-full")
            value = ui.input("凭证值").classes("w-full")

            def do_set() -> None:
                if not key.value or not value.value or not selected["id"]:
                    ui.notify("请填写凭证名和值", type="warning")
                    return
                try:
                    services.set_credential_value(selected["id"], key.value, value.value, settings)
                    ui.notify(f"凭证 {key.value} 已保存", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"写入失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_set).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：助手链接 ----------
    def open_helper_dialog() -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:520px"):
            ui.label("导入助手分享链接").classes("ah-title q-mb-sm")
            ui.label("粘贴助手活动「三国谋定天下 → 分享到微博」得到的链接").classes(
                "ah-muted text-caption"
            )
            url = (
                ui.input("分享链接")
                .classes("w-full")
                .props("placeholder=https://game.bilibili.com/nslg/...userId=...&token=...")
            )

            def do_import() -> None:
                if not url.value or not selected["id"]:
                    ui.notify("请粘贴链接", type="warning")
                    return
                try:
                    keys = services.do_helper_link_import(selected["id"], url.value, settings)
                    ui.notify(f"已导入凭证：{', '.join(keys)}", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"导入失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("导入", icon="link", on_click=do_import).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：助手 WebView 自动抓取 ----------
    def open_helper_cdp_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:520px"):
            ui.label("从手机自动导入助手凭证").classes("ah-title q-mb-sm")
            ui.label(
                "用 USB 连接手机并授权 adb，在 DNF 助手 App 里打开「编年有礼 / 编年史」页面。"
                "脚本会通过 WebView 调试通道自动读取票据，无需复制链接。"
            ).classes("ah-muted text-caption")
            ui.label("点击下方按钮后开始抓取。").classes("ah-muted text-caption")

            async def do_capture() -> None:
                aid = selected["id"]
                if not aid:
                    ui.notify("请先选择账号", type="warning")
                    return
                dlg.close()
                ui.notify("正在等待手机打开编年史页面（最长 120 秒）…")
                try:
                    keys = await run.io_bound(
                        lambda: services.do_helper_cdp_import(aid, settings, timeout=120.0)
                    )
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"自动抓取失败：{exc}", type="negative")
                    return
                ui.notify(f"已自动导入凭证：{', '.join(keys)}", type="positive")
                refresh_credentials()

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("开始抓取", icon="phone_android", on_click=do_capture).classes(
                    "ah-btn"
                ).props("color=primary")
        dlg.open()

    # ---------- 弹窗：编年史设置 ----------
    async def open_chronicle_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        creds = services.list_credential_values(aid, settings)
        trio_ready = all(creds.get(k) for k in ("helper_userId", "helper_token", "helper_roleId"))

        saved_counts: dict[str, int] = {}
        try:
            saved_items = json.loads(creds.get("helper_exchange_items", "") or "[]")
            if isinstance(saved_items, list):
                for item in saved_items:
                    if not isinstance(item, dict):
                        continue
                    code = str(item.get("sLbcode", "")).strip()
                    if not code:
                        continue
                    try:
                        saved_counts[code] = max(1, int(item.get("count", 1)))
                    except (TypeError, ValueError):
                        saved_counts[code] = 1
        except (ValueError, TypeError):
            pass

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:620px"):
            ui.label("DNF 助手编年史设置").classes("ah-title q-mb-sm")
            ui.label(
                "固定搭档、兑换清单与抽奖开关；助手三件套请先用「助手链接」导入。"
            ).classes("ah-muted text-caption q-mb-md")
            ui.label(
                "助手三件套：" + ("已配置" if trio_ready else "未配置，请先导入助手链接")
            ).classes(
                "ah-badge ah-badge-positive" if trio_ready else "ah-badge ah-badge-warning"
            )

            partner_id = ui.input(
                "固定搭档 userId",
                value=creds.get("helper_partner_userId", ""),
            ).classes("w-full")
            partner_name = ui.input(
                "搭档昵称（可选，仅用于日志）", value=creds.get("helper_partner_name", "")
            ).classes("w-full")

            ui.label("可兑换道具（勾选，按列表从上到下优先）").classes(
                "ah-muted text-caption q-mt-sm"
            )
            exchange_area = ui.column().classes("w-full ah-scroll-area").style("max-height:260px")
            exchange_rows: list[tuple[str, ui.checkbox, ui.number]] = []
            with exchange_area:
                spinner = ui.spinner(size="sm")
                loading_label = ui.label("正在读取兑换列表…").classes(
                    "ah-muted text-caption"
                )

            def fill_exchange(options: list[Any]) -> None:
                spinner.delete()
                loading_label.delete()
                for opt in options:
                    remaining = max(0, opt.limit - opt.used)
                    count_value = min(saved_counts.get(opt.code, 1), max(1, remaining))
                    with ui.row().classes("w-full items-center gap-2 q-py-xs"):
                        chk = ui.checkbox(
                            f"{opt.name} · {opt.card} 碎片/次 · 剩 {remaining} 次"
                            + (f" · 需 LV{opt.level}" if opt.level else ""),
                            value=opt.code in saved_counts and remaining > 0,
                        ).classes("text-caption flex-1")
                        num = ui.number(
                            value=count_value, min=1, max=max(1, remaining)
                        ).classes("w-20").props("dense")
                        if remaining <= 0:
                            chk.disable()
                            num.disable()
                        exchange_rows.append((opt.code, chk, num))
                if not options:
                    ui.label("没有可兑换道具（或读取失败），可稍后重试").classes(
                        "ah-muted text-caption"
                    )

            async def load_exchange() -> None:
                # 已在 UI 事件循环：await 后台线程不阻塞界面，回来后直接更新控件。
                try:
                    options = await run.io_bound(
                        services.fetch_chronicle_exchange_items, aid, settings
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
                    services.set_credential_value(aid, key, value.strip(), settings)
                else:
                    services.clear_credential_value(aid, key)

            def do_save() -> None:
                normalized: list[dict[str, object]] = []
                for code, chk, num in exchange_rows:
                    if not chk.value:
                        continue
                    try:
                        count = max(1, int(num.value or 1))
                    except (TypeError, ValueError):
                        count = 1
                    normalized.append({"sLbcode": code, "count": count})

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
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_save).classes("ah-btn").props(
                    "color=primary"
                )
            ui.timer(0, load_exchange, once=True)  # 弹窗打开后再异步加载列表
        dlg.open()

    # ---------- 弹窗：道聚城 cookie 导入 ----------
    def open_qc_import_dialog() -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:560px"):
            ui.label("导入道聚城 Cookie").classes("ah-title q-mb-sm")
            ui.label(
                "从浏览器登录后复制包含 openid / access_token 的完整 cookie 字符串粘贴到下方"
            ).classes("ah-muted text-caption")
            cookie_input = (
                ui.input("Cookie 字符串")
                .classes("w-full")
                .props("placeholder=openid=xxx; access_token=xxx; ...")
            )

            def do_import() -> None:
                if not cookie_input.value or not selected["id"]:
                    ui.notify("请粘贴 cookie", type="warning")
                    return
                try:
                    services.do_qc_import(selected["id"], cookie_input.value, settings)
                    ui.notify("道聚城登录态已导入", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"导入失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("导入", icon="content_paste", on_click=do_import).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    def do_qc_clear() -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        try:
            services.do_qc_clear(selected["id"], settings)
            ui.notify("道聚城登录态已清除", type="positive")
            refresh_credentials()
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"清除失败：{exc}", type="negative")

    # ---------- 弹窗：心悦 app 密文 ----------
    def open_cipher_dialog() -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:520px"):
            ui.label("导入心悦 app 抓包密文").classes("ah-title q-mb-sm")
            ui.label("抓 a.xinyue.qq.com 的 POST body，转十六进制后粘贴").classes(
                "ah-muted text-caption"
            )
            key = ui.input("凭证名", value="xyapp_body_复活币").classes("w-full")
            body = ui.textarea("抓包 body（0x## 或十六进制）").classes("w-full").props("rows=4")

            def do_import() -> None:
                if not selected["id"]:
                    ui.notify("请先选择账号", type="warning")
                    return
                try:
                    n = services.import_cipher(
                        selected["id"], key.value or "", body.value or "", settings
                    )
                    ui.notify(f"已导入 {n} 字节密文", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"导入失败：{exc}", type="negative")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("导入", icon="save", on_click=do_import).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 二维码投屏 ----------
    def open_qr_dialog(account_id: int | None, name: str) -> None:
        timer_holder: dict[str, ui.timer | None] = {"obj": None}

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(f"data:image/png;base64,{base64.b64encode(image).decode()}")
                status_label.text = f"二维码已加载（{age:.0f} 秒前刷新）"
            done, cookies, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and cookies:
                uin = cookies.get("uin") or cookies.get("p_uin", "")
                if uin:
                    try:
                        if account_id is not None:
                            aid = services.save_cookies_to_account(
                                account_id, uin, cookies, settings
                            )
                        else:
                            aid = services.save_account_cookies(name, uin, cookies, settings)
                        ui.notify(
                            f"扫码成功，登录态已写入账号「{name}」（#{aid}）", type="positive"
                        )
                        selected["id"] = aid
                        refresh_accounts()
                        refresh_credentials()
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"保存失败：{exc}", type="negative")
                else:
                    ui.notify("扫码完成但未获取到 uin", type="warning")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg items-center"):
            ui.label("扫码登录（二维码投屏）").classes("ah-title q-mb-sm")
            ui.label("用手机 QQ 扫描下方二维码；二维码会自动刷新。").classes(
                "ah-muted text-caption"
            )
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在加载二维码…").classes("ah-muted text-caption")
            ui.button("取消", on_click=on_close).classes("ah-btn q-mt-sm").props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.QrSession(timeout=300)
        qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 登录动作 ----------
    async def with_account(fn: Callable[[int, float, Settings], None]) -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        ui.notify("已在后台启动，请按浏览器提示完成登录…")
        try:
            await run.io_bound(fn, selected["id"], 300.0, settings)
            ui.notify("登录态已更新", type="positive")
            refresh_credentials()
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"登录失败：{exc}", type="negative")

    async def do_qr() -> None:
        current = list_accounts()
        aid = selected["id"]
        label = next((a.name for a in current if a.id == aid), "") if aid else ""
        if not label:
            label = f"账号{len(current) + 1}"
            aid = None
        if _in_container():
            open_qr_dialog(aid, label)
            return
        ui.notify("即将打开浏览器，请在页面中扫码登录…")
        try:
            account_id = await run.io_bound(services.do_qr_login, label, 300.0, settings, aid)
            ui.notify(
                f"扫码成功，登录态已写入账号「{label}」（#{account_id}）", type="positive"
            )
            selected["id"] = account_id
            refresh_accounts()
            refresh_credentials()
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"扫码失败：{exc}", type="negative")

    def drain_verify() -> None:
        """把后台线程写入的阶段进度投递到结果标签（仅事件循环线程调用）。"""
        verify_result = holder.get("verify_result")
        if not verify_queue or not isinstance(verify_result, ui.label):
            return
        verify_result.text = f"⏳ {verify_queue[-1]}"
        verify_result.classes(remove="text-positive text-negative")
        verify_queue.clear()

    def show_relogin_button(show: bool) -> None:
        """验证失败时显示「一键扫码重登」按钮，复用现有二维码投屏/有头扫码流程。"""
        btn = holder.get("relogin_btn")
        if isinstance(btn, ui.button):
            btn.set_visibility(show)

    async def do_relogin() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        current = {a.id: a.name for a in list_accounts()}
        name = current.get(aid, f"账号#{aid}")

        # auto_login 模式：用加密保存的密码自动账密重登（后台线程，不卡 UI）
        from app.sessions.relogin import auto_relogin, get_login_mode

        if get_login_mode(aid, settings) == "auto_login":
            ui.notify("正在用保存的密码自动重登…")
            try:
                ok, detail = await run.io_bound(auto_relogin, aid, settings)
                if not ok:
                    ui.notify(detail, type="warning")
                    return
                ui.notify(f"{detail}，正在重新验证…", type="positive")
                refresh_credentials()
                await do_verify(allow_relogin=False)
                return
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"自动重登失败：{exc}", type="negative")
                return

        if _in_container():
            # 容器内走二维码投屏；扫码成功后弹窗回调会写入同一 account_id
            open_qr_dialog(aid, name)
            return
        ui.notify("即将打开浏览器，请扫码重新登录…")
        try:
            await run.io_bound(services.do_qr_login, name, 300.0, settings, aid)
            ui.notify("扫码成功，登录态已更新，正在重新验证…", type="positive")
            refresh_accounts()
            refresh_credentials()
            await do_verify(allow_relogin=False)
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"重登失败：{exc}", type="negative")

    async def do_verify(allow_relogin: bool = True) -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        if verifying["active"]:
            ui.notify("正在检测中，请稍候", type="warning")
            return
        verifying["active"] = True
        verify_queue.clear()
        verify_btn = holder.get("verify_btn")
        verify_result = holder.get("verify_result")
        if isinstance(verify_btn, ui.button):
            verify_btn.props("loading")
        if isinstance(verify_result, ui.label):
            verify_result.text = "⏳ 正在准备检测…"
            verify_result.classes(remove="text-positive text-negative")
        hint = holder.get("verify_hint")
        if isinstance(hint, ui.label):
            hint.set_visibility(False)
        show_relogin_button(False)
        try:
            result, relogin_detail = await run.io_bound(
                services.verify_session_with_relogin,
                aid,
                settings,
                verify_queue.append,
                allow_relogin=allow_relogin,
            )
            if relogin_detail:
                ui.notify(relogin_detail, type="positive" if result.overall_ok else "warning")
                refresh_accounts()
                refresh_credentials()
            if isinstance(verify_result, ui.label):
                verify_result.text = f"🛡 {result.summary()}"
                verify_result.classes(
                    add="text-positive" if result.overall_ok else "text-negative",
                    remove="text-negative" if result.overall_ok else "text-positive",
                )
            # 失效时在结果旁显示针对性重登引导 + 一键扫码按钮
            hint = holder.get("verify_hint")
            if isinstance(hint, ui.label):
                if result.overall_ok:
                    hint.set_visibility(False)
                else:
                    hint.text = f"⚠ {relogin_hint(result)}"
                    hint.set_visibility(True)
            show_relogin_button(not result.overall_ok)
        except Exception as exc:  # noqa: BLE001
            if isinstance(verify_result, ui.label):
                verify_result.text = f"⚠ 验证失败：{exc}"
                verify_result.classes(add="text-negative", remove="text-positive")
        finally:
            verifying["active"] = False
            verify_queue.clear()
            if isinstance(verify_btn, ui.button):
                verify_btn.props(remove="loading")

    # ---------- 道聚城绑定角色 ----------
    def refresh_role_area(view: services.BoundRoleView | None = None) -> None:
        area = holder.get("role_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        with area:
            if view is None:
                ui.label("点击「查询绑定角色」查看当前账号在道聚城绑定的 DNF 角色。").classes(
                    "ah-muted text-caption"
                )
                return
            color = "text-positive" if view.found else "text-negative"
            icon = "🎮" if view.found else "⚠"
            ui.label(f"{icon} {view.text}").classes(f"text-sm q-mb-xs {color}")
            for line in view.details:
                ui.label(f"· {line}").classes("ah-muted text-caption")

    async def do_query_role() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        refresh_role_area(services.BoundRoleView(False, "⏳ 正在查询绑定角色…"))
        query_btn = holder.get("role_query_btn")
        if isinstance(query_btn, ui.button):
            query_btn.props("loading")
        try:
            view = await run.io_bound(services.query_bound_dnf_role, aid, settings)
            refresh_role_area(view)
        except Exception as exc:  # noqa: BLE001
            refresh_role_area(services.BoundRoleView(False, f"查询失败：{exc}"))
        finally:
            query_btn = holder.get("role_query_btn")
            if isinstance(query_btn, ui.button):
                query_btn.props(remove="loading")

    # ================= 页面结构 =================
    with ui.row().classes("w-full items-start gap-4"):
        # ---- 左栏：账号 ----
        with ui.card().classes("ah-card q-pa-md").style("width: 290px; flex: 0 0 290px;"):
            _header("账号", "👥")
            holder["account_area"] = ui.column().classes("w-full gap-2 q-mt-sm")
            ui.button("添加账号", icon="add", on_click=open_add_dialog).classes(
                "ah-btn w-full q-mt-sm"
            ).props("color=primary")
            if _in_container():
                ui.label("🐳 容器模式：扫码请用「扫码登录(QQ)」中的二维码投屏").classes(
                    "ah-muted text-caption q-mt-sm"
                )

        # ---- 右栏：详情 ----
        with ui.column().classes("flex-1 gap-4"):
            with ui.card().classes("ah-card q-pa-md w-full"):
                _header("扩展凭证", "🔑")
                holder["cred_area"] = ui.column().classes("w-full q-mt-sm")

            with ui.card().classes("ah-card q-pa-md w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    _header("道聚城绑定角色", "🎮")
                    holder["role_query_btn"] = ui.button(
                        "查询绑定角色",
                        icon="search",
                        on_click=do_query_role,
                    ).classes("ah-btn").props("outline size=sm")
                holder["role_area"] = ui.column().classes("w-full q-mt-sm")

            with ui.card().classes("ah-card q-pa-md w-full"):
                _header("登录与凭证导入", "⚡")
                ui.label("按序号依次补登；同一账号的登录态按字段合并，不会互相覆盖。").classes(
                    "ah-muted text-caption q-mt-sm"
                )
                with ui.element("div").classes("ah-login-grid q-mt-sm"):
                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("1").classes("ah-login-step")
                            ui.label("QQ 扫码").classes("ah-login-group-title")
                        ui.label("写入 uin / skey，建议最先完成").classes("ah-login-group-desc")
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "扫码登录(QQ)", icon="account_circle", on_click=do_qr
                            ).classes("ah-btn").props("outline size=sm")

                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("2").classes("ah-login-step")
                            ui.label("道聚城 QC").classes("ah-login-group-title")
                        ui.label("openid / access_token，可扫码或粘贴 cookie").classes(
                            "ah-login-group-desc"
                        )
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "道聚城登录",
                                icon="login",
                                on_click=lambda: with_account(services.do_qc_login),
                            ).classes("ah-btn").props("outline size=sm")
                            ui.button(
                                "QC导入",
                                icon="content_paste",
                                on_click=open_qc_import_dialog,
                            ).classes("ah-btn").props("outline size=sm").tooltip(
                                "粘贴 cookie 导入道聚城登录态"
                            )
                            ui.button(
                                "QC清除",
                                icon="delete",
                                on_click=do_qc_clear,
                            ).classes("ah-btn").props(
                                "outline size=sm color=negative"
                            ).tooltip("清除道聚城登录态")

                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("3").classes("ah-login-step")
                            ui.label("DNF 论坛").classes("ah-login-group-title")
                        ui.label("论坛签到用的 bbs_cookie").classes("ah-login-group-desc")
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "论坛登录",
                                icon="forum",
                                on_click=lambda: with_account(services.do_bbs_login),
                            ).classes("ah-btn").props("outline size=sm")

                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("4").classes("ah-login-step")
                            ui.label("心悦").classes("ah-login-group-title")
                        ui.label("xy_openid / xy_token，扫码或粘贴抓包密文").classes(
                            "ah-login-group-desc"
                        )
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "心悦扫码",
                                icon="qr_code",
                                on_click=lambda: with_account(services.do_xinyue_login),
                            ).classes("ah-btn").props("outline size=sm")
                            ui.button(
                                "心悦密文",
                                icon="content_paste",
                                on_click=open_cipher_dialog,
                            ).classes("ah-btn").props("outline size=sm")

                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("5").classes("ah-login-step")
                            ui.label("助手凭证").classes("ah-login-group-title")
                        ui.label(
                            "主路径：从助手活动分享链接导入（无需 adb）"
                        ).classes("ah-login-group-desc")
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "助手链接", icon="link", on_click=open_helper_dialog
                            ).classes("ah-btn").props("color=primary size=sm")
                            ui.button(
                                "手机自动抓取",
                                icon="phone_android",
                                on_click=open_helper_cdp_dialog,
                            ).classes("ah-btn").props("outline size=sm").tooltip(
                                "实验性：仅当助手 WebView 开启 DevTools 调试时可用；"
                                "release 版通常不可用"
                            )

                    with ui.element("div").classes("ah-login-group"):
                        with ui.row().classes("ah-login-group-head"):
                            ui.label("+").classes("ah-login-step")
                            ui.label("通用凭证").classes("ah-login-group-title")
                        ui.label("凭证写入与登录设置统一入口").classes(
                            "ah-login-group-desc"
                        )
                        with ui.row().classes("ah-login-actions"):
                            ui.button(
                                "写入凭证", icon="add", on_click=open_set_cred_dialog
                            ).classes("ah-btn").props("outline size=sm")
                            ui.button(
                                "登录方式", icon="settings", on_click=open_login_mode_dialog
                            ).classes("ah-btn").props("outline size=sm").tooltip(
                                "设置 skey 失效后的重登方式，可加密保存 QQ 密码"
                            )
                            ui.button(
                                "编年史设置", icon="tune", on_click=open_chronicle_dialog
                            ).classes("ah-btn").props("outline size=sm").tooltip(
                                "设置固定搭档、兑换清单与抽奖开关"
                            )
                            ui.button(
                                "账密登录", icon="lock", on_click=open_password_dialog
                            ).classes("ah-btn").props("outline size=sm").tooltip(
                                "一次性账密登录，不保存密码；可选 QQ / 道聚城 / 心悦"
                            )

            with ui.card().classes("ah-card q-pa-md w-full"):
                with ui.row().classes("w-full items-center gap-3"):
                    _header("登录态验证", "🛡")
                    holder["verify_btn"] = (
                        ui.button("验证", icon="verified_user", on_click=do_verify)
                        .classes("ah-btn")
                        .props("color=primary size=sm")
                    )
                holder["verify_result"] = ui.label(
                    "点「验证」检查登录态；auto_login 模式下 skey 失效会自动重登一次"
                ).classes("text-caption ah-muted q-mt-sm")
                hint_label = ui.label("").classes("text-caption q-mt-sm ah-relogin-hint")
                hint_label.set_visibility(False)
                holder["verify_hint"] = hint_label
                relogin_btn = ui.button(
                    "一键扫码重登", icon="qr_code", on_click=do_relogin
                ).classes("ah-btn q-mt-sm").props("color=primary size=sm")
                relogin_btn.set_visibility(False)
                holder["relogin_btn"] = relogin_btn

    # 后台线程写进度 → 事件循环线程定时消费，避免跨线程更新控件
    ui.timer(0.15, drain_verify)
    refresh_accounts()
    refresh_credentials()
