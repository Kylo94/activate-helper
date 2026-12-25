"""START 云游戏 ``start_token`` 获取：主态派生 / 纯 HTTP QQ 扫码 / 浏览器扫码兜底。

优先级与账号页 START 行的入口一致：

1. 派生：把已保存的 QQ 主态 Cookie 注入无头浏览器打开 START 的 QQ 授权页，
   若该 QQ 已授权过 START 会自动回调 ``code`` 并换取 ``start_token``（失败静默，
   不阻塞主登录）；
2. QQ 官方登录：纯 HTTP 扫码（``xlogin`` → ``ptqrshow`` → ``ptqrlogin`` →
   graph 授权 → ``/capi/login/v2/oauth``），无需浏览器内核；
3. 网页扫码登录：无头浏览器打开授权页投屏二维码，兜底处理首次授权确认。

协议参数来自 ``my.start.qq.com`` 的 ``qqlogin-main-code.js`` 与 graph 登录页
``qlogin_v2.js``（``client_id=101504368``、``pt_3rd_aid=101504368``、
``appid=716027609``、``daid=383``、``s_url=https://graph.qq.com/oauth2.0/login_jump``）。
"""

from __future__ import annotations

import random
import re
import threading
import time
import urllib.parse
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from app.http.tencent import qq_plain
from app.sessions.qq_http_qr import (
    CANCELLED,
    EXPIRED,
    SUCCESS,
    QrLoginError,
    QrState,
    build_session,
    hash33,
    parse_ptui_cb,
)

APPID = "716027609"
DAID = "383"
START_APPID = "101504368"
PT_3RD_AID = "101504368"
PT_UISTYLE = "33"
JSVER = "3ea7b82c"
S_URL = "https://graph.qq.com/oauth2.0/login_jump"
CALLBACK_URL = "https://my.start.qq.com/qqlogin/callback-code-v1.html"
GRAPH_SHOW_URL = "https://graph.qq.com/oauth2.0/show"
GRAPH_AUTHORIZE_URL = "https://graph.qq.com/oauth2.0/authorize"
START_OAUTH2_URL = "https://my.start.qq.com/capi/login/v2/oauth"
START_HOME = "https://my.start.qq.com/"
XLOGIN_URL = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
PTQR_SHOW = "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
PTQR_LOGIN = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin"
OAUTH_STATE = "start_login"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class StartToken:
    """换到的 START 登录态；``uin`` 用于多账号串号校验。"""

    start_token: str
    uin: str = ""


# ---------- 纯函数：URL / 参数 / 解析 ----------


def g_tk(p_skey: str) -> int:
    """graph.qq.com 的 g_tk 算法（qlogin_v2.js 的 ``Q.getToken``）。"""
    value = 5381
    for char in p_skey or "":
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def build_xlogin_url() -> str:
    """内嵌登录框地址（由 graph 登录页 iframe 的 src 还原）。"""
    params = {
        "appid": APPID,
        "daid": DAID,
        "style": PT_UISTYLE,
        "login_text": "登录",
        "hide_title_bar": "1",
        "hide_border": "1",
        "target": "self",
        "s_url": S_URL,
        "pt_3rd_aid": PT_3RD_AID,
        "theme": "2",
    }
    return XLOGIN_URL + "?" + urllib.parse.urlencode(params)


def build_qrshow_url() -> str:
    """二维码图片地址；参数与实测可用的 ``ptqrshow`` 一致。"""
    params = {
        "appid": APPID,
        "e": "2",
        "l": "M",
        "s": "3",
        "d": "72",
        "v": "4",
        "t": f"{random.random():.16f}",
        "daid": DAID,
        "pt_3rd_aid": PT_3RD_AID,
        "u1": S_URL,
    }
    return PTQR_SHOW + "?" + urllib.parse.urlencode(params)


