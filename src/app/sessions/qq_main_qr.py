"""QQ 主态 ``uin/skey`` 的纯 HTTP 扫码登录（无需浏览器内核）。

与助手扫码的区别：助手走 QQ Connect OAuth（appid 716027609 / pt_3rd_aid
1105742785），回调 fragment 里带 ``openid/access_token``；主态走 QQ 网站登录
（appid 21000127 / daid 8），``ptqrlogin`` 成功后返回 jump URL，访问它才把
``uin/skey`` 写进 ``.qq.com`` cookie 域。整条链路只用 HTTP，宿主机与容器通用。

手动验证（只打印 cookie，不写数据库）::

    uv run python -m app.sessions.qq_main_qr

"""

from __future__ import annotations

import random
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path

import requests

from app.http.tencent import qq_plain
from app.sessions.qq_http_qr import (
    CANCELLED,
    EXPIRED,
    SCANNED,
    SUCCESS,
    WAITING,
    QrLoginError,
    QrState,
    build_session,
    hash33,
    parse_ptui_cb,
    qr_state_error,
)
from app.sessions.qr_login import LOGIN_URL

APPID = "21000127"
DAID = "8"
S_URL = "https://dnf.qq.com/"
PT_UISTYLE = "34"

PTQR_SHOW = "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
PTQR_LOGIN = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin"

# 桌面浏览器 UA：主态登录框是 PC 页面，避免被当成移动端走另一套流程。
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 判断登录态是否齐备时重点看的字段。
KEY_COOKIES = (
    "uin",
    "p_uin",
    "u_uin",
    "skey",
    "p_skey",
    "superkey",
    "supertoken",
    "pt_login_sig",
)


def check_main_uin_matches(cookies: dict[str, str], expected_uin: str) -> None:
    """校验扫码登录的 QQ 与目标账号一致（兼容 `o` 前缀与前导 0）。"""
    if not expected_uin:
        return
    uin = cookies.get("uin") or cookies.get("p_uin") or ""
    if uin and qq_plain(uin) != qq_plain(expected_uin):
        raise QrLoginError(
            f"扫码登录的是 QQ {uin}，与当前账号的 {expected_uin} 不一致，"
            "请切换到对应账号后重新扫码"
        )


def extract_uin(cookies: dict[str, str]) -> str:
    """从扫码 cookie 中取 QQ 号；缺失时明确报错，避免写入空 uin。"""
    uin = cookies.get("uin") or cookies.get("p_uin") or ""
    if not uin:
        raise QrLoginError("扫码完成但未获取到 uin，请重新扫码或手动导入")
    return uin


def build_main_session(*, trust_env: bool = False) -> requests.Session:
    """复用助手扫码的会话配置，只把 UA 换成桌面浏览器。"""
    session = build_session(trust_env=trust_env)
    session.headers["User-Agent"] = UA
    return session


def build_qrshow_url() -> str:
    """主态 ptqrshow 地址；参数对齐登录页里二维码 img 的 src。"""
    params = {
        "s": "8",
        "e": "0",
        "appid": APPID,
        "type": "0",
        "t": str(random.random()),
        "daid": DAID,
        "pt_uistyle": PT_UISTYLE,
    }
    return PTQR_SHOW + "?" + urllib.parse.urlencode(params)


def start_main_qr(session: requests.Session) -> QrState:
    """打开登录框建立 pt_login_sig，再取二维码 PNG。"""
    session.get(LOGIN_URL, timeout=20)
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


def build_poll_payload(state: QrState) -> dict[str, str]:
    """主态 ptqrlogin 参数：不带 pt_3rd_aid / pt_openlogin_data。"""
    return {
        "u1": S_URL,
        "from_ui": "1",
        "type": "1",
        "ptlang": "2052",
        "ptqrtoken": str(state.ptqrtoken),
        "daid": DAID,
        "aid": APPID,
        "pt_uistyle": PT_UISTYLE,
        "r": str(random.random()),
    }


def poll_once_main(session: requests.Session, state: QrState) -> tuple[str, str]:
    """轮询一次扫码状态。"""
    url = PTQR_LOGIN + "?" + urllib.parse.urlencode(build_poll_payload(state))
    return parse_ptui_cb(session.get(url, timeout=20).text)


def collect_main_cookies(
    session: requests.Session,
    state: QrState,
    *,
    timeout: float = 180,
    expected_uin: str = "",
    on_progress: Callable[[str], None] | None = None,
    is_stopped: Callable[[], bool] | None = None,
) -> dict[str, str]:
    """轮询到扫码成功后访问 jump URL，返回 session 里落地的全部 cookie。"""
    deadline = time.monotonic() + timeout
    last_code = ""
    while time.monotonic() < deadline:
        if is_stopped and is_stopped():
            raise QrLoginError("已取消扫码")
        code, payload = poll_once_main(session, state)
        if code != last_code:
            last_code = code
            if on_progress:
                on_progress(f"扫码状态：{code}")
        if code == SUCCESS:
            if "http" not in payload:
                raise QrLoginError(f"登录成功但没有 jump URL：{payload[:200]}")
            if on_progress:
                on_progress("正在访问登录回调，落地 cookie…")
            session.get(payload, timeout=20, allow_redirects=True)
            cookies = session.cookies.get_dict()
            check_main_uin_matches(cookies, expected_uin)
            extract_uin(cookies)
            return cookies
        if code in (EXPIRED, CANCELLED):
            raise QrLoginError("二维码已失效或被取消，请重新打开")
        if code not in (WAITING, SCANNED):
            raise qr_state_error(code, payload)
        time.sleep(1)
    raise QrLoginError("扫码超时，请重新打开")


def run_login(timeout: int = 180, *, trust_env: bool = False) -> int:
    """手动验证入口：出二维码 → 扫码 → 打印 cookie（不写库）。"""
    session = build_main_session(trust_env=trust_env)
    try:
        state = start_main_qr(session)
    except QrLoginError as exc:
        print(f"获取二维码失败：{exc}")
        session.close()
        return 2

    qr_path = Path.cwd() / "qq_main_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（实验入口：只打印 cookie，不写入数据库）。")
    try:
        cookies = collect_main_cookies(
            session,
            state,
            timeout=timeout,
            on_progress=lambda msg: print(f"  {msg}"),
        )
    except QrLoginError as exc:
        print(f"失败：{exc}")
        session.close()
        return 2

    print("\n登录成功，session 全部 cookie：")
    for name, value in cookies.items():
        print(f"  {name} = {value[:120]}")
    print("\n关键字段：")
    for name in KEY_COOKIES:
        if name in cookies:
            print(f"  [有] {name} = {cookies[name][:120]}")
        else:
            print(f"  [无] {name}")
    session.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - 手动验证入口
    raise SystemExit(run_login())
