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

import logging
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

logger = logging.getLogger(__name__)

APPID = "716027609"
DAID = "383"
START_APPID = "101504368"
PT_3RD_AID = "101504368"
PT_UISTYLE = "33"
JSVER = "26111016"
PT_JS_VERSION = "526f1ebd"
WEB_HEADER_URL = "https://my.start.qq.com/capi/user/v1/webcg_header"
WEB_CLIENT_VERSION = "0.10.800.2001012"
WEB_BUILD_NUMBER = "2001012"
DEFAULT_API_IDS: tuple[str, ...] = ("1010",)
S_URL = "https://graph.qq.com/oauth2.0/login_jump"
CALLBACK_URL = "https://my.start.qq.com/qqlogin/callback-code-v1.html"
GRAPH_SHOW_URL = "https://graph.qq.com/oauth2.0/show"
GRAPH_AUTHORIZE_URL = "https://graph.qq.com/oauth2.0/authorize"
START_OAUTH2_URL = "https://my.start.qq.com/capi/login/v2/oauth"
START_HOME = "https://my.start.qq.com/"
XLOGIN_URL = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
PTQR_SHOW = "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
PTQR_LOGIN = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin"
FEEDBACK_LINK = "https://support.qq.com/products/77942?customInfo=.appid" + START_APPID
OAUTH_STATE = "start_login"
WAITING = "66"
SCANNED = "67"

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
    """内嵌登录框地址（与 graph 授权页 JS 拼出的 xlogin 参数一致）。"""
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
        "pt_feedback_link": FEEDBACK_LINK,
        "theme": "2",
        "verify_theme": "",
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


def build_poll_payload(state: QrState, *, login_sig: str = "") -> dict[str, str]:
    """ptqrlogin 查询参数（对齐授权页登录框 JS 发出的参数）。"""
    return {
        "u1": S_URL,
        "ptqrtoken": str(state.ptqrtoken),
        "ptredirect": "0",
        "h": "1",
        "t": "1",
        "g": "1",
        "from_ui": "1",
        "ptlang": "2052",
        "action": f"0-0-{int(time.time() * 1000)}",
        "js_ver": JSVER,
        "js_type": "1",
        "login_sig": login_sig,
        "pt_uistyle": "40",
        "aid": APPID,
        "daid": DAID,
        "pt_3rd_aid": PT_3RD_AID,
        "o1vId": uuid.uuid4().hex,
        "pt_js_version": PT_JS_VERSION,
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


def build_direct_authorize_url() -> str:
    """已登录后直接走 authorize 端点（已授权时 302 直接带 code）。"""
    params = {
        "client_id": START_APPID,
        "response_type": "code",
        "scope": "all",
        "redirect_uri": CALLBACK_URL,
        "state": OAUTH_STATE,
        "display": "pc",
    }
    return GRAPH_AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)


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
    login_sig = _cookie_value(session, "pt_login_sig")
    url = PTQR_LOGIN + "?" + urllib.parse.urlencode(build_poll_payload(state, login_sig=login_sig))
    return parse_ptui_cb(session.get(url, timeout=20).text)


def _cookie_value(session: requests.Session, name: str) -> str:
    """取指定 Cookie 值；优先 graph / .qq.com 域，避免同名多域取错。"""
    candidates: list[Any] = []
    try:
        for cookie in session.cookies:
            if getattr(cookie, "name", "") == name and getattr(cookie, "value", ""):
                candidates.append(cookie)
    except TypeError:  # 兼容测试里的假 CookieJar
        pass
    for cookie in candidates:
        domain = str(getattr(cookie, "domain", "") or "")
        if "graph.qq.com" in domain:
            return str(cookie.value)
    for cookie in candidates:
        domain = str(getattr(cookie, "domain", "") or "")
        if domain.endswith("qq.com"):
            return str(cookie.value)
    if candidates:
        return str(candidates[0].value)
    try:
        value = session.cookies.get(name)
    except Exception:  # noqa: BLE001
        value = None
    return str(value or "")


