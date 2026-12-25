"""授权与更新页：账号激活码、授权状态、手动同步。

服务端地址未配置时整页显示「未启用」，不打扰 1.x 免费用户。
授权语义：license 管「拉取权」，不管「使用权」——过期只影响拉新活动。
授权模型 v2：一码最多激活 2 台机器、QQ 数不限、无兑换截止期。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from nicegui import run, ui

from app.accounts import get_account, list_accounts, sort_accounts_by_priority
from app.config import Settings
from app.core.constants import SUPPORT_QQ_GROUP
from app.core.timeutil import resolve_tz
from app.http.tencent import qq_plain
from app.machine_id import get_machine_id
from app.models import GameAccount
from app.ui import state as ui_state
from app.ui import usage_notice
from app.update_notes import notes_line


def _format_expiry(expires_at: str, timezone: str) -> str:
    """把 ISO UTC 到期时间转成用户时区的 ``YYYY-MM-DD HH:MM``。"""
    try:
        exp = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    try:
        return exp.astimezone(resolve_tz(timezone)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return exp.astimezone().strftime("%Y-%m-%d %H:%M")


def _format_remaining(expires_at: str, remaining_text: str) -> str:
    """剩余超过一年时改按「约 N 年」显示，避免「剩余 36496 天」这种读数。"""
    try:
        exp = dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return remaining_text
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    days = (exp - dt.datetime.now(dt.UTC)).days
    if days > 365:
        return f"约 {days / 365:.1f} 年"
    return remaining_text


def _account_qq(account: GameAccount | None) -> str:
    """账号 uin → 可激活的 QQ；空/纯前缀/全 0 一律返回空串。

    不能用 ``qq_plain`` 的结果直接判定：它对空串会兜底成 ``"0"``，
    拿去激活会被服务端判「QQ 号格式不正确」。这里先自己判干净再归一化。
    """
    if account is None:
        return ""
    cleaned = (account.uin or "").strip().lstrip("oOdD").lstrip("0")
    return cleaned


def pick_default_account(settings: Settings) -> int | None:
    """默认选中「有 QQ 且已授权」的账号，让已有授权立刻可见。

    同级按「大号优先、否则创建顺序」排序；没有已授权账号时退到第一个
    有 QQ 的账号；全都没 QQ 才退到第一个账号（此时页面给出「请先补录 QQ」
    提示，不会拿空号去查/激活）。
    """
    from app.license import license_status

    accounts = sort_accounts_by_priority(list_accounts())
    if not accounts:
        return None
    mid = get_machine_id()
    with_qq = [(a, _account_qq(a)) for a in accounts]
    for account, qq in with_qq:
        if qq and license_status(qq, settings, machine_id=mid).valid:
            return account.id
    for account, qq in with_qq:
        if qq:
            return account.id
    return accounts[0].id


def render(settings: Settings) -> None:
    if not settings.license_server_url.strip():
        with ui.column().classes("w-full items-center gap-2 q-py-xl text-grey"):
            ui.icon("lock", size="48px")
            ui.label("收费功能未启用").classes("text-h6")
            ui.label("当前为免费版本，所有内置活动可正常使用；如需拉取新活动，请配置授权服务器。")
        return

    with ui.column().classes("w-full gap-4"):
        with ui.card().classes("ah-card q-pa-md w-full"):
            ui.label("授权与更新").classes("ah-title")
            ui.label(
                "授权仅用于拉取新活动；已下载的活动可用到活动结束，不受授权到期影响。"
            ).classes("text-caption ah-muted q-mt-xs")
            ui.separator().classes("q-my-sm")

            # 授权账号只在本页选，与全局「配置账号」解耦：新增账号不会再顶掉当前
            # 正在查看的授权状态。默认优先落在「有 QQ 且已授权」的号上。
            accounts = sort_accounts_by_priority(list_accounts())
            account_options = {
                a.id: f"#{a.id} {a.name}"
                + (f"（QQ {qq_plain(a.uin)}）" if _account_qq(a) else "（未填 QQ）")
                for a in accounts
            }
            default_id = pick_default_account(settings)
            selected_id: dict[str, int | None] = {"id": default_id}

            status_label = ui.label("").classes("ah-badge")
            hint_label = ui.label("").classes("text-caption ah-muted q-mt-sm")

            def current_qq() -> tuple[int | None, str]:
                """本页选中账号的 QQ；uin 为空返回空串，调用方据此提示补录。"""
                account_id = selected_id["id"]
                account = get_account(account_id) if account_id else None
                return account_id, _account_qq(account)

            account_select = ui.select(
                account_options,
                value=default_id,
                label="授权账号",
                on_change=lambda e: _on_account_change(e.value),
            ).classes("w-72")

            def _on_account_change(account_id: int | str | None) -> None:
                try:
                    selected_id["id"] = int(account_id) if account_id is not None else None
                except (TypeError, ValueError):
                    selected_id["id"] = None
                refresh()

            # 激活区：已授权默认折叠，未授权自动展开；输入框限宽，不再占满整行
            with ui.expansion("激活 / 续期", icon="vpn_key").classes(
                "ah-card w-full"
            ) as activate_expansion:
                with ui.column().classes("w-full gap-2 q-pa-sm"):
                    code_input = ui.input("激活码", placeholder="DH-XXXX-XXXX-XXXX").classes(
                        "w-full"
                    ).style("max-width:420px")
                    ui.button("激活", icon="check", on_click=lambda: do_activate()).classes(
                        "ah-btn"
                    ).props("color=primary")
                    ui.label(
                        "一码最多可用于 2 台机器、QQ 数不限、无兑换截止期；"
                        "同一码重复激活叠加剩余时长，换码覆盖当前授权。"
                    ).classes("text-caption ah-muted")

            with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                ui.label(f"用户群：{SUPPORT_QQ_GROUP}").classes("text-caption ah-muted")
                # 额外活动需要同步拉取时，加群私聊群主获取拉取方式。
                # QQ 加群协议链接（mqqapi://）在主流浏览器普遍被拦截，故用「复制群号」
                # 最稳妥；复制后提示用户在 QQ 里搜索群号，私聊群主。
                def copy_group_and_notify() -> None:
                    ui.run_javascript(f"navigator.clipboard.writeText({SUPPORT_QQ_GROUP!r})")
                    ui.notify(
                        f"群号 {SUPPORT_QQ_GROUP} 已复制，请到 QQ 搜索加群并私聊群主",
                        type="positive",
                    )

                ui.button(
                    "一键加群", icon="content_copy", on_click=copy_group_and_notify
                ).classes("ah-btn").props("outline size=sm").tooltip(
                    "复制群号，到 QQ 搜索加群并私聊群主"
                )
                # 已同意的用户可随时重读使用须知（只读，不重走倒计时门槛）。
                ui.button(
                    "重新阅读使用须知",
                    icon="article",
                    on_click=usage_notice.open_notice_dialog,
                ).classes("ah-btn").props("flat size=sm").tooltip(
                    "查看软件性质、免责与数据敏感性说明"
                )

        # 活动同步与客户端热更新：统一 ah-card/ah-btn 风格，按钮与说明同一行对齐
        with ui.card().classes("ah-card q-pa-md w-full gap-2"):
            sync_hint = ui.label("").classes("text-caption ah-muted")
            sync_progress = ui.linear_progress(value=0, show_value=False).classes("w-full")
            sync_queue: list[str] = []
            syncing = {"active": False}

            def drain_sync_progress() -> None:
                if not sync_queue:
                    return
                # 工作线程只入队，控件更新留在 UI 线程；展示最近阶段避免刷屏。
                sync_hint.text = " → ".join(sync_queue[-3:])
                sync_queue.clear()

            async def do_sync() -> None:
                from app.activities import remote

                if syncing["active"]:
                    return
                syncing["active"] = True
                sync_button.disable()
                sync_queue.clear()
                sync_hint.text = "准备同步…"
                sync_progress.props("indeterminate")
                result: Any = None

                def on_progress(message: str) -> None:
                    sync_queue.append(message)

                try:
                    # 活动包是全机共享的：遍历所有已授权账号取第一个有效者同步，
                    # 不再绑死本页选中的账号（它可能没 QQ / 没授权，但别的号有）。
                    result = await run.io_bound(
                        remote.sync_on_start, settings, on_progress=on_progress
                    )
                    if result.updated:
                        detail = f"已同步至版本 {result.version}（{result.files} 个活动）"
                        note_text = notes_line(result.notes)
                        if note_text:
                            detail += f" · {note_text}"
                        if result.removed:
                            detail += f"，清理 {result.removed} 个过期活动"
                    else:
                        detail = result.reason
                    sync_hint.text = detail
                    ui.notify(
                        (notes_line(result.notes, prefix="活动已更新：") or "活动已更新到最新")
                        if result.updated else result.reason,
                        type="positive" if result.ok else "warning",
                    )
                    if result.updated:
                        # sync 里已重新注册缓存活动；通知工作台等页面立即重读活动列表，
                        # 否则要等工作台 30 秒定时刷新才会出现新同步的活动。
                        ui_state.notify_account_changed()
                finally:
                    sync_progress.props(remove="indeterminate")
                    sync_progress.value = 1 if result is not None and result.ok else 0
                    syncing["active"] = False
                    sync_button.enable()

            with ui.row().classes("w-full items-center gap-3 flex-wrap"):
                with ui.column().classes("gap-0"):
                    ui.label("活动同步").classes("ah-section-title")
                    ui.label("拉取最新活动与修复包").classes("text-caption ah-muted")
                ui.space()
                sync_button = ui.button(
                    "立即同步", icon="sync", on_click=do_sync
                ).classes("ah-btn").props("outline")

            ui.separator()

            from app import app_update

            client_hint = ui.label("").classes("text-caption ah-muted")
            client_progress = ui.linear_progress(value=0, show_value=False).classes("w-full")
            client_queue: list[str] = []
            client_syncing = {"active": False}

            def drain_client_progress() -> None:
                if not client_queue:
                    return
                client_hint.text = " → ".join(client_queue[-3:])
                client_queue.clear()

            def do_restart_client() -> None:
                """热更新已落盘，原地重启主服务进程让覆盖层生效。"""
                from app.desktop.restart import restart_client

                ui.notify("正在重启客户端，稍后页面会自动刷新…", type="positive")
                ui.run_javascript("setTimeout(() => location.reload(), 2500)")
                restart_client(delay=1.2)

            async def do_client_update() -> None:
                if client_syncing["active"]:
                    return
                client_syncing["active"] = True
                client_button.disable()
                client_queue.clear()
                client_hint.text = "准备检查客户端热更新…"
                client_progress.props("indeterminate")
                client_result: Any = None

                def on_client_progress(message: str) -> None:
                    client_queue.append(message)

                try:
                    client_result = await run.io_bound(
                        app_update.sync_on_start, settings, on_progress=on_client_progress
                    )
                    result = client_result
                    if result.updated:
                        cv = (
                            f"（代码版本 {result.client_version}）"
                            if result.client_version
                            else ""
                        )
                        note_text = notes_line(result.notes)
                        client_hint.text = (
                            f"已下载热更新 v{result.version}{cv}，点击「重启客户端」生效"
                            + (f" · {note_text}" if note_text else "")
                        )
                        client_status.text = app_update.status_text()
                        restart_button.set_visibility(True)
                        ui.notify(
                            ("客户端热更新：" + note_text if note_text else "客户端热更新已下载")
                            + "，请点「重启客户端」生效",
                            type="positive",
                        )
                    else:
                        client_hint.text = result.reason
                        ui.notify(
                            result.reason,
                            type="positive" if result.ok else "warning",
                        )
                finally:
                    client_progress.props(remove="indeterminate")
                    client_progress.value = (
                        1 if client_result is not None and client_result.ok else 0
                    )
                    client_syncing["active"] = False
                    client_button.enable()

            with ui.row().classes("w-full items-center gap-3 flex-wrap"):
                with ui.column().classes("gap-0"):
                    ui.label("客户端热更新").classes("ah-section-title")
                    client_status = ui.label(app_update.status_text()).classes(
                        "text-caption ah-muted"
                    )
                ui.space()
                client_button = ui.button(
                    "检查并更新", icon="system_update_alt", on_click=do_client_update
                ).classes("ah-btn").props("outline")
                restart_button = ui.button(
                    "重启客户端", icon="restart_alt", on_click=do_restart_client
                ).classes("ah-btn").props("color=primary")
                restart_button.set_visibility(False)

        def submit_activate(code: str, qq: str) -> None:
            """真正提交激活（已激活场景由二次确认框确认后才会调用）。"""
            from app.license import activate

            result = activate(code, qq, settings, machine_id=get_machine_id())
            if result.valid:
                code_input.value = ""
                ui.notify("激活成功，授权已保存", type="positive")
            else:
                ui.notify(result.reason, type="negative")
            refresh()

        def refresh() -> None:
            from app.license import license_status

            account_id, qq = current_qq()
            if not qq:
                if account_id is None:
                    status_label.text = "请先到「账号」页添加账号"
                else:
                    status_label.text = "该账号未填写 QQ 号，无法查询授权"
                    hint_label.text = (
                        "请到「账号」页为该账号补录 QQ 号或重新扫码登录，再回来激活。"
                    )
                status_label.classes(add="ah-badge-warning", remove="ah-badge-positive")
                activate_expansion.value = True
                return
            status = license_status(qq, settings, machine_id=get_machine_id())
            if status.valid:
                expires = _format_expiry(status.expires_at, settings.timezone)
                remaining = _format_remaining(status.expires_at, status.remaining_text)
                status_label.text = f"✅ 已授权 · 到期 {expires}（剩余 {remaining}）"
                status_label.classes(add="ah-badge-positive", remove="ah-badge-warning")
                hint_label.text = "可拉取新活动；到期后已下载活动仍可用到活动结束。"
                activate_expansion.value = False
            else:
                status_label.text = f"未授权：{status.reason}"
                status_label.classes(add="ah-badge-warning", remove="ah-badge-positive")
                hint_label.text = (
                    "输入激活码后点「激活」；一码最多可用于 2 台机器、QQ 数不限、无兑换截止期。"
                    "已激活的 QQ 用同一张码续期会叠加剩余时长，换用其他码会覆盖当前授权。"
                )
                activate_expansion.value = True

        def do_activate() -> None:
            from app.license import license_status

            _, qq = current_qq()
            if not qq:
                hint_label.text = "该账号未填写 QQ 号，请先到「账号」页补录或重新扫码登录"
                ui.notify("该账号未填写 QQ 号，无法激活", type="warning")
                return
            code = (code_input.value or "").strip()
            if not code:
                hint_label.text = "请输入激活码"
                return

            # 已激活时先二次确认，不静默提交。服务端按「是否同一张码」决定续期语义：
            # 同码续期会在剩余时长上叠加，换码则覆盖重置——两种结果都让用户先看清楚。
            current = license_status(qq, settings, machine_id=get_machine_id())
            if not current.valid:
                submit_activate(code, qq)
                return

            with ui.dialog() as confirm_dlg, ui.card().classes("ah-card q-pa-lg"):
                ui.label("确认再次激活？").classes("ah-title q-mb-sm")
                expires = _format_expiry(current.expires_at, settings.timezone)
                remaining = _format_remaining(
                    current.expires_at, current.remaining_text
                )
                ui.label(
                    f"账号 {qq} 已授权，到期 {expires}（剩余 {remaining}）。"
                ).classes("text-body2")
                ui.label(
                    "若填的是同一张激活码，会在剩余时长上叠加新码天数（剩余小时不浪费）；"
                    "若换用另一张码，则覆盖当前授权、从现在重新计时。"
                    "绑定机器码以本次激活为准。"
                ).classes("text-caption ah-muted q-mt-sm")
                with ui.row().classes("w-full justify-end q-mt-md gap-2"):

                    def confirm() -> None:
                        confirm_dlg.close()
                        submit_activate(code, qq)

                    ui.button("取消", on_click=confirm_dlg.close).classes("ah-btn").props("flat")
                    ui.button("确认激活", color="warning", on_click=confirm).classes("ah-btn")
            confirm_dlg.open()

        def on_accounts_changed() -> None:
            # 账号增删时同步选项；选中的账号若已删除则回退到默认，避免悬空。
            current = list_accounts()
            account_select.options = {
                a.id: f"#{a.id} {a.name}"
                + (f"（QQ {qq_plain(a.uin)}）" if _account_qq(a) else "（未填 QQ）")
                for a in current
            }
            if selected_id["id"] is None or not any(
                a.id == selected_id["id"] for a in current
            ):
                fallback = pick_default_account(settings)
                selected_id["id"] = fallback
                account_select.value = fallback
            refresh()

        ui.timer(0.1, drain_sync_progress)
        ui.timer(0.1, drain_client_progress)
        ui_state.subscribe(on_accounts_changed)
        refresh()
