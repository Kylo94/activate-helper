"""实验：用已有 QQ 主态 skey 静默登录 DNF 论坛（不写库、只打印诊断）。

思路来自用户观察：QQ 主态与道聚城登录后，论坛/心悦页面点一下登录就能通过，
不必重复扫码——因为浏览器已有 `.qq.com` 的 skey，xlogin 走的是头像快捷登录
（qlogin）而非二维码。本脚本尝试用纯 HTTP 复现这一步：把账号里已存的 skey
注入 `.qq.com`，走论坛 appid 的 xlogin，观察是否能落地 Discuz 的 ``*_auth``。

前提：账号里的主态 skey 必须有效（刚用 ``qr-login --http`` 扫码刷新过）。
skey 失效时 xlogin 会退回二维码，这正是扫码兜底的触发条件。

手动验证（只打印、不写数据库）::

    uv run python -m app.sessions.bbs_silent_login --account 1

"""

from __future__ import annotations

import argparse
import re
import urllib.parse

import requests

from app.sessions.qq_main_qr import build_main_session

FORUM_APPID = "1600000527"
FORUM_DAID = "6"
FORUM_URL = "https://dnf.gamebbs.qq.com/"
XLOGIN_URL = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"

QQ_COOKIE_NAMES = ("uin", "p_uin", "skey", "p_skey", "pt_login_sig", "pt4_token")


def build_xlogin_url(*, s_url: str = FORUM_URL, appid: str = FORUM_APPID) -> str:
    """论坛 xlogin 入口：带 skey 时服务端会让页面走头像快捷登录。"""
    params = {
        "appid": appid,
        "daid": FORUM_DAID,
        "s_url": s_url,
        "style": "20",
        "protocol": "https",
        "pt_uistyle": "20",
    }
    return XLOGIN_URL + "?" + urllib.parse.urlencode(params)


def inject_qq_cookies(session: requests.Session, cookies: dict[str, str]) -> list[str]:
    """把 QQ 主态 cookie 注入 `.qq.com` 域，返回实际注入的字段名。"""
    injected: list[str] = []
    for name in QQ_COOKIE_NAMES:
        value = cookies.get(name, "")
        if value:
            session.cookies.set(name, value, domain=".qq.com")
            injected.append(name)
    return injected


def looks_logged_in(html: str) -> bool:
    """xlogin 页面是否呈现「已登录」（头像快捷登录）而非二维码。

    判据取页面脚本里的快捷登录标记；skey 失效时页面只给 ``qrlogin``，
    ``ptui_loginuin`` / ``defaultUin`` 为空。
    """
    if "qrlogin" in html and "ptui_loginuin" not in html:
        return False
    patterns = (
        r"ptui_loginuin\s*[:=]\s*['\"]([^'\"]+)",
        r"defaultUin\s*[:=]\s*['\"]([^'\"]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, html)
        if match and match.group(1):
            return True
    return False


def has_forum_auth(cookies: dict[str, str]) -> bool:
    """是否落地了 Discuz 登录态 cookie（形如 ``xxx_auth``）。"""
    return any(name.lower().endswith("_auth") and value for name, value in cookies.items())


def trace_hops(response: requests.Response) -> list[str]:
    """打印重定向链每一步的状态码与 URL，便于定位断点。"""
    return [f"  {hop.status_code} {hop.url[:180]}" for hop in [*response.history, response]]


def run_login(account_id: int) -> int:
    """从数据库读账号 skey，走一遍论坛静默登录并打印诊断。"""
    from app.accounts import _load_cookies, get_account
    from app.config import get_settings
    from app.db import ensure_schema, init_db

    settings = get_settings()
    init_db(settings.database_url, debug=settings.debug)
    ensure_schema()
    account = get_account(account_id)
    if account is None:
        print(f"账号 #{account_id} 不存在")
        return 2
    saved = _load_cookies(account_id, settings)
    if not saved.get("skey"):
        print("账号未保存主态 skey，请先扫码：uv run python -m app.cli qr-login --http --account "
              f"{account_id}")
        return 2

    session = build_main_session()
    injected = inject_qq_cookies(session, saved)
    print(f"账号：{account.name} (#{account_id}) uin={account.uin}")
    print(f"注入 QQ cookie：{injected}")

    xlogin_url = build_xlogin_url()
    response = session.get(xlogin_url, timeout=20, allow_redirects=True)
    print("\n[1] xlogin 响应：")
    for line in trace_hops(response):
        print(line)
    print(f"  快捷登录态：{'是' if looks_logged_in(response.text) else '否（skey 失效，需扫码）'}")
    print(f"  session cookie：{sorted(session.cookies.get_dict())}")

    # 带 skey 再访问论坛首页，看 Discuz 是否据 QQ 登录态签发 *_auth。
    forum = session.get(FORUM_URL, timeout=20, allow_redirects=True)
    cookies = session.cookies.get_dict()
    print("\n[2] 访问论坛首页：")
    print(f"  最终 URL：{forum.url[:180]}")
    print(f"  落地 *_auth：{'是' if has_forum_auth(cookies) else '否'}")
    auth_names = [name for name in cookies if name.lower().endswith("_auth")]
    print(f"  auth cookie 名：{auth_names if auth_names else '无'}")
    print(f"  全部 cookie：{sorted(cookies)}")

    if has_forum_auth(cookies):
        print("\n结论：纯 HTTP 可静默拿到论坛登录态，可考虑正式化。")
        return 0
    print("\n结论：未拿到论坛登录态；xlogin 快捷登录需要浏览器 JS 回调，纯 HTTP 可能走不通，"
          "建议保留扫码兜底。")
    return 1


def main() -> int:  # pragma: no cover - CLI 手动入口
    parser = argparse.ArgumentParser(description="论坛 skey 静默登录诊断（不写库）")
    parser.add_argument("--account", type=int, default=1, help="账号 id（默认 1）")
    args = parser.parse_args()
    return run_login(args.account)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
