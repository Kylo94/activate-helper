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

import json
import random
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass

from app.activities.ide import probe_skey
from app.core.timeutil import utcnow
from app.crypto import make_djc_sign_v2
from app.http.client import HttpClient, HttpError
from app.http.tencent import (
    app_version,
    build_balance_url,
    build_djc_headers,
    build_game_role_list_url,
    build_headers,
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
# 未登录（该渠道没有凭证）：不做网络探测，UI 显示灰色圆点
STATUS_ABSENT = "absent"

# 登录态项目与展示顺序：按「必扫 → 按需 → 派生」排列。
# 道聚城/助手覆盖活动最多且是查角/编年史的基础；QQ 主态只剩少数活动强依赖；
# START/COLG 用才登录；论坛/心悦随主态/道聚城自动补齐，放最后。
LOGIN_STATE_ORDER = ("qc", "helper", "skey", "start", "colg", "bbs", "xinyue")
LOGIN_STATE_LABELS = {
    "qc": "道聚城",
    "helper": "助手",
    "skey": "主态(可选)",
    "start": "云游戏",
    "colg": "COLG",
    "bbs": "DNF 论坛",
    "xinyue": "心悦",
}
# 三个核心登录态始终展示（未登录显示灰点）；其余为可选登录态，按账号情况动态展示
CORE_LOGIN_STATES = ("qc", "helper", "skey")
OPTIONAL_LOGIN_STATES = ("xinyue", "colg", "bbs", "start")
LOGIN_STATE_ATTRS = {
    "skey": ("skey_status", "skey_detail"),
    "qc": ("qc_status", "qc_detail"),
    "helper": ("helper_status", "helper_detail"),
    "xinyue": ("xinyue_status", "xinyue_detail"),
    "colg": ("colg_status", "colg_detail"),
    "bbs": ("bbs_status", "bbs_detail"),
    "start": ("start_status", "start_detail"),
}

_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_BBS_URL = "https://dnf.gamebbs.qq.com/"
_START_LOGIN_INVALID_CODES = frozenset({"22001"})
_START_LOGIN_INVALID_WORDS = (
    "登录失效",
    "登录态失效",
    "请先登录",
    "登录已失效",
    "token失效",
    "token 失效",
    "token已过期",
    "token 已过期",
)

# 表示「道聚城鉴权已过期」的服务端错误码（旧仓 is_login_info_valid 判定的两个码）
_QC_INVALID_CODES = frozenset({"-990301", "-9908"})

_HELPER_CHATROLES_URL = "https://api.dnfhelper.qq.com/game/chatroles"
# 助手失效时可能 returnCode=0，只能靠文案识别（真实样本见 dnf_column_subscribe 逆向文档）
_HELPER_INVALID_WORDS = ("登录态失效", "登录已失效", "请重新登录", "token失效", "token 失效")


@dataclass
class SessionCheckResult:
    """一次登录态验证的结果（按渠道分别记录，未登录渠道记为 absent）。"""

    qc_status: str  # ok / invalid / unknown / absent（未登录）
    qc_detail: str
    skey_status: str  # ok / invalid / unknown / absent
    skey_detail: str
    device_id: str = ""
    cookie_names: list[str] | None = None
    helper_status: str = STATUS_UNKNOWN
    helper_detail: str = "未检测"
    xinyue_status: str = STATUS_ABSENT
    xinyue_detail: str = "未登录（未配置心悦票据）"
    colg_status: str = STATUS_ABSENT
    colg_detail: str = "未登录（未配置COLG Cookie）"
    bbs_status: str = STATUS_ABSENT
    bbs_detail: str = "未登录（未配置DNF 论坛 Cookie）"
    start_status: str = STATUS_ABSENT
    start_detail: str = "未登录（未配置云游戏 Token）"

    def status_for(self, key: str) -> str:
        """按 ``LOGIN_STATE_ORDER`` 的 key 取状态。"""
        status_attr, _ = LOGIN_STATE_ATTRS[key]
        return str(getattr(self, status_attr, STATUS_UNKNOWN))

    def detail_for(self, key: str) -> str:
        """按 key 取该渠道的结论说明。"""
        _, detail_attr = LOGIN_STATE_ATTRS[key]
        return str(getattr(self, detail_attr, "") or "")

    def statuses(self) -> tuple[str, ...]:
        """全部登录态渠道的状态（用于整体结论与失效提示）。"""
        return tuple(self.status_for(key) for key in LOGIN_STATE_ORDER)

    @property
    def overall_ok(self) -> bool:
        """除 QQ 主态（可选）外，没有其他已登录渠道明确失效即视为正常。

        QQ 主态只在「小酱油周礼包」强制需要，其余活动都能降级到道聚城态/助手态；
        因此主态失效不再算整体异常，也不提示用户重新登录主态。
        """
        return all(
            self.status_for(key) != STATUS_INVALID
            for key in LOGIN_STATE_ORDER
            if key != "skey"
        )

    def summary(self) -> str:
        """给用户看的一句话结论。"""
        return (
            f"道聚城：{self.qc_detail}；主态：{self.skey_detail}；"
            f"助手：{self.helper_detail}"
        )


def relogin_hint(result: SessionCheckResult, *, skey_required: bool = False) -> str:
    """按失效的一侧给出针对性的重登引导（含可执行命令）。

    三套鉴权互相独立，必须指向正确的操作：助手失效要重新扫码助手凭证，
    重扫 QQ 并不会刷新 helper_userId/helper_token。

    QQ 主态（skey）是可选登录态：默认不提示重新登录主态，只有调用方明确
    需要主态（``skey_required=True``，如小酱油周礼包预检）时才给出主态重登引导。
    """
    skey_bad = result.skey_status == STATUS_INVALID
    qc_bad = result.qc_status == STATUS_INVALID
    helper_bad = result.helper_status == STATUS_INVALID
    parts: list[str] = []
    if qc_bad:
        parts.append(
            "道聚城态（openid/access_token）已失效，请执行 qc-login 或 qc-import 重新导入"
        )
    if skey_bad and skey_required:
        parts.append(
            "QQ 主态已失效（小酱油周礼包必须 QQ 主态），请执行 qr-login 重新扫码，"
            "或用 import-cookie 导入新 cookie"
        )
    if helper_bad:
        parts.append(
            "助手态（helper_userId/helper_token）已失效，"
            "请在账号页「助手凭证 → 扫码登录」重新扫码导入"
        )
    if result.status_for("xinyue") == STATUS_INVALID:
        parts.append("心悦态已失效，请在账号页重新完成心悦登录")
    if result.status_for("colg") == STATUS_INVALID:
        parts.append("COLG 论坛 Cookie 已失效，请在账号页重新浏览器登录")
    if result.status_for("bbs") == STATUS_INVALID:
        parts.append("DNF 论坛 Cookie 已失效，请在账号页重新登录论坛")
    if result.status_for("start") == STATUS_INVALID:
        parts.append("START 云游戏 Token 已失效，请在账号页重新扫码或导入 Token")
    return "；".join(parts)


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
    xy_openid: str = "",
    xy_token: str = "",
    bbs_cookie: str = "",
    colg_cookie: str = "",
    start_token: str = "",
    colg_probe: Callable[[str], tuple[bool | None, str]] | None = None,
    timeout: float = _CHECK_TIMEOUT,
    retries: int = _CHECK_RETRIES,
    http_client: HttpClient | None = None,
    on_progress: Callable[[str], None] | None = None,
    only_channels: Collection[str] | None = None,
    baseline: SessionCheckResult | None = None,
) -> SessionCheckResult:
    """验证登录态，并把结果写回 ``login_session``（调用方负责 commit）。

    传入的是已解密的明文凭证；本函数只做只读探测，不修改任何服务端状态。
    只探测**已登录过（配置了凭证）**的渠道；未登录的渠道返回 ``absent``，
    不会发网络请求（如从未登录过论坛/云游戏就无需检测）。
    ``http_client`` 仅用于测试注入；不传时自行创建短超时客户端。
    ``on_progress`` 在每一步探测前后收到简短阶段说明，供 UI 展示进度；
    回调在调用方线程执行（可能在后台线程），UI 需自行切回事件循环更新控件。

    ``only_channels`` 用于增量复检（例如刚扫码登录一个渠道）：只探测指定渠道，
    其余渠道沿用 ``baseline`` 的既有结论，避免新增一个登录态就把所有渠道重验一遍。
    不传 ``only_channels`` 时保持全量探测，行为与原来完全一致。
    """
    selected = set(LOGIN_STATE_ORDER) if only_channels is None else set(only_channels)

    def inherited(key: str) -> tuple[str, str]:
        if baseline is not None:
            return baseline.status_for(key), baseline.detail_for(key)
        return STATUS_UNKNOWN, "未检测"

    device_id = (
        login_session.device_id
        if login_session.device_id and is_valid_device_id(login_session.device_id)
        else make_device_id()
    )
    owns_client = http_client is None
    http = http_client or HttpClient(timeout=timeout, retries=retries)
    try:
        if "qc" in selected:
            if on_progress:
                on_progress("正在检查道聚城登录态…")
            qc_status, qc_detail = _check_qc(
                openid, access_token, djc_skey or skey, device_id, http
            )
        else:
            qc_status, qc_detail = inherited("qc")
        if "skey" in selected:
            if on_progress:
                on_progress("正在检查 QQ 登录态（skey）…")
            skey_status, skey_detail, cookie_names = _check_skey(uin, skey, device_id, http)
        else:
            skey_status, skey_detail = inherited("skey")
            cookie_names = list(baseline.cookie_names or []) if baseline is not None else []
        if "helper" in selected:
            helper_status, helper_detail = STATUS_UNKNOWN, "未导入助手登录态（userId/token）"
            if helper_user_id and helper_token:
                if on_progress:
                    on_progress("正在检查助手登录态…")
                helper_status, helper_detail = _check_helper(
                    helper_user_id, helper_token, uin, http
                )
        else:
            helper_status, helper_detail = inherited("helper")
        optional_selected = {"xinyue", "bbs", "colg", "start"} & selected
        has_optional = any(
            (
                "xinyue" in optional_selected and xy_openid and xy_token,
                "bbs" in optional_selected and (bbs_cookie or "").strip(),
                "colg" in optional_selected and (colg_cookie or "").strip(),
                "start" in optional_selected and (start_token or "").strip(),
            )
        )
        if has_optional and on_progress:
            on_progress("正在检查其他已登录渠道（心悦 / 论坛 / COLG / 云游戏）…")
        if "xinyue" in selected:
            xinyue_status, xinyue_detail = _check_xinyue(
                xy_openid, xy_token, openid, access_token, qc_status, qc_detail
            )
        else:
            xinyue_status, xinyue_detail = inherited("xinyue")
        if "bbs" in selected:
            bbs_status, bbs_detail = _check_forum_cookie("DNF 论坛", _BBS_URL, bbs_cookie, http)
        else:
            bbs_status, bbs_detail = inherited("bbs")
        if "colg" in selected:
            colg_status, colg_detail = _check_colg(colg_cookie, probe=colg_probe)
        else:
            colg_status, colg_detail = inherited("colg")
        if "start" in selected:
            start_status, start_detail = _check_start_token(start_token, http)
        else:
            start_status, start_detail = inherited("start")
        if on_progress:
            on_progress("正在汇总检查结果…")
    finally:
        if owns_client:
            http.close()

    # 整体状态取更严重的一侧：invalid > ok > unknown。
    # QQ 主态是可选登录态（仅小酱油周礼包强制需要），主态失效不算整体异常。
    required_statuses = (
        qc_status,
        helper_status,
        xinyue_status,
        colg_status,
        bbs_status,
        start_status,
    )
    if STATUS_INVALID in required_statuses:
        overall = STATUS_INVALID
    elif STATUS_OK in (required_statuses + (skey_status,)):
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
        xinyue_status=xinyue_status,
        xinyue_detail=xinyue_detail,
        colg_status=colg_status,
        colg_detail=colg_detail,
        bbs_status=bbs_status,
        bbs_detail=bbs_detail,
        start_status=start_status,
        start_detail=start_detail,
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
    # 探测桩（绑定手机活动）要求账号绑定大区：未绑定大区/角色的账号会返回
    # 99998「请刷新页面，先绑定大区」，但 skey 本身可能是有效的。改用 ACI
    # 角色查询接口（只读、无绑定大区前提）二次确认，避免界面永久卡「待验证」。
    if ret in ("99998", "-9998") or "绑定大区" in msg or "绑定角色" in msg:
        aci_status, aci_detail = _check_skey_via_aci(http, uin, skey, device_id)
        if aci_status != STATUS_UNKNOWN:
            return aci_status, aci_detail, cookie_names
    return STATUS_UNKNOWN, f"无法判定（ret={ret} {msg}）".strip(), cookie_names