def _parse_graph_page(html: str) -> tuple[bool, list[str]]:
    """解析 graph 授权页状态：是否仍需登录 + 已选权限 id 列表。"""
    need_login = True
    matches = re.findall(r"Q\.isNeedLogin\s*=\s*(true|false)", html or "")
    if matches:
        need_login = matches[-1] == "true"
    ids: list[str] = []
    for tag in re.findall(r"<input\b[^>]*>", html or "", flags=re.IGNORECASE):
        if not re.search(r"""name\s*=\s*["']api_choose["']""", tag, re.IGNORECASE):
            continue
        if not re.search(r"\bchecked\b", tag, re.IGNORECASE):
            continue
        value = re.search(r"""value\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
        if value and value.group(1) not in ids:
            ids.append(value.group(1))
    return need_login, ids


def _inject_qq_cookies(session: requests.Session, cookies: dict[str, str]) -> None:
    for name, value in (cookies or {}).items():
        if name and value:
            session.cookies.set(name, str(value), domain=".qq.com", path="/")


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


def post_authorize(
    session: requests.Session,
    *,
    state: str = OAUTH_STATE,
    page_html: str = "",
    api_ids: list[str] | None = None,
    update_auth: int = 0,
) -> str:
    """提交 graph 授权确认表单（与 qlogin_v2.js 的 ``Q.agree`` 字段一致）。"""
    p_skey = _cookie_value(session, "p_skey")
    parsed_need_login, parsed_ids = _parse_graph_page(page_html)
    defaults = list(DEFAULT_API_IDS)
    ids = api_ids if api_ids is not None else (parsed_ids or defaults)
    if not ids:
        ids = defaults
    attempts: list[tuple[int, str]] = [(update_auth, "_".join(ids))]
    other = 1 - update_auth
    if (other, "_".join(ids)) != attempts[0]:
        attempts.append((other, "_".join(ids)))
    if "_".join(ids) != "#":
        for flag in (update_auth, other):
            pair = (flag, "#")
            if pair not in attempts:
                attempts.append(pair)

    last_response: requests.Response | None = None
    last_snippet = ""
    for flag, openapi in attempts:
        payload = {
            "response_type": "code",
            "client_id": START_APPID,
            "redirect_uri": CALLBACK_URL,
            "scope": "all",
            "state": state,
            "switch": "",
            "from_ptlogin": "1",
            "src": "1",
            "update_auth": str(flag),
            "openapi": openapi,
            "g_tk": str(g_tk(p_skey)),
            "auth_time": str(int(time.time() * 1000)),
            "ui": str(uuid.uuid4()).upper(),
        }
        try:
            response = session.post(
                GRAPH_AUTHORIZE_URL,
                data=payload,
                headers={
                    "Referer": build_graph_show_url(),
                    "Origin": "https://graph.qq.com",
                },
                timeout=20,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            logger.warning("START 授权确认请求失败：%s", exc)
            last_snippet = str(exc)
            continue
        last_response = response
        code = _code_from_response(response)
        if code:
            logger.info("START 授权确认成功（openapi=%s, update_auth=%s）", openapi, flag)
            return code
        final_url = str(getattr(response, "url", "") or "")
        last_snippet = _snippet(getattr(response, "text", ""))
        logger.warning(
            "START 授权确认未返回 code：openapi=%s update_auth=%s status=%s url=%s body=%s",
            openapi,
            flag,
            getattr(response, "status_code", "?"),
            final_url[:120],
            last_snippet,
        )
    if page_html and parsed_need_login:
        raise QrLoginError("START 授权确认失败：QQ 登录态未建立（可能需要重新扫码）")
    status = getattr(last_response, "status_code", "?")
    raise QrLoginError(f"START 授权确认失败（HTTP {status}）：{last_snippet}")


def fetch_oauth_code(session: requests.Session, jump_url: str, *, state: str = OAUTH_STATE) -> str:
    """扫码成功跳转后完成 QQ 授权，返回 START 的 OAuth ``code``。

    ``check_sig`` 跳转会在 ``graph.qq.com`` 种下新的 ``p_skey`` 等 Cookie，
    之后直接 POST 授权确认表单即可换到 ``code``；服务端 GET 授权页仍可能按
    未登录渲染（登录态由页面 JS 的 postMessage 维护），不能拿它当判断条件。
    """
    if not jump_url.startswith("http"):
        raise QrLoginError(f"登录成功但没有跳转地址：{_snippet(jump_url)}")
    try:
        response = session.get(jump_url, timeout=20, allow_redirects=True)
    except requests.RequestException as exc:
        raise QrLoginError(f"访问 QQ 登录回调失败：{exc}") from exc
    code = _code_from_response(response)
    if code:
        logger.info("登录回调直接返回 OAuth code")
        return code
    logger.info(
        "登录回调完成：status=%s url=%s，开始提交 graph 授权确认",
        getattr(response, "status_code", "?"),
        str(getattr(response, "url", "") or "")[:120],
    )
    return post_authorize(
        session,
        state=state,
        page_html="",
        api_ids=list(DEFAULT_API_IDS),
        update_auth=0,
    )


def _session_uin(session: requests.Session) -> str:
    """从会话 Cookie 中取扫码 QQ 号（优先 graph / qq.com 域下的 uin）。"""
    for name in ("uin", "p_uin", "superuin"):
        value = _cookie_value(session, name)
        if value:
            return value
    return ""


def fetch_web_header(session: requests.Session, *, device_id: str) -> dict[str, str]:
    """调 ``webcg_header`` 拿客户端签名头与版本（换 START Token 必需）。"""
    payload = {
        "os": "Mac OS X",
        "os-version": "10.15.7",
        "brand": "Chrome",
        "brand-version": "131.0.0.0",
        "resolution": "1440 * 900",
        "start-client-env": "1",
        "start-client-net-type": "0",
        "start-device-id": device_id,
        "start-feature-version": "10",
        "start-supply-id": "",
        "start-client-version": WEB_CLIENT_VERSION,
        "start-device-name": "Chrome",
    }
    headers = {
        "Origin": "https://my.start.qq.com",
        "Referer": START_HOME,
        "Accept": "application/json, text/plain, */*",
    }
    try:
        response = session.post(
            WEB_HEADER_URL,
            params={"version_build_number": WEB_BUILD_NUMBER},
            json=payload,
            headers=headers,
            timeout=20,
        )
    except requests.RequestException as exc:
        raise QrLoginError(f"获取 START 客户端签名失败：{exc}") from exc
    try:
        body = response.json()
    except ValueError:
        raise QrLoginError(
            f"获取 START 客户端签名异常（HTTP {response.status_code}）：{_snippet(response.text)}"
        ) from None
    raw: dict[str, Any] = body if isinstance(body, dict) else {}
    data_raw = raw.get("data")
    data: dict[str, Any] = data_raw if isinstance(data_raw, dict) else {}
    sign = str(data.get("header_sign") or "").strip()
    version = str(data.get("client_version") or "").strip()
    if not sign or not version:
        message = str(raw.get("message") or raw.get("msg") or "")
        logger.warning("START 客户端签名获取失败：%s %s", raw.get("code"), message)
        raise QrLoginError(f"获取 START 客户端签名失败：{raw.get('code')} {message}".strip())
    device_type = str(data.get("device_type") or "0")
    return {"header_sign": sign, "client_version": version, "device_type": device_type}


def exchange_start_token(session: requests.Session, code: str) -> StartToken:
    """用 OAuth ``code`` 调 ``/capi/login/v2/oauth`` 换 ``start_token``。

    不带 ``start-client-header`` 时服务端会以 ``21008 whiteChannel deny`` 拒绝；
    版本号与签名由 ``webcg_header`` 动态签发，写死版本会报 ``22005``。
    """
    device_id = uuid.uuid4().hex
    web = fetch_web_header(session, device_id=device_id)
    params = {
        "state": "0",
        "platform": "1",
        "login_mode": "0",
        "device_id": device_id,
        "device_type": web["device_type"],
        "client_version": web["client_version"],
        "pay_channel": "web_cloudgame",
        "openid": "",
    }
    headers = {
        "Origin": "https://my.start.qq.com",
        "Referer": START_HOME,
        "Accept": "application/json, text/plain, */*",
        "start-client-header": web["header_sign"],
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
    info_raw = raw.get("session_info")
    info: dict[str, Any] = info_raw if isinstance(info_raw, dict) else {}
    token = str(
        raw.get("start_token") or data.get("start_token") or info.get("start_token") or ""
    ).strip()
    if not token:
        message = str(raw.get("message") or raw.get("msg") or raw.get("errmsg") or "")
        logger.warning(
            "START 换取登录态失败：code=%s message=%s body=%s",
            raw.get("code"),
            message,
            _snippet(payload),
        )
        raise QrLoginError(f"START 登录失败：{raw.get('code')} {message}".strip())
    logger.info("START 换取登录态成功（start_token 长度 %s）", len(token))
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
            if code == WAITING:
                message = "等待扫码"
            elif code == SCANNED:
                message = "已扫码，请在手机上确认登录"
            else:
                message = f"扫码状态：{code}"
            logger.info("START 扫码轮询：%s（%s）", code, payload[:120])
            if on_progress:
                on_progress(message)
        if code == SCANNED:
            time.sleep(1)
            continue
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
        if code == WAITING:
            time.sleep(1)
            continue
        raise QrLoginError(f"扫码状态异常（{code}）：{_snippet(payload)}")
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
    """授权确认按钮出现时尝试点击「授权并登录」。"""
    for selector in (
        "button:has-text('授权并登录')",
        "a:has-text('授权并登录')",
        "input[value*='授权']",
        "#agree",
        ".agree-btn",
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
    """无头浏览器驱动的 START QQ 扫码会话，接口与 ``MainQrSession`` 一致。

    打开 graph 授权页并投屏登录框二维码；扫码确认后由官方页面自动完成
    授权并跳转到 START 回调地址。``get_message`` 返回当前进度文案供弹窗显示。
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
        self._message = "正在打开 START 授权页…"
        self._code = ""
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

    def get_message(self) -> str:
        with self._lock:
            return self._message

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _set_qr(self, image: bytes | None) -> None:
        with self._lock:
            if image is None or image == self._qr_image:
                return
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def _set_message(self, message: str) -> None:
        with self._lock:
            self._message = message

    def _capture_url(self, url: str) -> None:
        if self._code or not url:
            return
        code = code_from_url(url)
        if code:
            with self._lock:
                self._code = code
            logger.info("浏览器扫码回调已拿到 OAuth code")

    def _finish_with_code(self, code: str) -> None:
        self._set_message("扫码成功，正在换取 START 登录态…")
        logger.info("浏览器扫码成功，开始换 START Token")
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
                    accept_downloads=False,
                )
                try:
                    entries = _cookies_for_context(self.cookies)
                    if entries:
                        context.add_cookies(entries)
                    page = context.new_page()
                    page.on("framenavigated", lambda frame: self._capture_url(frame.url))
                    page.on("request", lambda req: self._capture_url(req.url))
                    page.on("response", lambda res: self._capture_url(res.url))
                    page.goto(
                        build_graph_show_url(),
                        wait_until="domcontentloaded",
                        timeout=60_000,
                    )
                    logger.info("START 浏览器扫码页已打开：%s", (page.url or "")[:120])
                    self._set_message("请用手机 QQ 扫码并在手机上确认")
                    deadline = time.monotonic() + self.timeout
                    refreshed = 0
                    qr_since = time.monotonic()
                    while time.monotonic() < deadline and not self._stop.is_set():
                        code = self._code or code_from_url(page.url or "")
                        if code:
                            self._finish_with_code(code)
                            return
                        _click_agree(page)
                        png = _find_qr_png(page)
                        if png:
                            self._set_qr(png)
                            if refreshed < 2 and time.monotonic() - qr_since > 90:
                                # QQ 二维码约 2 分钟过期：刷新授权页重新出码。
                                try:
                                    page.goto(
                                        build_graph_show_url(),
                                        wait_until="domcontentloaded",
                                        timeout=30_000,
                                    )
                                    qr_since = time.monotonic()
                                    refreshed += 1
                                except Exception:  # noqa: BLE001  刷新失败继续轮询
                                    pass
                        elif self._qr_image is not None:
                            self._set_message("已扫码，正在确认授权…")
                        page.wait_for_timeout(1000)
                    if not self._stop.is_set() and self._token is None and not self._code:
                        self._error = "等待扫码超时，请重新打开扫码弹窗"
                finally:
                    try:
                        context.close()
                        browser.close()
                    except Exception:  # noqa: BLE001
                        pass
        except ImportError as exc:  # pragma: no cover - 可选依赖未安装
            self._error = f"需要浏览器内核：uv sync --group qr（{exc}）"
            logger.exception("START 浏览器扫码缺少依赖")
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码失败：{exc}"
            logger.exception("START 浏览器扫码失败：%s", exc)
        finally:
            self._done.set()


