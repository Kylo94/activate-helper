"""DNF 论坛登录：从浏览器 cookie 中提取论坛签到凭证。"""

from __future__ import annotations

import time
from typing import Any

from app.sessions.browser import (
    LOGIN_VIEWPORT,
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    new_login_context,
    reveal_login_frame,
    wait_and_reveal_captcha,
)
from app.sessions.login_cancel import LoginCancel

BBS_URL = "https://dnf.gamebbs.qq.com/plugin.php?id=k_misign:sign"
DEFAULT_TIMEOUT = 300


def cookie_string(cookies: dict[str, str]) -> str:
    """把 cookie 字典序列化成可直接写入 bbs_cookie 的字符串。"""
    return "; ".join(f"{key}={value}" for key, value in cookies.items() if value)


def _is_logged_in(cookies: dict[str, str]) -> bool:
    # Discuz 登录态写在形如 dh1tw_21056_auth 的 cookie 里。
    return any(name.lower().endswith("_auth") and value for name, value in cookies.items())


def cookie_is_valid(cookie: str, *, url: str = BBS_URL, timeout: float = 15) -> bool:
    """探测已保存的论坛 cookie 是否仍能登录，有效则免去再次扫码。"""
    if not cookie:
        return False
    try:
        import requests

        from app.accounts import parse_cookie_string

        response = requests.get(
            url, cookies=parse_cookie_string(cookie), timeout=timeout, allow_redirects=True
        )
        if response.status_code != 200:
            return False
        # Discuz 已登录页面有「退出」，未登录会提示「请先登录」
        return "退出" in response.text and "请先登录" not in response.text
    except Exception:  # noqa: BLE001  网络异常按失效处理，继续走扫码
        return False


def wait_for_bbs_cookies(
    context: Any,
    *,
    timeout: float,
    page: Any | None = None,
    cancel: LoginCancel | None = None,
) -> str:
    """轮询浏览器上下文，直到论坛写入登录态 cookie。

    论坛扫码后 QQ 登录 iframe 会消失，但 ``*_auth`` cookie 常在页面跳转后才写入。
    这里自动检测「iframe 消失但还没登录态」并刷新页面（最多 3 次），
    避免用户必须手动刷新浏览器才能完成登录。``cancel`` 触发时抛出
    :class:`LoginCancelled`。
    """
    deadline = time.time() + timeout
    last_tip = 0.0
    last_names: list[str] = []
    saw_login_frame = False
    frame_gone_since: float | None = None
    auto_refreshes = 0

    while time.time() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
        has_login_frame = False
        if page is not None:
            # 二维码 iframe 400×400，小窗口会裁掉右半边导致扫不到；验证码出现时也要放大。
            reveal_login_frame(page)
            wait_and_reveal_captcha(page, timeout=1.0, cancel=cancel)
            try:
                has_login_frame = page.locator("iframe[src*='ptlogin']").count() > 0
            except Exception:  # noqa: BLE001  页面结构未知时跳过自动刷新判断
                pass
        saw_login_frame = saw_login_frame or has_login_frame
        cookies = {item["name"]: item["value"] for item in context.cookies()}
        last_names = sorted(cookies)

        if _is_logged_in(cookies):
            if page is not None:
                for _ in range(3):
                    try:
                        page.reload(wait_until="domcontentloaded", timeout=20_000)
                        time.sleep(1)
                        cookies = {item["name"]: item["value"] for item in context.cookies()}
                        if _is_logged_in(cookies):
                            break
                    except Exception:  # noqa: BLE001  刷新失败就用已拿到的 cookie
                        break
            return cookie_string(cookies)

        now = time.time()
        if (
            page is not None
            and saw_login_frame
            and not has_login_frame
            and auto_refreshes < 3
        ):
            if frame_gone_since is None:
                frame_gone_since = now
            elif now - frame_gone_since >= 2:
                # iframe 消失 2 秒仍无登录态，多半是扫码后停在中间页
                try:
                    page.reload(wait_until="domcontentloaded", timeout=20_000)
                    auto_refreshes += 1
                    frame_gone_since = None
                    time.sleep(1)
                    continue
                except Exception:  # noqa: BLE001  刷新失败继续轮询
                    frame_gone_since = None
        else:
            frame_gone_since = None

        if now - last_tip >= 15:
            last_tip = now
            seen = ", ".join(last_names) if last_names else "无"
            print(f"等待论坛登录…尚未发现 *_auth cookie；已见 cookie: {seen}")
        if cancel is not None:
            cancel.wait(2)
        else:
            time.sleep(2)

    seen = ", ".join(last_names) if last_names else "无"
    raise TimeoutError(
        f"等待论坛登录超时；未发现 *_auth cookie；已见 cookie: {seen}"
    )


def collect_bbs_cookies(
    *,
    url: str = BBS_URL,
    timeout: float = DEFAULT_TIMEOUT,
    cancel: LoginCancel | None = None,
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
        cancel_on_browser_close(context, cancel)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("请在页面中完成论坛登录；如果已是登录状态，请先退出再重新登录。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            return wait_for_bbs_cookies(context, timeout=timeout, page=page, cancel=cancel)
        finally:
            close_login_context(browser, context)
