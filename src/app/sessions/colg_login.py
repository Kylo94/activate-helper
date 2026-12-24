"""COLG 论坛 QQ 扫码登录：自动获取 ``colg_cookie``。

COLG 的 PC / 手机端登录页都通过 ``#qqlogin`` 进入标准 QQ Connect 授权
（``connect.php?mod=login&op=init`` → ``graph.qq.com`` → 回调写入 Discuz
``*_auth`` cookie）。用本机真实 Chromium 走这条链路即可，不需要助手 WebView、
不需要 USB 调试，也不需要手工从开发者工具复制 Cookie。

注意：COLG 的 EdgeOne 安全校验会拦掉纯 requests/curl（567 安全访问提示），
真实浏览器可正常通过，因此这里复用项目已有的 Playwright 登录浏览器框架。
"""

from __future__ import annotations

import time

from app.cookie_utils import COLG_COOKIE_DOMAINS
from app.sessions.browser import (
    LOGIN_VIEWPORT,
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    new_login_context,
    reveal_login_frame,
)
from app.sessions.login_cancel import LoginCancel

COLG_LOGIN_URL = "https://bbs.colg.cn/member.php?mod=logging&action=login"
COLG_QQ_SELECTOR = "#qqlogin"
DEFAULT_TIMEOUT = 300


def _allowed_cookie(hostname: str) -> bool:
    host = hostname.lower().lstrip(".")
    return any(host == item or host.endswith("." + item) for item in COLG_COOKIE_DOMAINS)


def _has_auth(cookies: dict[str, str]) -> bool:
    """Discuz 登录态写在形如 ``TQjV_2132_auth`` 的 cookie 里。"""
    return any(name.lower().endswith("_auth") and value for name, value in cookies.items())


def collect_colg_cookie(
    *,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: LoginCancel | None = None,
) -> str:
    """打开本机浏览器完成 COLG QQ 登录，返回可直接写入 ``colg_cookie`` 的字符串。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "COLG 扫码登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    with sync_playwright() as playwright:
        ensure_browser(playwright)
        browser, context = new_login_context(playwright, viewport=LOGIN_VIEWPORT)
        cancel_on_browser_close(context, cancel)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{COLG_LOGIN_URL}")
            print("点击 QQ 登录并用手机 QQ 扫码；若浏览器已有 QQ 登录态会自动完成授权。")
            page.goto(COLG_LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            page.locator(COLG_QQ_SELECTOR).click(timeout=20_000)

            deadline = time.time() + timeout
            last_tip = 0.0
            last_names: list[str] = []
            refreshed = 0
            while time.time() < deadline:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                try:
                    reveal_login_frame(page)
                except Exception:  # noqa: BLE001  页面结构未知时跳过窗口自适应
                    pass
                entries = context.cookies()
                cookies = {
                    item["name"]: item["value"]
                    for item in entries
                    if _allowed_cookie(item.get("domain", ""))
                    and item.get("name")
                    and item.get("value")
                }
                last_names = sorted(cookies)
                if _has_auth(cookies):
                    return "; ".join(f"{key}={value}" for key, value in cookies.items())

                now = time.time()
                # 有头浏览器若已跳回 COLG 但登录态尚未落地，刷新一次帮助回调完成。
                if (
                    refreshed < 2
                    and now - last_tip >= 8
                    and "bbs.colg.cn" in page.url
                    and "mod=logging" not in page.url
                ):
                    try:
                        page.reload(wait_until="domcontentloaded", timeout=20_000)
                        refreshed += 1
                    except Exception:  # noqa: BLE001  刷新失败继续轮询
                        pass
                if now - last_tip >= 15:
                    last_tip = now
                    print(
                        "等待 COLG QQ 扫码登录…尚未发现 *_auth cookie；"
                        f"已见 {len(last_names)} 项 cookie"
                    )
                time.sleep(1.5)

            raise TimeoutError(
                "等待 COLG QQ 登录超时；未发现 *_auth cookie；"
                f"已见 cookie: {', '.join(last_names)}"
            )
        finally:
            close_login_context(browser, context)
