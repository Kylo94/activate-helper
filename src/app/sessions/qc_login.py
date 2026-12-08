"""道聚城网页登录：从浏览器 cookie 中提取 QC 凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import (
    OAUTH_VIEWPORT,
    add_cached_cookies,
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    new_login_context,
)
from app.sessions.login_cancel import LoginCancel

MALL_URL = "https://daoju.qq.com/mall/"
# 登录框本质是下面这个 OAuth 页；但实验发现直接在顶层打开它，登录后会卡在
# 「QQ正在登录中…」——OAuth 回调依赖商城父页面处理 postMessage。
# 因此默认仍打开商城首页并点击登录按钮弹出 iframe，只做视觉聚焦。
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


def wait_for_qc_cookies(
    context: Any, *, timeout: float, cancel: LoginCancel | None = None
) -> dict[str, str]:
    """轮询浏览器上下文，直到拿到 openid 与 access_token。

    ``cancel`` 触发时抛出 :class:`LoginCancelled`。
    """
    deadline = time.time() + timeout
    last_tip = 0.0
    last_missing: list[str] = []
    last_names: list[str] = []

    while time.time() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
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
        if cancel is not None:
            cancel.wait(2)
        else:
            time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待道聚城登录超时；缺少 cookie: {', '.join(last_missing)}；已见 cookie: {seen}"
    )


def open_login_dialog(page: Any, *, timeout: float = 30.0) -> bool:
    """等待道聚城页面加载后点击右上角登录，弹出登录框。

    先等 #unlogin 可见并静置几秒，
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


def focus_login_frame(page: Any) -> None:
    """把 .loginframe 之外的页面内容隐藏，让窗口只显示登录框。

    必须保留父页面（商城首页）本身，OAuth 回调依赖父页面处理 postMessage；
    只做视觉隐藏，不移除 DOM，不影响登录流程。
    """
    try:
        # 只滚动 iframe 到视口，不改 CSS 定位（改定位会导致点击坐标错位）
        page.locator(".loginframe").first.scroll_into_view_if_needed(timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    try:
        page.evaluate(
            """
            () => {
              const frame = document.querySelector('.loginframe');
              if (!frame) return;
              // 隐藏 body 的所有直接子元素，唯独保留登录框及其祖先链
              const ancestors = new Set();
              let node = frame;
              while (node && node !== document.body) {
                ancestors.add(node);
                node = node.parentElement;
              }
              for (const child of Array.from(document.body.children)) {
                if (!ancestors.has(child)) {
                  child.style.visibility = 'hidden';
                }
              }
              document.body.style.overflow = 'hidden';
              document.documentElement.style.background = '#fff';
              // 不修改 iframe 的位置/变换：否则点击坐标与事件坐标错位，
              // 头像登录能看到却点不动。
              frame.style.zIndex = '999999';
            }
            """
        )
    except Exception:  # noqa: BLE001  视觉优化失败不影响登录
        pass


def collect_qc_cookies(
    *,
    url: str = MALL_URL,
    timeout: float = DEFAULT_TIMEOUT,
    cached: dict[str, str] | None = None,
    cancel: LoginCancel | None = None,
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
        cancel_on_browser_close(context, cancel)
        add_cached_cookies(context, cached or {}, domain=".daoju.qq.com")
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            # 必须保留商城父页面：OAuth 回调依赖它处理 postMessage，
            # 否则会卡在「QQ正在登录中…」。这里只做视觉聚焦，让窗口只显示登录框。
            if open_login_dialog(page):
                focus_login_frame(page)
                print("已弹出登录框并聚焦；请在窗口中完成扫码或点击头像登录。")
            else:
                print("未能自动弹出登录框，请在页面中手动点右上角「登录」。")
            cookies = wait_for_qc_cookies(context, timeout=timeout, cancel=cancel)
        finally:
            close_login_context(browser, context)
    return cookies
