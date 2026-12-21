"""工作台顶部的多账号登录态总览卡片。

一次看全部账号的登录态整体结论，取代原先「只查当前选中账号」的三行卡片。
设计要点：

- 工作台只给结论：每个账号一行，账号名用颜色代表整体登录态，不再展开
  skey/道聚城/助手三路明细；「具体哪路失效」只在账号页显示。
- 手动触发，保留「检测运行账号 / 一键检测全部」双按钮，每行另有单账号
  「登录态检测」按钮；进页面显示上次结果。
- 全部账号平铺展示（问题账号前置），不再折叠；明细区 220px 封顶滚动。
- 检测结果缓存在用户会话里，切页/刷新不丢。
- 点某账号「去处理」先把该账号设为选中再跳账号页，避免改错账号。

登录态探测复用 services 层的只读封装，本模块只负责展示与交互。
"""

from __future__ import annotations

import asyncio
from typing import Any

from nicegui import app, run, ui

from app.accounts import list_accounts
from app.config import Settings
from app.core.timeutil import now_in_tz
from app.session_verify import (
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
    relogin_hint,
)
from app.ui import navigation, services, state

_CACHE_KEY = "session_health_overview"
_DETAIL_MAX_HEIGHT = "220px"
_IDLE_HINT = "点「检测选中账号」或「一键检测全部」查看登录态（只读，不改会话）"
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
# 矩阵单元格里去掉 emoji，避免六列挤在一起
_CELL_TEXT = {
    STATUS_OK: "有效",
    STATUS_INVALID: "失效",
    STATUS_UNKNOWN: "未检测",
}
_STATUS_CLASS = {
    STATUS_OK: "text-positive",
    STATUS_INVALID: "text-negative",
    STATUS_UNKNOWN: "ah-muted",
}
_TITLES = {key: title for key, title, *_ in _CHANNELS}
_CSS_COLS = "1.2fr .7fr .7fr .7fr 1.3fr .8fr"


def channel_rows(result: SessionCheckResult) -> list[tuple[str, str, str, str]]:
    """返回三行展示数据：(简称, 状态文案, 颜色类, 详情)。保留供复用与测试。"""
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
    """单账号一句话总结，失效时不重复各路详情。保留供复用与测试。"""
    if result.overall_ok:
        return "✅ 三路均有效"
    return "⚠ 有渠道失效，去账号页处理"


def split_healths(
    healths: list[services.AccountHealth],
) -> tuple[list[services.AccountHealth], list[services.AccountHealth]]:
    """按「待处理优先」拆分：问题账号在前，正常账号折叠收纳。"""
    attention = [h for h in healths if h.needs_attention]
    normal = [h for h in healths if not h.needs_attention]
    return attention, normal


def overview_summary(healths: list[services.AccountHealth]) -> str:
    """汇总条文案：账号总数 + 正常/待处理数量，不重复各路细节。"""
    if not healths:
        return "未配置账号"
    attention = sum(1 for h in healths if h.needs_attention)
    normal = len(healths) - attention
    if attention == 0:
        return f"{len(healths)} 个账号 · 全部正常"
    return f"{len(healths)} 个账号 · {normal} 正常 · {attention} 待处理"


def health_to_dict(health: services.AccountHealth) -> dict[str, Any]:
    """把单账号结果序列化为可存 app.storage.user 的字典。"""
    data: dict[str, Any] = {
        "account_id": health.account_id,
        "name": health.name,
        "error": health.error,
    }
    if health.session is not None:
        data["session"] = {
            "qc_status": health.session.qc_status,
            "qc_detail": health.session.qc_detail,
            "skey_status": health.session.skey_status,
            "skey_detail": health.session.skey_detail,
            "helper_status": health.session.helper_status,
            "helper_detail": health.session.helper_detail,
        }
    if health.role is not None:
        data["role"] = {
            "found": health.role.found,
            "text": health.role.text,
            "details": list(health.role.details),
        }
    return data


def health_from_dict(data: dict[str, Any]) -> services.AccountHealth | None:
    """反序列化缓存；结构异常时返回 None 由调用方忽略。"""
    try:
        account_id = int(data["account_id"])
        name = str(data["name"])
    except (KeyError, TypeError, ValueError):
        return None
    health = services.AccountHealth(
        account_id=account_id, name=name, error=str(data.get("error") or "")
    )
    raw_session = data.get("session")
    if isinstance(raw_session, dict):
        try:
            health.session = SessionCheckResult(
                qc_status=str(raw_session["qc_status"]),
                qc_detail=str(raw_session.get("qc_detail") or ""),
                skey_status=str(raw_session["skey_status"]),
                skey_detail=str(raw_session.get("skey_detail") or ""),
                helper_status=str(raw_session.get("helper_status", STATUS_UNKNOWN)),
                helper_detail=str(raw_session.get("helper_detail") or "未检测"),
            )
        except (KeyError, TypeError, ValueError):
            health.session = None
    raw_role = data.get("role")
    if isinstance(raw_role, dict):
        health.role = services.BoundRoleView(
            found=bool(raw_role.get("found")),
            text=str(raw_role.get("text") or ""),
            details=[str(x) for x in (raw_role.get("details") or [])],
        )
    return health


