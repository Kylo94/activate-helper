"""登录取消机制的纯逻辑测试（不打开浏览器）。

覆盖两类问题：
1. wait_for_* 轮询在 cancel 触发后立即抛 LoginCancelled，不再等到超时；
2. GUI 层（accounts_page）的取消按钮既停会话又关弹窗，且登录动作登记取消器。
"""

from __future__ import annotations

import inspect
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from app.sessions.bbs_login import wait_for_bbs_cookies
from app.sessions.login_cancel import LoginCancel, LoginCancelled
from app.sessions.qc_login import wait_for_qc_cookies
from app.sessions.qr_login import wait_for_cookies
from app.sessions.xinyue_login import wait_for_xinyue_tickets


def _empty_context() -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: [])


# ---- LoginCancel 基础语义 ----


def test_login_cancel_starts_not_cancelled() -> None:
    cancel = LoginCancel()
    assert cancel.is_cancelled() is False


def test_login_cancel_cancel_is_idempotent_and_threadsafe() -> None:
    cancel = LoginCancel()
    threads = [threading.Thread(target=cancel.cancel) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert cancel.is_cancelled() is True
    cancel.cancel()  # 重复设置不报错
    assert cancel.is_cancelled() is True


def test_login_cancel_raise_if_cancelled() -> None:
    cancel = LoginCancel()
    cancel.raise_if_cancelled()  # 未取消不抛
    cancel.cancel()
    with pytest.raises(LoginCancelled):
        cancel.raise_if_cancelled()


def test_login_cancel_wait_wakes_immediately_on_cancel() -> None:
    cancel = LoginCancel()

    def setter() -> None:
        threading.Event().wait(0.05)
        cancel.cancel()

    threading.Thread(target=setter).start()
    # wait(30) 本应阻塞，但 cancel 唤醒后立即返回 True
    assert cancel.wait(30) is True


# ---- 各 wait_for_* 在取消时立即中断 ----


def test_wait_for_cookies_raises_when_cancelled() -> None:
    cancel = LoginCancel()
    cancel.cancel()
    with pytest.raises(LoginCancelled):
        wait_for_cookies(_empty_context(), timeout=30, cancel=cancel)


def test_wait_for_qc_cookies_raises_when_cancelled() -> None:
    cancel = LoginCancel()
    cancel.cancel()
    with pytest.raises(LoginCancelled):
        wait_for_qc_cookies(_empty_context(), timeout=30, cancel=cancel)


def test_wait_for_bbs_cookies_raises_when_cancelled() -> None:
    cancel = LoginCancel()
    cancel.cancel()
    with pytest.raises(LoginCancelled):
        wait_for_bbs_cookies(_empty_context(), timeout=30, cancel=cancel)


def test_wait_for_xinyue_tickets_raises_when_cancelled() -> None:
    cancel = LoginCancel()
    cancel.cancel()
    with pytest.raises(LoginCancelled):
        wait_for_xinyue_tickets(_empty_context(), timeout=30, cancel=cancel)


def test_wait_for_cookies_cancel_from_another_thread() -> None:
    """等待循环中从另一线程取消，应在下一轮（≤2s）中断而非等到 30s 超时。"""
    cancel = LoginCancel()

    def canceller() -> None:
        threading.Event().wait(0.1)
        cancel.cancel()

    threading.Thread(target=canceller, daemon=True).start()
    import time

    start = time.monotonic()
    with pytest.raises(LoginCancelled):
        wait_for_cookies(_empty_context(), timeout=30, cancel=cancel)
    elapsed = time.monotonic() - start
    assert elapsed < 3, f"取消后应在数秒内中断，实际 {elapsed:.1f}s"


# ---- services 层透传 cancel ----


def test_services_do_login_functions_accept_cancel() -> None:
    """确保 do_* 登录函数都接受 cancel 参数并透传到 collect_*。"""
    from app.ui import services

    for name in (
        "do_qr_login",
        "do_password_login",
        "do_bbs_login",
        "do_qc_login",
        "do_xinyue_login",
    ):
        fn = getattr(services, name)
        assert "cancel" in inspect.signature(fn).parameters, f"{name} 缺少 cancel 参数"


def test_auto_relogin_accepts_cancel() -> None:
    from app.sessions.relogin import auto_relogin

    assert "cancel" in inspect.signature(auto_relogin).parameters


# ---- GUI 取消按钮与取消钩子（源码静态检查，避免无头环境实例化 Tk） ----


def test_qr_dialog_cancel_button_closes_dialog() -> None:
    """4 个扫码弹窗的取消按钮必须既清理会话又关闭弹窗。"""
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src/app/ui/pages/accounts_page.py").read_text()
    # 取消按钮走 helper，helper 内部先清理再 dialog.close()
    assert 'on_click=lambda: _cleanup_and_close(on_close, dlg)' in src
    assert "def _cleanup_and_close(cleanup: Callable[[], None], dialog: ui.dialog) -> None:" in src
    assert "dialog.close()" in src
    # 不应再有只 on_close 不关弹窗的取消按钮
    assert 'ui.button("取消", on_click=on_close)' not in src


def test_accounts_page_registers_disconnect_cancel_hook() -> None:
    """页面断开时必须取消活跃登录与所有投屏会话。"""
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src/app/ui/pages/accounts_page.py").read_text()
    assert "context.client.on_disconnect(cancel_active_login)" in src
    # 4 个投屏会话都要在断开时 stop
    assert src.count("on_disconnect(\n        lambda: ") >= 3
    assert "on_disconnect(lambda: qr_session" in src


# ---- 取消原因与浏览器关闭检测 ----


def test_cancel_reason_propagates_to_ui_exception() -> None:
    cancel = LoginCancel()
    cancel.cancel("页面已关闭，登录已取消")
    with pytest.raises(LoginCancelled) as info:
        cancel.raise_if_cancelled()
    assert info.value.reason == "页面已关闭，登录已取消"


def test_browser_close_cancels_wait_with_reason() -> None:
    """用户直接关掉有头浏览器窗口时，也要立即中断等待。"""
    from app.sessions.browser import cancel_on_browser_close

    handlers: dict[str, Any] = {}
    context = SimpleNamespace(on=lambda event, handler: handlers.__setitem__(event, handler))
    cancel = LoginCancel()
    cancel_on_browser_close(context, cancel)
    assert "close" in handlers
    handlers["close"]()
    assert cancel.is_cancelled() is True
    assert "浏览器窗口已关闭" in cancel.reason


class _FakeContext:
    """模拟 Playwright BrowserContext 的 close 事件与 remove_listener。"""

    def __init__(self) -> None:
        self.handlers: dict[str, list[Any]] = {}
        self.closed = False

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Any) -> None:
        listeners = self.handlers.get(event, [])
        if handler in listeners:
            listeners.remove(handler)

    def close(self) -> None:
        self.closed = True
        for handler in list(self.handlers.get("close", [])):
            handler()


