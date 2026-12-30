"""道聚城 QC 凭证主用登录：QQ 扫码走纯 HTTP，不依赖浏览器内核。

链路：``m_authorize``（appid 1101958653）→ ``xlogin`` → ``ptqrshow`` →
``ptqrlogin``。``response_type=token`` 的回调 fragment 直接带
``openid``/``access_token``，不必像网页版那样模拟 postMessage + 授权 POST +
前置跳转页。

回调不带 ``uin``，也不种道域 ``skey``：写库时保留账号已有的 ``djc_skey``
（浏览器扫码时拿到的），账号一致性校验仅在回调偶然带上 uin 时执行。
无浏览器内核依赖，宿主机与容器都可用；网页扫码保留为降级。

代码按协议事实独立重写，未复制任何 GPL 项目源码。

手动验证::

    uv run python -m app.sessions.djc_mobile_qr

"""

from __future__ import annotations

import random
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests

from app.sessions.qq_http_qr import (
    APPID,
    CANCELLED,
    EXPIRED,
    SCANNED,
    SUCCESS,
    WAITING,
    QrLoginError,
    QrState,
    _extract_xlogin_url,
    build_authorize_params,
    build_session,
    hash33,
    parse_ptui_cb,
    parse_success_url,
    qr_state_error,
)

CLIENT_ID = "1101958653"
DAID = "381"
U1 = "http://connect.qq.com"
MALL_URL = "https://daoju.qq.com/mall/"


def start_mobile_qr(session: requests.Session) -> QrState:
    """m_authorize（道聚城 appid）→ xlogin → ptqrshow。"""
    params = build_authorize_params()
    params["client_id"] = CLIENT_ID
    authorize = session.get(
        "https://openmobile.qq.com/oauth2.0/m_authorize?" + urllib.parse.urlencode(params),
        timeout=20,
    )
    xlogin_url = _extract_xlogin_url(authorize.text)
    openlogin_data = urllib.parse.urlparse(xlogin_url).query.lstrip("?")
    session.get(xlogin_url, timeout=20)

    qr_url = (
        "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
        f"?s=8&e=0&appid={APPID}&type=0&t={random.random()}"
        f"&u1={urllib.parse.quote(U1, safe='')}&daid={DAID}&pt_3rd_aid={CLIENT_ID}"
    )
    response = session.get(qr_url, timeout=20)
    qrsig = session.cookies.get("qrsig")
    if not qrsig:
        raise QrLoginError(f"未拿到 qrsig（HTTP {response.status_code}）")
    if not response.content.startswith(b"\x89PNG"):
        raise QrLoginError("ptqrshow 未返回 PNG 二维码")
    return QrState(
        qrsig=qrsig,
        ptqrtoken=hash33(qrsig),
        openlogin_data=openlogin_data,
        png=response.content,
    )


def build_poll_payload(state: QrState) -> dict[str, str]:
    """移动端 ptqrlogin 参数，与助手扫码一致，只有 pt_3rd_aid 不同。"""
    return {
        "u1": U1,
        "from_ui": "1",
        "type": "1",
        "ptlang": "2052",
        "ptqrtoken": str(state.ptqrtoken),
        "daid": DAID,
        "aid": APPID,
        "pt_3rd_aid": CLIENT_ID,
        "pt_openlogin_data": state.openlogin_data,
        "device": "2",
        "ptopt": "1",
        "pt_uistyle": "35",
        "jsver": "3ea7b82c",
        "r": f"{random.random()}",
    }


def poll_once(session: requests.Session, state: QrState) -> tuple[str, str]:
    url = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin?" + urllib.parse.urlencode(
        build_poll_payload(state)
    )
    return parse_ptui_cb(session.get(url, timeout=20).text)


@dataclass(frozen=True)
class DjcTickets:
    """扫码拿到的道聚城 QC 票据。"""

    credentials: dict[str, str]
    uin: str
    appid: str


def check_djc_uin_matches(tickets: DjcTickets, expected_uin: str) -> None:
    """回调偶尔带 uin 时做账号一致性校验，避免多账号串号。"""
    if not expected_uin or not tickets.uin:
        return
    from app.http.tencent import qq_plain

    if qq_plain(tickets.uin) != qq_plain(expected_uin):
        raise QrLoginError(
            f"扫码登录的是 QQ {tickets.uin}，与当前账号的 {expected_uin} 不一致，"
            "请切换到对应账号后重新扫码"
        )


def collect_djc_tickets(
    session: requests.Session,
    state: QrState,
    *,
    expected_uin: str = "",
    timeout: float = 180,
    on_progress: Callable[[str], None] | None = None,
    is_stopped: Callable[[], bool] | None = None,
) -> DjcTickets:
    """轮询扫码 → 校验票据归属，返回可直接写入的 openid/access_token。"""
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
            oauth = parse_success_url(payload)
            if not oauth.get("openid") or not oauth.get("access_token"):
                raise QrLoginError("扫码成功但未拿到 openid/access_token")
            appid = oauth.get("appid", "")
            if appid and appid != CLIENT_ID:
                raise QrLoginError(f"票据 appid={appid} 与道聚城 {CLIENT_ID} 不一致")
            tickets = DjcTickets(
                credentials={
                    "openid": oauth["openid"],
                    "access_token": oauth["access_token"],
                },
                uin=oauth.get("uin", ""),
                appid=appid,
            )
            check_djc_uin_matches(tickets, expected_uin)
            return tickets
        if code in (EXPIRED, CANCELLED):
            raise QrLoginError("二维码已失效或被取消，请重新打开")
        if code not in (WAITING, SCANNED):
            raise qr_state_error(code, payload)
        time.sleep(1)
    raise QrLoginError("扫码超时，请重新打开")


def run_login(timeout: int = 180, *, trust_env: bool = False) -> int:
    """手动验证入口：出二维码 → 轮询 → 打印 OAuth 票据（不落库）。"""
    session = build_session(trust_env=trust_env)
    state = start_mobile_qr(session)
    qr_path = Path.cwd() / "djc_mobile_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（手动验证：只打印票据，不写入数据库）。")

    try:
        tickets = collect_djc_tickets(
            session, state, timeout=timeout, on_progress=lambda msg: print(f"  {msg}")
        )
    except QrLoginError as exc:
        print(f"失败：{exc}")
        return 2
    print("登录成功：")
    for key, value in tickets.credentials.items():
        print(f"[有] {key} = {value[:12]}…")
    print(f"appid = {tickets.appid or '（未带）'}；uin = {tickets.uin or '（未带）'}")
    session.get(MALL_URL, timeout=20, allow_redirects=True)
    cookies = session.cookies.get_dict()
    print(f"商城 cookie 名：{sorted(cookies)}")
    print("[有] skey" if cookies.get("skey") else "[无] skey（道域 skey 需另行获取）")
    return 0


if __name__ == "__main__":  # pragma: no cover - 手动验证入口
    raise SystemExit(run_login())
