"""Lv2 代表活动：道聚城每日签到（新版 IGW app.sign.* 链路）。

2026-12-03 Android 模拟器抓包确认：客户端 v5.0.7.38 已不再调用
``comm.ams.game.qq.com/ams/ame/amesvr`` 的 flow 接口，改为通过
``djcapp.game.qq.com/daoju/igw/main/?_service=app.sign.*`` 转发；
响应仍是 AMS 的 ``ret/flowRet/modRet`` 结构（日志流水号包含 11117-96939）。

流程：查询签到状态 → 执行签到 → 领取聚豆 → 查询签到记录。
"""

import logging
import random
import time
from collections.abc import Callable
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.sign_errors import is_signature_error as is_sign_invalid
from app.activities.sign_errors import signature_message
from app.crypto import make_djc_sign_v2
from app.http.client import HttpError
from app.http.tencent import (
    app_version,
    build_djc_headers,
    build_headers,
    build_igw_sign_url,
    calc_g_tk,
)

logger = logging.getLogger(__name__)

# 2026-12-03 Android 模拟器抓包：appVersion=5007038、sVersionName=v5.0.7.38。
# 该值会进入 sDjcSign 的 AES 明文参与签名，服务端按此验签。
APP_VERSION = app_version()

_SERVICE_QUERY = "app.sign.query"
_SERVICE_CHECKIN = "app.sign.checkin"
_SERVICE_RECEIVE = "app.sign.receive"
_SERVICE_RECORD = "app.sign.record"

# 腾讯服务端常用语义关键词（用于把“已达成”从失败中区分出来）
_ALREADY_KEYWORDS = ("已领取", "领取过", "已签到", "重复", "已达", "上限")
# 重复领取时服务端返回「获取每日签到礼包单版本new异常」：首次已领取成功，
# 再领时找不到新的礼包单版本。实测为已领取的幂等响应，不是失败，也不展示原始文案。
_RECEIVE_ALREADY_KEYWORDS = ("获取每日签到礼包单版本new异常", "礼包单版本")
# 「登录信息已失效/请重新登录」是道聚城 QC 登录态过期的专属文案，命中即需重新导入
_LOGIN_KEYWORDS = (
    "登录信息已失效",
    "请先登录",
    "请重新登录",
    "重新登录qq",
    "登录态无效",
    "手Q互联登录态校验失败",
)
_RISK_KEYWORDS = ("频繁", "操作过快")
# 服务端繁忙/网关限流的泛化文案，短暂等待后可重试（签名失效除外）
_BUSY_KEYWORDS = ("系统繁忙", "请稍后再试", "繁忙")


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


def _is_signature_error(res: dict[str, Any]) -> bool:
    return is_sign_invalid(_message_of(res))


def _classify_error(res: dict[str, Any]) -> ErrorKind:
    msg = _message_of(res)
    if any(k in msg for k in _LOGIN_KEYWORDS):
        return ErrorKind.LOGIN_INVALID
    if is_sign_invalid(msg):
        return ErrorKind.SERVER  # 确定失败，不是可等待恢复的风控
    if any(k in msg for k in _RISK_KEYWORDS):
        return ErrorKind.RISK_CONTROL
    return ErrorKind.SERVER


def _failure_message(label: str, res: dict[str, Any]) -> str:
    msg = _message_of(res)
    if _is_signature_error(res):
        return signature_message(label, msg)
    return f"{label}失败: {msg}"


def _post_with_busy_retry(
    get_fn: Callable[[], dict[str, Any]],
    *,
    max_attempts: int = 3,
    wait_seconds: float = 2.0,
) -> dict[str, Any]:
    """执行 IGW 请求；命中「系统繁忙/稍后再试」类泛化文案时短暂等待后重试。"""
    for attempt in range(1, max_attempts + 1):
        res = get_fn()
        if _is_ok(res) or attempt == max_attempts or _is_signature_error(res):
            return res
        if any(k in _message_of(res) for k in _BUSY_KEYWORDS):
            time.sleep(wait_seconds)
            continue
        return res
    return get_fn()  # pragma: no cover - 不可达，仅满足类型检查


