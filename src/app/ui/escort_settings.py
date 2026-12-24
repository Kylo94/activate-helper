"""荣耀镖局活动专属设置弹窗：本地组队、手动队伍 ID 与队伍状态展示。

配置存账号扩展凭证与本地队伍缓存，执行时由 xinyue_escort 活动读取。
「谁点设置谁当队长」：选中本地另一个有登录态且未组队的账号作为队友，
先检测双方登录态，再由队长建队（或复用手机端已建的队伍）写缓存、队友按缓存加入。
"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import run, ui

from app import escort_team
from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog
from app.ui.escort_team_service import (
    EscortPartnerCandidate,
    EscortTeamBindError,
    EscortTeamStatus,
)

_SAVED_MODES = {
    escort_team.MODE_OFF,
    escort_team.MODE_LOCAL_LEADER,
    escort_team.MODE_LOCAL_MEMBER,
    escort_team.MODE_MANUAL,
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
    saved_mode = creds.get(escort_team.KEY_MODE, escort_team.MODE_OFF) or escort_team.MODE_OFF
    if saved_mode not in _SAVED_MODES:
        saved_mode = escort_team.MODE_OFF
    team_code_value = (
        creds.get(escort_team.KEY_TEAM_CODE, "")
        if saved_mode == escort_team.MODE_MANUAL
        else ""
    )

    def finish(message: str) -> None:
        ui.notify(message, type="positive")
        dlg.close()
        if on_saved:
            on_saved()

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
        "min-width:640px;max-width:760px"
    ):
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
        ).classes("ah-muted text-caption q-mb-sm")
        tickets_text = (
            "已配置" if tickets_ready else "未配置，请先到「账号」页完成心悦扫码登录"
        )
        ui.label("心悦票据：" + tickets_text).classes(
            "ah-badge ah-badge-positive" if tickets_ready else "ah-badge ah-badge-warning"
        )

        ui.label("当前队伍状态").classes("ah-section-title q-mt-md")
        with ui.column().classes("w-full gap-1") as status_slot:
            ui.spinner(size="sm")
            ui.label("正在查询队伍状态…").classes("ah-muted text-caption")

        with ui.column().classes("w-full gap-2") as bind_slot:
            pass

        def render_bind_area(
            candidates: list[EscortPartnerCandidate], *, in_team: bool = False
        ) -> None:
            bind_slot.clear()
            with bind_slot:
                ui.label(
                    "队长：同步已有队伍到本地缓存" if in_team
                    else "本地固定队（当前账号作为队长）"
                ).classes("ah-section-title q-mt-sm")
                ready = [c for c in candidates if c.ready]
                blocked = [c for c in candidates if not c.ready]
                ui.label(
                    "谁点设置谁就是队长；选中本地另一个有登录态且未组队的账号作为队友。"
                    "保存时会先检测双方登录态，再由队长建队或复用已有队伍，队友按队伍缓存加入。"
                    + ("若队伍是在手机端手动创建的，点下方按钮手填队伍 ID 写入缓存即可。"
                       if in_team else "")
                ).classes("ah-muted text-caption")

                options = {c.account_id: c.name for c in ready}
                partner = ui.select(
                    options,
                    value=next(iter(options), None),
                    label="选择本地队友",
                ).classes("w-full") if options else None
                if not options:
                    ui.label(
                        "暂无可组队的本地账号（需登录态正常、心悦票据齐备且未加入队伍）"
                    ).classes("ah-badge ah-badge-warning text-caption")
                joined = [c for c in blocked if c.same_team]
                for c in joined:
                    ui.label(f"✅ {c.name}{c.reason}（与当前队长同队）").classes(
                        "ah-badge ah-badge-positive text-caption"
                    )
                unavailable = [c for c in blocked if not c.same_team]
                if unavailable:
                    reasons = "；".join(f"{c.name}：{c.reason}" for c in unavailable)
                    ui.label(f"其他账号暂不可用：{reasons}").classes(
                        "ah-muted text-caption"
                    )

                # 队长已在手机端手动建队时，本地缓存无队伍 ID，可点击展开手动填写
                with ui.row().classes("w-full items-center"):
                    toggle_btn = ui.button(
                        "手动填写已有队伍 ID", icon="edit",
                    ).props("flat dense color=primary")
                manual_id_row = ui.row().classes("w-full items-center gap-2")
                manual_id_row.set_visibility(False)
                with manual_id_row:
                    manual_team_id = ui.input(
                        "队长已创建的队伍 ID（手机端建队时填，保存后写入队伍缓存）",
                        placeholder="如 DNF1704679425RLDV6I",
                    ).classes("w-full")
                    manual_team_id.props("clearable")

                def toggle_manual() -> None:
                    manual_id_row.set_visibility(not manual_id_row.visible)

                toggle_btn.on_click(toggle_manual)

                async def bind_local() -> None:
                    if partner is None or partner.value is None:
                        ui.notify("请先选择本地队友", type="warning")
                        return
                    try:
                        team_code = await run.io_bound(
                            services.bind_local_escort_team,
                            account_id,
                            int(partner.value),
                            settings,
                            team_code_override=(manual_team_id.value or "").strip(),
                        )
                    except EscortTeamBindError as exc:
                        ui.notify(str(exc), type="negative")
                        return
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"本地组队失败：{exc}", type="negative")
                        return
                    finish(f"本地组队成功，队伍 ID：{team_code}")

                if in_team:
                    def save_cache_only() -> None:
                        code = (manual_team_id.value or "").strip()
                        if not code:
                            ui.notify("请先填写已有的队伍 ID", type="warning")
                            return
                        escort_team.write_team_cache(account_id, code)
                        finish(f"队伍 ID {code} 已写入本地缓存，队友将按缓存加入")

                    with ui.row().classes("w-full gap-2"):
                        ui.button(
                            "写入缓存并绑定队友", icon="link", on_click=bind_local,
                        ).props("color=primary").classes("ah-btn")
                        ui.button(
                            "仅保存队伍 ID", icon="save", on_click=save_cache_only,
                        ).props("flat")
                    return

                ui.button(
                    "绑定并组队", icon="link", on_click=bind_local,
                ).props("color=primary").classes("ah-btn")

                ui.element("div").classes("w-full ah-activity-col-sep")
                ui.label("或者：填写队伍 ID 手动互组").classes("ah-section-title")
                team_code = ui.input(
                    "队伍 ID（填队友创建的队伍号；留空则由自己建队）",
                    value=team_code_value,
                ).classes("w-full")
                team_code.props("clearable")

                def save_manual() -> None:
                    try:
                        services.set_credential_value(
                            account_id, escort_team.KEY_MODE,
                            escort_team.MODE_MANUAL, settings,
                        )
                        services.set_credential_value(
                            account_id, escort_team.KEY_TEAM_CODE,
                            (team_code.value or "").strip(), settings,
                        )
                        services.clear_credential_value(account_id, escort_team.KEY_PARTNER)
                        services.clear_credential_value(account_id, "xy_match_server")
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"保存失败：{exc}", type="negative")
                        return
                    finish("荣耀镖局设置已保存")

                with ui.row().classes("w-full justify-end gap-2 q-mt-sm"):
                    ui.button(
                        "仅个人运镖", on_click=lambda: _save_off(account_id, settings, finish),
                    ).props("flat")
                    ui.button(
                        "保存队伍 ID", icon="save", on_click=save_manual,
                    ).classes("ah-btn").props("color=primary")

        def _save_off(
            aid: int, st: Settings, done: Callable[[str], None]
        ) -> None:
            try:
                services.set_credential_value(aid, escort_team.KEY_MODE, escort_team.MODE_OFF, st)
                services.clear_credential_value(aid, escort_team.KEY_PARTNER)
                services.clear_credential_value(aid, escort_team.KEY_TEAM_CODE)
                services.clear_credential_value(aid, "xy_match_server")
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"保存失败：{exc}", type="negative")
                return
            done("已切换为仅个人运镖")

        async def load_state() -> None:
            try:
                status, candidates = await run.io_bound(
                    _load_status_and_candidates, account_id, settings
                )
            except Exception as exc:  # noqa: BLE001
                status_slot.clear()
                with status_slot:
                    ui.label(f"队伍状态查询失败：{exc}").classes(
                        "ah-badge ah-badge-warning text-caption"
                    )
                return
            status_slot.clear()
            with status_slot:
                if status.in_team:
                    ui.label(f"✅ {status.detail}").classes(
                        "ah-badge ah-badge-positive"
                    )
                    ui.label(
                        "队伍每周会自动解散；解散后回到本页可重新绑定本地队友或填写队伍 ID。"
                    ).classes("ah-muted text-caption")
                    # 队友端只展示状态；队长端（含手机端已建队）允许手填 ID 写缓存并绑定队友
                    if saved_mode != escort_team.MODE_LOCAL_MEMBER:
                        render_bind_area(candidates, in_team=True)
                else:
                    ui.label(f"⏭ {status.detail}").classes(
                        "ah-badge ah-badge-warning"
                    )
                    render_bind_area(candidates)

        ui.timer(0, load_state, once=True)
        with ui.row().classes("w-full justify-end q-mt-md"):
            ui.button("关闭", on_click=dlg.close).props("flat")
    dlg.open()


def _load_status_and_candidates(
    account_id: int, settings: Settings
) -> tuple[EscortTeamStatus, list[EscortPartnerCandidate]]:
    """在后台线程一次性查询队伍状态与本地候选队友。"""
    status = services.query_escort_team_status(account_id, settings)
    return status, services.escort_partner_candidates(account_id, settings)
