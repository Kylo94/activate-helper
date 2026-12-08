"""QQ 账号密码登录：基于 ptlogin 账密流程，用 Playwright 获取登录态。

密码只用于本次浏览器登录，不写入数据库或日志。验证码需要用户在浏览器窗口手动完成。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from app.http.tencent import qq_plain
from app.sessions.browser import (
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    new_login_context,
    reveal_login_frame,
    wait_and_reveal_captcha,
)
from app.sessions.login_cancel import LoginCancel
from app.sessions.qc_login import MALL_URL, wait_for_qc_cookies
from app.sessions.qr_login import wait_for_cookies
from app.sessions.xinyue_login import XINYUE_URL, wait_for_xinyue_tickets

DEFAULT_TIMEOUT = 300
MODES = ("normal", "djc", "xinyue")
# 账密登录用 appid/daid/s_url 与扫码一致，但 style=20 是整页登录框：
# 扫码的 style=34 是限定大小小窗，账密表单与其宫格验证码在其中会被裁切，
# 出现「登录按钮看不见、验证码 6 宫格只显示 1 张半、提交按钮缺失」。
_APP_ID = "21000127"
_DA_ID = "8"
_S_URL = "https://dnf.qq.com/"
PASSWORD_LOGIN_URL = (
    "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
    f"?appid={_APP_ID}&daid={_DA_ID}&s_url={quote_plus(_S_URL)}"
    "&style=20&theme=2&target=self"
)
_MODE_URLS = {"normal": PASSWORD_LOGIN_URL, "djc": MALL_URL, "xinyue": XINYUE_URL}


def normalize_account(account: str) -> str:
    """账密登录只接受纯数字 QQ 号，兼容 cookie 里的 o/d 前缀与数字前导 0。

    QQ 号本身不以 0 开头；cookie uin 常写成 ``o0903467977``，直接填进
    ptlogin 的 ``#u`` 会多出一个 0 导致登录失败。这里统一用 qq_plain()
    去掉前导 0。
    """
    qq = qq_plain(account.strip())
    if not qq.isdigit():
        raise ValueError("QQ 号应为数字（如 123456）")
    return qq


def _click_if_present(frame: Any, selector: str, timeout: int = 5000) -> bool:
    try:
        frame.locator(selector).first.click(timeout=timeout)
        return True
    except Exception:  # noqa: BLE001  页面可能已是账密输入态
        return False


def _fill_credentials(frame: Any, account: str, password: str) -> None:
    """在 ptlogin 页面（或 iframe）里切到账密页并填表提交。"""
    _click_if_present(frame, "#switcher_plogin")
    frame.locator("#u").fill(account, timeout=15_000)
    frame.locator("#p").fill(password, timeout=15_000)
    frame.locator("#login_button").click(timeout=15_000)


def _login_frame(page: Any, mode: str) -> Any:
    """返回承载 ptlogin 的页面或嵌套 iframe。"""
    if mode == "normal":
        return page
    if mode == "djc":
        return page.frame_locator(".loginframe").frame_locator("#ptlogin_iframe")
    return page.frame_locator(".qcwx-frame-qc").frame_locator("#ptlogin_iframe")


def collect_by_password(
    account: str,
    password: str,
    *,
    mode: str = "normal",
    timeout: float = DEFAULT_TIMEOUT,
    expected_uin: str = "",
    cancel: LoginCancel | None = None,
) -> dict[str, str]:
    """用 QQ 账号密码登录，返回该场景需要的凭证。

    mode:
        normal - 整页 ptlogin，返回 uin/skey 等完整 cookie
        djc    - 道聚城商城内嵌登录，返回 openid/access_token
        xinyue - 心悦特权页内嵌登录，返回 xy_openid/xy_token
    """
    if mode not in MODES:
        raise ValueError(f"不支持的登录方式：{mode}")
    qq = normalize_account(account)
    if not password:
        raise ValueError("密码不能为空")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - 可选依赖未被测试安装
        raise RuntimeError(
            "账号密码登录需要可选依赖 playwright，请先执行：uv sync --group qr"
        ) from exc

    url = _MODE_URLS[mode]
    with sync_playwright() as playwright:
        ensure_browser(playwright)
        browser, context = new_login_context(playwright)
        cancel_on_browser_close(context, cancel)
        page = context.new_page()
        try:
            print(f"即将打开浏览器：{url}")
            print("正在用账号密码登录；如出现验证码，请在浏览器窗口手动完成。")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            if mode == "djc":
                _click_if_present(page, "#unlogin a", timeout=15_000)
            # 先确保 ptlogin 表单完整居中（style=20 全页下仍可能被缩放裁切），
            # 否则账号密码框与登录按钮可能显示在视口外，需要点空白才出现。
            reveal_login_frame(page)
            _fill_credentials(_login_frame(page, mode), qq, password)
            # 宫格验证码是点击登录后才异步插入的；只查一次会漏掉，
            # 轮询等待并在出现时放大，避免 6 宫格只显示 2 张。
            if wait_and_reveal_captcha(page, cancel=cancel):
                print("检测到验证码，已放大并居中显示，请在浏览器窗口完成验证。")

            if mode == "normal":
                return wait_for_cookies(context, timeout=timeout, cancel=cancel)
            if mode == "djc":
                return wait_for_qc_cookies(context, timeout=timeout, cancel=cancel)
            return wait_for_xinyue_tickets(
                context, timeout=timeout, expected_uin=expected_uin, cancel=cancel
            )
        finally:
            close_login_context(browser, context)