def build_poll_payload(state: QrState) -> dict[str, str]:
    """ptqrlogin 查询参数。"""
    return {
        "u1": S_URL,
        "from_ui": "1",
        "type": "1",
        "ptlang": "2052",
        "daid": DAID,
        "aid": APPID,
        "pt_3rd_aid": PT_3RD_AID,
        "pt_uistyle": PT_UISTYLE,
        "ptqrtoken": str(state.ptqrtoken),
        "jsver": JSVER,
        "r": f"{random.random()}",
    }


def build_graph_show_url() -> str:
    """START 的 QQ Connect 授权入口（与前端 ``callbackUrlQQ`` 对应）。"""
    params = {
        "which": "Login",
        "display": "pc",
        "client_id": START_APPID,
        "response_type": "code",
        "scope": "all",
        "redirect_uri": CALLBACK_URL,
        "state": OAUTH_STATE,
    }
    return GRAPH_SHOW_URL + "?" + urllib.parse.urlencode(params)


def code_from_url(url: str) -> str:
    """从 START 回调页 URL 中取 OAuth ``code``（只认 ``callback-code-v1.html``）。"""
    if not url or "callback-code-v1.html" not in url:
        return ""
    parsed = urllib.parse.urlparse(url if "://" in url else "https://my.start.qq.com" + url)
    values = urllib.parse.parse_qs(parsed.query).get("code") or []
    if values and values[0].strip():
        return values[0].strip()
    match = re.search(r"[?&]code=([^&#\s\"']+)", url)
    return urllib.parse.unquote(match.group(1)) if match else ""


def check_uin_matches(uin: str, expected_uin: str) -> None:
    """校验扫码/派生的 QQ 与目标账号一致（兼容 ``o`` 前缀与前导 0）。"""
    if not uin or not expected_uin:
        return
    if qq_plain(uin) != qq_plain(expected_uin):
        raise QrLoginError(
            f"扫码登录的是 QQ {uin}，与当前账号的 {expected_uin} 不一致，请切换到对应账号后重新扫码"
        )


# ---------- 纯 HTTP 扫码 ----------


def build_start_session(*, trust_env: bool = False) -> requests.Session:
    """建请求会话；使用桌面浏览器 UA（登录框是 PC 页面）。"""
    session = build_session(trust_env=trust_env)
    session.headers["User-Agent"] = UA
    return session


def start_qr(session: requests.Session) -> QrState:
    """打开登录框建立 ``pt_login_sig``，再取二维码 PNG。"""
    session.get(build_xlogin_url(), timeout=20)
    response = session.get(build_qrshow_url(), timeout=20)
    qrsig = session.cookies.get("qrsig")
    if not qrsig:
        raise QrLoginError(f"未拿到 qrsig（HTTP {response.status_code}）")
    if not response.content.startswith(b"\x89PNG"):
        raise QrLoginError("ptqrshow 未返回 PNG 二维码")
    return QrState(
        qrsig=qrsig,
        ptqrtoken=hash33(qrsig),
        openlogin_data="",
        png=response.content,
        cookies=session.cookies.get_dict(),
    )


def poll_once(session: requests.Session, state: QrState) -> tuple[str, str]:
    """轮询一次扫码状态。"""
    url = PTQR_LOGIN + "?" + urllib.parse.urlencode(build_poll_payload(state))
    return parse_ptui_cb(session.get(url, timeout=20).text)


def _snippet(text: Any, limit: int = 140) -> str:
    value = str(text or "").strip().replace("\n", " ")
    return value[:limit]


def _code_from_response(response: requests.Response) -> str:
    """从响应 URL / 重定向历史 / HTML（callback JSON）中提取回调 ``code``。"""
    history = getattr(response, "history", None) or []
    for item in [response, *history]:
        code = code_from_url(getattr(item, "url", "") or "")
        if code:
            return code
        headers = getattr(item, "headers", None) or {}
        code = code_from_url(str(headers.get("Location", "")))
        if code:
            return code
    text = getattr(response, "text", "") or ""
    match = re.search(r"callback-code-v1\.html[^\"'\s<>]*[?&](?:amp;)?code=([^&#\"'\s<>]+)", text)
    if match:
        return urllib.parse.unquote(match.group(1))
    match = re.search(r"callback[\"']?\s*[:=]\s*[\"']([^\"']+)", text)
    if match:
        url = match.group(1).replace("\\u0026", "&").replace("\\/", "/")
        return code_from_url(urllib.parse.unquote(url))
    return ""