def _check_skey_via_aci(
    http: HttpClient,
    uin: str,
    skey: str,
    device_id: str,
) -> tuple[str, str]:
    """用 ACI 角色查询接口确认 skey 是否有效（只读；不要求账号已绑定大区）。

    固定查询「广东 / 广东一区」：有效 skey 返回 retCode=0（无角色也是成功），
    无效 skey 返回 retCode=-1001/「查询失败或未登录」。响应正文是 GBK，
    需显式按 GBK 解码才能识别「未登录」等中文文案。
    """
    from app.services.role_scanner import _parse_js_object

    callback = f"cb{int(time.time() * 1000)}{random.randint(0, 9999)}"
    url = build_game_role_list_url(
        area_id="21",
        area_name="广东",
        service_id="1",
        service_name="广东一区",
        callback=callback,
    )
    try:
        text = http.get_text(
            url,
            headers=build_headers(uin, skey, device_id),
            encoding="gbk",
        )
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（ACI 角色查询网络异常：{exc}）"
    obj = _parse_js_object(text)
    if not obj:
        return STATUS_UNKNOWN, "无法判定（ACI 角色查询响应无法解析）"
    ret_code = str(obj.get("retCode", "")).strip()
    msg = str(obj.get("msg") or "").strip()
    if ret_code == "0":
        return STATUS_OK, "登录态有效（ACI 角色查询通过）"
    if ret_code in ("-1001", "-1019") and ("未登录" in msg or "登录" in msg):
        return (
            STATUS_INVALID,
            "登录态已失效（ACI 角色查询未登录），请重新获取 skey",
        )
    return STATUS_UNKNOWN, f"无法判定（ACI 角色查询 retCode={ret_code} {msg}）".strip()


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




