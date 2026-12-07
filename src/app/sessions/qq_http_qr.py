"""纯 HTTP QQ 扫码登录原型（实验分支，尚未接入生产流程）。

链路：m_authorize → xlogin → ptqrshow → ptqrlogin → /user/login。
不依赖浏览器内核，适合无头 / 容器环境。

协议参数来自对公开接口行为的观察，属于实验性实现；appid / sign 与 App 版本绑定，
版本升级后需重新核对。参考思路来自公开仓库说明，代码为独立重写。

用法（实验）：::

    uv run python -m app.sessions.qq_http_qr

"""

from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

APPID = "716027609"
DAID = "381"
PT_3RD_AID = "1105742785"
M_AUTHORIZE_SIGN = "2d8d386a605ac87b47c297f3cabf4344"

UA = (
    "Mozilla/5.0 (Linux; Android 11; sdk_gphone_x86_64 Build/RSR1.240422.006; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/83.0.4103.106 "
    "Mobile Safari/537.36"
)
NATIVE_UA = "Dalvik/2.1.0 (Linux; U; Android 11; sdk_gphone_x86_64 Build/RSR1.240422.006)"
HELPER_BASE = "https://api.dnfhelper.qq.com"
DEVICE_ID = "c21b20b3b6c22fdf"

# ptqrlogin 状态码
WAITING = "66"
SCANNED = "67"
EXPIRED = "65"
SUCCESS = "0"
CANCELLED = "1"


@dataclass(frozen=True)
class QrState:
    """一次扫码会话所需的最小状态。"""

    qrsig: str
    ptqrtoken: int
    openlogin_data: str
    png: bytes = field(repr=False)
    cookies: dict[str, str] = field(default_factory=dict)


class QrLoginError(RuntimeError):
    """扫码协议链失败。"""


def hash33(text: str) -> int:
    """QQ 的 ptqrtoken 算法：e = e*33 + ord(c)，取低 31 位。"""
    value = 0
    for char in text:
        value += (value << 5) + ord(char)
    return 2147483647 & value


def build_session(*, trust_env: bool = False) -> requests.Session:
    """建请求会话；默认不走系统代理（代理会干扰腾讯直连）。"""
    session = requests.Session()
    session.trust_env = trust_env
    session.headers.update({"User-Agent": UA})
    return session


def build_authorize_params(sign: str = M_AUTHORIZE_SIGN, ts: int = 0) -> dict[str, str]:
    """m_authorize 参数；sign 服务端只回显、不校验，但必须带上。"""
    return {
        "cancel_display": "1",
        "sdkp": "a",
        "display": "mobile",
        "format": "json",
        "sdkv": "3.5.14.lite",
        "response_type": "token",
        "status_os": "11",
        "client_id": PT_3RD_AID,
        "switch": "1",
        "status_version": "30",
        "show_download_ui": "true",
        "pf": "openmobile_android",
        "scope": "all",
        "compat_v": "1",
        "status_machine": "sdk_gphone_x86_64",
        "style": "qr",
        "time": str(ts or int(time.time())),
        "redirect_uri": "auth://tauth.qq.com/",
        "sign": sign,
    }


def _extract_xlogin_url(html: str) -> str:
    """从 m_authorize 的 HTML 中抠出 xlogin 地址。"""
    match = re.search(r'src\s*=\s*"([^"]+)"', html)
    if not match:
        raise QrLoginError("m_authorize 未返回 xlogin 地址")
    return match.group(1).encode().decode("unicode_escape")


def start_qr(session: requests.Session) -> QrState:
    """走完 m_authorize → xlogin → ptqrshow，返回二维码 PNG 与轮询状态。"""
    authorize = build_authorize_params()
    response = session.get(
        "https://openmobile.qq.com/oauth2.0/m_authorize?" + urllib.parse.urlencode(authorize),
        timeout=20,
    )
    xlogin_url = _extract_xlogin_url(response.text)
    openlogin_data = urllib.parse.urlparse(xlogin_url).query.lstrip("?")

    # xlogin 建立 pt_login_sig 等 cookie；query 原样留作 pt_openlogin_data
    session.get(xlogin_url, timeout=20)

    qr_url = (
        "https://xui.ptlogin2.qq.com/ssl/ptqrshow"
        f"?s=8&e=0&appid={APPID}&type=0&t={random.random()}"
        f"&u1=http%3A%2F%2Fconnect.qq.com&daid={DAID}&pt_3rd_aid={PT_3RD_AID}"
    )
    qr_response = session.get(qr_url, timeout=20)
    qrsig = session.cookies.get("qrsig")
    if not qrsig:
        raise QrLoginError(f"未拿到 qrsig（HTTP {qr_response.status_code}）")
    if not qr_response.content.startswith(b"\x89PNG"):
        raise QrLoginError("ptqrshow 未返回 PNG 二维码")

    return QrState(
        qrsig=qrsig,
        ptqrtoken=hash33(qrsig),
        openlogin_data=openlogin_data,
        png=qr_response.content,
        cookies=session.cookies.get_dict(),
    )


def parse_ptui_cb(body: str) -> tuple[str, str]:
    """解析 ptuiCB(...) 响应，返回 (状态码, 附加信息)。"""
    text = body.strip()
    if not text.startswith("ptuiCB(") or not text.endswith(")"):
        return "-1", text[:400]
    inner = text[len("ptuiCB(") : -1]
    fields = [part.strip().strip("'") for part in inner.split(",")]
    if not fields:
        return "-1", text[:400]
    code = fields[0]
    if code == SUCCESS:
        candidate = fields[2] if len(fields) > 2 else ""
        if "http" not in candidate:
            match = re.search(r"https?://[^'\"\s,)]+", text)
            candidate = match.group(0) if match else candidate
        return code, candidate
    return code, fields[4] if len(fields) > 4 else ""


