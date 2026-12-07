"""实验：道聚城 QC 凭证能否走纯 HTTP 扫码拿到（只打印，不落库）。

网页登录链路：``graph.qq.com/oauth2.0/authorize`` → ``xlogin`` → ``ptqrshow``
→ ``ptqrlogin`` → ``login_jump`` → ``daoju.qq.com/connect/qc_redirect.html``。

与助手扫码的区别：助手走 ``openmobile.qq.com/oauth2.0/m_authorize`` 的移动端
``response_type=token``，回调 fragment 直接带 openid/access_token；道聚城网页 OAuth
是 ``response_type=code``，code 由腾讯回调到道聚城域，再由道聚城服务端换成
openid/access_token 写进 cookie。本实验验证这条纯 HTTP 回调是否真的能落地票据，
以及道域 ``skey``（用于派生 ``p_tk``）是否同时拿到。

手动验证::

    uv run python -m app.sessions.djc_http_qr

"""

from __future__ import annotations

import random
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import requests

from app.sessions.qq_http_qr import hash33, parse_ptui_cb

CLIENT_ID = "1101958653"
REDIRECT_URI = (
    "https://daoju.qq.com/connect/qc_redirect.html"
    "?parent_domain=https%3A%2F%2Fdaoju.qq.com"
)
APPID = "716027609"
DAID = "383"
S_URL = "https://graph.qq.com/oauth2.0/login_jump"
MALL_URL = "https://daoju.qq.com/mall/"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

WAITING = "66"
SCANNED = "67"
EXPIRED = "65"
SUCCESS = "0"
CANCELLED = "1"

KEY_COOKIES = (
    "openid",
    "access_token",
    "refresh_token",
    "skey",
    "p_skey",
    "uin",
    "p_uin",
    "acctype",
    "appid",
)

_XLOGIN_PREFIX = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?"


class DjcQrError(RuntimeError):
    """道聚城扫码协议链失败。"""


@dataclass(frozen=True)
class DjcQrState:
    """一次扫码会话的状态。"""

    qrsig: str
    ptqrtoken: int
    png: bytes = field(repr=False)


def build_session(*, trust_env: bool = False) -> requests.Session:
    """建请求会话；默认不走系统代理（代理会干扰腾讯直连）。"""
    session = requests.Session()
    session.trust_env = trust_env
    session.headers.update({"User-Agent": UA})
    return session


def build_authorize_url() -> str:
    """道聚城网页 OAuth 授权入口。"""
    params = {
        "response_type": "code",
        "state": "STATE",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
    }
    return "https://graph.qq.com/oauth2.0/authorize?" + urllib.parse.urlencode(params)


def extract_xlogin_url(html: str) -> str:
    """从授权页脚本里抠出 xlogin 地址；页面改版时回退到实测可用的最小参数。"""
    match = re.search(
        r"(" + re.escape(_XLOGIN_PREFIX) + r"[^']+)'\s*\+\s*encodeURIComponent\(s_url\)",
        html,
    )
    if match:
        url = match.group(1) + urllib.parse.quote(S_URL, safe="")
    else:
        params = {
            "appid": APPID,
            "daid": DAID,
            "style": "33",
            "login_text": "登录",
            "hide_title_bar": "1",
            "hide_border": "1",
            "target": "self",
            "s_url": S_URL,
        }
        url = _XLOGIN_PREFIX + urllib.parse.urlencode(params)
    if "pt_3rd_aid=" not in url:
        url += "&pt_3rd_aid=" + CLIENT_ID
    return url


def start_qr(session: requests.Session) -> DjcQrState:
    """走完 authorize → xlogin → ptqrshow，返回二维码 PNG 与轮询状态。"""
    authorize = session.get(build_authorize_url(), timeout=20)
    xlogin_url = extract_xlogin_url(authorize.text)
    session.get(xlogin_url, timeout=20)

    qr_url = (
        "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
        f"?s=8&e=0&appid={APPID}&type=0&t={random.random()}"
        f"&u1={urllib.parse.quote(S_URL, safe='')}&daid={DAID}&pt_3rd_aid={CLIENT_ID}"
    )
    response = session.get(qr_url, timeout=20)
    qrsig = session.cookies.get("qrsig")
    if not qrsig:
        raise DjcQrError(f"未拿到 qrsig（HTTP {response.status_code}）")
    if not response.content.startswith(b"\x89PNG"):
        raise DjcQrError("ptqrshow 未返回 PNG 二维码")

    return DjcQrState(qrsig=qrsig, ptqrtoken=hash33(qrsig), png=response.content)


