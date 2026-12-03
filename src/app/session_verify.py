"""登录态验证：用只读接口探测 skey 与道聚城 QC 登录态是否仍被服务端接受。

两套鉴权相互独立，必须分开报结果：

- **uin/skey（QQ 登录）**：AMS 活动平台使用。探测方式为 amesvr 的只读 flow
  （``iActivityId=11117`` + ``iFlowId=321961``）：实测有效 skey → ``ret=0``，
  无效 skey → ``ret=101 请先登录``。**必须带 iFlowId**，否则服务端返回
  ``ret=3 error actid or flowid``。
- **openid/access_token（QC 互联）**：道聚城 igw 使用。探测方式为余额查询（只读），
  旧仓即用该接口判断道聚城鉴权是否过期（``-990301`` 登录态无效、``-9908`` 手Q互联校验失败）。

## 已知边界（不要把本模块的结论过度解读）

**余额查询能通过，不代表依赖 QC 登录态的活动也能跑通。** 线上实测（2026-09，同一份
openid/access_token、同一设备指纹）：

======================  ====================================================
接口                     结果
======================  ====================================================
``app.bean.balance``     ``ret=0 ok``
``app.reward.sign.rule`` ``-5315 很抱歉，您还没有登录``
``amesvr`` 签到 11117    ``88888 您的登录信息已失效…重新登录qq账号``
``app.login.user.first`` ``-50930``（旧仓从不检查该步返回值，非鉴权信号）
======================  ====================================================

即：QC 凭证对 igw 的基础查询有效，但**道聚城 App 侧的登录会话**需要真实的 App 登录
（服务端文案明确要求「在 app 内点击全局设置-退出当前账号，并重新登录」）。
因此返回 ``ok`` 只说明「凭证格式与基础鉴权没问题」，不能保证活动可执行。
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.core.timeutil import utcnow
from app.crypto import make_djc_sign_v2
from app.http.client import HttpClient, HttpError
from app.http.tencent import (
    DJC_IGW_BASE,
    app_version,
    build_ams_probe_url,
    build_balance_url,
    build_djc_headers,
    build_headers,
    calc_g_tk,
    is_valid_device_id,
    make_device_id,
    os_version,
    s_version_name,
)
from app.models import LoginSession

# 探测用：AMS 活动 11117（道聚城）的「查询本月签到」flow。
# 实测：真实 skey 返回 ret=0/sMsg=MODULE OK；无效 skey 返回 ret=101/请先登录。
# 注意必须带 iFlowId，否则服务端返回 ret=3 error actid or flowid。
_PROBE_ACTIVITY_ID = "11117"
_PROBE_FLOW_ID = "321961"
# 签到序列的第一步（登录事件上报）；用它顺便看服务端是否下发额外 cookie
_LOGIN_EVENT_SERVICE = "app.login.user.first"
# 验证是交互式操作，超时与重试都要比活动执行更短
_CHECK_TIMEOUT = 8.0
_CHECK_RETRIES = 2

STATUS_OK = "ok"
STATUS_INVALID = "invalid"
STATUS_UNKNOWN = "unknown"

# 表示「道聚城鉴权已过期」的服务端错误码（旧仓 is_login_info_valid 判定的两个码）
_QC_INVALID_CODES = frozenset({"-990301", "-9908"})


@dataclass
class SessionCheckResult:
    """一次登录态验证的结果。"""

    qc_status: str  # ok / invalid / unknown（未提供 QC 登录态时）
    qc_detail: str
    skey_status: str  # ok / invalid / unknown
    skey_detail: str
    device_id: str = ""
    cookie_names: list[str] | None = None

    @property
    def overall_ok(self) -> bool:
        """只要没有一侧明确失效，就不算失败（未提供的按 unknown 处理）。"""
        return STATUS_INVALID not in (self.qc_status, self.skey_status)

    def summary(self) -> str:
        """给用户看的一句话结论。"""
        return f"道聚城：{self.qc_detail}；skey：{self.skey_detail}"


def relogin_hint(result: SessionCheckResult) -> str:
    """按失效的一侧给出针对性的重登引导（含可执行命令）。

    两套鉴权互相独立，必须指向正确的操作，否则用户重新扫码 QQ 后 QC 仍然失效。
    """
    skey_bad = result.skey_status == STATUS_INVALID
    qc_bad = result.qc_status == STATUS_INVALID
    if skey_bad and qc_bad:
        return (
            "QQ 与道聚城登录态均已失效，"
            "请依次执行 qr-login（重扫 QQ）与 qc-login（重新导入道聚城票据）"
        )
    if skey_bad:
        return (
            "QQ 登录态（skey）已失效，请执行 qr-login 重新扫码，或 import-cookie 导入新 cookie；"
            "道聚城签名还需执行 qc-login 写入道域 skey"
        )
    if qc_bad:
        return "道聚城登录态（openid/access_token）已失效，请执行 qc-login 或 qc-import 重新导入"
    return "登录态存在未知异常，请执行 verify 后用 qr-login / qc-login 重新导入"


def verify_login_session(
    *,
    login_session: LoginSession,
    uin: str,
    skey: str,
    openid: str,
    access_token: str,
    timeout: float = _CHECK_TIMEOUT,
    retries: int = _CHECK_RETRIES,
    http_client: HttpClient | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> SessionCheckResult:
    """验证登录态，并把结果写回 ``login_session``（调用方负责 commit）。

    传入的是已解密的明文凭证；本函数只做只读探测，不修改任何服务端状态。
    ``http_client`` 仅用于测试注入；不传时自行创建短超时客户端。
    ``on_progress`` 在每一步探测前后收到简短阶段说明，供 UI 展示进度；
    回调在调用方线程执行（可能在后台线程），UI 需自行切回事件循环更新控件。
    """
    device_id = (
        login_session.device_id
        if login_session.device_id and is_valid_device_id(login_session.device_id)
        else make_device_id()
    )
    owns_client = http_client is None
    http = http_client or HttpClient(timeout=timeout, retries=retries)
    try:
        if on_progress:
            on_progress("正在检查道聚城登录态…")
        qc_status, qc_detail = _check_qc(
            openid, access_token, uin, skey, device_id, http
        )
        if on_progress:
            on_progress("正在检查 QQ 登录态（skey）…")
        skey_status, skey_detail, cookie_names = _check_skey(
            uin, skey, openid, device_id, http
        )
        if on_progress:
            on_progress("正在汇总检查结果…")
    finally:
        if owns_client:
            http.close()

    # 整体状态取更严重的一侧：invalid > ok > unknown
    if STATUS_INVALID in (qc_status, skey_status):
        overall = STATUS_INVALID
    elif STATUS_OK in (qc_status, skey_status):
        overall = STATUS_OK
    else:
        overall = STATUS_UNKNOWN

    result = SessionCheckResult(
        qc_status=qc_status,
        qc_detail=qc_detail,
        skey_status=skey_status,
        skey_detail=skey_detail,
        device_id=device_id,
        cookie_names=cookie_names,
    )
    login_session.device_id = device_id
    login_session.status = overall
    login_session.status_message = result.summary()
    login_session.last_check_at = utcnow()
    return result


def _check_qc(
    openid: str,
    access_token: str,
    uin: str,
    skey: str,
    device_id: str,
    http: HttpClient,
) -> tuple[str, str]:
    del uin
    if not (openid and access_token):
        return STATUS_UNKNOWN, "未导入 QC 登录态（openid/access_token）"
    now_ms = int(time.time() * 1000)
    now_us = int(time.time() * 1_000_000)
    request_id = f"{device_id}-{now_us}-{random.randint(0, 999)}"
    sign = make_djc_sign_v2(openid, device_id, app_version(), now_ms)
    url = build_balance_url(
        device_id, sign, request_id, str(calc_g_tk(skey)) if skey else ""
    )
    headers = build_djc_headers(openid, access_token, device_id)
    try:
        res = http.get_json(url, headers=headers)
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）"

    ret = str(res.get("ret", ""))
    msg = str(res.get("msg") or res.get("message") or "").strip()
    if ret == "0":
        return STATUS_OK, "登录态有效（余额查询成功）"
    if ret in _QC_INVALID_CODES:
        return STATUS_INVALID, f"登录态已失效：{msg or ret}，请重新登录道聚城后更新"
    return STATUS_UNKNOWN, f"未通过（ret={ret} {msg}）".strip()


def _check_skey(
    uin: str,
    skey: str,
    openid: str,
    device_id: str,
    http: HttpClient,
) -> tuple[str, str, list[str]]:
    if not (uin and skey):
        return STATUS_UNKNOWN, "未导入 uin/skey", []

    url = build_ams_probe_url(_PROBE_ACTIVITY_ID, _PROBE_FLOW_ID, device_id)
    body = {
        "iFlowId": _PROBE_FLOW_ID,
        "iActivityId": _PROBE_ACTIVITY_ID,
        "sServiceType": "dj",
        "sServiceDepartment": "djc",
        "g_tk": str(calc_g_tk(skey)),
        "sDeviceID": device_id,
        "osVersion": os_version(),
        "sVersionName": s_version_name(),
        "appSource": "android",
    }
    headers = build_headers(uin, skey, device_id)
    try:
        res = http.post_form(url, body, headers=headers)
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）", []

    # 顺便执行签到序列第一步：既验证链路，也能看到服务端下发了哪些 cookie
    cookie_names: list[str] = []
    try:
        http.get_json(_build_login_event_url(uin, device_id, openid), headers=headers)
        cookie_names = http.cookie_names()
    except HttpError:
        pass  # 登录事件仅作诊断，不影响 skey 判定

    ret = str(res.get("ret", "")).strip()
    flow_ret = res.get("flowRet") if isinstance(res.get("flowRet"), dict) else {}
    msg = str(
        (flow_ret or {}).get("sMsg") or res.get("sMsg") or res.get("msg") or ""
    ).strip()
    if ret == "0":
        return STATUS_OK, "登录态有效（AMS 已接受）", cookie_names
    if ret == "101" or "请先登录" in msg:
        return (
            STATUS_INVALID,
            f"登录态已失效（{msg or 'ret=' + ret}），请重新获取 skey",
            cookie_names,
        )
    return STATUS_UNKNOWN, f"无法判定（ret={ret} {msg}）".strip(), cookie_names


def _build_login_event_url(uin: str, device_id: str, openid: str) -> str:
    """签到序列第一步的用户事件上报 URL（新版 IGW 格式）。"""
    del uin
    now_ms = int(time.time() * 1000)
    now_us = int(time.time() * 1_000_000)
    request_id = f"{device_id}-{now_us}-{random.randint(0, 999)}"
    sign = make_djc_sign_v2(openid, device_id, app_version(), now_ms)
    return (
        f"{DJC_IGW_BASE}?_service={_LOGIN_EVENT_SERVICE}&appVersion={app_version()}"
        f"&sDeviceID={device_id}&sDjcSign={sign}&osVersion={os_version()}&ch=10000"
        f"&sVersionName={s_version_name()}&appSource=android&djcRequestId={request_id}"
    )