def derive_start_token(
    cookies: dict[str, str],
    *,
    timeout: float = 8.0,
    trust_env: bool = False,
) -> StartToken | None:
    """用已存 QQ 主态 Cookie 尝试静默换取 START 登录态；失败返回 None。

    先请求 graph 授权页探测主态 Cookie 是否被认可：若页面仍要求登录（多数
    情况，主态 ``p_skey`` 对 web 登录有效但对 graph 授权域不生效），立刻返回
    None，不启动浏览器；若已认可则尝试直接拿 code 或提交授权确认。
    """
    if not cookies or not (cookies.get("p_skey") or cookies.get("skey")):
        return None
    session = build_start_session(trust_env=trust_env)
    try:
        _inject_qq_cookies(session, cookies)
        response = session.get(build_direct_authorize_url(), timeout=timeout, allow_redirects=True)
        code = _code_from_response(response)
        if not code:
            need_login, api_ids = _parse_graph_page(str(response.text or ""))
            if need_login:
                logger.info("START 主态派生跳过：graph 授权页仍要求登录")
                return None
            code = post_authorize(
                session,
                page_html=str(response.text or ""),
                api_ids=api_ids,
                update_auth=0,
            )
        token = exchange_start_token(session, code)
        check_uin_matches(token.uin, str(cookies.get("uin") or ""))
        logger.info("START 主态派生成功")
        return token
    except Exception as exc:  # noqa: BLE001  派生失败静默降级到扫码
        logger.info("START 主态派生失败：%s", exc)
        return None
    finally:
        session.close()