def _check_xinyue(
    xy_openid: str,
    xy_token: str,
    openid: str,
    access_token: str,
    qc_status: str,
    qc_detail: str,
) -> tuple[str, str]:
    """心悦票据只读结论：未登录不探测；与道聚城共用票据时直接复用 QC 结论。"""
    if not (xy_openid and xy_token):
        return STATUS_ABSENT, "未登录（未配置心悦票据）"
    if openid and access_token and xy_openid == openid and xy_token == access_token:
        if qc_status == STATUS_OK:
            return STATUS_OK, "登录态有效（与道聚城共用票据）"
        if qc_status == STATUS_INVALID:
            return STATUS_INVALID, f"登录态已失效（与道聚城共用票据）：{qc_detail}"
        return STATUS_UNKNOWN, "与道聚城共用票据，但道聚城登录态尚未确认"
    return STATUS_UNKNOWN, "已配置独立心悦票据，暂无法只读校验"


def _check_forum_cookie(
    label: str,
    url: str,
    cookie: str,
    http: HttpClient,
) -> tuple[str, str]:
    """DNF 论坛 Cookie 只读探测：未登录不探测；访问首页看登录/退出标记。"""
    raw = (cookie or "").strip()
    if not raw:
        return STATUS_ABSENT, f"未登录（未配置{label} Cookie）"
    try:
        html = http.get_text(url, cookies=raw, headers={"User-Agent": _DESKTOP_UA})
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）"
    text = (html or "").lower()
    if "action=logout" in text:
        return STATUS_OK, f"登录态有效（{label}已登录）"
    if "action=login" in text:
        return STATUS_INVALID, f"登录态已失效（{label}要求重新登录）"
    return STATUS_UNKNOWN, f"无法判定（{label}页面未包含登录标记）"


