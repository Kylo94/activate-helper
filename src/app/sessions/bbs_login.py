"""DNF 论坛登录：从浏览器 cookie 中提取论坛签到凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import (
    LOGIN_VIEWPORT,
    close_login_context,
    ensure_browser,
    new_login_context,
    reveal_captcha,
    reveal_login_frame,
)

BBS_URL = "https://dnf.gamebbs.qq.com/plugin.php?id=k_misign:sign"
DEFAULT_TIMEOUT = 300


def cookie_string(cookies: dict[str, str]) -> str:
    """把 cookie 字典序列化成可直接写入 bbs_cookie 的字符串。"""
    return "; ".join(f"{key}={value}" for key, value in cookies.items() if value)


def _is_logged_in(cookies: dict[str, str]) -> bool:
    # Discuz 登录态写在形如 dh1tw_21056_auth 的 cookie 里。
    return any(name.lower().endswith("_auth") and value for name, value in cookies.items())


def wait_for_bbs_cookies(context: Any, *, timeout: float, page: Any | None = None) -> str:
    """轮询浏览器上下文，直到论坛写入登录态 cookie。

    ``page`` 可选：论坛扫码成功后常跳到报错页，刷新一次再取 cookie，
    避免用户必须手动刷新浏览器才能完成登录。
    """
    deadline = time.time() + timeout
    last_tip = 0.0
    last_names: list[str] = []

    while time.time() < deadline:
        if page is not None:
            # 二维码 iframe 400×400，小窗口会裁掉右半边导致扫不到；验证码出现时也要放大。
            reveal_login_frame(page)
            reveal_captcha(page)
        cookies = {item["name"]: item["value"] for item in context.cookies()}
        last_names = sorted(cookies)
        if _is_logged_in(cookies):
            if page is not None:
                try:
                    page.reload(wait_until="domcontentloaded", timeout=20_000)
                    time.sleep(1)
                    cookies = {item["name"]: item["value"] for item in context.cookies()}
                except Exception:  # noqa: BLE001  刷新失败就用已拿到的 cookie
                    pass
            return cookie_string(cookies)

        now = time.time()
        if now - last_tip >= 15:
            last_tip = now
            seen = ", ".join(last_names) if last_names else "无"
            print(f"等待论坛登录…尚未发现 *_auth cookie；已见 cookie: {seen}")
        time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待论坛登录超时；未发现 *_auth cookie；已见 cookie: {seen}"
    )


def collect_bbs_cookies(
    *, url: str = BBS_URL, timeout: float = DEFAULT_TIMEOUT
) -> str:
    """打开本机浏览器并等待用户完成论坛登录，返回完整 cookie 字符串。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "论坛登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    with sync_playwright() as playwright:
        ensure_browser(playwright)
        browser, context = new_login_context(playwright, viewport=LOGIN_VIEWPORT)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("请在页面中完成论坛登录；如果已是登录状态，请先退出再重新登录。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            return wait_for_bbs_cookies(context, timeout=timeout, page=page)
        finally:
            close_login_context(browser, context)
