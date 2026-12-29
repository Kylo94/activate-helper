"""心悦战场活动专属设置弹窗：四种组队方案与手动查询队伍状态。

配置存账号扩展凭证与本地队伍缓存，执行时由 xinyue_escort 活动读取。
方案分为：本地账号组队、输入队伍 ID 加入、创建队伍、批量加入（预留）。
打开弹窗不自动发起网络请求（官方查询接口有节流且耗时），由用户按需点击查询。
所有异步/写操作都有加载动画与内联结果反馈，期间禁用操作控件，避免并发写冲突。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from nicegui import run, ui

from app import escort_team
from app.accounts import list_accounts
from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog
from app.ui.escort_team_service import (
    EscortTeamActionError,
    EscortTeamBindError,
    EscortTeamStatus,
)

_SAVED_MODES = {
    escort_team.MODE_OFF,
    escort_team.MODE_LOCAL_LEADER,
    escort_team.MODE_LOCAL_MEMBER,
    escort_team.MODE_MANUAL,
}

_CARD_STYLE = (
    "border:1px solid var(--ah-border);border-radius:12px;"
    "background:var(--ah-surface-2)"
)

_ControlT = TypeVar("_ControlT", bound=ui.element)


class _DialogGuard:
    """弹窗内写操作的互斥与一次性收尾保护。"""

    def __init__(self) -> None:
        self.busy = False
        self.finished = False

    def begin(self) -> bool:
        """尝试占用操作权；已有操作在进行或弹窗已收尾时返回 False。"""
        if self.busy or self.finished:
            return False
        self.busy = True
        return True

    def end(self) -> None:
        self.busy = False

    def finish_once(self) -> bool:
        """标记弹窗已成功收尾，保证只通知/关闭/刷新一次。"""
        if self.finished or self.busy:
            return False
        self.finished = True
        return True


def open_escort_dialog(
    account_id: int,
    settings: Settings,
    on_saved: Callable[[], None] | None = None,
    account_options: dict[int, str] | None = None,
) -> None:
    """打开心悦战场设置弹窗；保存后可选回调刷新页面。"""
    creds = services.list_credential_values(account_id, settings)
    tickets_ready = all(creds.get(k) for k in ("xy_openid", "xy_token"))
    saved_mode = creds.get(escort_team.KEY_MODE, escort_team.MODE_OFF) or escort_team.MODE_OFF
    if saved_mode not in _SAVED_MODES:
        saved_mode = escort_team.MODE_OFF
    partner_id = str(creds.get(escort_team.KEY_PARTNER, "") or "").strip()
    team_code_value = (
        creds.get(escort_team.KEY_TEAM_CODE, "")
        if saved_mode == escort_team.MODE_MANUAL
        else ""
    )

    accounts = list_accounts()
    name_by_id = {a.id: a.name for a in accounts}
    other_accounts = [a for a in accounts if a.id != account_id]

    def display_name(account_value: str) -> str:
        value = str(account_value or "").strip()
        if not value:
            return "未指定"
        if value.isdigit() and int(value) in name_by_id:
            return name_by_id[int(value)]
        return f"#{value}"

    def saved_label() -> str:
        if saved_mode == escort_team.MODE_LOCAL_LEADER:
            return f"本地组队 · 队长（队友：{display_name(partner_id)}）"
        if saved_mode == escort_team.MODE_LOCAL_MEMBER:
            return f"本地组队 · 队员（队长：{display_name(partner_id)}）"
        if saved_mode == escort_team.MODE_MANUAL:
            if team_code_value:
                return f"输入队伍 ID（{team_code_value}）"
            return "创建队伍（无队伍时自动建队）"
        return "个人运镖（未组队）"

    guard = _DialogGuard()
    controls: list[ui.element] = []

    def register(control: _ControlT) -> _ControlT:
        controls.append(control)
        return control

    def set_busy(value: bool) -> None:
        for control in controls:
            try:
                toggle = getattr(control, "disable" if value else "enable", None)
                if callable(toggle):
                    toggle()
            except Exception:  # noqa: BLE001 - 已随局部重绘移除的控件忽略
                pass

    def try_begin() -> bool:
        if guard.begin():
            return True
        ui.notify("正在处理中，请等待当前操作完成", type="warning")
        return False

    def copy_text(text: str, what: str = "队伍 ID") -> None:
        value = (text or "").strip()
        if not value:
            return
        ui.clipboard.write(value)
        ui.notify(f"已复制{what}：{value}", type="positive")

    def set_msg(label: ui.label, text: str, *, status: str = "neutral") -> None:
        classes = {
            "neutral": "text-caption ah-muted",
            "positive": "text-caption text-positive",
            "negative": "text-caption text-negative",
        }
        label.classes(replace=classes.get(status, classes["neutral"]))
        label.text = text

    status_state = {"code": ""}
    created_state = {"code": ""}

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
        "min-width:640px;max-width:720px"
    ):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("心悦战场设置").classes("ah-title")
            ui.button(icon="close", on_click=dlg.close).props("flat round dense")

        if account_options and len(account_options) > 1:

            def switch_account(e: object) -> None:
                new_id = getattr(e, "value", None)
                if new_id is None or int(new_id) == account_id:
                    return
                if guard.busy:
                    ui.notify("正在处理中，请稍候再切换账号", type="warning")
                    return
                dlg.close()
                open_escort_dialog(int(new_id), settings, on_saved, account_options)

            with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                ui.label("配置账号").classes("ah-muted text-caption")
                register(
                    ui.select(
                        account_options, value=account_id,
                        on_change=switch_account,
                    ).props("outlined dense").classes("col-grow")
                )

        with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
            ui.label("心悦票据").classes("ah-muted text-caption")
            ui.label("已配置" if tickets_ready else "未配置").classes(
                "ah-badge ah-badge-positive"
                if tickets_ready
                else "ah-badge ah-badge-warning"
            )
            if not tickets_ready:
                ui.label("请先到「账号」页完成心悦扫码").classes(
                    "ah-muted text-caption"
                )

        saved_summary = ui.label(f"当前方案：{saved_label()}").classes(
            "ah-muted text-caption"
        )

        # ---- 手动查询队伍状态（打开弹窗时不自动查询） ----
        with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
            ui.label("队伍状态").classes("ah-section-title")
            status_badge = ui.label("未查询").classes("ah-badge")
            status_spinner = ui.spinner(size="xs")
            status_spinner.set_visibility(False)
            query_btn = register(
                ui.button("查询队伍", icon="search").props("flat dense color=primary")
            )
            status_copy_btn = ui.button(
                icon="content_copy",
                on_click=lambda: copy_text(status_state["code"]),
            ).props("flat dense")
            status_copy_btn.tooltip("复制队伍 ID")
            status_copy_btn.set_visibility(False)

        def apply_status_success(code: str) -> None:
            status_state["code"] = code
            status_badge.classes(replace="ah-badge ah-badge-positive")
            status_badge.text = f"已加入队伍 {code}"
            status_copy_btn.set_visibility(True)

        def apply_status_from_result(status: EscortTeamStatus) -> None:
            if status.in_team and status.team_code:
                apply_status_success(status.team_code)
                return
            status_state["code"] = ""
            status_copy_btn.set_visibility(False)
            detail = status.detail or "未加入队伍"
            warning = any(
                word in detail
                for word in ("失败", "未配置", "未绑定", "失效", "无法", "请先")
            )
            status_badge.classes(
                replace="ah-badge ah-badge-warning" if warning else "ah-badge"
            )
            status_badge.text = detail

        async def do_query() -> None:
            if not try_begin():
                return
            set_busy(True)
            status_spinner.set_visibility(True)
            status_badge.classes(replace="ah-badge ah-badge-info")
            status_badge.text = "查询中…"
            status_copy_btn.set_visibility(False)
            try:
                status = await run.io_bound(
                    services.query_escort_team_status, account_id, settings
                )
            except Exception as exc:  # noqa: BLE001
                guard.end()
                set_busy(False)
                status_spinner.set_visibility(False)
                status_state["code"] = ""
                status_badge.classes(replace="ah-badge ah-badge-warning")
                status_badge.text = f"查询失败：{exc}"
                return
            guard.end()
            set_busy(False)
            status_spinner.set_visibility(False)
            apply_status_from_result(status)

        query_btn.on_click(do_query)

        # ---- 四种组队方案 ----
        with ui.column().classes("w-full gap-3 q-mt-md"):
            # 方案 1：本地账号组队
            with ui.column().classes("w-full gap-2 q-pa-md").style(_CARD_STYLE):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("1").classes("ah-badge ah-badge-primary")
                    ui.label("本地账号组队").style("font-weight:700")
                    if saved_mode in (
                        escort_team.MODE_LOCAL_LEADER,
                        escort_team.MODE_LOCAL_MEMBER,
                    ):
                        ui.label("当前方案").classes("ah-badge ah-badge-positive")

                local_msg = ui.label("").classes("text-caption ah-muted")
                if other_accounts:
                    default_partner = next(
                        (
                            a.id
                            for a in other_accounts
                            if str(a.id) == partner_id
                        ),
                        other_accounts[0].id,
                    )
                    with ui.row().classes("w-full items-center gap-2 no-wrap"):
                        partner_select = register(
                            ui.select(
                                {a.id: a.name for a in other_accounts},
                                value=default_partner,
                                label="队友账号（当前账号为队长）",
                            ).props("outlined dense").classes("col-grow")
                        )
                        local_btn = register(
                            ui.button("组队", icon="link").props("color=primary")
                        )

                    async def bind_local() -> None:
                        if partner_select.value is None:
                            ui.notify("请先选择队友账号", type="warning")
                            return
                        if not try_begin():
                            return
                        member_id = int(partner_select.value)
                        set_busy(True)
                        local_btn.props("loading")
                        set_msg(local_msg, "正在组队，请稍候…")
                        try:
                            code = await run.io_bound(
                                services.bind_local_escort_team,
                                account_id,
                                member_id,
                                settings,
                            )
                        except EscortTeamBindError as exc:
                            guard.end()
                            set_busy(False)
                            local_btn.props(remove="loading")
                            set_msg(local_msg, f"组队失败：{exc}", status="negative")
                            return
                        except Exception as exc:  # noqa: BLE001
                            guard.end()
                            set_busy(False)
                            local_btn.props(remove="loading")
                            set_msg(local_msg, f"组队失败：{exc}", status="negative")
                            return
                        guard.end()
                        set_busy(False)
                        local_btn.props(remove="loading")
                        set_msg(
                            local_msg,
                            f"组队成功，队伍 ID：{code}",
                            status="positive",
                        )
                        saved_summary.text = (
                            "当前方案：本地组队 · 队长"
                            f"（队友：{display_name(str(member_id))}）"
                        )
                        apply_status_success(code)
                        if on_saved:
                            on_saved()

                    local_btn.on_click(bind_local)
                else:
                    ui.label("本地没有其他账号可作为队友").classes(
                        "ah-muted text-caption"
                    )

            # 方案 2：输入队伍 ID 加入
            with ui.column().classes("w-full gap-2 q-pa-md").style(_CARD_STYLE):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("2").classes("ah-badge ah-badge-primary")
                    ui.label("输入队伍 ID 加入").style("font-weight:700")
                    if saved_mode == escort_team.MODE_MANUAL and team_code_value:
                        ui.label("当前方案").classes("ah-badge ah-badge-positive")

                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    join_input = register(
                        ui.input(
                            label="队伍 ID", value=team_code_value,
                            placeholder="粘贴或输入队伍 ID",
                        ).props("outlined dense clearable").classes("col-grow")
                    )
                    join_btn = register(
                        ui.button("尝试加入队伍", icon="login").props("color=primary")
                    )
                join_msg = ui.label("").classes("text-caption ah-muted")

                async def join_team() -> None:
                    code = (join_input.value or "").strip()
                    if not code:
                        ui.notify("请输入队伍 ID", type="warning")
                        return
                    if not try_begin():
                        return
                    set_busy(True)
                    join_btn.props("loading")
                    set_msg(join_msg, "正在尝试加入队伍，请稍候…")
                    try:
                        matched = await run.io_bound(
                            services.join_escort_team, account_id, code, settings
                        )
                    except EscortTeamActionError as exc:
                        guard.end()
                        set_busy(False)
                        join_btn.props(remove="loading")
                        set_msg(join_msg, f"加入失败：{exc}", status="negative")
                        return
                    except Exception as exc:  # noqa: BLE001
                        guard.end()
                        set_busy(False)
                        join_btn.props(remove="loading")
                        set_msg(join_msg, f"加入失败：{exc}", status="negative")
                        return
                    guard.end()
                    set_busy(False)
                    join_btn.props(remove="loading")
                    set_msg(
                        join_msg,
                        f"已加入队伍 {matched}",
                        status="positive",
                    )
                    saved_summary.text = f"当前方案：输入队伍 ID（{matched}）"
                    apply_status_success(matched)
                    if on_saved:
                        on_saved()

                join_btn.on_click(join_team)

            # 方案 3：创建队伍
            with ui.column().classes("w-full gap-2 q-pa-md").style(_CARD_STYLE):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("3").classes("ah-badge ah-badge-primary")
                    ui.label("创建队伍").style("font-weight:700")
                    if saved_mode == escort_team.MODE_MANUAL and not team_code_value:
                        ui.label("当前方案").classes("ah-badge ah-badge-positive")

                with ui.row().classes("w-full items-center gap-2"):
                    create_btn = register(
                        ui.button("创建队伍", icon="group_add").props("color=primary")
                    )
                    created_label = ui.label("").style("font-weight:700")
                    copy_btn = ui.button(
                        "复制", icon="content_copy",
                        on_click=lambda: copy_text(created_state["code"]),
                    ).props("flat dense color=primary")
                    copy_btn.set_visibility(False)
                create_msg = ui.label("").classes("text-caption ah-muted")

                async def create_team() -> None:
                    if not try_begin():
                        return
                    set_busy(True)
                    create_btn.props("loading")
                    set_msg(create_msg, "正在创建队伍，请稍候…")
                    try:
                        result = await run.io_bound(
                            services.create_escort_team, account_id, settings
                        )
                    except EscortTeamActionError as exc:
                        guard.end()
                        set_busy(False)
                        create_btn.props(remove="loading")
                        set_msg(create_msg, f"创建失败：{exc}", status="negative")
                        return
                    except Exception as exc:  # noqa: BLE001
                        guard.end()
                        set_busy(False)
                        create_btn.props(remove="loading")
                        set_msg(create_msg, f"创建失败：{exc}", status="negative")
                        return
                    guard.end()
                    set_busy(False)
                    create_btn.props(remove="loading")
                    created_state["code"] = result.team_code
                    created_label.text = result.team_code
                    copy_btn.set_visibility(True)
                    set_msg(create_msg, result.message, status="positive")
                    if result.created:
                        saved_summary.text = "当前方案：创建队伍（无队伍时自动建队）"
                    apply_status_success(result.team_code)
                    if result.created and on_saved:
                        on_saved()

                create_btn.on_click(create_team)

            # 方案 4：预留
            with ui.column().classes("w-full gap-1 q-pa-md").style(
                _CARD_STYLE + ";opacity:.65"
            ):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("4").classes("ah-badge ah-badge-primary")
                    ui.label("批量加入").style("font-weight:700")
                    ui.label("预留 · 实验性").classes("ah-badge ah-badge-warning")
                ui.label("预留：后续支持批量队伍 ID 自动尝试加入").classes(
                    "ah-muted text-caption"
                )

        # ---- 底部 ----
        with ui.row().classes("w-full items-center justify-between q-mt-md"):
            with ui.row().classes("items-center gap-2"):
                ui.label("不组队时：").classes("ah-muted text-caption")
                personal_btn = register(
                    ui.button("个人运镖", icon="directions_run").props(
                        "flat dense color=primary"
                    )
                )
            ui.button("关闭", on_click=dlg.close).props("flat")

        async def save_personal() -> None:
            if not try_begin():
                return
            set_busy(True)
            try:
                await run.io_bound(
                    services.set_credential_value,
                    account_id,
                    escort_team.KEY_MODE,
                    escort_team.MODE_OFF,
                    settings,
                )
                services.clear_credential_value(account_id, escort_team.KEY_PARTNER)
                services.clear_credential_value(
                    account_id, escort_team.KEY_TEAM_CODE
                )
                services.clear_credential_value(account_id, "xy_match_server")
            except Exception as exc:  # noqa: BLE001
                guard.end()
                set_busy(False)
                ui.notify(f"保存失败：{exc}", type="negative")
                return
            guard.end()
            set_busy(False)
            saved_summary.text = "当前方案：个人运镖（未组队）"
            ui.notify("已切换为个人运镖", type="positive")
            if on_saved:
                on_saved()

        personal_btn.on_click(save_personal)

    dlg.open()
