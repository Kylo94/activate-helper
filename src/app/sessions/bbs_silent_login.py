"""用已有 QQ 主态 skey 静默登录 DNF 论坛（纯 HTTP，无需浏览器）。

实测结论：把账号里已存的 ``.qq.com`` 登录态（uin/skey/p_skey 等）注入
requests.Session，访问论坛首页后 Discuz 服务端会自行签发 ``*_auth`` cookie，
无需打开浏览器、也无需扫码。这实现了用户观察到的事实现：QQ 登录过后，
论坛那一步「点开登录」其实可以自动完成。

关键判据只有一个：访问论坛首页后是否落地 ``*_auth``。早期实验用 xlogin
页面的 ``ptui_loginuin`` 判断「快捷登录态」，实测 skey 有效时该标记也可能
缺失（误报），已废弃；``looks_logged_in`` 仅保留作诊断参考。

前提：账号里的主态 skey 必须有效（刚扫码/账密登录刷新过）。skey 失效时
论坛不会签发 auth，此时返回空串，由调用方降级到浏览器扫码兜底。

手动诊断（只打印、不写数据库）::

    uv run python -m app.sessions.bbs_silent_login --account 1

"""

from __future__ import annotations

import argparse
import re
import urllib.parse

import requests

from app.sessions.bbs_login import cookie_string
from app.sessions.qq_main_qr import build_main_session

FORUM_APPID = "1600000527"
FORUM_DAID = "6"
FORUM_URL = "https://dnf.gamebbs.qq.com/"
XLOGIN_URL = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"

QQ_COOKIE_NAMES = ("uin", "p_uin", "skey", "p_skey", "pt_login_sig", "pt4_token")


def build_xlogin_url(*, s_url: str = FORUM_URL, appid: str = FORUM_APPID) -> str:
    """论坛 xlogin 入口：带 skey 时让服务端补全 ``pt_login_sig`` 等辅助 cookie。"""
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
    """把 QQ 主态 cookie 注入 ``.qq.com`` 域，返回实际注入的字段名。"""
    injected: list[str] = []
    for name in QQ_COOKIE_NAMES:
        value = cookies.get(name, "")
        if value:
            session.cookies.set(name, value, domain=".qq.com")
            injected.append(name)
    return injected


def has_forum_auth(cookies: dict[str, str]) -> bool:
    """是否落地了 Discuz 登录态 cookie（形如 ``xxx_auth``）。"""
    return any(name.lower().endswith("_auth") and value for name, value in cookies.items())


def looks_logged_in(html: str) -> bool:
    """（仅诊断参考）xlogin 页面是否呈现头像快捷登录。

    实测该判据不可靠：skey 有效时页面也可能不带 ``ptui_loginuin``。
    正式判定一律以 :func:`has_forum_auth` 为准，不要用本函数决定是否降级扫码。
    """
    patterns = (
        r"ptui_loginuin\s*[:=]\s*['\"]([^'\"]+)",
        r"defaultUin\s*[:=]\s*['\"]([^'\"]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, html)
        if match and match.group(1):
            return True
    return False


def trace_hops(response: requests.Response) -> list[str]:
    """打印重定向链每一步的状态码与 URL，便于定位断点。"""
    return [f"  {hop.status_code} {hop.url[:180]}" for hop in [*response.history, response]]


def collect_bbs_cookie_via_skey(
    cookies: dict[str, str], *, timeout: float = 20, trust_env: bool = False
) -> str:
    """用主态 cookie 静默登录论坛，成功返回可写入 ``bbs_cookie`` 的字符串。

    步骤：注入 ``.qq.com`` 主态 cookie → 访问 xlogin 补全辅助 cookie →
    访问论坛首页 → 检查是否落地 ``*_auth``。只有落地 auth 才算成功；
    否则（skey 失效、论坛改版等）返回空串，调用方应降级到扫码兜底。

    ``cookies`` 直接取账号已存的 login_sessions cookie（含 skey）。
    """
    skey = cookies.get("skey", "")
    # 真实主态 skey 形如 @EvgLdJ9Gp（@ 开头、约 10 字符）；明显无效的值不发请求。
    if not (skey.startswith("@") and len(skey) >= 10):
        return ""
    session = build_main_session(trust_env=trust_env)
    try:
        inject_qq_cookies(session, cookies)
        session.get(build_xlogin_url(), timeout=timeout, allow_redirects=True)
        session.get(FORUM_URL, timeout=timeout, allow_redirects=True)
        all_cookies = session.cookies.get_dict()
        if not has_forum_auth(all_cookies):
            return ""
        return cookie_string(all_cookies)
    except Exception:  # noqa: BLE001  静默失败交回调用方走扫码兜底
        return ""
    finally:
        session.close()


def run_login(account_id: int) -> int:  # pragma: no cover - CLI 手动诊断入口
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

    session = build_main_session(trust_env=settings.helper_qr_trust_env)
    injected = inject_qq_cookies(session, saved)
    print(f"账号：{account.name} (#{account_id}) uin={account.uin}")
    print(f"注入 QQ cookie：{injected}")

    xlogin_url = build_xlogin_url()
    response = session.get(xlogin_url, timeout=20, allow_redirects=True)
    print("\n[1] xlogin 响应：")
    for line in trace_hops(response):
        print(line)
    print(f"  session cookie：{sorted(session.cookies.get_dict())}")

    forum = session.get(FORUM_URL, timeout=20, allow_redirects=True)
    cookies = session.cookies.get_dict()
    print("\n[2] 访问论坛首页：")
    print(f"  最终 URL：{forum.url[:180]}")
    print(f"  落地 *_auth：{'是' if has_forum_auth(cookies) else '否'}")
    auth_names = [name for name in cookies if name.lower().endswith("_auth")]
    print(f"  auth cookie 名：{auth_names if auth_names else '无'}")
    session.close()

    if has_forum_auth(cookies):
        print("\n结论：纯 HTTP 可静默拿到论坛登录态。")
        return 0
    print("\n结论：未拿到论坛登录态（skey 可能失效），需扫码兜底。")
    return 1


def main() -> int:  # pragma: no cover - CLI 手动入口
    parser = argparse.ArgumentParser(description="论坛 skey 静默登录诊断（不写库）")
    parser.add_argument("--account", type=int, default=1, help="账号 id（默认 1）")
    args = parser.parse_args()
    return run_login(args.account)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
