"""心悦战场活动专属设置弹窗：本地组队、手动队伍 ID 与队伍状态展示。

配置存账号扩展凭证与本地队伍缓存，执行时由 xinyue_escort 活动读取。
「谁点设置谁当队长」：选中本地另一个有登录态且未组队的账号作为队友，
先检测双方登录态，再由队长建队（或复用手机端已建的队伍）写缓存、队友按缓存加入。

弹窗交互约定：
- 一键绑定是唯一推荐入口；手动保存队伍 ID 收进折叠区，并明确标注适用场景。
- 所有异步/写操作都有加载动画、阶段进度与内联结果反馈，期间禁用全部操作按钮，
  避免用户在长时间等待中重复点击不同按钮造成并发写冲突（曾出现「保存失败」但
  后台绑定最终成功、提示与实际结果相反的情况）。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import TypeVar

from nicegui import run, ui

from app import escort_team
from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog
from app.ui.escort_team_service import (
    EscortPartnerCandidate,
    EscortTeamBindError,
)

_SAVED_MODES = {
    escort_team.MODE_OFF,
    escort_team.MODE_LOCAL_LEADER,
    escort_team.MODE_LOCAL_MEMBER,
    escort_team.MODE_MANUAL,
}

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
    """打开心悦战场设置弹窗；保存后可选回调刷新页面。

    ``account_options`` 提供时弹窗顶部显示账号选择器，切换后按新账号重开。
    """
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
    cached_team_code = ""
    if saved_mode == escort_team.MODE_LOCAL_LEADER:
        cached_team_code = escort_team.read_team_cache(account_id)
    elif saved_mode == escort_team.MODE_LOCAL_MEMBER and partner_id.isdigit():
        cached_team_code = escort_team.read_team_cache(int(partner_id))

    guard = _DialogGuard()
    progress: deque[str] = deque()
    static_controls: list[ui.element] = []
    dynamic_controls: list[ui.element] = []
    progress_text: ui.label | None = None
    loading_stage = "正在查询队伍状态…"
    loading_seconds = 0

    def register(control: _ControlT, *, dynamic: bool = True) -> _ControlT:
        (dynamic_controls if dynamic else static_controls).append(control)
        return control

    def set_busy(value: bool) -> None:
        for control in (*static_controls, *dynamic_controls):
            try:
                method = "disable" if value else "enable"
                toggle = getattr(control, method, None)
                if callable(toggle):
                    toggle()
            except Exception:  # noqa: BLE001 - 已随局部重绘移除的控件忽略
                pass

    def show_progress(visible: bool, message: str = "") -> None:
        if progress_row is not None:
            progress_row.set_visibility(visible)
        if progress_text is not None and message:
            progress_text.text = message

    def set_action_msg(message: str, *, status: str = "neutral") -> None:
        styles = {
            "neutral": "text-caption ah-muted",
            "positive": "text-caption text-positive",
            "negative": "text-caption text-negative",
        }
        action_msg.classes(replace=styles.get(status, styles["neutral"]))
        action_msg.text = message

    def stop_timers() -> None:
        loading_timer.deactivate()
        progress_timer.deactivate()

    def finish(message: str) -> None:
        guard.end()
        if not guard.finish_once():
            return
        set_busy(False)
        show_progress(False)
        stop_timers()
        set_action_msg(message, status="positive")
        ui.notify(message, type="positive")
        dlg.close()
        if on_saved:
            on_saved()

    def fail(message: str) -> None:
        set_action_msg(message, status="negative")
        ui.notify(message, type="negative")

    def try_begin() -> bool:
        if guard.begin():
            return True
        if not guard.finished:
            ui.notify("正在处理中，请等待当前操作完成", type="warning")
        return False

    def drain_progress() -> None:
        """把后台线程投递的阶段文案安全地在事件循环里刷新。"""
        latest: str | None = None
        while progress:
            latest = progress.popleft()
        if latest is None:
            return
        if loading_timer.active:
            nonlocal loading_stage
            loading_stage = latest
            loading_label.text = f"{loading_stage} 已等待 {loading_seconds} 秒"
        elif progress_text is not None:
            progress_text.text = latest

    def tick_loading() -> None:
        nonlocal loading_seconds
        loading_seconds += 1
        loading_label.text = f"{loading_stage} 已等待 {loading_seconds} 秒"

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
        "min-width:640px;max-width:760px"
    ):
        ui.label("心悦战场设置").classes("ah-title q-mb-sm")
        if account_options and len(account_options) > 1:

            def switch_account(e: object) -> None:
                new_id = getattr(e, "value", None)
                if new_id is None or int(new_id) == account_id:
                    return
                if guard.busy:
                    ui.notify("正在处理中，请稍候再切换账号", type="warning")
                    return
                stop_timers()
                dlg.close()
                open_escort_dialog(int(new_id), settings, on_saved, account_options)

            register(
                ui.select(
                    account_options, value=account_id, label="配置账号",
                    on_change=switch_account,
                ).classes("w-full"),
                dynamic=False,
            )
        ui.label(
            "运镖/抽奖不需要抓包密文；只要心悦票据和道聚城绑定角色即可。"
        ).classes("ah-muted text-caption q-mb-sm")
        tickets_text = (
            "已配置" if tickets_ready else "未配置，请先到「账号」页完成心悦扫码登录"
        )
        ui.label("心悦票据：" + tickets_text).classes(
            "ah-badge ah-badge-positive" if tickets_ready else "ah-badge ah-badge-warning"
        )
        ui.label(
            "心悦战场只使用心悦票据与道聚城 QC，不依赖 QQ 主态 skey。"
        ).classes("ah-muted text-caption q-mb-sm")

        with ui.column().classes("w-full gap-1 q-mb-sm"):
            if saved_mode == escort_team.MODE_LOCAL_LEADER:
                partner_text = f"队友账号 #{partner_id}" if partner_id else "未指定队友"
                ui.label(
                    f"每周自动组队：已开启 · 当前是队长（{partner_text}）"
                ).classes("ah-badge ah-badge-positive")
                ui.label(
                    "每周队伍会自动解散；解散后运行本账号脚本会自动重新建队并更新队伍缓存"
                    f"（当前缓存：{cached_team_code or '暂无'}），队友随后运行会自动加入。"
                ).classes("ah-muted text-caption")
            elif saved_mode == escort_team.MODE_LOCAL_MEMBER:
                leader_text = f"队长账号 #{partner_id}" if partner_id else "队长账号未指定"
                ui.label(
                    f"每周自动组队：已开启 · 当前是队员（{leader_text}）"
                ).classes("ah-badge ah-badge-positive")
                ui.label(
                    "每周队伍解散后先运行队长账号（自动建队并更新缓存），"
                    f"再运行本账号会自动按缓存加入（当前缓存：{cached_team_code or '暂无'}）。"
                ).classes("ah-muted text-caption")
            elif saved_mode == escort_team.MODE_MANUAL:
                ui.label(
                    f"组队模式：手动队伍 ID（{team_code_value or '未填写'}），不会自动建队/重组"
                ).classes("ah-badge")
            else:
                ui.label("每周自动组队：未开启（当前为个人运镖）").classes(
                    "ah-badge ah-badge-warning"
                )
                ui.label(
                    "完成下方「绑定并组队」或把已有同队队友设为固定队后，"
                    "每周运行脚本会自动检测队伍解散并重新组队。"
                ).classes("ah-muted text-caption")

        with ui.row().classes("w-full items-center justify-between"):
            ui.label("当前队伍状态").classes("ah-section-title q-mt-md")
            register(
                ui.button(
                    "", icon="refresh", on_click=lambda: load_state()
                ).props("flat dense color=primary").tooltip("重新查询队伍状态"),
                dynamic=False,
            )

        with ui.column().classes("w-full gap-1") as status_slot:
            with ui.row().classes("w-full items-center gap-2"):
                ui.spinner(size="sm")
                loading_label = ui.label(loading_stage).classes("ah-muted text-caption")

        # 计时器挂在稳定槽位，避免 status_slot.clear() 删除后刷新按钮无法再激活
        loading_timer = ui.timer(1.0, tick_loading)

        with ui.column().classes("w-full gap-2") as bind_slot:
            ui.label("正在检测本地队友登录态与队伍状态…").classes("ah-muted text-caption")

        progress_row = ui.row().classes("w-full items-center gap-2 q-mt-sm")
        progress_row.set_visibility(False)
        with progress_row:
            ui.spinner(size="xs")
            progress_text = ui.label("").classes("ah-muted text-caption")

        action_msg = ui.label("").classes("text-caption")
        progress_timer = ui.timer(0.2, drain_progress)

        def render_bind_area(
            candidates: list[EscortPartnerCandidate],
            *,
            in_team: bool = False,
            team_code: str = "",
        ) -> None:
            dynamic_controls.clear()
            bind_slot.clear()
            with bind_slot:
                ui.label(
                    "同步已有队伍并绑定队友" if in_team
                    else "本地固定队（推荐：一键绑定）"
                ).classes("ah-section-title q-mt-sm")
                ready = [c for c in candidates if c.ready]
                blocked = [c for c in candidates if not c.ready]
                ui.label(
                    "当前账号作为队长；点击下方按钮后会自动检测双方心悦票据"
                    "与道聚城登录态（不依赖 QQ 主态 skey），再由队长建队或复用队伍、"
                    "让队友加入，一次完成，无需再点其他保存按钮。"
                    + (
                        "当前账号已在队伍中，可直接把队伍同步到本地并绑定队友。"
                        if in_team else ""
                    )
                ).classes("ah-muted text-caption")

                options = {c.account_id: c.name for c in ready}
                partner = (
                    register(
                        ui.select(
                            options,
                            value=next(iter(options), None),
                            label="选择本地队友",
                        ).classes("w-full")
                    )
                    if options else None
                )
                if not options:
                    ui.label(
                        "暂无可组队的本地账号（需登录态正常、心悦票据齐备且未加入队伍）"
                    ).classes("ah-badge ah-badge-warning text-caption")
                joined = [c for c in blocked if c.same_team]
                for c in joined:
                    ui.label(f"✅ {c.name}{c.reason}（与当前队长同队）").classes(
                        "ah-badge ah-badge-positive text-caption"
                    )
                if in_team and joined and saved_mode != escort_team.MODE_LOCAL_MEMBER:
                    joined_options = {c.account_id: c.name for c in joined}
                    same_team_partner = register(
                        ui.select(
                            joined_options,
                            value=next(iter(joined_options)),
                            label="同队本地队友（保存后成为每周固定队友）",
                        ).classes("w-full")
                    )

                    def save_weekly_auto() -> None:
                        if not try_begin():
                            return
                        code = (team_code or "").strip()
                        if not code:
                            guard.end()
                            ui.notify("当前队伍 ID 为空，请刷新队伍状态后重试", type="warning")
                            return
                        partner_value = same_team_partner.value
                        if partner_value is None:
                            guard.end()
                            ui.notify("请先选择同队队友", type="warning")
                            return
                        partner_account = int(partner_value)
                        set_busy(True)
                        set_action_msg("正在保存每周自动组队配置…")
                        try:
                            escort_team.write_team_cache(
                                account_id, code, member_account_id=partner_account
                            )
                            services.set_credential_value(
                                account_id, escort_team.KEY_MODE,
                                escort_team.MODE_LOCAL_LEADER, settings,
                            )
                            services.set_credential_value(
                                account_id, escort_team.KEY_PARTNER,
                                str(partner_account), settings,
                            )
                            services.clear_credential_value(
                                account_id, escort_team.KEY_TEAM_CODE
                            )
                            services.set_credential_value(
                                partner_account, escort_team.KEY_MODE,
                                escort_team.MODE_LOCAL_MEMBER, settings,
                            )
                            services.set_credential_value(
                                partner_account, escort_team.KEY_PARTNER,
                                str(account_id), settings,
                            )
                            services.clear_credential_value(
                                partner_account, escort_team.KEY_TEAM_CODE
                            )
                        except Exception as exc:  # noqa: BLE001
                            guard.end()
                            set_busy(False)
                            fail(f"保存失败：{exc}")
                            return
                        guard.end()
                        finish(
                            f"已设为每周自动组队（队伍 {code}）：每周解散后先运行本账号"
                            "自动建队，队友再运行会自动加入"
                        )

                    register(
                        ui.button(
                            "设为每周自动组队（每周解散后自动重建）", icon="autorenew",
                            on_click=save_weekly_auto,
                        ).props("color=primary").classes("ah-btn")
                    )
                unavailable = [c for c in blocked if not c.same_team]
                if unavailable:
                    reasons = "；".join(f"{c.name}：{c.reason}" for c in unavailable)
                    ui.label(f"其他账号暂不可用：{reasons}").classes(
                        "ah-muted text-caption"
                    )

                # 队长已在手机端手动建队时，本地缓存无队伍 ID，可手动指定
                manual_id_row = ui.row().classes("w-full items-center gap-2")
                if in_team:
                    manual_id_row.set_visibility(True)
                else:
                    manual_id_row.set_visibility(False)
                    register(
                        ui.button(
                            "手机端已建队？手动指定队伍 ID", icon="edit",
                        ).props("flat dense color=primary")
                    ).on_click(lambda: manual_id_row.set_visibility(not manual_id_row.visible))
                with manual_id_row:
                    manual_team_id = register(
                        ui.input(
                            "队长已有队伍 ID（手机端建队、自动查询不到时填写，可留空）",
                            placeholder="如 DNF1704679425RLDV6I",
                        ).classes("w-full")
                    )
                    manual_team_id.props("clearable")

                async def bind_local() -> None:
                    if not try_begin():
                        return
                    if partner is None or partner.value is None:
                        guard.end()
                        ui.notify("请先选择本地队友", type="warning")
                        return
                    set_busy(True)
                    progress.clear()
                    show_progress(True, "正在准备绑定…")
                    try:
                        team_code = await run.io_bound(
                            services.bind_local_escort_team,
                            account_id,
                            int(partner.value),
                            settings,
                            team_code_override=(manual_team_id.value or "").strip(),
                            on_progress=progress.append,
                        )
                    except EscortTeamBindError as exc:
                        fail(f"绑定失败：{exc}")
                        return
                    except Exception as exc:  # noqa: BLE001
                        fail(f"本地组队失败：{exc}")
                        return
                    finally:
                        guard.end()
                        set_busy(False)
                        show_progress(False)
                    finish(f"本地组队成功，队伍 ID：{team_code}")

                register(
                    ui.button(
                        "同步队伍并绑定队友" if in_team else "绑定并组队",
                        icon="link", on_click=bind_local,
                    ).props("color=primary").classes("ah-btn")
                )

                # 次要入口与一键绑定明确隔离，避免误点
                ui.element("div").classes("w-full ah-activity-col-sep")
                with ui.expansion(
                    "其他操作（使用上方一键绑定时无需点击）", icon="more_horiz"
                ).classes("w-full"):
                    ui.label(
                        "仅用于特殊情况：手机端已建队需要记录队伍 ID、与队友手动互组，"
                        "或改回个人运镖。这些操作不会检测队友登录态，也不会自动把队友拉进队伍。"
                    ).classes("ah-muted text-caption")
                    manual_code_input = register(
                        ui.input(
                            "队伍 ID（填队友创建的队伍号；留空则由自己建队）",
                            value=team_code_value,
                        ).classes("w-full")
                    )
                    manual_code_input.props("clearable")

                    def save_manual() -> None:
                        if not try_begin():
                            return
                        set_busy(True)
                        set_action_msg("正在保存队伍 ID…")
                        try:
                            services.set_credential_value(
                                account_id, escort_team.KEY_MODE,
                                escort_team.MODE_MANUAL, settings,
                            )
                            services.set_credential_value(
                                account_id, escort_team.KEY_TEAM_CODE,
                                (manual_code_input.value or "").strip(), settings,
                            )
                            services.clear_credential_value(account_id, escort_team.KEY_PARTNER)
                            services.clear_credential_value(account_id, "xy_match_server")
                        except Exception as exc:  # noqa: BLE001
                            guard.end()
                            set_busy(False)
                            fail(f"保存失败：{exc}")
                            return
                        guard.end()
                        finish("心悦战场设置已保存")

                    with ui.row().classes("w-full gap-2 q-mt-sm"):
                        register(
                            ui.button(
                                "仅保存队伍 ID", icon="save", on_click=save_manual,
                            ).props("flat")
                        )
                        if in_team:
                            def save_cache_only() -> None:
                                if not try_begin():
                                    return
                                code = (manual_team_id.value or "").strip()
                                if not code:
                                    guard.end()
                                    ui.notify("请先填写已有的队伍 ID", type="warning")
                                    return
                                set_busy(True)
                                try:
                                    escort_team.write_team_cache(account_id, code)
                                except Exception as exc:  # noqa: BLE001
                                    guard.end()
                                    set_busy(False)
                                    fail(f"写入队伍缓存失败：{exc}")
                                    return
                                guard.end()
                                finish(f"队伍 ID {code} 已写入本地缓存，队友将按缓存加入")

                            register(
                                ui.button(
                                    "仅写入队伍缓存", icon="save", on_click=save_cache_only,
                                ).props("flat")
                            )

                    register(
                        ui.button(
                            "仅个人运镖",
                            on_click=lambda: _save_off(account_id, settings, finish, fail, guard),
                        ).props("flat")
                    )

        def _save_off(
            aid: int,
            st: Settings,
            done: Callable[[str], None],
            error: Callable[[str], None],
            action_guard: _DialogGuard,
        ) -> None:
            if not action_guard.begin():
                ui.notify("正在处理中，请等待当前操作完成", type="warning")
                return
            set_busy(True)
            try:
                services.set_credential_value(aid, escort_team.KEY_MODE, escort_team.MODE_OFF, st)
                services.clear_credential_value(aid, escort_team.KEY_PARTNER)
                services.clear_credential_value(aid, escort_team.KEY_TEAM_CODE)
                services.clear_credential_value(aid, "xy_match_server")
            except Exception as exc:  # noqa: BLE001
                action_guard.end()
                set_busy(False)
                error(f"保存失败：{exc}")
                return
            action_guard.end()
            done("已切换为仅个人运镖")

        async def load_state() -> None:
            nonlocal loading_seconds, loading_stage, loading_label
            if not try_begin():
                return
            set_busy(True)
            progress.clear()
            loading_seconds = 0
            loading_stage = "正在查询队伍状态…"
            loading_label.text = loading_stage
            loading_timer.activate()
            try:
                status, candidates = await run.io_bound(
                    services.load_escort_dialog_state,
                    account_id,
                    settings,
                    on_progress=progress.append,
                )
            except Exception as exc:  # noqa: BLE001
                status_slot.clear()
                with status_slot:
                    ui.label(f"队伍状态查询失败：{exc}").classes(
                        "ah-badge ah-badge-warning text-caption"
                    )
                bind_slot.clear()
                with bind_slot:
                    ui.label("状态查询未完成，可点右上角刷新按钮重试。").classes(
                        "ah-muted text-caption"
                    )
                return
            finally:
                guard.end()
                set_busy(False)
                loading_timer.deactivate()
                progress.clear()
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
                        render_bind_area(
                            candidates, in_team=True, team_code=status.team_code
                        )
                else:
                    ui.label(f"⏭ {status.detail}").classes(
                        "ah-badge ah-badge-warning"
                    )
                    render_bind_area(candidates)

        dlg.on("hide", lambda _: stop_timers())
        ui.timer(0, load_state, once=True)
        with ui.row().classes("w-full justify-end q-mt-md"):
            register(ui.button("关闭", on_click=dlg.close).props("flat"), dynamic=False)
    dlg.open()