def _check_colg(
    cookie: str,
    *,
    probe: Callable[[str], tuple[bool | None, str]] | None = None,
) -> tuple[str, str]:
    """COLG Cookie 只读探测：站点有 EdgeOne 风控，纯 HTTP 必得 567，改用无头浏览器。"""
    raw = (cookie or "").strip()
    if not raw:
        return STATUS_ABSENT, "未登录（未配置COLG Cookie）"
    if probe is None:
        from app.sessions.colg_probe import probe_colg_cookie

        probe = probe_colg_cookie
    try:
        logged_in, reason = probe(raw)
    except Exception as exc:  # noqa: BLE001 - 探测异常只影响这一渠道
        return STATUS_UNKNOWN, f"无法判定（COLG 探测异常：{type(exc).__name__}）"
    if logged_in is True:
        return STATUS_OK, "登录态有效（COLG 已登录）"
    if logged_in is False:
        return (
            STATUS_INVALID,
            reason or "登录态已失效（COLG 未登录或 Cookie 已过期），请重新浏览器登录",
        )
    return STATUS_UNKNOWN, reason or "无法判定（COLG 暂时无法校验）"


def _start_response_code_message(response: dict[str, object]) -> tuple[str, str]:
    """从 START/AMS 响应里取出业务 code 与文案（兼容 data / jData 嵌套 JSON）。"""
    code: object = None
    message = ""

    def unwrap(value: object) -> dict[str, object]:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                return {}
        return value if isinstance(value, dict) else {}

    data = unwrap(response.get("data"))
    jdata = unwrap(data.get("jData"))
    for source in (jdata, data, response):
        if code is None and source.get("code") is not None:
            code = source.get("code")
        if not message:
            message = str(
                source.get("sMsg") or source.get("message") or source.get("msg") or ""
            ).strip()
    return ("" if code is None else str(code)), message


