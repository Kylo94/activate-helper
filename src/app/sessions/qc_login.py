"""道聚城网页登录：从浏览器 cookie 中提取 QC 凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import ensure_browser, new_login_context

MALL_URL = "https://daoju.qq.com/mall/"
DEFAULT_TIMEOUT = 300
_REQUIRED_COOKIES = ("openid", "access_token")


def _missing_qc_cookies(cookies: dict[str, str]) -> list[str]:
    return [name for name in _REQUIRED_COOKIES if not cookies.get(name)]


def wait_for_qc_cookies(context: Any, *, timeout: float) -> dict[str, str]:
    """轮询浏览器上下文，直到拿到 openid 与 access_token。"""
    deadline = time.time() + timeout
    last_tip = 0.0
    last_missing: list[str] = []
    last_names: list[str] = []

    while time.time() < deadline:
        cookies = {item["name"]: item["value"] for item in context.cookies()}
        last_missing = _missing_qc_cookies(cookies)
        last_names = sorted(cookies)
        if not last_missing:
            return cookies

        now = time.time()
        if now - last_tip >= 15:
            last_tip = now
            seen = ", ".join(last_names) if last_names else "无"
            print(
                f"等待道聚城登录…缺少 cookie: {', '.join(last_missing)}；"
                f"已见 cookie: {seen}"
            )
        time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待道聚城登录超时；缺少 cookie: {', '.join(last_missing)}；已见 cookie: {seen}"
    )


def open_login_dialog(page: Any, *, timeout: float = 30.0) -> bool:
    """等待道聚城页面加载后点击右上角登录，弹出登录框。

    对齐原项目 djc_helper 的节奏：先等 #unlogin 可见并静置几秒，
    再点 #unlogin > a，最后确认 .loginframe 弹出。返回是否成功弹出。
    """
    try:
        unlogin = page.locator("#unlogin")
        unlogin.wait_for(state="visible", timeout=timeout * 1000)
        time.sleep(3)  # 页面异步渲染，过早点击会点空
        link = page.locator("#unlogin > a")
        if link.count() == 0:
            link = page.locator("#unlogin a").first
        else:
            link = link.first
        link.click(timeout=timeout * 1000)
        page.locator(".loginframe").first.wait_for(
            state="visible", timeout=timeout * 1000
        )
        return True
    except Exception:  # noqa: BLE001  已登录/页面结构变化都交给调用方提示
        return False


def collect_qc_cookies(
    *, url: str = MALL_URL, timeout: float = DEFAULT_TIMEOUT
) -> dict[str, str]:
    """打开本机浏览器并等待用户完成道聚城登录。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "QC 登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    with sync_playwright() as playwright:
        ensure_browser(playwright)
        browser, context = new_login_context(playwright)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            # 道聚城的 openid/access_token 只在登录成功后下发，直接打开商城不能跳过。
            if open_login_dialog(page):
                print("已自动点击右上角登录，请在弹出的登录框中完成扫码或账密登录。")
            else:
                print(
                    "未能自动弹出登录框（可能已登录或页面结构变化）。"
                    "请在浏览器中手动点右上角「登录」后再完成验证。"
                )
            cookies = wait_for_qc_cookies(context, timeout=timeout)
        finally:
            browser.close()
    return cookies