def post_authorize(session: requests.Session, *, state: str = OAUTH_STATE) -> str:
    """提交 graph 授权确认表单（与 qlogin_v2.js 的 ``Q.agree`` 字段一致）。"""
    p_skey = session.cookies.get("p_skey") or ""
    payload = {
        "response_type": "code",
        "client_id": START_APPID,
        "redirect_uri": CALLBACK_URL,
        "scope": "all",
        "state": state,
        "switch": "",
        "from_ptlogin": "1",
        "src": "1",
        "update_auth": "0",
        "openapi": "#",
        "g_tk": str(g_tk(p_skey)),
        "auth_time": str(int(time.time() * 1000)),
        "ui": str(uuid.uuid4()).upper(),
    }
    response = session.post(
        GRAPH_AUTHORIZE_URL,
        data=payload,
        headers={
            "Referer": build_graph_show_url(),
            "Origin": "https://graph.qq.com",
        },
        timeout=20,
    )
    code = _code_from_response(response)
    if code:
        return code
    raise QrLoginError(f"START 授权确认失败：{_snippet(response.text)}")


def fetch_oauth_code(session: requests.Session, jump_url: str, *, state: str = OAUTH_STATE) -> str:
    """扫码成功跳转后完成 QQ 授权，返回 START 的 OAuth ``code``。"""
    if not jump_url.startswith("http"):
        raise QrLoginError(f"登录成功但没有跳转地址：{_snippet(jump_url)}")
    try:
        response = session.get(jump_url, timeout=20, allow_redirects=True)
    except requests.RequestException as exc:
        raise QrLoginError(f"访问 QQ 登录回调失败：{exc}") from exc
    code = _code_from_response(response)
    if code:
        return code
    try:
        response = session.get(build_graph_show_url(), timeout=20, allow_redirects=True)
    except requests.RequestException as exc:
        raise QrLoginError(f"访问 QQ 授权页失败：{exc}") from exc
    code = _code_from_response(response)
    if code:
        return code
    text = response.text or ""
    if "Q.isNeedLogin = true" in text or ("ptlogin_iframe" in text and "agree" not in text):
        raise QrLoginError("QQ 登录成功但未建立授权登录态，请改用「网页扫码登录」")
    return post_authorize(session, state=state)


def _session_uin(session: requests.Session) -> str:
    """从会话 Cookie 中取扫码 QQ 号（优先 graph / qq.com 域下的 uin）。"""
    for cookie in session.cookies:
        if cookie.name in {"uin", "p_uin", "superuin"} and cookie.value:
            return str(cookie.value)
    return ""


def exchange_start_token(session: requests.Session, code: str) -> StartToken:
    """用 OAuth ``code`` 调 ``/capi/login/v2/oauth`` 换 ``start_token``。"""
    params = {
        "state": "0",
        "platform": "1",
        "login_mode": "0",
        "device_id": "",
        "device_type": "",
        "client_version": "",
        "pay_channel": "",
        "openid": "",
    }
    headers = {
        "Origin": "https://my.start.qq.com",
        "Referer": START_HOME,
        "Accept": "application/json, text/plain, */*",
    }
    try:
        response = session.post(
            START_OAUTH2_URL,
            params=params,
            json={"appid": START_APPID, "code": code},
            headers=headers,
            timeout=20,
        )
    except requests.RequestException as exc:
        raise QrLoginError(f"请求 START 登录接口失败：{exc}") from exc
    try:
        payload = response.json()
    except ValueError:
        raise QrLoginError(
            f"START 登录接口返回异常（HTTP {response.status_code}）：{_snippet(response.text)}"
        ) from None
    raw: dict[str, Any] = payload if isinstance(payload, dict) else {}
    data_raw = raw.get("data")
    data: dict[str, Any] = data_raw if isinstance(data_raw, dict) else {}
    token = str(raw.get("start_token") or data.get("start_token") or "").strip()
    if not token:
        message = str(raw.get("message") or raw.get("msg") or raw.get("errmsg") or "")
        raise QrLoginError(f"START 登录失败：{raw.get('code')} {message}".strip())
    return StartToken(start_token=token, uin=_session_uin(session))