def _month_days(res: dict[str, Any]) -> int | None:
    """从签到记录响应里提取本月已签天数（兼容多种字段位置/命名）。"""
    candidates: list[Any] = []
    for block in (res, res.get("modRet"), res.get("data"), res.get("jData")):
        if not isinstance(block, dict):
            continue
        for key in ("monthNum", "month_days", "monthDays", "signDays", "days"):
            if key in block:
                candidates.append(block[key])
        nested = block.get("jData")
        if isinstance(nested, dict):
            for key in ("monthNum", "month_days", "monthDays", "signDays", "days"):
                if key in nested:
                    candidates.append(nested[key])
    for value in candidates:
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


@register
class DjcDailySignActivity(Activity):
    required_sessions = ("qc",)  # p_tk 优先取 djc_skey，不依赖 QQ 主态 skey
    # 道聚城每日签到，常驻入口，官方无结束日期（常驻/无官方时间窗，不设起止日期）。
    code = "djc_daily_sign"
    name = "道聚城每日签到"
    description = "每日签到领取聚豆（新版 IGW app.sign.* 链路）"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        if not ctx.skey:
            return ActivityResult(
                False,
                "缺少 skey 登录态（用于派生 p_tk），请在「更新登录态」中补充。",
                category=ErrorKind.NOT_ELIGIBLE.value,
            )

        device_id = ctx.device_id
        sign_openid = ctx.openid
        p_tk = str(calc_g_tk(ctx.djc_skey or ctx.skey))
        if ctx.openid and ctx.access_token:
            headers = build_djc_headers(ctx.openid, ctx.access_token, device_id)
        else:
            headers = build_headers(ctx.uin, ctx.skey, device_id)

        def request(service: str, page_name: str = "home") -> dict[str, Any]:
            # APK 反编译（addDjcSignParams）：签名时间戳用 currentTimeMillis()（毫秒），
            # 而 djcRequestId 用微秒。两者单位不同，之前把微秒传给签名导致验签失败。
            now_ms = int(time.time() * 1000)
            now_us = int(time.time() * 1_000_000)
            request_id = f"{device_id}-{now_us}-{random.randint(0, 999)}"
            sign = make_djc_sign_v2(sign_openid, device_id, APP_VERSION, now_ms)
            url = build_igw_sign_url(
                service,
                device_id,
                sign,
                request_id,
                p_tk,
                page_name=page_name,
            )
            return ctx.http.get_json(url, headers=headers)

        def call(
            service: str,
            label: str,
            *,
            page_name: str = "home",
            already_keywords: tuple[str, ...] = _ALREADY_KEYWORDS,
            soft_fail: bool = False,
        ) -> dict[str, Any]:
            res = _post_with_busy_retry(lambda: request(service, page_name))
            msg = _message_of(res)
            # 幂等响应与诊断步骤的原始报错只写 debug 日志，不进 details：
            # runner 会把 details 拼进展示文案，用户只需看到最终业务结论。
            if not _is_ok(res) and any(k in msg for k in already_keywords):
                logger.debug("%s 幂等响应：%s", label, msg)
                return res
            if not _is_ok(res):
                if soft_fail:
                    logger.debug("%s 诊断步骤失败：%s", label, msg)
                    return res
                raise ActivityError(
                    _failure_message(label, res), kind=_classify_error(res), details=details
                )
            return res

        try:
            query_res = call(_SERVICE_QUERY, "查询签到状态")
            already = any(k in _message_of(query_res) for k in _ALREADY_KEYWORDS)

            if already:
                details.append("今日已签到")
            else:
                call(_SERVICE_CHECKIN, "每日签到")
                details.append("已签到")

            call(
                _SERVICE_RECEIVE,
                "领取签到聚豆",
                already_keywords=_ALREADY_KEYWORDS + _RECEIVE_ALREADY_KEYWORDS,
            )
            details.append("已领取签到聚豆")

            # 签到记录仅用于补充「本月累计签到 N 天」；查不到就静默，
            # 不把「非法请求」等诊断噪音暴露给正常签到结果。
            record_res = call(
                _SERVICE_RECORD,
                "查询签到记录",
                page_name="bean_view",
                soft_fail=True,
            )
            month_days = _month_days(record_res) if _is_ok(record_res) else None
            if month_days is not None:
                details.append(f"本月累计签到 {month_days} 天")

            return ActivityResult(True, "道聚城每日签到执行完成", details=details)
        except ActivityError:
            raise
        except HttpError as exc:
            raise ActivityError(f"网络异常: {exc}", kind=ErrorKind.NETWORK) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ActivityError(f"响应解析异常: {exc}", kind=ErrorKind.SERVER) from exc
