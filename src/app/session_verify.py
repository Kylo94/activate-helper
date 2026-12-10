"""登录态验证：用只读接口探测 skey、道聚城 QC 与助手三套登录态。

三套鉴权相互独立，必须分开报结果：

- **uin/skey（QQ 登录）**：AMS 活动平台使用。探测使用
  **长期 IDE 活动桩**：``iActivityId=3_Rsi2sk`` + ``iFlowId=414203`` +
  预置 ``sIdeToken=HL2qNl``（接口注释预计 2029-03-31 才结束）。
  实测过期 skey → ``ret=101 请先登录``；业务 amesvr flow（如 321961）在同样
  过期 skey 下可能返回 ``88888`` 无法判定，故不再使用。
- **openid/access_token（QC 互联）**：道聚城 igw 使用。探测方式为余额查询（只读），
  旧仓即用该接口判断道聚城鉴权是否过期（``-990301`` 登录态无效、``-9908`` 手Q互联校验失败）。
- **helper_userId/helper_token（DNF 助手）**：用 ``/game/chatroles`` 角色查询（只读）。
  实测失效时服务端可能仍返回 ``returnCode=0``，但 ``returnMsg=登录态失效，请重新登录``，
  所以**不能只看返回码**，必须同时检查错误文案。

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

from app.activities.ide import probe_skey
from app.core.timeutil import utcnow
from app.crypto import make_djc_sign_v2
from app.http.client import HttpClient, HttpError
from app.http.tencent import (
    app_version,
    build_balance_url,
    build_djc_headers,
    calc_g_tk,
    is_valid_device_id,
    make_device_id,
)
from app.models import LoginSession

# 验证是交互式操作，超时与重试都要比活动执行更短
_CHECK_TIMEOUT = 8.0
_CHECK_RETRIES = 2

STATUS_OK = "ok"
STATUS_INVALID = "invalid"
STATUS_UNKNOWN = "unknown"

# 表示「道聚城鉴权已过期」的服务端错误码（旧仓 is_login_info_valid 判定的两个码）
_QC_INVALID_CODES = frozenset({"-990301", "-9908"})

_HELPER_CHATROLES_URL = "https://api.dnfhelper.qq.com/game/chatroles"
# 助手失效时可能 returnCode=0，只能靠文案识别（真实样本见 dnf_column_subscribe 逆向文档）
_HELPER_INVALID_WORDS = ("登录态失效", "登录已失效", "请重新登录", "token失效", "token 失效")


@dataclass
class SessionCheckResult:
    """一次登录态验证的结果。"""

    qc_status: str  # ok / invalid / unknown（未提供 QC 登录态时）
    qc_detail: str
    skey_status: str  # ok / invalid / unknown
    skey_detail: str
    device_id: str = ""
    cookie_names: list[str] | None = None
    helper_status: str = STATUS_UNKNOWN
    helper_detail: str = "未检测"

    @property
    def overall_ok(self) -> bool:
        """只要没有一侧明确失效，就不算失败（未提供的按 unknown 处理）。"""
        return STATUS_INVALID not in (
            self.qc_status,
            self.skey_status,
            self.helper_status,
        )

    def summary(self) -> str:
        """给用户看的一句话结论。"""
        return (
            f"道聚城：{self.qc_detail}；skey：{self.skey_detail}；"
            f"助手：{self.helper_detail}"
        )


def relogin_hint(result: SessionCheckResult) -> str:
    """按失效的一侧给出针对性的重登引导（含可执行命令）。

    三套鉴权互相独立，必须指向正确的操作：助手失效要重新扫码助手凭证，
    重扫 QQ 并不会刷新 helper_userId/helper_token。
    """
    skey_bad = result.skey_status == STATUS_INVALID
    qc_bad = result.qc_status == STATUS_INVALID
    helper_bad = result.helper_status == STATUS_INVALID
    parts: list[str] = []
    if skey_bad and qc_bad:
        parts.append(
            "QQ 与道聚城登录态均已失效，"
            "请依次执行 qr-login（重扫 QQ）与 qc-login（重新导入道聚城票据）"
        )
    elif skey_bad:
        parts.append(
            "QQ 登录态（skey）已失效，请执行 qr-login 重新扫码，或 import-cookie 导入新 cookie；"
            "道聚城签名还需执行 qc-login 写入道域 skey"
        )
    elif qc_bad:
        parts.append(
            "道聚城登录态（openid/access_token）已失效，请执行 qc-login 或 qc-import 重新导入"
        )
    if helper_bad:
        parts.append(
            "助手登录态（helper_userId/helper_token）已失效，"
            "请在账号页「助手凭证 → 扫码登录」重新扫码导入"
        )
    if parts:
        return "；".join(parts)
    return "登录态存在未知异常，请执行 verify 后用 qr-login / qc-login 重新导入"


def verify_login_session(
    *,
    login_session: LoginSession,
    uin: str,
    skey: str,
    djc_skey: str = "",
    openid: str,
    access_token: str,
    helper_user_id: str = "",
    helper_token: str = "",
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
            openid, access_token, djc_skey or skey, device_id, http
        )
        if on_progress:
            on_progress("正在检查 QQ 登录态（skey）…")
        skey_status, skey_detail, cookie_names = _check_skey(
            uin, skey, device_id, http
        )
        helper_status, helper_detail = STATUS_UNKNOWN, "未导入助手登录态（userId/token）"
        if helper_user_id and helper_token:
            if on_progress:
                on_progress("正在检查助手登录态…")
            helper_status, helper_detail = _check_helper(
                helper_user_id, helper_token, uin, http
            )
        if on_progress:
            on_progress("正在汇总检查结果…")
    finally:
        if owns_client:
            http.close()

    # 整体状态取更严重的一侧：invalid > ok > unknown
    statuses = (qc_status, skey_status, helper_status)
    if STATUS_INVALID in statuses:
        overall = STATUS_INVALID
    elif STATUS_OK in statuses:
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
        helper_status=helper_status,
        helper_detail=helper_detail,
    )
    login_session.device_id = device_id
    login_session.status = overall
    login_session.status_message = result.summary()
    login_session.last_check_at = utcnow()
    return result


def _check_qc(
    openid: str,
    access_token: str,
    djc_skey: str,
    device_id: str,
    http: HttpClient,
) -> tuple[str, str]:
    if not (openid and access_token):
        return STATUS_UNKNOWN, "未导入 QC 登录态（openid/access_token）"
    now_ms = int(time.time() * 1000)
    now_us = int(time.time() * 1_000_000)
    request_id = f"{device_id}-{now_us}-{random.randint(0, 999)}"
    sign = make_djc_sign_v2(openid, device_id, app_version(), now_ms)
    url = build_balance_url(
        device_id, sign, request_id, str(calc_g_tk(djc_skey)) if djc_skey else ""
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
    device_id: str,
    http: HttpClient,
) -> tuple[str, str, list[str]]:
    if not (uin and skey):
        return STATUS_UNKNOWN, "未导入 uin/skey", []

    try:
        res = probe_skey(http, uin, skey, device_id)
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）", []

    # 只读探测：使用长期 IDE 活动桩（3_Rsi2sk/414203）。
    # 不再调用 app.login.user.first 登录事件接口（可能改变服务端会话）。
    cookie_names: list[str] = []

    ret = str(res.get("ret", "")).strip()
    flow_ret = res.get("flowRet") if isinstance(res.get("flowRet"), dict) else {}
    msg = str(
        (flow_ret or {}).get("sMsg") or res.get("sMsg") or res.get("msg") or ""
    ).strip()
    if ret == "0":
        return STATUS_OK, "登录态有效（长期 IDE 探测桩已接受）", cookie_names
    if ret == "101" or "请先登录" in msg:
        return (
            STATUS_INVALID,
            f"登录态已失效（{msg or 'ret=' + ret}），请重新获取 skey",
            cookie_names,
        )
    # 探测活动本身结束/维护，不能用来判断 skey —— 归为无法判定而非失效。
    if ret in ("300", "301", "302") or "结束" in msg or "维护" in msg:
        return STATUS_UNKNOWN, f"探测活动不可用（ret={ret} {msg}），需更换探测桩", cookie_names
    return STATUS_UNKNOWN, f"无法判定（ret={ret} {msg}）".strip(), cookie_names


def _check_helper(
    user_id: str,
    token: str,
    uin: str,
    http: HttpClient,
) -> tuple[str, str]:
    """用 /game/chatroles 只读探测助手票据；返回码与错误文案都要看。"""
    from app.http.dnfhelper_api import build_common, build_headers

    data = build_common(user_id, token, uin or "0")
    data["gameId"] = "10014"
    try:
        res = http.post_form(
            _HELPER_CHATROLES_URL,
            data=data,
            headers=build_headers(user_id),
        )
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）"

    code = res.get("returnCode", res.get("result", res.get("ret", "")))
    msg = str(res.get("returnMsg") or res.get("msg") or res.get("message") or "").strip()
    payload = res.get("data")
    roles = payload.get("roles") if isinstance(payload, dict) else None

    # 真实样本：returnCode=0 但 returnMsg=登录态失效，请重新登录 → 必须判失效
    if any(word in msg for word in _HELPER_INVALID_WORDS):
        return STATUS_INVALID, f"登录态已失效：{msg}，请在账号页重新扫码助手凭证"
    if str(code) == "0" and isinstance(roles, list):
        return STATUS_OK, f"登录态有效（查询到 {len(roles)} 个角色）"
    if code and str(code) != "0":
        return STATUS_INVALID, f"登录态已失效（returnCode={code} {msg}），请重新扫码助手凭证"
    return STATUS_UNKNOWN, f"无法判定（returnCode={code} {msg}）".strip()


