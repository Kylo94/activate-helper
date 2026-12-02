"""Lv2 代表活动：道聚城每日签到（sDjcSign 签名体系）。

旧代码 djc_helper.djc_sign_in 的从 0 重构实现。
依赖：QC 登录态（openid/access_token，来自道具城网页 Cookie）+ skey（用于派生 g_tk）。
每次执行：上报 app 登录事件 → 每日签到 → 领取签到聚豆 → 查询本月已签天数 →
按档领取累计签到奖励（服务器在档位不足时提示「签到次数不够」）。
"""

import time
from collections.abc import Callable
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.core.timeutil import local_month
from app.crypto import make_djc_sign
from app.http.client import HttpError
from app.http.tencent import build_djc_headers, calc_g_tk, qq_number

ACTIVITY_ID = "11117"
# 与旧仓 const.py 一致：appVersion=149、sVersionName=v4.7.3.0。
# 该值会进入 sDjcSign 的 AES 明文（{qq}+{device}+{ts}+{appVersion}）参与签名，
# 若写成其它值服务端验签不通过，只会返回「系统繁忙,请稍后再试」之类的泛化错误。
_APP_VERSION = "149"
_S_VERSION_NAME = "v4.7.3.0"

_SIGN_URL = (
    "https://comm.ams.game.qq.com/ams/ame/amesvr?ameVersion=0.3&appVersion={app_version}"
    "&&sDeviceID={device_id}&sServiceType=dj&iActivityId=11117&sServiceDepartment=djc"
    "&set_info=newterminals&&weexVersion=0.9.4&platform=android&deviceModel=MIX%202"
    "&&appSource=android&ch=10000&osVersion=Android-28&sVersionName={s_version_name}"
)
_LOGIN_EVENT_URL = (
    "https://djcapp.game.qq.com/daoju/igw/main/?_service=app.login.user.first"
    "&appVersion={app_version}&&sDeviceID={device_id}&sDjcSign={s_djc_sign}"
    "&osVersion=Android-28&ch=10000&sVersionName={s_version_name}&appSource=android"
)

# flows（amesvr iFlowId）
_FLOW_SIGN = "96939"  # 每日签到
_FLOW_POINT = "324410"  # 领取签到赠送聚豆
_FLOW_MONTH_QUERY = "321961"  # 查询本月已签天数

# 累计签到奖励（从低到高；服务器在档位不足时提示「签到次数不够」）
_CUMULATIVE_AWARDS: list[tuple[str, str]] = [
    ("累计 3 天领取 5 聚豆", "322021"),
    ("累计 7 天领取 15 聚豆", "322036"),
    ("累计 10 天领取 20 聚豆", "322037"),
    ("累计 15 天领取 25 聚豆", "322038"),
    ("累计 20 天领取 30 聚豆", "322039"),
    ("累计 25 天领取 50 聚豆", "322040"),
    ("累计整月（全勤）", "881740"),
]

# 腾讯服务端常用语义关键词（用于把“已达成”从失败中区分出来）
_ALREADY_KEYWORDS = ("已领取", "领取过", "已签到", "重复", "已达", "上限")
# 「登录信息已失效/请重新登录」是道聚城 QC 登录态过期的专属文案，命中即需重新导入
_LOGIN_KEYWORDS = (
    "登录信息已失效",
    "请重新登录",
    "重新登录qq",
    "登录态无效",
    "手Q互联登录态校验失败",
    "登录",
    "过期",
    "失效",
    "无效",
)
_RISK_KEYWORDS = ("访问人数过多", "频繁")
# 服务端繁忙/网关限流的泛化文案，短暂等待后可重试
_BUSY_KEYWORDS = ("系统繁忙", "请稍后再试", "访问人数过多", "繁忙")