def poll_payload(state: QrState) -> dict[str, str]:
    """ptqrlogin 查询参数。"""
    return {
        "u1": "http://connect.qq.com",
        "from_ui": "1",
        "type": "1",
        "ptlang": "2052",
        "ptqrtoken": str(state.ptqrtoken),
        "daid": DAID,
        "aid": APPID,
        "pt_3rd_aid": PT_3RD_AID,
        "pt_openlogin_data": state.openlogin_data,
        "device": "2",
        "ptopt": "1",
        "pt_uistyle": "35",
        "jsver": "3ea7b82c",
        "r": f"{random.random()}",
    }


def poll_once(session: requests.Session, state: QrState) -> tuple[str, str]:
    """轮询一次扫码状态。"""
    url = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin?" + urllib.parse.urlencode(poll_payload(state))
    return parse_ptui_cb(session.get(url, timeout=20).text)


def parse_success_url(url: str) -> dict[str, str]:
    """从成功 URL 的 fragment 中抠出 openid / access_token 等字段。"""
    fragment = urllib.parse.urlparse(url).fragment or url
    values: dict[str, str] = {}
    for part in fragment.replace("#&", "&").split("&"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        values[key.lstrip("#")] = value
    keep = (
        "openid",
        "access_token",
        "pay_token",
        "appid",
        "key",
        "pf",
        "pfkey",
        "redirect_uri_key",
        "uin",
    )
    return {key: values[key] for key in keep if key in values}


def build_device_params(uin: str = "", now_ms: int = 0) -> dict[str, str]:
    """助手原生请求必需的设备指纹字段；缺字段服务端报 -20011。"""
    return {
        "cGzip": "1",
        "cDevicePPI": "420",
        "cEnableTeenMode": "0",
        "cGameId": "1006",
        "cDeviceImei": "0",
        "cRfixPatch": "",
        "cDeviceScreenHeight": "2400",
        "cDeviceCPU": "armeabi-v7a$armeabi",
        "cDeviceSP": "",
        "cUin": uin,
        "cSystemVersionCode": "30",
        "cDeviceNet": "WIFI",
        "cGameChannelId": "",
        "cClientVersionCode": "2104130004",
        "gameId": "1006",
        "cChannelId": "",
        "cDeviceMem": "5939",
        "dstType": "1",
        "cDeviceMac": "00-00-00-00-00-00",
        "cCurrentGameId": "10014",
        "cRand": str(now_ms or int(time.time() * 1000)),
        "cDeviceScreenWidth": "1080",
        "cDeviceModel": "google sdk_gphone_x86_64",
        "cClientVersionName": "4.13.0",
        "cSystem": "android",
        "cDeviceId": DEVICE_ID,
        "cSystemVersionName": "11",
        "cLoginType": "qqConnect",
    }


def _json_object(raw: bytes) -> dict[str, Any]:
    """把响应解析成 JSON 对象；失败返回带诊断信息的对象。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"_raw": raw[:200].decode("utf-8", "replace")}
    return data if isinstance(data, dict) else {"_raw": str(data)[:200]}


def exchange_helper_token(
    session: requests.Session,
    oauth: dict[str, str],
    *,
    uin: str = "",
    now_ms: int = 0,
) -> dict[str, Any]:
    """用 QQ OAuth 凭证换助手 userId/token。"""
    params = build_device_params(uin=uin, now_ms=now_ms)
    params.update(
        {
            "appOpenid": oauth["openid"],
            "openid": oauth["openid"],
            "accessToken": oauth["access_token"],
            "loginType": "qqConnect",
        }
    )
    if uin:
        params["uin"] = uin
        params["cUin"] = uin
    response = session.post(
        f"{HELPER_BASE}/user/login",
        data=params,
        headers={
            "host": "api.dnfhelper.qq.com",
            "x-online-host": "api.dnfhelper.qq.com",
            "accept-encrypt": "",
            "content-encrypt": "",
            "gh-header": "2-1-1006-2104130004-",
            "user-agent": NATIVE_UA,
            "content-type": "application/x-www-form-urlencoded",
            "accept-encoding": "gzip",
        },
        timeout=20,
    )
    return _json_object(response.content)


def run_login(timeout: int = 180, *, trust_env: bool = False) -> int:
    """实验入口：出二维码 → 轮询扫码 → 打印助手登录态（不落盘）。"""
    session = build_session(trust_env=trust_env)
    state = start_qr(session)
    qr_path = Path.cwd() / "qq_http_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（实验模式：仅打印凭证，不写入数据库）。")
    last_code = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, payload = poll_once(session, state)
        if code != last_code:
            print(f"  code={code}")
            last_code = code
        if code == SUCCESS:
            oauth = parse_success_url(payload)
            print(f"  openid={oauth.get('openid', '')[:20]}")
            result = exchange_helper_token(session, oauth, uin=oauth.get("uin", ""))
            print(f"  /user/login returnCode={result.get('returnCode')}")
            print(f"  {str(result)[:400]}")
            return 0
        if code in (EXPIRED, CANCELLED):
            print(f"二维码失效或被取消（code={code}），请重试。")
            return 2
        time.sleep(1)
    print("轮询超时。")
    return 3


if __name__ == "__main__":  # pragma: no cover - 手动实验入口
    raise SystemExit(run_login())
