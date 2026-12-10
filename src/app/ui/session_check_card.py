"""工作台顶部的登录态检测卡片。

复用账号页背后的同一套只读探测（skey / 道聚城 QC / 助手），不复制检测逻辑；
工作台只负责展示三路结论与失效引导。需要重登时跳到账号页，避免在两处
重复维护二维码投屏与取消逻辑。

三路各自一行、独立着色：有效绿、失效红、未检测灰。详细原因和重登引导
放在悬停提示里，卡片本身只保留短文案。
"""

from __future__ import annotations

from nicegui import run, ui

from app.config import Settings
from app.session_verify import (
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
    relogin_hint,
)
from app.ui import navigation, services, state

_IDLE_HINT = "点「检测」查看三路状态（只读探测，不改会话）"
_CHANNELS = (
    ("skey", "QQ skey", "skey_status", "skey_detail"),
    ("qc", "道聚城", "qc_status", "qc_detail"),
    ("helper", "助手", "helper_status", "helper_detail"),
)
_STATUS_TEXT = {
    STATUS_OK: "✅ 有效",
    STATUS_INVALID: "❌ 失效",
    STATUS_UNKNOWN: "⚪ 未检测",
}
_STATUS_CLASS = {
    STATUS_OK: "text-positive",
    STATUS_INVALID: "text-negative",
    STATUS_UNKNOWN: "ah-muted",
}
_TITLES = {key: title for key, title, *_ in _CHANNELS}


def channel_rows(result: SessionCheckResult) -> list[tuple[str, str, str, str]]:
    """返回三行展示数据：(简称, 状态文案, 颜色类, 详情)。"""
    rows: list[tuple[str, str, str, str]] = []
    for key, _title, status_attr, detail_attr in _CHANNELS:
        status = str(getattr(result, status_attr))
        rows.append(
            (
                key,
                _STATUS_TEXT.get(status, _STATUS_TEXT[STATUS_UNKNOWN]),
                _STATUS_CLASS.get(status, _STATUS_CLASS[STATUS_UNKNOWN]),
                str(getattr(result, detail_attr) or ""),
            )
        )
    return rows


def summary_text(result: SessionCheckResult) -> str:
    """一句话总结，失效时不重复各路详情。"""
    if result.overall_ok:
        return "✅ 三路均有效"
    return "⚠ 有渠道失效，去账号页处理"


def render(settings: Settings) -> None:
    """在工作台当前位置渲染检测卡片（每个 client 独立持有控件）。"""
    holder: dict[str, object] = {}
    progress: list[str] = []  # 后台线程只入队，UI 线程由 timer 消费
    checking = {"active": False}
    generation = {"value": 0}  # 账号切换后丢弃旧账号的在途结果

    def set_status(key: str, text: str, css_class: str, detail: str) -> None:
        labels = holder.get("statuses")
        if not isinstance(labels, dict):
            return
        label = labels.get(key)
        if not isinstance(label, ui.label):
            return
        label.text = f"{_TITLES[key]}：{text}"
        others = " ".join(c for c in _STATUS_CLASS.values() if c != css_class)
        label.classes(add=css_class, remove=others)
        label.tooltip(detail)

    def reset_statuses() -> None:
        for key, *_ in _CHANNELS:
            set_status(key, "⚪ 未检测", _STATUS_CLASS[STATUS_UNKNOWN], "")

    def drain_progress() -> None:
        summary = holder.get("summary")
        if not progress or not isinstance(summary, ui.label):
            return
        summary.text = f"⏳ {progress[-1]}"
        summary.classes(add="ah-muted", remove="text-positive text-negative")
        progress.clear()

    def reset(*_: object) -> None:
        generation["value"] += 1
        progress.clear()
        reset_statuses()
        summary = holder.get("summary")
        if isinstance(summary, ui.label):
            summary.text = _IDLE_HINT
            summary.classes(add="ah-muted", remove="text-positive text-negative")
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
        reset_statuses()
        summary = holder.get("summary")
        if isinstance(summary, ui.label):
            summary.text = "⏳ 正在准备检测…"
            summary.classes(add="ah-muted", remove="text-positive text-negative")
        fix_btn = holder.get("fix_btn")
        if isinstance(fix_btn, ui.button):
            fix_btn.set_visibility(False)

        try:
            result = await run.io_bound(
                services.verify_session, account_id, settings, progress.append
            )
            if current_generation != generation["value"]:
                return  # 检测期间切换了账号，旧结果不再展示
            hint = relogin_hint(result) if not result.overall_ok else ""
            invalid_cls = _STATUS_CLASS[STATUS_INVALID]
            for key, text, css_class, detail in channel_rows(result):
                with_hint = hint and css_class == invalid_cls
                set_status(key, text, css_class, f"{detail}\n{hint}" if with_hint else detail)
            if isinstance(summary, ui.label):
                good = result.overall_ok
                summary.text = summary_text(result)
                summary.classes(
                    add="text-positive" if good else "text-negative",
                    remove="ah-muted text-negative" if good else "ah-muted text-positive",
                )
            if not result.overall_ok and isinstance(fix_btn, ui.button):
                fix_btn.set_visibility(True)
        except Exception as exc:  # noqa: BLE001 - 检测失败只影响这张卡片
            if current_generation != generation["value"]:
                return
            if isinstance(summary, ui.label):
                summary.text = "⚠ 检测失败"
                summary.tooltip(str(exc))
                summary.classes(add="text-negative", remove="ah-muted text-positive")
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

        statuses: dict[str, ui.label] = {}
        with ui.column().classes("w-full gap-0 q-mt-sm"):
            for key, title, *_ in _CHANNELS:
                label = ui.label(f"{title}：⚪ 未检测").classes("text-caption ah-muted")
                statuses[key] = label
        holder["statuses"] = statuses
        holder["summary"] = ui.label(_IDLE_HINT).classes("text-caption ah-muted q-mt-sm")

    ui.timer(0.15, drain_progress)
    state.subscribe(reset)
