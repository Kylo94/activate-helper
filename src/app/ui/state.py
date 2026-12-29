"""UI 全局状态：当前配置账号、订阅刷新、运行账号范围与共享活动勾选。

NiceGUI 每个客户端连接都会重建页面，因此账号选择存 ``app.storage.user``
（按浏览器会话持久化），并通过 :func:`subscribe` 让各页注册刷新回调。

账号按场景拆分职责：

- ``selected_account_id`` 只作为「配置账号」——账号页/授权页/记录页筛选等
  单账号场景使用（右上角已无账号切换器）。
- ``run_account_ids`` 是工作台执行的账号范围（默认全部），决定本次给谁领。
- 活动勾选是一份共享清单（``remembered_activities_shared``），对所有运行
  账号生效；专属参数仍按账号存凭证，由设置弹窗内的账号选择器区分。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

from nicegui import app, context
from nicegui.client import Client
from nicegui.storage import request_contextvar

from app.accounts import (
    default_config_account_id,
    list_accounts,
    list_credentials,
    sort_accounts_by_priority,
)
from app.config import Settings, get_settings

_LOGGER = logging.getLogger(__name__)

# 账号变更订阅者按 NiceGUI client 隔离：签名为 () -> None。
# 若用全局列表，页面重载后旧 client 的回调仍持有已删除元素，
# 通知时会抛 "The client this element belongs to has been deleted"。
_LISTENERS: dict[str, list[Callable[[], None]]] = {}
# 登录态专用订阅：检测结果变化时只刷新显示（工作台总览/顶部状态灯/账号页标记），
# 不触发账号页完整的 sync_selected（那会重新拉凭证并自动复检，形成循环）。
_SESSION_LISTENERS: dict[str, list[Callable[[], None]]] = {}
# 扫码回填成功订阅（签名为 (account_id) -> None）：账号页回填弹窗据此自动关闭。
_RELAY_LISTENERS: dict[str, list[Callable[[int], None]]] = {}
# 主 UI 事件循环：由 Web UI 启动钩子写入。局域网回填小监听运行在独立线程，
# 跨线程通知必须先切回该循环，并在每个客户端上下文补齐请求上下文，
# 否则 NiceGUI 的 app.storage.user 会报 "can only be used within a UI context"。
_UI_LOOP: asyncio.AbstractEventLoop | None = None


def set_ui_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """记录主 UI 事件循环（测试传 None 可恢复同步直调）。"""
    global _UI_LOOP
    _UI_LOOP = loop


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
    return default_config_account_id(list_accounts())


def set_selected_account_id(account_id: int | str | None) -> None:
    """切换账号并通知所有订阅页刷新。"""
    try:
        normalized = int(account_id) if account_id is not None else None
    except (TypeError, ValueError):
        normalized = None
    app.storage.user["selected_account_id"] = normalized
    notify_account_changed()


# ---------- 运行记录页的账号筛选记忆 ----------
# 与全局配置账号 selected_account_id 独立：运行记录页最后点的是哪个账号（或「全部」），
# 下次打开仍停留在那里，不随其它页面切换账号而改变。
_RECORDS_ACCOUNT_KEY = "records_account_filter"


def records_account_filter() -> int | None:
    """运行记录页最后查看的账号筛选；``None`` 表示「全部账号」。

    从未选择过时默认「全部账号」；记忆中的账号已删除时也回退「全部账号」。
    """
    raw = app.storage.user.get(_RECORDS_ACCOUNT_KEY)
    if raw is None or raw == "":
        return None
    try:
        account_id = int(raw)
    except (TypeError, ValueError):
        return None
    if any(a.id == account_id for a in list_accounts()):
        return account_id
    return None


def set_records_account_filter(account_id: int | str | None) -> None:
    """保存运行记录页的账号筛选（``None`` 表示「全部账号」）。"""
    try:
        normalized = (
            int(account_id)
            if account_id is not None and account_id != ""
            else None
        )
    except (TypeError, ValueError):
        normalized = None
    app.storage.user[_RECORDS_ACCOUNT_KEY] = normalized


# ---------- 运行账号范围（工作台执行用） ----------

_RUN_ACCOUNTS_KEY = "run_account_ids"


def run_account_ids() -> list[int]:
    """本次执行的账号范围；默认全部现存账号，已删除账号自动剔除。

    返回列表至少保留顺序稳定；全部账号被删空时返回空列表。
    """
    accounts = list_accounts()
    valid = {a.id for a in accounts}
    raw = app.storage.user.get(_RUN_ACCOUNTS_KEY)
    if isinstance(raw, (list, tuple, set)):
        picked: list[int] = []
        for item in raw:
            try:
                aid = int(item)
            except (TypeError, ValueError):
                continue
            if aid in valid and aid not in picked:
                picked.append(aid)
        if picked:
            return picked
    # 无有效记录时默认全选，跟账号增删保持同步
    return [a.id for a in accounts]


def set_run_account_ids(account_ids: object) -> None:
    """保存运行账号范围并通知订阅页刷新；空集合回退为全选。"""
    accounts = list_accounts()
    valid = {a.id for a in accounts}
    normalized: list[int] = []
    if isinstance(account_ids, (list, tuple, set)):
        for item in account_ids:
            try:
                aid = int(item)
            except (TypeError, ValueError):
                continue
            if aid in valid and aid not in normalized:
                normalized.append(aid)
    if not normalized:
        normalized = [a.id for a in accounts]
    app.storage.user[_RUN_ACCOUNTS_KEY] = normalized
    notify_account_changed()


def subscribe(listener: Callable[[], None]) -> None:
    """注册当前客户端的账号变更回调；页面 render 时调用。"""
    client = context.client
    listeners = _LISTENERS.setdefault(client.id, [])
    if listener in listeners:
        return
    listeners.append(listener)
    client.on_delete(lambda: unsubscribe(client.id, listener))


def subscribe_session_health(listener: Callable[[], None]) -> None:
    """注册当前客户端的登录态刷新回调；页面 render 时调用。"""
    client = context.client
    listeners = _SESSION_LISTENERS.setdefault(client.id, [])
    if listener in listeners:
        return
    listeners.append(listener)
    client.on_delete(lambda: unsubscribe_session_health(client.id, listener))


def unsubscribe_session_health(client_id: str, listener: Callable[[], None]) -> None:
    """移除指定客户端的登录态订阅；客户端删除时由 NiceGUI 回调触发。"""
    listeners = _SESSION_LISTENERS.get(client_id)
    if listeners is None:
        return
    if listener in listeners:
        listeners.remove(listener)
    if not listeners:
        _SESSION_LISTENERS.pop(client_id, None)


def unsubscribe(client_id: str, listener: Callable[[], None]) -> None:
    """移除指定客户端的订阅；客户端删除时由 NiceGUI 回调触发。"""
    listeners = _LISTENERS.get(client_id)
    if listeners is None:
        return
    if listener in listeners:
        listeners.remove(listener)
    if not listeners:
        _LISTENERS.pop(client_id, None)


def subscribe_relay_done(listener: Callable[[int], None]) -> None:
    """注册当前客户端的「手机回填成功」回调。"""
    client = context.client
    listeners = _RELAY_LISTENERS.setdefault(client.id, [])
    if listener in listeners:
        return
    listeners.append(listener)
    client.on_delete(lambda: unsubscribe_relay_done(client.id, listener))


def unsubscribe_relay_done(client_id: str, listener: Callable[[int], None]) -> None:
    """移除指定客户端的回填成功订阅。"""
    listeners = _RELAY_LISTENERS.get(client_id)
    if listeners is None:
        return
    if listener in listeners:
        listeners.remove(listener)
    if not listeners:
        _RELAY_LISTENERS.pop(client_id, None)


def reset_client_subscriptions() -> None:
    """清空当前客户端的旧订阅，供页面重建时避免重复注册。"""
    client_id = context.client.id
    _LISTENERS.pop(client_id, None)
    _SESSION_LISTENERS.pop(client_id, None)
    _RELAY_LISTENERS.pop(client_id, None)


def _on_ui_loop(deliver: Callable[[], None]) -> bool:
    """当前不在主 UI 事件循环线程时，把 ``deliver`` 投递回该循环并返回 True。"""
    loop = _UI_LOOP
    if loop is None or not loop.is_running():
        return False
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None
    if current is loop:
        return False
    loop.call_soon_threadsafe(deliver)
    return True


def _invoke_in_client(client: Any, callback: Callable[[], None]) -> None:
    """在单个客户端上下文里执行回调，并补齐请求上下文供 app.storage.user 使用。"""
    token = request_contextvar.set(getattr(client, "request", None))
    try:
        # safe_invoke 会把「恰好 1 个形参」的回调当成 `func(client)` 调用；
        # 用零参包装隔离这一约定，避免带默认参数的回调被塞入 Client 对象。
        client.safe_invoke(lambda: callback())
    finally:
        request_contextvar.reset(token)


def _dispatch(listeners_by_client: dict[str, list[Callable[[], None]]]) -> None:
    """向存活客户端投递回调；跳过已删除客户端，单个回调异常不影响其他页。"""

    def deliver() -> None:
        for client_id, listeners in list(listeners_by_client.items()):
            client = Client.instances.get(client_id)
            if client is None or client.is_deleted:
                listeners_by_client.pop(client_id, None)
                continue
            for listener in list(listeners):
                # safe_invoke 会在该 client 上下文中执行并兜住异常
                _invoke_in_client(client, listener)

    if _on_ui_loop(deliver):
        return
    deliver()


def notify_account_changed() -> None:
    """通知各客户端账号/凭证集合变化，触发各页完整刷新。"""
    _dispatch(_LISTENERS)


def notify_session_health_changed() -> None:
    """通知各客户端登录态检测结论已更新，只刷新显示。"""
    _dispatch(_SESSION_LISTENERS)


def notify_relay_submitted(account_id: int) -> None:
    """手机回填提交成功：通知页面订阅者（如让电脑端回填弹窗自动关闭）。"""

    def deliver() -> None:
        for client_id, listeners in list(_RELAY_LISTENERS.items()):
            client = Client.instances.get(client_id)
            if client is None or client.is_deleted:
                _RELAY_LISTENERS.pop(client_id, None)
                continue
            for listener in list(listeners):
                _invoke_in_client(client, lambda listener=listener: listener(account_id))

    if _on_ui_loop(deliver):
        return
    deliver()


def notify_credential_updated(message: str) -> None:
    """凭证在 PC 之外被写入时，刷新所有页面并在各客户端弹出提示。

    手机扫码回填可能来自独立局域网监听线程（无 NiceGUI 请求上下文），
    因此先切回主 UI 事件循环，再逐个客户端补齐请求上下文后投递刷新与提示。
    """
    from nicegui import ui

    def deliver() -> None:
        notify_account_changed()

        def show_notice() -> None:
            ui.notify(message, type="positive")

        for client_id in list(_LISTENERS):
            client = Client.instances.get(client_id)
            if client is None or client.is_deleted:
                _LISTENERS.pop(client_id, None)
                continue
            _invoke_in_client(client, show_notice)

    if _on_ui_loop(deliver):
        return
    deliver()


def account_options(allowed_ids: Iterable[int] | None = None) -> dict[int, str]:
    """设置/筛选用的账号下拉：大号优先、同级按创建顺序，与默认账号一致。"""
    accounts = sort_accounts_by_priority(list_accounts())
    if allowed_ids is not None:
        allowed = {int(i) for i in allowed_ids}
        accounts = [a for a in accounts if a.id in allowed]
    return {a.id: f"#{a.id} {a.name}" for a in accounts}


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


# ---------- 共享活动勾选（工作台上一次勾选作用于所有运行账号） ----------

_SHARED_SELECTION_KEY = "helper_ui_activities_shared"


def remembered_activities_shared() -> list[str]:
    """读取工作台共享勾选清单；无记录或读取失败返回空列表。"""
    raw = app.storage.user.get(_SHARED_SELECTION_KEY)
    if not isinstance(raw, str) or not raw:
        return []
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [str(code) for code in value] if isinstance(value, list) else []


def remember_activities_shared(codes: list[str]) -> None:
    """保存工作台共享勾选清单（会话级持久化，对所有运行账号生效）。"""
    app.storage.user[_SHARED_SELECTION_KEY] = json.dumps(codes, ensure_ascii=False)


def has_shared_selection() -> bool:
    """用户是否保存过共享勾选（空列表也算「保存过」，代表主动全不选）。

    用来区分「从没选过 → 回退到活动默认启用」和「主动全不选 → 保持全不选」：
    单看 ``remembered_activities_shared()`` 的空列表无法区分这两者。
    """
    raw = app.storage.user.get(_SHARED_SELECTION_KEY)
    return isinstance(raw, str) and bool(raw)