def _is_ok(res: dict[str, Any]) -> bool:
    """腾讯接口通用成功判定：ret/iRet/code/ecode==0 或 status in {0,1,200}。"""
    for key in ("ret", "iRet", "code", "ecode"):
        if key in res:
            try:
                return int(res[key]) == 0
            except (TypeError, ValueError):
                return False
    if "status" in res:
        val = res["status"]
        if isinstance(val, str) and not val.isdigit():
            return False
        try:
            return int(val) in (0, 1, 200)
        except (TypeError, ValueError):
            return False
    return False


def _message_of(res: dict[str, Any]) -> str:
    """提取用户可读的失败原因。

    优先级很重要：``modRet.sMsg`` 是业务层的真实原因，而 ``flowRet.sMsg`` 在登录态
    失效等场景只会返回泛化的「系统繁忙,请稍后再试」（ret=88888），照它展示会把
    可行动的错误盖成无意义的提示。
    """
    for container in ("modRet", "flowRet"):
        block = res.get(container)
        if isinstance(block, dict):
            msg = block.get("sMsg") or block.get("msg")
            if msg:
                return str(msg)
    return str(
        res.get("sMsg")
        or res.get("msg")
        or res.get("message")
        or f"未知响应 {str(res)[:200]}"
    )


def _classify_error(res: dict[str, Any]) -> ErrorKind:
    msg = _message_of(res)
    if any(k in msg for k in _LOGIN_KEYWORDS):
        return ErrorKind.LOGIN_INVALID
    if any(k in msg for k in _RISK_KEYWORDS):
        return ErrorKind.RISK_CONTROL
    return ErrorKind.SERVER


def _post_with_busy_retry(
    post_fn: Callable[[], dict[str, Any]],
    *,
    max_attempts: int = 3,
    wait_seconds: float = 2.0,
) -> dict[str, Any]:
    """执行 amesvr 请求；命中「系统繁忙/稍后再试」类泛化文案时短暂等待后重试，其余响应原样返回。"""
    for attempt in range(1, max_attempts + 1):
        res = post_fn()
        if _is_ok(res) or attempt == max_attempts:
            return res
        if any(k in _message_of(res) for k in _BUSY_KEYWORDS):
            time.sleep(wait_seconds)
            continue
        return res
    return post_fn()  # pragma: no cover - 不可达，仅满足类型检查