def test_close_login_context_removes_cancel_listener() -> None:
    """登录成功后主动关浏览器，不得触发「窗口已关闭 = 取消」导致静默无反馈。"""
    from app.sessions.browser import cancel_on_browser_close, close_login_context

    context = _FakeContext()
    cancel = LoginCancel()
    cancel_on_browser_close(context, cancel)
    close_login_context(None, context)
    assert context.closed is True
    assert context.handlers.get("close") == []
    assert cancel.is_cancelled() is False
    # 二次关闭/再次取消注册也不会报错
    close_login_context(None, context)
    assert cancel.is_cancelled() is False


def test_close_login_context_tolerates_missing_remove_listener() -> None:
    """测试桩或旧版 Playwright 无 remove_listener 时仍能安全关闭。"""
    from app.sessions.browser import cancel_on_browser_close, close_login_context

    context = SimpleNamespace(
        on=lambda _event, _handler: None,
        close=lambda: setattr(context, "closed", True),
    )
    cancel = LoginCancel()
    cancel_on_browser_close(context, cancel)
    close_login_context(None, context)
    assert context.closed is True
    assert cancel.is_cancelled() is False


def test_account_login_flows_wire_cancel_into_io_bound() -> None:
    """账号页的账密/扫码登录必须登记取消器，关闭网页时才能中断等待。

    手动验证登录态已统一到工作台（只读探测，无有头等待）；本页保留的是
    账密登录、助手网页扫码、有头 QQ 扫码等真正需要取消器的有头流程。
    """
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src/app/ui/pages/accounts_page.py").read_text()
    assert "cancel = LoginCancel()" in src
    assert "active_login[\"cancel\"] = cancel" in src
    assert "except LoginCancelled as exc:" in src
    assert "active_login[\"cancel\"] = None" in src
    # 有头等待走 io_bound，取消器透传进去
    assert "await run.io_bound(" in src
    assert "cancel," in src
    # 手动有头验证流程已移出账号页
    assert "allow_relogin=allow_relogin" not in src
