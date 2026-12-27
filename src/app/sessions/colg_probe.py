"""COLG 登录态只读探测：bbs.colg.cn 前置 EdgeOne 风控，纯 HTTP 必得 567。

实测（见 docs/activity-generation/colg_election_2026.md）：用 requests / curl
直接请求 ``bbs.colg.cn`` 一律返回 HTTP 567「当前访问暂时受限」，即使携带完整
Cookie 与浏览器请求头；把同一份 Cookie 注入 Chromium 后可正常通过。因此这里
复用项目已有的 Playwright 无头浏览器：注入 ``colg_cookie`` 后访问只读账号接口
（返回 ``logged_in``），接口不可用时退回首页 HTML 的登录标记。

对外只暴露 :func:`probe_colg_cookie`：返回 ``(logged_in, reason)``，其中
``logged_in`` 为 True（有效）/ False（失效或未登录）/ None（无法判定，原因在
``reason``）。不修改任何服务端状态，不打印 Cookie。

实现要点：探测在独立线程里启动 Playwright；拿到结论后立即唤醒调用方，浏览器
关闭放到后台线程收尾（Windows 上系统 Edge 关闭约需数秒，不能阻塞界面），进程
退出前由 ``atexit`` 等待收尾线程结束，避免残留浏览器进程。
"""

from __future__ import annotations

import atexit
import json
import re
import threading
from typing import Any

from app.cookie_utils import COLG_COOKIE_DOMAINS, normalize_cookie_header

# 只读账号接口：明确返回 logged_in / account.uid / username，不写任何数据
COLG_ACCOUNT_API = "https://bbs.colg.cn/colg_activity_v2-account.html?code=election_2026"
COLG_HOME_URL = "https://bbs.colg.cn/"
# 风控拦截后先访问 hub 静态页重置会话，再重试业务接口（与付费插件一致）
COLG_HUB_URL = "https://hub.bbs.colg.cn/"
COLG_COOKIE_DOMAIN = ".colg.cn"
COLG_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_PROBE_TIMEOUT_MS = 8000
_WAIT_TIMEOUT_S = 35.0
# 多个账号并行检测时串行执行浏览器探测部分，避免同时拉起多个 Chromium 占满内存
_PROBE_LOCK = threading.Lock()
_CLOSING_LOCK = threading.Lock()
_CLOSING_THREADS: set[threading.Thread] = set()

BROWSER_MISSING_REASON = (
    "无法判定（COLG 站点有 EdgeOne 风控，校验需要浏览器内核；"
    "请回启动器「浏览器内核」下载安装后再检测）"
)
RISK_BLOCKED_REASON = "无法判定（COLG 站点风控拦截了本次校验，可稍后重试）"
TIMEOUT_REASON = "无法判定（COLG 探测超时，可稍后重试）"


def _cookie_entries(raw: str) -> list[dict[str, Any]]:
    """把 ``k=v; k2=v2`` 形式的 colg_cookie 转成 Playwright Cookie 列表。"""
    normalized = normalize_cookie_header(raw, COLG_COOKIE_DOMAINS)
    entries: list[dict[str, Any]] = []
    for part in normalized.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name or not value:
            continue
        entries.append(
            {"name": name, "value": value, "domain": COLG_COOKIE_DOMAIN, "path": "/"}
        )
    return entries


def parse_account_logged_in(text: str) -> bool | None:
    """解析只读账号接口响应：``{"data": {"logged_in": true/false}}``。"""
    stripped = (text or "").strip()
    if not stripped:
        return None
    try:
        payload = json.loads(stripped)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict) or "logged_in" not in data:
        return None
    value = data["logged_in"]
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
    return None


def parse_home_logged_in(html: str) -> bool | None:
    """首页 HTML 兜底：未登录有 unlogin-div / uid=0，已登录有非 0 的空间链接。"""
    text = html or ""
    if not text:
        return None
    lowered = text.lower()
    if "unlogin-div" in lowered:
        return False
    match = re.search(r"home\.php\?mod=space&(?:amp;)?uid=(\d+)", text)
    if match:
        return match.group(1) != "0"
    if "action=logout" in lowered:
        return True
    return None


def _page_text(page: Any) -> str:
    try:
        value = page.evaluate("() => (document.body ? document.body.innerText : '')")
    except Exception:  # noqa: BLE001 - 页面未就绪时按空文本处理
        return ""
    return str(value or "")