def _check_start_token(start_token: str, http: HttpClient) -> tuple[str, str]:
    """START 云游戏 Token 只读探测：未登录不探测；调用只读状态查询 flow 判鉴权。"""
    raw = (start_token or "").strip()
    if not raw:
        return STATUS_ABSENT, "未登录（未配置云游戏 Token）"
    from app.activities.start_common import (
        ACT_CLIENT_TYPE,
        MY_BASE_URL,
        PAAS_FLOW_PATH,
        QUERY_STATUS_ACTIVITY_ID,
        QUERY_STATUS_FLOW_ID,
        parse_start_token,
    )

    token = parse_start_token(raw) or raw
    try:
        response = http.post_json(
            f"{MY_BASE_URL}{PAAS_FLOW_PATH}",
            json={
                "activity_id": QUERY_STATUS_ACTIVITY_ID,
                "flow_id": QUERY_STATUS_FLOW_ID,
                "start_token": token,
                "ext_data": {},
            },
            params={"act_client_type": ACT_CLIENT_TYPE, "act_adtag": ""},
            headers={"Content-Type": "application/json", "start_token": token},
        )
    except HttpError as exc:
        return STATUS_UNKNOWN, f"无法判定（网络异常：{exc}）"
    code, message = _start_response_code_message(response if isinstance(response, dict) else {})
    if code == "0":
        return STATUS_OK, "登录态有效（START 网关已接受 Token）"
    combined = f"{code} {message}".strip()
    if code in _START_LOGIN_INVALID_CODES or any(
        word in message for word in _START_LOGIN_INVALID_WORDS
    ):
        return STATUS_INVALID, f"登录态已失效（{combined}），请重新扫码或导入 Token"
    return STATUS_UNKNOWN, f"无法判定（{combined or '无返回'}）".strip()
