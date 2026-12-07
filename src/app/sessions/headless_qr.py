"""无头环境下的渠道扫码登录：在页面（含 iframe）中定位 QQ 二维码并等待凭证。

QQ / 道聚城 / 论坛 / 心悦的登录本质都是 QQ 扫码，二维码元素均为 ``#qrlogin_img``，
区别只在入口 URL、是否需要先点「登录」弹出 iframe，以及完成后的凭证判定。
本模块把这些差异集中成一张渠道表，供 UI 的二维码投屏会话复用。

仅供容器内 ``QrSession`` 使用；宿主机仍走 ``new_login_context`` 的有头浏览器。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.sessions.bbs_login import BBS_URL, _is_logged_in
from app.sessions.qc_login import MALL_URL, _missing_qc_cookies
from app.sessions.qr_login import LOGIN_URL
from app.sessions.xinyue_login import XINYUE_URL, _tickets

# 登录入口的候选选择器：不同渠道页面结构不同，逐个尝试，命中即可。
_LOGIN_TRIGGERS: dict[str, tuple[str, ...]] = {
    "qq": (),
    "djc": ("#unlogin > a", "#unlogin a", "a[href*='graph.qq.com']"),
    "bbs": (
        "a[href*='mod=logging']",
        "a[href*='action=login']",
        ".login a",
    ),
    "xinyue": (
        ".login-btn",
        "#login",
        "a[href*='graph.qq.com']",
        ".user-login",
    ),
}


def _done_qq(cookies: dict[str, str]) -> bool:
    return bool((cookies.get("uin") or cookies.get("p_uin")) and cookies.get("skey"))


def _done_djc(cookies: dict[str, str]) -> bool:
    return not _missing_qc_cookies(cookies)


def _done_bbs(cookies: dict[str, str]) -> bool:
    return _is_logged_in(cookies)


def _done_xinyue(cookies: dict[str, str]) -> bool:
    return all(_tickets(cookies).values())


CHANNEL_DONE: dict[str, Callable[[dict[str, str]], bool]] = {
    "qq": _done_qq,
    "djc": _done_djc,
    "bbs": _done_bbs,
    "xinyue": _done_xinyue,
}


def is_channel_done(channel: str, cookies: dict[str, str]) -> bool:
    """判断某渠道的登录凭证是否已齐备。"""
    checker = CHANNEL_DONE.get(channel)
    return checker(cookies) if checker else False


@dataclass(frozen=True)
class QrChannel:
    """一种渠道的投屏参数。"""

    url: str
    label: str
    viewport: dict[str, int]
    done: Callable[[dict[str, str]], bool]


CHANNELS: dict[str, QrChannel] = {
    "qq": QrChannel(LOGIN_URL, "QQ 主态", {"width": 560, "height": 680}, _done_qq),
    "djc": QrChannel(MALL_URL, "道聚城", {"width": 560, "height": 680}, _done_djc),
    "bbs": QrChannel(BBS_URL, "DNF 论坛", {"width": 1440, "height": 960}, _done_bbs),
    "xinyue": QrChannel(XINYUE_URL, "心悦", {"width": 1440, "height": 960}, _done_xinyue),
}


def channel_cookie_entries(channel: str, cookies: dict[str, str]) -> dict[str, str]:
    """把浏览器完整 cookie 收敛成该渠道需要写入的凭证字典。"""
    if channel == "qq":
        return cookies
    if channel == "djc":
        return {
            key: cookies[key]
            for key in ("openid", "access_token", "skey", "p_tk")
            if cookies.get(key)
        }
    if channel == "bbs":
        return {"bbs_cookie": "; ".join(f"{k}={v}" for k, v in cookies.items() if v)}
    if channel == "xinyue":
        return {key: value for key, value in _tickets(cookies).items() if value}
    return {}


def click_login_trigger(page: Any, channel: str) -> bool:
    """点击页面（含 iframe）里的登录入口，弹出二维码。返回是否点到。"""
    for selector in _LOGIN_TRIGGERS.get(channel, ()):
        frames = [page, *page.frames]
        for frame in frames:
            try:
                locator = frame.locator(selector)
                if locator.count() > 0 and locator.first.is_visible():
                    locator.first.click(timeout=3000)
                    return True
            except Exception:  # noqa: BLE001  页面结构未知，换下一个选择器
                continue
    return False


def find_qr_src(page: Any) -> str:
    """遍历页面及所有 iframe，找到二维码图片的 src。"""
    frames = [page, *page.frames]
    for frame in frames:
        try:
            element = frame.locator("#qrlogin_img")
            if element.count() == 0:
                continue
            src = element.first.get_attribute("src", timeout=2000)
            if isinstance(src, str) and src:
                return "https:" + src if src.startswith("//") else src
        except Exception:  # noqa: BLE001  继续找下一个 frame
            continue
    return ""


def collect_headless_cookies(
    channel: str,
    *,
    timeout: float,
    browser: Any,
    on_qr: Callable[[bytes], None],
    is_stopped: Callable[[], bool],
    expected_uin: str = "",
) -> dict[str, str]:
    """在已启动的无头浏览器里完成一次渠道扫码，返回完整 cookie。

    ``on_qr`` 每约 2 秒收到一次二维码图片字节；``is_stopped`` 让 UI 可随时取消。
    """
    spec = CHANNELS.get(channel)
    if spec is None:
        raise ValueError(f"不支持的投屏渠道：{channel}")

    context = browser.new_context(viewport=spec.viewport)
    page = context.new_page()
    deadline = time.monotonic() + timeout
    last_fetch = 0.0
    last_trigger = 0.0
    try:
        page.goto(spec.url, wait_until="domcontentloaded", timeout=60_000)
        while not is_stopped() and time.monotonic() < deadline:
            cookies = {item["name"]: item["value"] for item in context.cookies()}
            if channel == "xinyue" and expected_uin and spec.done(cookies):
                from app.sessions.xinyue_login import _UIN_NAMES, _first, _same_qq

                browser_uin = _first(cookies, _UIN_NAMES)
                if browser_uin and not _same_qq(browser_uin, expected_uin):
                    raise ValueError(
                        f"心悦页面登录的 QQ 与目标账号不一致："
                        f"账号为 {expected_uin}，浏览器为 {browser_uin}"
                    )
            if spec.done(cookies):
                return cookies

            now = time.monotonic()
            if now - last_fetch >= 2:
                last_fetch = now
                src = find_qr_src(page)
                if src:
                    try:
                        import requests

                        response = requests.get(src, timeout=10)
                        if response.ok and response.content:
                            on_qr(response.content)
                    except Exception:  # noqa: BLE001  下一轮重试
                        pass
                elif now - last_trigger >= 8:
                    # 没二维码时尝试点登录入口；论坛/心悦可能跳到报错页，需刷新再试
                    last_trigger = now
                    if not click_login_trigger(page, channel):
                        try:
                            page.reload(wait_until="domcontentloaded", timeout=20_000)
                        except Exception:  # noqa: BLE001
                            pass
            time.sleep(0.5)
        raise TimeoutError(f"{spec.label}扫码超时，请重试")
    finally:
        context.close()