def collect_start_token_http(
    session: requests.Session,
    state: QrState,
    *,
    timeout: float = 180,
    expected_uin: str = "",
    on_progress: Callable[[str], None] | None = None,
    is_stopped: Callable[[], bool] | None = None,
) -> StartToken:
    """轮询扫码 → 完成 graph 授权 → 换 ``start_token``。"""
    deadline = time.monotonic() + timeout
    last_code = ""
    while time.monotonic() < deadline:
        if is_stopped and is_stopped():
            raise QrLoginError("已取消扫码")
        code, payload = poll_once(session, state)
        if code != last_code:
            last_code = code
            if on_progress:
                on_progress(f"扫码状态：{code}")
        if code == SUCCESS:
            if "http" not in payload:
                raise QrLoginError(f"登录成功但没有跳转地址：{_snippet(payload)}")
            if on_progress:
                on_progress("扫码成功，正在完成 QQ 授权…")
            oauth_code = fetch_oauth_code(session, payload)
            if on_progress:
                on_progress("正在换取 START 登录态…")
            token = exchange_start_token(session, oauth_code)
            check_uin_matches(token.uin, expected_uin)
            return token
        if code in (EXPIRED, CANCELLED):
            raise QrLoginError("二维码已失效或被取消，请重新打开")
        time.sleep(1)
    raise QrLoginError("扫码超时，请重新打开")


# ---------- 浏览器扫码 / 主态 Cookie 派生 ----------


def _find_qr_png(page: Any) -> bytes | None:
    """在页面及 iframe 中截取 ``ptqrshow`` 二维码 PNG。"""
    for frame in page.frames:
        try:
            locator = frame.locator('img[src*="ptqrshow"]')
            if locator.count() > 0 and locator.first.is_visible():
                return bytes(locator.first.screenshot(timeout=5_000))
        except Exception:  # noqa: BLE001  页面/iframe 尚未就绪时继续找
            continue
    return None


def _click_agree(page: Any) -> bool:
    """授权确认页出现时自动点击「授权并登录」。"""
    for selector in (
        "button:has-text('授权并登录')",
        "a:has-text('授权并登录')",
        "input[value*='授权']",
        "#agree",
        ".agree-btn",
        ".face",
    ):
        for frame in [page, *page.frames]:
            try:
                locator = frame.locator(selector)
                if locator.count() > 0 and locator.first.is_visible():
                    locator.first.click(timeout=2_000)
                    return True
            except Exception:  # noqa: BLE001  选择器不命中时换下一个
                continue
    return False


def _cookies_for_context(cookies: dict[str, str] | None) -> list[dict[str, str]]:
    return [
        {"name": name, "value": str(value), "domain": ".qq.com", "path": "/"}
        for name, value in (cookies or {}).items()
        if name and value
    ]


def _browser_token(code: str, *, trust_env: bool) -> StartToken:
    session = build_start_session(trust_env=trust_env)
    try:
        return exchange_start_token(session, code)
    finally:
        session.close()