@register
class DjcDailySignActivity(Activity):
    code = "djc_daily_sign"
    name = "道聚城每日签到"
    description = "每日签到领取聚豆与累计签到奖励（需道聚城 openid/access_token 登录态）"
    # 2026-09 实测：服务端已不接受 QQ 互联 OAuth（openid/access_token）路径的登录态。
    # 同一份凭证下，igw 基础接口（app.bean.balance）返回 ret=0，但签到链路被拒：
    #   app.reward.sign.rule → -5315「很抱歉，您还没有登录」
    #   amesvr 签到 11117    → 88888「您的登录信息已失效，请在 app 内重新登录」
    # 手工复制网页 cookie、浏览器扫码登录（Playwright）、浏览器真实 UA 三种方式均已验证失败，
    # 故非签名/设备指纹/UA/参数问题，而是服务端要求真正的 App 登录会话。
    # 恢复条件：若将来该活动重新接受网页登录态，清空下面的字段即可（代码保持完整）。
    unavailable_reason = (
        "服务端已要求道聚城 App 内登录态，网页/扫码获取的 QC 凭证被签到接口拒绝"
        "（-5315 / 88888）。已实测手工导入与扫码登录均无法通过。"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        if not ctx.openid or not ctx.access_token:
            return ActivityResult(
                False,
                "道聚城每日签到需要 QC 登录态（openid/access_token）。"
                "请登录道具城网页后复制 Cookie 中的 openid/access_token，"
                "在账号「更新登录态」中补充。",
                category=ErrorKind.NOT_ELIGIBLE.value,
            )
        if not ctx.skey:
            return ActivityResult(
                False,
                "缺少 skey 登录态（用于派生 g_tk），请在「更新登录态」中补充。",
                category=ErrorKind.NOT_ELIGIBLE.value,
            )

        device_id = ctx.device_id
        qq = qq_number(ctx.uin)
        # 按业务时区取年月：签到是「自然月」语义，用 UTC 会在月初/月末错月
        month = local_month(ctx.timezone)
        g_tk = calc_g_tk(ctx.skey)
        headers = build_djc_headers(ctx.openid, ctx.access_token, device_id)
        sign_url = _SIGN_URL.format(
            app_version=_APP_VERSION,
            device_id=device_id,
            s_version_name=_S_VERSION_NAME,
        )
        login_url = _LOGIN_EVENT_URL.format(
            app_version=_APP_VERSION,
            device_id=device_id,
            s_version_name=_S_VERSION_NAME,
            s_djc_sign=make_djc_sign(qq, device_id, _APP_VERSION),
        )

        def sign_body(flow_id: str) -> dict[str, str]:
            return {
                "appVersion": _APP_VERSION,
                "g_tk": str(g_tk),
                "iFlowId": flow_id,
                "month": month,
                "sDeviceID": device_id,
                "sDjcSign": make_djc_sign(qq, device_id, _APP_VERSION),
                "sign_version": "1.0",
                "ch": "10000",
                "iActivityId": ACTIVITY_ID,
                "osVersion": "Android-28",
                "sVersionName": _S_VERSION_NAME,
                "sServiceDepartment": "djc",
                "sServiceType": "dj",
                "appSource": "android",
            }

        def do_flow(
            flow_id: str, label: str, *, skip_keyword: str = ""
        ) -> tuple[bool, str]:
            """执行签到类 flow。

            返回 (成功?, 消息)；「已达上限/已领取」与 skip_keyword 命中视为可继续
            的已达成态返回 (False, 消息)，其余失败 raise ActivityError（携带已完成步骤）。
            """
            res = _post_with_busy_retry(
                lambda: ctx.http.post_form(
                    sign_url, sign_body(flow_id), headers=headers
                )
            )
            if _is_ok(res):
                return True, ""
            msg = _message_of(res)
            if skip_keyword and skip_keyword in msg:
                return False, msg
            if any(k in msg for k in _ALREADY_KEYWORDS):
                return False, msg
            raise ActivityError(
                f"{label}失败: {msg}", kind=_classify_error(res), details=details
            )

        try:
            try:
                ctx.http.get_json(login_url, headers=headers)
                details.append("已上报 app 登录事件")
            except HttpError as exc:
                # 登录事件仅作统计上报，失败不阻断签到流程
                details.append(f"登录事件上报失败（已忽略）: {exc}")

            ok, msg = do_flow(_FLOW_SIGN, "每日签到")
            if ok:
                details.append("已签到")
            else:
                details.append(f"每日签到：{msg}")

            ok, msg = do_flow(_FLOW_POINT, "领取签到聚豆")
            if ok:
                details.append("已领取签到聚豆")
            else:
                details.append(f"签到聚豆：{msg}")

            res = _post_with_busy_retry(
                lambda: ctx.http.post_form(
                    sign_url, sign_body(_FLOW_MONTH_QUERY), headers=headers
                )
            )
            if not _is_ok(res):
                raise ActivityError(
                    f"查询本月签到失败: {_message_of(res)}",
                    kind=_classify_error(res),
                )
            try:
                month_days = int(res["modRet"]["jData"]["monthNum"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ActivityError(f"查询本月签到响应解析失败: {exc}") from exc
            details.append(f"本月累计签到 {month_days} 天")

            for label, flow_id in _CUMULATIVE_AWARDS:
                ok, msg = do_flow(flow_id, label, skip_keyword="签到次数不够")
                if ok:
                    details.append(f"已领取：{label}")
                else:
                    details.append(f"{label}：{msg}")
                    if "签到次数不够" in msg:
                        break

            return ActivityResult(True, "道聚城每日签到执行完成", details=details)
        except ActivityError:
            raise
        except HttpError as exc:
            raise ActivityError(f"网络异常: {exc}", kind=ErrorKind.NETWORK) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ActivityError(f"响应解析异常: {exc}", kind=ErrorKind.SERVER) from exc
