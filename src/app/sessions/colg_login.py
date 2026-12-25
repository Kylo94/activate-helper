"""COLG 论坛 QQ 扫码登录：自动获取 ``colg_cookie``。

COLG 的 PC / 手机端登录页都通过 ``#qqlogin`` 进入标准 QQ Connect 授权
（``connect.php?mod=login&op=init`` → ``graph.qq.com`` → 回调写入 Discuz
``*_auth`` cookie）。用本机真实 Chromium 走这条链路即可，不需要助手 WebView、
不需要 USB 调试，也不需要手工从开发者工具复制 Cookie。

注意：COLG 的 EdgeOne 安全校验会拦掉纯 requests/curl（567 安全访问提示），
真实浏览器可正常通过，因此这里复用项目已有的 Playwright 登录浏览器框架。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from app.cookie_utils import COLG_COOKIE_DOMAINS
from app.sessions.browser import (
    LOGIN_VIEWPORT,
    cancel_on_browser_close,
    close_login_context,
    ensure_browser,
    launch_headless,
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


def _allowed_cookies(context: Any) -> dict[str, str]:
    return {
        item["name"]: item["value"]
        for item in context.cookies()
        if _allowed_cookie(item.get("domain", ""))
        and item.get("name")
        and item.get("value")
    }


def _capture_qr(page: Any) -> bytes | None:
    """从 QQ 登录 iframe 中截取 ``ptqrshow`` 二维码 PNG；尚未加载时返回 None。"""
    for frame in page.frames:
        try:
            locator = frame.locator('img[src*="ptqrshow"]')
            if locator.count() > 0 and locator.first.is_visible():
                return bytes(locator.first.screenshot(timeout=5_000))
        except Exception:  # noqa: BLE001  页面/iframe 尚未就绪时继续找
            continue
    return None


class ColgQrSession:
    """无头浏览器驱动的 COLG QQ 扫码会话：向 UI 投屏二维码并轮询 cookie。

    接口与 ``services.MainQrSession`` 一致（start / get_qr / get_result / stop），
    便于「点击扫码然后在客户端页面直接出二维码」的统一体验；因 COLG 的
    EdgeOne 拦截纯 requests（567），最终回调仍需真实 Chromium 完成，但全程
    无头运行，不弹外部浏览器窗口。
    """

    def __init__(self, timeout: float = 180) -> None:
        self.timeout = timeout
        self._qr_image: bytes | None = None
        self._qr_updated: float = 0.0
        self._cookie: str | None = None
        self._error: str = ""
        self._stop = threading.Event()
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, str | None, str]:
        with self._lock:
            return self._done.is_set(), self._cookie, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def _worker(self) -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                ensure_browser(playwright)
                browser = launch_headless(playwright)
                context = browser.new_context(
                    viewport={"width": 1440, "height": 960},
                    device_scale_factor=2,
                    user_agent=(
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                )
                page = context.new_page()
                try:
                    page.goto(COLG_LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
                    page.locator(COLG_QQ_SELECTOR).click(timeout=20_000)
                    deadline = time.monotonic() + self.timeout
                    refreshed = 0
                    while time.monotonic() < deadline and not self._stop.is_set():
                        cookies = _allowed_cookies(context)
                        if _has_auth(cookies):
                            with self._lock:
                                self._cookie = "; ".join(
                                    f"{key}={value}" for key, value in cookies.items()
                                )
                            return
                        if self._qr_image is None:
                            png = _capture_qr(page)
                            if png:
                                self._set_qr(png)
                        elif refreshed < 2 and time.monotonic() - self._qr_updated > 90:
                            # QQ 二维码约 2 分钟过期：刷新授权页重新出码。
                            try:
                                page.goto(
                                    COLG_LOGIN_URL,
                                    wait_until="domcontentloaded",
                                    timeout=30_000,
                                )
                                page.locator(COLG_QQ_SELECTOR).click(timeout=15_000)
                                with self._lock:
                                    self._qr_image = None
                                refreshed += 1
                            except Exception:  # noqa: BLE001  刷新失败继续轮询
                                pass
                        time.sleep(1.5)
                    if not self._stop.is_set() and self._cookie is None:
                        self._error = "等待扫码超时，请重新打开扫码弹窗"
                finally:
                    try:
                        context.close()
                        browser.close()
                    except Exception:  # noqa: BLE001
                        pass
        except ImportError as exc:  # pragma: no cover - 可选依赖未安装
            self._error = f"需要浏览器内核：uv sync --group qr（{exc}）"
        except Exception as exc:  # noqa: BLE001
            self._error = f"扫码失败：{exc}"
        finally:
            self._done.set()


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
                cookies = _allowed_cookies(context)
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
