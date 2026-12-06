"""道聚城网页登录：从浏览器 cookie 中提取 QC 凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import OAUTH_VIEWPORT, ensure_browser, new_login_context

MALL_URL = "https://daoju.qq.com/mall/"
# 道聚城登录框本质是这个 OAuth 页（商城首页点「登录」弹出的 iframe 就是它）。
# 直接打开它即可只看到登录框，不用整页商城、也不用点 #unlogin。
# 登录成功后 OAuth 回调到 daoju.qq.com/connect/qc_redirect.html，
# 在 daoju 域下发 openid/access_token。
QC_OAUTH_URL = (
    "https://graph.qq.com/oauth2.0/authorize"
    "?response_type=code&state=STATE&client_id=1101958653"
    "&redirect_uri=https%3A%2F%2Fdaoju.qq.com%2Fconnect%2Fqc_redirect.html"
    "%3Fparent_domain%3Dhttps%253A%252F%252Fdaoju.qq.com"
)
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
    *, url: str = QC_OAUTH_URL, timeout: float = DEFAULT_TIMEOUT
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
        browser, context = new_login_context(playwright, viewport=OAUTH_VIEWPORT)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("这是道聚城登录页；请在页面中完成扫码或账密登录。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            cookies = wait_for_qc_cookies(context, timeout=timeout)
        finally:
            browser.close()
    return cookies
