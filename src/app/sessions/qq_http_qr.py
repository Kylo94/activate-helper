"""DNF 助手凭证主用登录：QQ 扫码走纯 HTTP，不依赖浏览器内核。

链路：m_authorize → xlogin → ptqrshow → ptqrlogin → /user/login → /game/chatroles。

前四步拿到 QQ OAuth 的 openid/access_token，`/user/login` 换成助手的
userId/token，`/game/chatroles` 取主角色补齐 ``helper_roleId``（= uniqueRoleId），
三者合起来就是编年史需要的凭证三件套。

无浏览器内核依赖，宿主机与容器都可用；二维码在 UI 里投屏，手机 QQ 扫码即可。
协议参数（appid / sign）与 App 版本绑定，换版后需重新核对；保留网页回填作为降级。
代码按协议事实独立重写，未复制任何 GPL 项目源码。

手动验证入口（仅打印，不落库）::

    uv run python -m app.sessions.qq_http_qr

"""

from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from app.http.tencent import qq_plain
from app.sessions.dnfhelper_crypto import encrypt_text, parse_response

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

# 写入凭证的键名（与 helper_link / helper_cdp 保持一致）
CREDENTIAL_USER_ID = "helper_userId"
CREDENTIAL_TOKEN = "helper_token"
CREDENTIAL_ROLE_ID = "helper_roleId"


@dataclass(frozen=True)
class QrState:
    """一次扫码会话所需的最小状态。"""

    qrsig: str
    ptqrtoken: int
    openlogin_data: str
    png: bytes = field(repr=False)
    cookies: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HelperTickets:
    """扫码拿到的助手凭证三件套 + 账号一致性校验用的 QQ 号。

    ``oauth`` 保存同一扫码得到的助手 QQ Connect ``openid/access_token``，
    持久化到账号的 ``helper_openid/helper_access_token/helper_appid`` 专用键，
    仅用于助手票据静默续期；不会写入通用 ``openid/access_token``（那是
    道聚城/官网的 QC 登录态，AppID 不同，混用会互相覆盖）。回调带
    ``expires_in`` 时另存换算后的绝对过期时间 ``expires_at``（epoch 秒）。
    """

    credentials: dict[str, str]
    uin: str
    nickname: str
    oauth: dict[str, str] = field(default_factory=dict)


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


def brief_text(text: Any, limit: int = 140) -> str:
    """把响应/异常文本压成单行片段，用于错误提示。"""
    value = "" if text is None else str(text)
    return value.strip().replace("\n", " ")[:limit]


def qr_state_error(code: str, payload: str = "") -> QrLoginError:
    """未知扫码状态：带状态码与响应片段立即报错，不再空等到超时。"""
    return QrLoginError(f"扫码状态异常（{code}）：{brief_text(payload)}")


def _expires_at_from_expires_in(expires_in: str, *, now: float | None = None) -> str:
    """把 OAuth 回调的 ``expires_in``（秒）换算成绝对过期时间戳；无效时返回空串。"""
    value = str(expires_in or "").strip()
    if not value.isdigit():
        return ""
    seconds = int(value)
    if seconds <= 0:
        return ""
    return str(int((time.time() if now is None else now) + seconds))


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
        "expires_in",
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


def describe_helper_result(result: dict[str, Any]) -> str:
    """把助手接口响应压成一行诊断摘要，附在报错后便于定位。

    只摘返回码、提示语与非对象 data 的摘要，不回显完整响应体或凭证。
    """
    parts = [f"returnCode={result.get('returnCode', '?')}"]
    message = str(result.get("returnMsg") or "").strip()
    if message:
        parts.append(f"returnMsg={brief_text(message, 80)}")
    data = result.get("data")
    if data is not None and not isinstance(data, dict):
        parts.append(f"data={brief_text(data, 80)}")
    raw = str(result.get("_raw") or "").strip()
    if raw:
        parts.append(f"响应片段={brief_text(raw, 80)}")
    return "；".join(parts)


def _native_headers(user_id: str) -> dict[str, str]:
    """助手原生接口请求头；gh-header 格式为 2-1-1006-版本码-用户ID。"""
    return {
        "host": "api.dnfhelper.qq.com",
        "x-online-host": "api.dnfhelper.qq.com",
        "accept-encrypt": "",
        "content-encrypt": "",
        "gh-header": f"2-1-1006-2104130004-{user_id}",
        "user-agent": NATIVE_UA,
        "content-type": "application/x-www-form-urlencoded",
        "accept-encoding": "gzip",
    }


def exchange_helper_token(
    session: requests.Session,
    oauth: dict[str, str],
    *,
    uin: str = "",
    now_ms: int = 0,
) -> dict[str, Any]:
    """用 QQ OAuth 凭证换助手 userId/token。

    2026-12 起该接口要求请求体 XXTEA 加密、响应密文返回；明文请求仍返回
    ``returnCode=0`` 但 ``data=[]``，看起来像「响应缺少 data」。
    """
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
    body = encrypt_text(urllib.parse.urlencode(params))
    response = session.post(
        f"{HELPER_BASE}/user/login",
        data=body,
        headers=_native_headers(""),
        timeout=20,
    )
    parsed = parse_response(response.content)
    if parsed is not None:
        return parsed
    return _json_object(response.content)


