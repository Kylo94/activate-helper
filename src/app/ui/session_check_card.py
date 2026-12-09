"""工作台顶部的登录态检测卡片。

复用账号页背后的同一套只读探测（skey / 道聚城 QC / 助手），不复制检测逻辑；
工作台只负责展示三路结论与失效引导。需要重登时跳到账号页，避免在两处
重复维护二维码投屏与取消逻辑。
"""

from __future__ import annotations

from nicegui import run, ui

from app.config import Settings
from app.session_verify import SessionCheckResult, relogin_hint
from app.ui import navigation, services, state

_IDLE_HINT = "点「检测」检查当前账号的 skey / 道聚城 / 助手登录态（只读探测，不改会话）"


def result_text(result: SessionCheckResult) -> str:
    """把三路结论合成一行文案。"""
    return f"🛡 {result.summary()}"


def hint_text(result: SessionCheckResult) -> str:
    """失效时给出针对对应渠道的引导，避免误导用户重扫不相关的渠道。"""
    return f"⚠ {relogin_hint(result)}"


def render(settings: Settings) -> None:
    """在工作台当前位置渲染检测卡片（每个 client 独立持有控件）。"""
    holder: dict[str, object] = {}
    progress: list[str] = []  # 后台线程只入队，UI 线程由 timer 消费
    checking = {"active": False}
    generation = {"value": 0}  # 账号切换后丢弃旧账号的在途结果

    def drain_progress() -> None:
        label = holder.get("result")
        if not progress or not isinstance(label, ui.label):
            return
        label.text = f"⏳ {progress[-1]}"
        label.classes(remove="text-positive text-negative")
        progress.clear()

    def reset(*_: object) -> None:
        generation["value"] += 1
        progress.clear()
        label = holder.get("result")
        if isinstance(label, ui.label):
            label.text = _IDLE_HINT
            label.classes(remove="text-positive text-negative")
        hint = holder.get("hint")
        if isinstance(hint, ui.label):
            hint.set_visibility(False)
        fix_btn = holder.get("fix_btn")
        if isinstance(fix_btn, ui.button):
            fix_btn.set_visibility(False)

    async def do_check() -> None:
        account_id = state.selected_account_id()
        if account_id is None:
            ui.notify("请先添加账号", type="warning")
            return
        if checking["active"]:
            ui.notify("正在检测中，请稍候", type="warning")
            return

        checking["active"] = True
        progress.clear()
        current_generation = generation["value"]
        btn = holder.get("check_btn")
        if isinstance(btn, ui.button):
            btn.props("loading")
        label = holder.get("result")
        if isinstance(label, ui.label):
            label.text = "⏳ 正在准备检测…"
            label.classes(remove="text-positive text-negative")
        hint = holder.get("hint")
        if isinstance(hint, ui.label):
            hint.set_visibility(False)
        fix_btn = holder.get("fix_btn")
        if isinstance(fix_btn, ui.button):
            fix_btn.set_visibility(False)

        try:
            result = await run.io_bound(
                services.verify_session, account_id, settings, progress.append
            )
            if current_generation != generation["value"]:
                return  # 检测期间切换了账号，旧结果不再展示
            if isinstance(label, ui.label):
                label.text = result_text(result)
                label.classes(
                    add="text-positive" if result.overall_ok else "text-negative",
                    remove="text-negative" if result.overall_ok else "text-positive",
                )
            if not result.overall_ok:
                # 只提示需要重登的渠道；助手失效不等于 QQ skey 失效。
                # overall_ok 为假说明三路中至少有一路明确 invalid，
                # unknown（未导入/网络异常）不显示重登引导。
                if isinstance(hint, ui.label):
                    hint.text = hint_text(result)
                    hint.set_visibility(True)
                if isinstance(fix_btn, ui.button):
                    fix_btn.set_visibility(True)
        except Exception as exc:  # noqa: BLE001 - 检测失败只影响这张卡片
            if current_generation != generation["value"]:
                return
            if isinstance(label, ui.label):
                label.text = f"⚠ 检测失败：{exc}"
                label.classes(add="text-negative", remove="text-positive")
        finally:
            checking["active"] = False
            progress.clear()
            if isinstance(btn, ui.button):
                btn.props(remove="loading")

    with ui.card().classes("ah-card q-pa-sm w-full q-mb-md"):
        with ui.row().classes("w-full items-center gap-3 flex-wrap"):
            ui.label("🛡 登录态检测").classes("ah-section-title")
            holder["check_btn"] = (
                ui.button("检测", icon="verified_user", on_click=do_check)
                .classes("ah-btn")
                .props("color=primary size=sm")
            )
            fix_btn = (
                ui.button("去账号页处理", icon="login", on_click=lambda: navigation.go("accounts"))
                .classes("ah-btn")
                .props("outline size=sm")
            )
            fix_btn.set_visibility(False)
            holder["fix_btn"] = fix_btn
        holder["result"] = ui.label(_IDLE_HINT).classes("text-caption ah-muted q-mt-sm")
        hint = ui.label("").classes("text-caption q-mt-sm ah-relogin-hint")
        hint.set_visibility(False)
        holder["hint"] = hint

    ui.timer(0.15, drain_progress)
    state.subscribe(reset)