class StartBrowserQrSession:
    """无头浏览器驱动的 START QQ 扫码/派生会话，接口与 ``MainQrSession`` 一致。

    可传入主态 ``cookies``：若该 QQ 已登录且已授权过 START，会直接完成回调并
    返回 ``StartToken``；否则停在二维码页，由 ``get_qr`` 投屏给用户扫码。
    """

    def __init__(
        self,
        timeout: float = 180,
        *,
        expected_uin: str = "",
        trust_env: bool = False,
        cookies: dict[str, str] | None = None,
    ) -> None:
        self.timeout = timeout
        self.expected_uin = expected_uin
        self.trust_env = trust_env
        self.cookies = dict(cookies or {})
        self._qr_image: bytes | None = None
        self._qr_updated: float = 0.0
        self._token: StartToken | None = None
        self._error = ""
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

    def get_result(self) -> tuple[bool, StartToken | None, str]:
        with self._lock:
            return self._done.is_set(), self._token, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def _finish_with_code(self, code: str) -> None:
        token = _browser_token(code, trust_env=self.trust_env)
        check_uin_matches(token.uin, self.expected_uin)
        with self._lock:
            self._token = token

    def _worker(self) -> None:
        try:
            from playwright.sync_api import sync_playwright

            from app.sessions.browser import ensure_browser, launch_headless

            with sync_playwright() as playwright:
                ensure_browser(playwright)
                browser = launch_headless(playwright)
                context = browser.new_context(
                    viewport={"width": 560, "height": 680},
                    user_agent=UA,
                )
                try:
                    entries = _cookies_for_context(self.cookies)
                    if entries:
                        context.add_cookies(entries)
                    page = context.new_page()
                    page.goto(build_graph_show_url(), wait_until="domcontentloaded", timeout=60_000)
                    deadline = time.monotonic() + self.timeout
                    refreshed = 0
                    while time.monotonic() < deadline and not self._stop.is_set():
                        code = code_from_url(page.url or "")
                        if code:
                            self._finish_with_code(code)
                            return
                        _click_agree(page)
                        if self._qr_image is None:
                            png = _find_qr_png(page)
                            if png:
                                self._set_qr(png)
                        elif refreshed < 2 and time.monotonic() - self._qr_updated > 90:
                            # QQ 二维码约 2 分钟过期：刷新授权页重新出码。
                            try:
                                page.goto(
                                    build_graph_show_url(),
                                    wait_until="domcontentloaded",
                                    timeout=30_000,
                                )
                                with self._lock:
                                    self._qr_image = None
                                refreshed += 1
                            except Exception:  # noqa: BLE001  刷新失败继续轮询
                                pass
                        time.sleep(1.2)
                    if not self._stop.is_set() and self._token is None:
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
            with self._lock:
                self._error = f"扫码失败：{exc}"
        finally:
            self._done.set()


def derive_start_token(
    cookies: dict[str, str],
    *,
    timeout: float = 8.0,
    trust_env: bool = False,
) -> StartToken | None:
    """用已存 QQ 主态 Cookie 静默尝试换取 START 登录态；失败返回 None。

    打开 START 授权页后，若主态已登录且此前授权过 START 会自动跳回调页；
    未授权时自动点「授权并登录」；仍停在登录页/超时则返回 None。
    """
    if not cookies or not (cookies.get("p_skey") or cookies.get("skey")):
        return None
    try:
        from playwright.sync_api import sync_playwright

        from app.sessions.browser import ensure_browser, launch_headless
    except Exception:  # noqa: BLE001
        return None
    code = ""
    try:
        with sync_playwright() as playwright:
            ensure_browser(playwright)
            browser = launch_headless(playwright)
            context = browser.new_context(viewport={"width": 560, "height": 680}, user_agent=UA)
            try:
                context.add_cookies(_cookies_for_context(cookies))
                page = context.new_page()
                page.goto(build_graph_show_url(), wait_until="domcontentloaded", timeout=20_000)
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    code = code_from_url(page.url or "")
                    if code:
                        break
                    _click_agree(page)
                    time.sleep(0.5)
            finally:
                try:
                    context.close()
                    browser.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001  派生失败静默降级到扫码
        return None
    if not code:
        return None
    try:
        return _browser_token(code, trust_env=trust_env)
    except Exception:  # noqa: BLE001
        return None