def fetch_chat_roles(
    session: requests.Session,
    user_id: str,
    token: str,
    uin: str,
    *,
    now_ms: int = 0,
) -> list[dict[str, Any]]:
    """取当前 QQ 绑定的游戏角色列表（gameId=10014 端游）。"""
    params = build_device_params(uin=uin, now_ms=now_ms)
    params.update({"userId": user_id, "token": token, "gameId": "10014"})
    response = session.post(
        f"{HELPER_BASE}/game/chatroles",
        data=params,
        headers=_native_headers(user_id),
        timeout=20,
    )
    result = _json_object(response.content)
    data = result.get("data")
    if not isinstance(data, dict):
        return []
    roles = data.get("roles")
    return [role for role in roles if isinstance(role, dict)] if isinstance(roles, list) else []


def pick_main_role(roles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """选主角色；没有标记主角色时退回第一个。"""
    return next((role for role in roles if role.get("isMainRole")), roles[0] if roles else None)


def check_uin_matches(tickets: HelperTickets, expected_uin: str) -> None:
    """校验票据属于目标账号，防止多账号串号。"""
    if not expected_uin or not tickets.uin:
        return
    if qq_plain(tickets.uin) != qq_plain(expected_uin):
        raise QrLoginError(
            f"扫码登录的是 QQ {tickets.uin}，与当前账号的 {expected_uin} 不一致，"
            "请切换到对应账号后重新扫码"
        )


def collect_helper_tickets(
    session: requests.Session,
    state: QrState,
    *,
    expected_uin: str = "",
    timeout: float = 180,
    on_progress: Callable[[str], None] | None = None,
    is_stopped: Callable[[], bool] | None = None,
) -> HelperTickets:
    """轮询扫码 → 换助手票据 → 补主角色，返回可直接写入的三件套。"""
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
            result = exchange_helper_token(session, oauth, uin=oauth.get("uin", ""))
            if result.get("returnCode") != 0:
                raise QrLoginError(
                    f"助手登录失败：returnCode={result.get('returnCode')} "
                    f"{result.get('returnMsg', '')}"
                )
            data = result.get("data")
            if not isinstance(data, dict):
                raise QrLoginError(
                    f"助手登录响应缺少 data（{describe_helper_result(result)}）"
                )
            user_id = str(data.get("userId") or "")
            token = str(data.get("token") or "")
            uin = str(data.get("uin") or oauth.get("uin") or "")
            if not user_id or not token:
                raise QrLoginError(
                    f"助手登录响应缺少 userId/token（{describe_helper_result(result)}）"
                )

            if on_progress:
                on_progress("正在读取游戏角色…")
            roles = fetch_chat_roles(session, user_id, token, uin)
            role = pick_main_role(roles)
            role_id = str((role or {}).get("roleId") or "")
            if not role_id:
                raise QrLoginError(
                    "未获取到绑定角色（helper_roleId）。请在助手 App 里确认已绑定 DNF 角色，"
                    "或改用「其他登录 / 导入方式 → 助手链接」回填"
                )
            saved_oauth = {
                "openid": oauth["openid"],
                "access_token": oauth["access_token"],
                "appid": oauth.get("appid") or PT_3RD_AID,
            }
            expires_at = _expires_at_from_expires_in(oauth.get("expires_in", ""))
            if expires_at:
                saved_oauth["expires_at"] = expires_at
            tickets = HelperTickets(
                credentials={
                    CREDENTIAL_USER_ID: user_id,
                    CREDENTIAL_TOKEN: token,
                    CREDENTIAL_ROLE_ID: role_id,
                },
                uin=uin,
                nickname=str(data.get("userName") or ""),
                oauth=saved_oauth,
            )
            check_uin_matches(tickets, expected_uin)
            return tickets
        if code in (EXPIRED, CANCELLED):
            raise QrLoginError("二维码已失效或被取消，请重新打开")
        if code not in (WAITING, SCANNED):
            raise qr_state_error(code, payload)
        time.sleep(1)
    raise QrLoginError("扫码超时，请重新打开")


def run_login(timeout: int = 180, *, trust_env: bool = False) -> int:
    """手动验证入口：出二维码 → 轮询扫码 → 打印三件套（不落库）。"""
    session = build_session(trust_env=trust_env)
    state = start_qr(session)
    qr_path = Path.cwd() / "qq_http_qr.png"
    qr_path.write_bytes(state.png)
    print(f"二维码已保存：{qr_path}")
    print("请用手机 QQ 扫码确认（手动验证：仅打印凭证，不写入数据库）。")
    try:
        tickets = collect_helper_tickets(
            session, state, timeout=timeout, on_progress=lambda msg: print(f"  {msg}")
        )
    except QrLoginError as exc:
        print(f"失败：{exc}")
        return 2
    print("登录成功：")
    for key, value in tickets.credentials.items():
        print(f"  {key} = {value[:24]}")
    print(f"  QQ = {tickets.uin}  昵称 = {tickets.nickname}")
    return 0


if __name__ == "__main__":  # pragma: no cover - 手动验证入口
    raise SystemExit(run_login())