def load_cached_healths() -> tuple[list[services.AccountHealth], str]:
    """读取会话缓存，返回 (结果, 检测时间文案)；无缓存返回空列表。"""
    raw = app.storage.user.get(_CACHE_KEY)
    if not isinstance(raw, dict):
        return [], ""
    items = raw.get("items")
    if not isinstance(items, list):
        return [], ""
    healths = [health_from_dict(item) for item in items if isinstance(item, dict)]
    return [h for h in healths if h is not None], str(raw.get("checked_at") or "")


def save_cached_healths(healths: list[services.AccountHealth], checked_at: str) -> None:
    """把本轮结果写入会话缓存，切页/刷新后可恢复。"""
    app.storage.user[_CACHE_KEY] = {
        "checked_at": checked_at,
        "items": [health_to_dict(h) for h in healths],
    }


def status_cell(health: services.AccountHealth, key: str) -> tuple[str, str, str]:
    """返回某账号某渠道的 (文案, 颜色类, 悬停详情)。"""
    if health.error:
        return "失败", _STATUS_CLASS[STATUS_UNKNOWN], health.error
    if health.session is None:
        return _CELL_TEXT[STATUS_UNKNOWN], _STATUS_CLASS[STATUS_UNKNOWN], ""
    status = str(getattr(health.session, f"{key}_status"))
    detail = str(getattr(health.session, f"{key}_detail") or "")
    return (
        _CELL_TEXT.get(status, _CELL_TEXT[STATUS_UNKNOWN]),
        _STATUS_CLASS.get(status, _STATUS_CLASS[STATUS_UNKNOWN]),
        detail,
    )


def role_cell(health: services.AccountHealth) -> tuple[str, str, str]:
    """返回绑定角色格的 (文案, 颜色类, 悬停详情)。"""
    if health.role is None:
        return "未查询", _STATUS_CLASS[STATUS_UNKNOWN], ""
    details = "\n".join(health.role.details)
    if health.role.found:
        return health.role.text, "text-positive", details
    return health.role.text, _STATUS_CLASS[STATUS_UNKNOWN], details


def overall_badge(health: services.AccountHealth) -> tuple[str, str]:
    """工作台单账号整体登录态徽标：(文案, 颜色类)。

    工作台只展示整体结论，具体哪路失效交给账号页。未检测到的账号不算健康。
    """
    if health.error:
        return "检测失败", _STATUS_CLASS[STATUS_UNKNOWN]
    if health.session is None:
        return "未检测", _STATUS_CLASS[STATUS_UNKNOWN]
    if health.session.overall_ok:
        return "正常", _STATUS_CLASS[STATUS_OK]
    return "待处理", _STATUS_CLASS[STATUS_INVALID]


