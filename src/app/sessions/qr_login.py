"""本地浏览器扫码登录：从浏览器 cookie 中提取登录态。"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote_plus

from app.sessions.browser import (
    QR_VIEWPORT,
    cancel_on_browser_close,
    close_login_context,
    new_login_context,
)
from app.sessions.browser import ensure_browser as _ensure_browser
from app.sessions.login_cancel import LoginCancel

_APP_ID = "21000127"
_DA_ID = "8"
_S_URL = "https://dnf.qq.com/"
# 34 = 限定大小-格式美化的登录小窗，避免 style=20 的整页扫码遮挡内容
_STYLE = "34"
_THEME = "2"

LOGIN_URL = (
    "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
    f"?appid={_APP_ID}&daid={_DA_ID}&s_url={quote_plus(_S_URL)}"
    f"&style={_STYLE}&theme={_THEME}&target=self"
)
DEFAULT_TIMEOUT = 300

_UIN_COOKIE_NAMES = ("uin", "p_uin", "u_uin")
_SKEY_COOKIE_NAMES = ("skey",)


def _first_present(cookies: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        value = cookies.get(name)
        if value:
            return value
    return ""


def _normalize_cookies(cookies: dict[str, str]) -> dict[str, str]:
    """把 QQ 号 cookie 统一成 `uin`，便于下游账号服务读取。"""
    result = dict(cookies)
    uin = _first_present(cookies, _UIN_COOKIE_NAMES)
    if uin:
        result["uin"] = uin
    return result


def _required_cookie_names(cookies: dict[str, str]) -> list[str]:
    missing: list[str] = []
    if not _first_present(cookies, _UIN_COOKIE_NAMES):
        missing.append("uin/p_uin")
    if not _first_present(cookies, _SKEY_COOKIE_NAMES):
        missing.append("skey")
    return missing


def wait_for_cookies(
    context: Any, *, timeout: float, cancel: LoginCancel | None = None
) -> dict[str, str]:
    """轮询浏览器上下文，直到拿到 QQ 号和真正的 skey。

    ``cancel`` 触发时抛出 :class:`LoginCancelled`，由 UI 层静默处理。
    """
    deadline = time.time() + timeout
    last_tip = 0.0
    last_missing: list[str] = []
    last_names: list[str] = []

    while time.time() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
        raw = {item["name"]: item["value"] for item in context.cookies()}
        cookies = _normalize_cookies(raw)
        last_missing = _required_cookie_names(cookies)
        last_names = sorted(cookies)

        if not last_missing:
            return cookies

        now = time.time()
        if now - last_tip >= 15:
            last_tip = now
            seen = ", ".join(last_names) if last_names else "无"
            print(
                f"等待扫码登录…缺少 cookie: {', '.join(last_missing)}；"
                f"已见 cookie: {seen}"
            )
        if cancel is not None:
            cancel.wait(2)
        else:
            time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待扫码登录超时；缺少 cookie: {', '.join(last_missing)}；已见 cookie: {seen}"
    )


def collect_cookies(
    *,
    url: str = LOGIN_URL,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: LoginCancel | None = None,
) -> dict[str, str]:
    """打开本地浏览器并等待用户扫码，返回浏览器上下文中的全部 cookie。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "扫码登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    with sync_playwright() as playwright:
        _ensure_browser(playwright)
        browser, context = new_login_context(playwright, viewport=QR_VIEWPORT)
        cancel_on_browser_close(context, cancel)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("请在页面中点击登录，并选择 QQ 扫码登录。")
            print("如果页面显示已登录，请先退出登录，再重新扫码。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            cookies = wait_for_cookies(context, timeout=timeout, cancel=cancel)
        finally:
            close_login_context(browser, context)
    return cookies
