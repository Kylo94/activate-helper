"""实验：道聚城 QC 票据能否走移动端 OAuth 扫码直接拿到（不落库）。

助手扫码（appid 1105742785）已验证 ``m_authorize → xlogin → ptqrshow → ptqrlogin``
这条纯 HTTP 链；这里只把 ``client_id`` / ``pt_3rd_aid`` 换成道聚城的
``1101958653``。``response_type=token`` 的回调 fragment 直接带 openid/access_token，
不必像网页版那样再模拟 postMessage + 授权 POST + 前置跳转页。

手动验证::

    uv run python -m app.sessions.djc_mobile_qr

"""

from __future__ import annotations

import random
import time
import urllib.parse
from pathlib import Path

import requests

from app.sessions.qq_http_qr import (
    APPID,
    CANCELLED,
    EXPIRED,
    SUCCESS,
    QrLoginError,
    QrState,
    _extract_xlogin_url,
    build_authorize_params,
    build_session,
    hash33,
    parse_ptui_cb,
    parse_success_url,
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


def run_login(timeout: int = 180, *, trust_env: bool = False) -> int:
    """手动验证入口：出二维码 → 轮询 → 打印 OAuth 票据（不落库）。"""
    session = build_session(trust_env=trust_env)
    state = start_mobile_qr(session)
    qr_path = Path.cwd() / "djc_mobile_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（实验入口：只打印票据，不写入数据库）。")

    deadline = time.monotonic() + timeout
    last_code = ""
    try:
        while time.monotonic() < deadline:
            code, payload = poll_once(session, state)
            if code != last_code:
                last_code = code
                print(f"扫码状态：{code}")
            if code == SUCCESS:
                oauth = parse_success_url(payload)
                print(f"回调字段：{sorted(oauth)}")
                for key in ("openid", "access_token", "pay_token", "uin"):
                    value = oauth.get(key, "")
                    shown = f" = {value[:12]}…" if value else ""
                    print(f"[{'有' if value else '无'}] {key}{shown}")
                if not oauth.get("openid") or not oauth.get("access_token"):
                    print("失败：回调里没有 openid/access_token")
                    return 2
                session.get(MALL_URL, timeout=20, allow_redirects=True)
                cookies = session.cookies.get_dict()
                print(f"商城 cookie 名：{sorted(cookies)}")
                print("[有] skey" if cookies.get("skey") else "[无] skey（道域 skey 需另行获取）")
                return 0
            if code == EXPIRED:
                print("二维码已失效，正在刷新…")
                state = start_mobile_qr(session)
                qr_path.write_bytes(state.png)
                last_code = ""
                print(f"新二维码已保存：{qr_path}，请尽快扫码")
                continue
            if code == CANCELLED:
                raise QrLoginError("已取消扫码，请重新打开")
            time.sleep(1)
        raise QrLoginError("扫码超时，请重新打开")
    except QrLoginError as exc:
        print(f"失败：{exc}")
        return 2


if __name__ == "__main__":  # pragma: no cover - 手动验证入口
    raise SystemExit(run_login())