def render(settings: Settings) -> None:
    """在工作台当前位置渲染多账号登录态总览（每个 client 独立持有控件）。"""
    holder: dict[str, Any] = {}
    checking = {"active": False}
    generation = {"value": 0}

    def summary_line(healths: list[services.AccountHealth]) -> str:
        if healths and all(h.session is None and not h.error for h in healths):
            return _IDLE_HINT
        return overview_summary(healths)

    def set_summary(healths: list[services.AccountHealth]) -> None:
        label = holder.get("summary")
        if not isinstance(label, ui.label):
            return
        label.text = summary_line(healths)
        has_problem = any(h.needs_attention for h in healths)
        label.classes(
            add="text-negative" if has_problem else "text-positive",
            remove="ah-muted text-positive text-negative",
        )

    def one_row(health: services.AccountHealth) -> None:
        # 工作台只给整体结论：账号名颜色代表登录态，具体哪路失效只在账号页显示。
        badge_text, badge_css = overall_badge(health)
        hint = (
            relogin_hint(health.session)
            if health.session and not health.session.overall_ok
            else ""
        )
        with ui.row().classes("w-full items-center q-pa-xs gap-2 ah-session-row"):
            ui.label(f"#{health.account_id} {health.name}").classes(
                f"text-caption text-weight-medium ellipsis {badge_css} flex-1"
            ).tooltip(hint or "点击「检测」重新探测该账号登录态")
            ui.label(badge_text).classes(f"text-caption {badge_css}")
            ui.button(
                "检测", icon="verified_user",
                on_click=lambda h=health: do_one(h),
            ).classes("ah-btn").props("flat size=sm").tooltip(
                "只检测这个账号的登录态（只读）"
            )
            if health.needs_attention:
                ui.button(
                    "去处理", icon="login", on_click=lambda h=health: go_fix(h),
                ).props("dense size=sm flat color=negative")

    def go_fix(health: services.AccountHealth) -> None:
        # 先把目标账号设为选中，否则跳到账号页操作的还是原账号
        state.set_selected_account_id(health.account_id)
        navigation.go("accounts")

    def render_rows(healths: list[services.AccountHealth], checked_at: str) -> None:
        current_ids = {a.id for a in list_accounts()}
        visible = [h for h in healths if h.account_id in current_ids]
        # 问题账号前置，但全部平铺展示，不再折叠正常账号。
        attention, normal = split_healths(visible)
        ordered = attention + normal
        detail = holder.get("detail")
        if not isinstance(detail, ui.column):
            return
        detail.clear()
        with detail:
            with ui.column().style(
                f"max-height:{_DETAIL_MAX_HEIGHT}; overflow-y:auto; width:100%"
            ).classes("gap-0"):
                if ordered:
                    for health in ordered:
                        one_row(health)
                else:
                    ui.label(_IDLE_HINT).classes("text-caption ah-muted q-pa-sm")
        set_summary(visible)
        footer = holder.get("footer")
        if isinstance(footer, ui.label):
            footer.text = f"上次检测 {checked_at}" if checked_at else "尚未检测"

    def refresh_from_cache() -> None:
        healths, checked_at = load_cached_healths()
        render_rows(healths, checked_at)

    def do_one(health: services.AccountHealth) -> None:
        """行内「检测」：只重测这一个账号的登录态。"""
        asyncio.create_task(do_check(account_ids=[health.account_id]))

    async def do_check(
        *, all_accounts: bool = False, account_ids: list[int] | None = None
    ) -> None:
        if checking["active"]:
            ui.notify("正在检测中，请稍候", type="warning")
            return
        if account_ids is None and not all_accounts:
            # 「检测运行账号」跟随工作台运行账号范围（默认全部）
            account_ids = state.run_account_ids()
            if not account_ids:
                ui.notify("请先添加账号", type="warning")
                return
        checking["active"] = True
        current_generation = generation["value"]
        btn = holder.get("check_all_btn" if all_accounts else "check_one_btn")
        if isinstance(btn, ui.button):
            btn.props("loading")
        label = holder.get("summary")
        if isinstance(label, ui.label):
            label.text = "⏳ 正在检测…"
            label.classes(add="ah-muted", remove="text-positive text-negative")
        try:
            healths = await run.io_bound(
                services.check_accounts_health, settings, account_ids=account_ids
            )
            if current_generation != generation["value"]:
                return
            checked_at = now_in_tz(settings.timezone).strftime("%m-%d %H:%M:%S")
            save_cached_healths(healths, checked_at)
            render_rows(healths, checked_at)
            attention = sum(1 for h in healths if h.needs_attention)
            ui.notify(
                f"检测完成：{len(healths)} 个账号，{attention} 个待处理",
                type="warning" if attention else "positive",
            )
        except Exception as exc:  # noqa: BLE001 - 检测失败只影响这张卡片
            if current_generation != generation["value"]:
                return
            label = holder.get("summary")
            if isinstance(label, ui.label):
                label.text = f"检测失败：{type(exc).__name__}"
                label.classes(add="text-negative", remove="ah-muted text-positive")
        finally:
            checking["active"] = False
            if isinstance(btn, ui.button):
                btn.props(remove="loading")

    def reset(*_: object) -> None:
        # 多账号结果不随选中账号切换而失效，只递增代次丢弃在途请求
        generation["value"] += 1

    with ui.card().classes("ah-card q-pa-sm w-full q-mb-md"):
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label("🛡 登录态总览").classes("ah-section-title")
            holder["summary"] = ui.label(_IDLE_HINT).classes(
                "text-caption ah-muted q-ml-sm"
            )
            holder["check_one_btn"] = ui.button(
                "检测运行账号",
                icon="verified_user",
                on_click=lambda: do_check(all_accounts=False),
            ).classes("ah-btn q-ml-auto").props("color=primary size=sm").tooltip(
                "只检测工作台「运行账号」里选中的账号"
            )
            holder["check_all_btn"] = ui.button(
                "一键检测全部",
                icon="fact_check",
                on_click=lambda: do_check(all_accounts=True),
            ).classes("ah-btn").props("outline size=sm")
        holder["detail"] = ui.column().classes("w-full")
        holder["footer"] = ui.label("").classes("text-caption ah-muted q-mt-xs")

    refresh_from_cache()
    state.subscribe(reset)