def build_poll_payload(state: DjcQrState) -> dict[str, str]:
    """ptqrlogin 查询参数（网页 OAuth 版）。

    与助手扫码不同，网页版不能带 ``pt_openlogin_data``：那是移动版 m_authorize
    透传的 OAuth 数据，带上去服务端会回 ``ptuiCB('7', ..., '提交参数错误')``。
    """
    return {
        "u1": S_URL,
        "from_ui": "1",
        "type": "1",
        "ptlang": "2052",
        "ptqrtoken": str(state.ptqrtoken),
        "daid": DAID,
        "aid": APPID,
        "pt_3rd_aid": CLIENT_ID,
        "device": "2",
        "ptopt": "1",
        "pt_uistyle": "33",
        "jsver": "3ea7b82c",
        "r": f"{random.random()}",
    }


def poll_once(session: requests.Session, state: DjcQrState) -> tuple[str, str]:
    """轮询一次扫码状态。"""
    url = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin?" + urllib.parse.urlencode(
        build_poll_payload(state)
    )
    return parse_ptui_cb(session.get(url, timeout=20).text)


def redact_url(url: str) -> str:
    """打印前隐藏一次性票据，保留 URL 结构便于诊断。"""
    parsed = urllib.parse.urlparse(url)
    hidden = {"code", "access_token", "openid", "key"}
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = urllib.parse.urlencode(
        [(key, "***" if key.lower() in hidden else value) for key, value in pairs],
        safe="*",
    )
    return urllib.parse.urlunparse(
        parsed._replace(query=query, fragment="***" if parsed.fragment else "")
    )


def describe_cookies(cookies: dict[str, str]) -> list[str]:
    """按关键程度列出 cookie 名与有无；值只显示前 8 位。"""
    lines = []
    for key in KEY_COOKIES:
        value = cookies.get(key)
        lines.append(f"[{'有' if value else '无'}] {key}" + (f" = {value[:8]}…" if value else ""))
    others = sorted(set(cookies) - set(KEY_COOKIES))
    lines.append("其他 cookie 名：" + (", ".join(others) if others else "无"))
    return lines


def run_login(
    timeout: int = 300,
    *,
    trust_env: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> int:
    """手动验证入口：出二维码 → 轮询扫码 → 打印回调与 cookie（不落库）。"""
    session = build_session(trust_env=trust_env)
    state = start_qr(session)
    qr_path = Path.cwd() / "djc_http_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（实验入口：只打印 cookie，不写入数据库）。")

    def report(message: str) -> None:
        print(f"  {message}")
        if on_progress:
            on_progress(message)

    deadline = time.monotonic() + timeout
    last_code = ""
    try:
        while time.monotonic() < deadline:
            code, payload = poll_once(session, state)
            if code != last_code:
                last_code = code
                report(f"扫码状态：{code}")
            if code == SUCCESS:
                if not payload:
                    raise DjcQrError("扫码成功但未返回回调 URL")
                report(f"回调 URL：{redact_url(payload)}")
                report("正在跟随回调，观察服务端 Set-Cookie…")
                response = session.get(payload, timeout=20, allow_redirects=True)
                for hop in [*response.history, response]:
                    raw = hop.headers.get("Set-Cookie", "")
                    names = re.findall(r"(?:^|,\s*)([A-Za-z0-9_-]+)=", raw)
                    report(f"  {hop.status_code} {redact_url(hop.url)}  Set-Cookie: {names}")
                report("回调落地后的 cookie：")
                cookies = session.cookies.get_dict()
                for line in describe_cookies(cookies):
                    report(line)
                if cookies.get("openid") and cookies.get("access_token"):
                    report("openid/access_token 已落地；再访问商城首页，检查道域 skey…")
                    session.get(MALL_URL, timeout=20, allow_redirects=True)
                    after = session.cookies.get_dict()
                    added = sorted(set(after) - set(cookies))
                    report(f"商城新增 cookie：{added if added else '无'}")
                    for line in describe_cookies(after):
                        report(line)
                else:
                    report("未拿到 openid/access_token：回调可能依赖商城父页面的 postMessage")
                return 0
            if code == EXPIRED:
                report("二维码已失效，正在刷新…")
                state = start_qr(session)
                qr_path.write_bytes(state.png)
                last_code = ""
                report(f"新二维码已保存：{qr_path}，请尽快扫码")
                continue
            if code == CANCELLED:
                raise DjcQrError("已取消扫码，请重新打开")
            time.sleep(1)
        raise DjcQrError("扫码超时，请重新打开")
    except DjcQrError as exc:
        report(f"失败：{exc}")
        return 2


if __name__ == "__main__":  # pragma: no cover - 手动验证入口
    raise SystemExit(run_login())
