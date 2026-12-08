"""心悦特权专区登录：从浏览器 cookie 中提取心悦票据。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import (
    LOGIN_VIEWPORT,
    add_cached_cookies,
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    new_login_context,
    reveal_login_frame,
    wait_and_reveal_captcha,
)
from app.sessions.login_cancel import LoginCancel

XINYUE_URL = "https://act.xinyue.qq.com/act/a20231103dnf/index.html"
DEFAULT_TIMEOUT = 300

_OPENID_NAMES = ("xinyue_openid", "openid")
_TOKEN_NAMES = ("xinyue_access_token", "access_token")
_UIN_NAMES = ("uin", "p_uin", "u_uin")


def _first(cookies: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        if cookies.get(name):
            return cookies[name]
    return ""


def _same_qq(left: str, right: str) -> bool:
    return left.lstrip("oOdD") == right.lstrip("oOdD")


def _tickets(cookies: dict[str, str]) -> dict[str, str]:
    return {
        "xy_openid": _first(cookies, _OPENID_NAMES),
        "xy_token": _first(cookies, _TOKEN_NAMES),
    }


def wait_for_xinyue_tickets(
    context: Any,
    *,
    timeout: float,
    expected_uin: str = "",
    page: Any | None = None,
    cancel: LoginCancel | None = None,
) -> dict[str, str]:
    """轮询浏览器上下文，直到拿到 openid 与 access_token。

    expected_uin 非空且页面出现 QQ 标识时，会校验必须与目标账号一致，避免串号。
    ``cancel`` 触发时抛出 :class:`LoginCancelled`。
    """
    deadline = time.time() + timeout
    last_tip = 0.0
    last_missing: list[str] = []
    last_names: list[str] = []

    while time.time() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if page is not None:
            reveal_login_frame(page)
            wait_and_reveal_captcha(page, timeout=1.0, cancel=cancel)
        cookies = {item["name"]: item["value"] for item in context.cookies()}
        tickets = _tickets(cookies)
        last_missing = [key for key, value in tickets.items() if not value]
        last_names = sorted(cookies)

        if not last_missing:
            if expected_uin:
                browser_uin = _first(cookies, _UIN_NAMES)
                if browser_uin and not _same_qq(browser_uin, expected_uin):
                    raise ValueError(
                        f"心悦页面登录的 QQ 与目标账号不一致："
                        f"账号为 {expected_uin}，浏览器为 {browser_uin}"
                    )
            return tickets

        now = time.time()
        if now - last_tip >= 15:
            last_tip = now
            seen = ", ".join(last_names) if last_names else "无"
            print(
                f"等待心悦登录…缺少 cookie: {', '.join(last_missing)}；"
                f"已见 cookie: {seen}"
            )
        if cancel is not None:
            cancel.wait(2)
        else:
            time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待心悦登录超时；缺少 cookie: {', '.join(last_missing)}；已见 cookie: {seen}"
    )


def collect_xinyue_tickets(
    *,
    url: str = XINYUE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    expected_uin: str = "",
    cached: dict[str, str] | None = None,
    cancel: LoginCancel | None = None,
) -> dict[str, str]:
    """打开本地浏览器并等待扫码登录心悦页面，返回 xy_* 凭证。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "心悦登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    with sync_playwright() as playwright:
        ensure_browser(playwright)
        browser, context = new_login_context(playwright, viewport=LOGIN_VIEWPORT)
        cancel_on_browser_close(context, cancel)
        add_cached_cookies(context, cached or {}, domain=".act.xinyue.qq.com")
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            if cached:
                print("已尝试复用保存的心悦票据；若已失效请在页面中重新登录。")
            else:
                print("请在页面中点击登录，并选择目标 QQ 扫码。")
                print("如果页面显示已登录，请先退出，再用正确的 QQ 重新登录。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            return wait_for_xinyue_tickets(
                context, timeout=timeout, expected_uin=expected_uin, page=page, cancel=cancel
            )
        finally:
            close_login_context(browser, context)
