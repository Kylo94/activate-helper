"""道聚城网页登录：从浏览器 cookie 中提取 QC 凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import ensure_browser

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
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("正在尝试自动点击道聚城登录；如未弹出扫码框，请在页面手动点右上角登录。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            try:
                # 道聚城的 openid/access_token 只在商城登录成功后下发，
                # 直接打开商城不能跳过这一步，这里替用户点掉手动入口。
                page.locator("#unlogin a").first.click(timeout=15_000)
            except Exception:  # noqa: BLE001  已登录或页面结构变化都继续轮询
                pass
            cookies = wait_for_qc_cookies(context, timeout=timeout)
        finally:
            browser.close()
    return cookies
