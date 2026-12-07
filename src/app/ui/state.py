"""UI 全局状态：当前选中账号、订阅刷新、按账号记忆活动勾选。

NiceGUI 每个客户端连接都会重建页面，因此账号选择存 ``app.storage.user``
（按浏览器会话持久化），并通过 :func:`subscribe` 让各页注册刷新回调，
账号切换时统一通知。活动勾选记忆落到数据库凭证（按账号、跨会话）。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

from nicegui import app, context
from nicegui.client import Client

from app.accounts import list_accounts, list_credentials
from app.config import Settings, get_settings

_LOGGER = logging.getLogger(__name__)

# 账号变更订阅者按 NiceGUI client 隔离：签名为 () -> None。
# 旧实现用一个全局列表，页面重载后旧 client 的回调仍持有已删除元素，
# 通知时会抛 "The client this element belongs to has been deleted"。
_LISTENERS: dict[str, list[Callable[[], None]]] = {}


def selected_account_id() -> int | None:
    """当前选中的账号 id；未选择或账号已删除时回退到第一个账号。"""
    raw = app.storage.user.get("selected_account_id")
    # NiceGUI select 的 value 可能是字符串（选项 key 序列化），统一转 int 校验
    try:
        candidate = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        candidate = None
    if candidate is not None and any(a.id == candidate for a in list_accounts()):
        return candidate
    accounts = list_accounts()
    return accounts[0].id if accounts else None


def set_selected_account_id(account_id: int | str | None) -> None:
    """切换账号并通知所有订阅页刷新。"""
    try:
        normalized = int(account_id) if account_id is not None else None
    except (TypeError, ValueError):
        normalized = None
    app.storage.user["selected_account_id"] = normalized
    notify_account_changed()


def subscribe(listener: Callable[[], None]) -> None:
    """注册当前客户端的账号变更回调；页面 render 时调用。"""
    client = context.client
    listeners = _LISTENERS.setdefault(client.id, [])
    if listener in listeners:
        return
    listeners.append(listener)
    client.on_delete(lambda: unsubscribe(client.id, listener))


def unsubscribe(client_id: str, listener: Callable[[], None]) -> None:
    """移除指定客户端的订阅；客户端删除时由 NiceGUI 回调触发。"""
    listeners = _LISTENERS.get(client_id)
    if listeners is None:
        return
    if listener in listeners:
        listeners.remove(listener)
    if not listeners:
        _LISTENERS.pop(client_id, None)


def reset_client_subscriptions() -> None:
    """清空当前客户端的旧订阅，供页面重建时避免重复注册。"""
    _LISTENERS.pop(context.client.id, None)


def notify_account_changed() -> None:
    """通知各客户端刷新；跳过已删除客户端，单个回调异常不影响其他页。"""
    for client_id, listeners in list(_LISTENERS.items()):
        client = Client.instances.get(client_id)
        if client is None or client.is_deleted:
            _LISTENERS.pop(client_id, None)
            continue
        for listener in list(listeners):
            # safe_invoke 会在该 client 上下文中执行并兜住异常
            client.safe_invoke(listener)


def notify_credential_updated(message: str) -> None:
    """凭证在 PC 之外被写入时，刷新所有页面并在各客户端弹出提示。

    手机扫码回填走的是 FastAPI 路由，没有 NiceGUI 客户端上下文，
    因此通过 ``Client.safe_invoke`` 把刷新与通知投递到每个已连接页面。
    """
    from nicegui import ui

    notify_account_changed()

    def show_notice() -> None:
        ui.notify(message, type="positive")

    for client_id in list(_LISTENERS):
        client = Client.instances.get(client_id)
        if client is None or client.is_deleted:
            _LISTENERS.pop(client_id, None)
            continue
        client.safe_invoke(show_notice)


def account_options() -> dict[int, str]:
    return {a.id: f"#{a.id} {a.name}" for a in list_accounts()}


# ---------- 按账号记忆活动勾选 ----------

_SELECTION_KEY = "helper_ui_activities"


def remembered_activities(account_id: int, settings: Settings | None = None) -> list[str]:
    """读取该账号上次勾选的活动；无记录或读取失败时返回空列表。"""
    settings = settings or get_settings()
    try:
        raw = list_credentials(account_id, settings).get(_SELECTION_KEY, "")
        if not raw:
            return []
        value = json.loads(raw)
    except Exception:  # noqa: BLE001 - 记忆非关键路径，失败当无记忆
        return []
    return [str(code) for code in value] if isinstance(value, list) else []


def remember_activities(
    account_id: int, codes: list[str], settings: Settings | None = None
) -> None:
    """保存该账号的活动勾选，供下次进入工作台恢复。"""
    from app.ui import services

    settings = settings or get_settings()
    services.set_credential_value(
        account_id, _SELECTION_KEY, json.dumps(codes, ensure_ascii=False), settings
    )