def _probe_in_page(page: Any, timeout_ms: int) -> tuple[bool | None, str]:
    """在已注入 Cookie 的页面里访问只读接口；风控/失败时重试并退回首页。"""
    last_status = 0
    for attempt in range(2):
        if attempt:
            try:
                page.goto(COLG_HUB_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(600)
            except Exception:  # noqa: BLE001 - 重置失败继续走下一次请求
                pass
        try:
            response = page.goto(
                COLG_ACCOUNT_API, wait_until="domcontentloaded", timeout=timeout_ms
            )
        except Exception:  # noqa: BLE001 - 超时按最后一次结果统一给出原因
            last_status = 0
            continue
        last_status = int(response.status) if response is not None else 0
        if last_status == 200:
            logged = parse_account_logged_in(_page_text(page))
            if logged is not None:
                return logged, ""
        elif last_status != 567 and last_status < 500:
            # 404 等接口变更不再重试，直接走首页兜底
            break
    try:
        response = page.goto(COLG_HOME_URL, wait_until="domcontentloaded", timeout=timeout_ms)
    except Exception:  # noqa: BLE001 - 首页也失败则归为无法判定
        if last_status == 567:
            return None, RISK_BLOCKED_REASON
        return None, "无法判定（COLG 页面访问超时）"
    status = int(response.status) if response is not None else 0
    if status == 200:
        logged = parse_home_logged_in(page.content())
        if logged is not None:
            return logged, ""
    if status == 567 or last_status == 567:
        return None, RISK_BLOCKED_REASON
    return None, "无法判定（COLG 页面未返回可识别的登录标记）"


def _register_closer(thread: threading.Thread) -> None:
    with _CLOSING_LOCK:
        _CLOSING_THREADS.add(thread)


def _unregister_closer(thread: threading.Thread) -> None:
    with _CLOSING_LOCK:
        _CLOSING_THREADS.discard(thread)


@atexit.register
def _wait_for_closers() -> None:
    """退出前等待后台收尾线程关掉浏览器，避免残留浏览器进程。"""
    with _CLOSING_LOCK:
        threads = list(_CLOSING_THREADS)
    for thread in threads:
        thread.join(timeout=15)


def _worker(
    entries: list[dict[str, Any]],
    timeout_ms: int,
    result: dict[str, Any],
    done: threading.Event,
    start_playwright: Any,
    launch_headless: Any,
    kernel_missing: type[BaseException],
) -> None:
    thread = threading.current_thread()
    playwright_obj: Any = None
    browser: Any = None
    try:
        with _PROBE_LOCK:
            playwright_obj = start_playwright()
            playwright = playwright_obj.start()
            try:
                browser = launch_headless(playwright)
            except kernel_missing:
                result["value"] = (None, BROWSER_MISSING_REASON)
                return
            context = browser.new_context(
                user_agent=COLG_UA, viewport={"width": 1280, "height": 800}
            )
            try:
                context.add_cookies(entries)
            except Exception as exc:  # noqa: BLE001 - Cookie 格式异常可读提示
                result["value"] = (
                    None,
                    f"无法判定（COLG Cookie 注入浏览器失败：{type(exc).__name__}）",
                )
                return
            page = context.new_page()
            page.set_default_timeout(timeout_ms)
            result["value"] = _probe_in_page(page, timeout_ms)
    except Exception as exc:  # noqa: BLE001 - 任何异常都转成无法判定
        result.setdefault(
            "value", (None, f"无法判定（COLG 探测异常：{type(exc).__name__}）")
        )
    finally:
        done.set()
        # 浏览器关闭放到锁外，慢速收尾不阻塞下一次探测
        if browser is not None:
            try:
                browser.close()
            except Exception:  # noqa: BLE001 - 清理失败不影响结论
                pass
        if playwright_obj is not None:
            try:
                playwright_obj.stop()
            except Exception:  # noqa: BLE001 - 清理失败不影响结论
                pass
        _unregister_closer(thread)


def probe_colg_cookie(
    cookie: str, *, timeout_ms: int = _PROBE_TIMEOUT_MS
) -> tuple[bool | None, str]:
    """用无头浏览器只读校验 colg_cookie 是否仍处于登录状态。

    返回 ``(True, "")`` / ``(False, 原因)`` / ``(None, 原因)``；不抛异常。
    浏览器关闭在后台线程收尾，本函数拿到结论即返回。
    """
    entries = _cookie_entries(cookie)
    if not entries:
        return False, "登录态已失效（COLG Cookie 为空或格式不正确），请重新网页扫码登录"
    try:
        from app import playwright_runtime

        playwright_runtime.ensure_importable()
    except Exception:  # noqa: BLE001 - 旧环境/无运行时模块时直接尝试导入 playwright
        pass
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001 - 未安装 Playwright 运行时
        return None, BROWSER_MISSING_REASON
    from app.sessions.browser import BrowserKernelMissing, launch_headless

    result: dict[str, Any] = {}
    done = threading.Event()
    worker = threading.Thread(
        target=_worker,
        args=(
            entries,
            timeout_ms,
            result,
            done,
            sync_playwright,
            launch_headless,
            BrowserKernelMissing,
        ),
        name="colg-probe",
        daemon=True,
    )
    _register_closer(worker)
    worker.start()
    if not done.wait(timeout=_WAIT_TIMEOUT_S):
        return None, TIMEOUT_REASON
    value = result.get("value")
    if isinstance(value, tuple) and len(value) == 2:
        logged, reason = value
        return (logged if isinstance(logged, bool) else None), str(reason or "")
    return None, "无法判定（COLG 探测未返回结论）"
