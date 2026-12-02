"""Lv1 代表活动：绑定手机活动（腾讯 ide 体系）。

旧代码同名活动（djc_helper.dnf_bind_phone）的从 0 重构实现。
依赖：腾讯 skey 登录态（uin/skey）。需账号已绑定手机。
"""

import time
import uuid
from typing import Any
from urllib.parse import quote_plus

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.http.client import HttpClient
from app.http.tencent import build_headers, make_device_id

ACTIVITY_ID = "3_Rsi2sk"
ACT_URL = "https://dnf.qq.com/cp/a20230817info/"
_DESC_URL = f"https://comm.ams.game.qq.com/ide/page/{ACTIVITY_ID}"
_IDE_URL = "https://comm.ams.game.qq.com/ide/"

# flows
_FLOW_QUERY = "414203"  # 查询信息
_FLOW_FIRST_REWARD = "415395"  # 首次绑定奖励（一次性）
_FLOW_SEND_POINT = "415262"  # 每月发送积分
_FLOW_EXCHANGE = "415424"  # 兑换增肥器（需 iIndex=2）

_DESC_CACHE_SECONDS = 600


def _double_quote_plus(value: str) -> str:
    """旧版对 eas_url/eas_refer 做双重 quote_plus。"""
    return quote_plus(quote_plus(value))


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


def _extract_ide_token(desc: dict[str, Any], flow_id: str) -> str:
    """从活动描述中提取指定 flow 的 sIdeToken（带容错）。"""
    flows: Any = desc.get("flows")
    if not isinstance(flows, dict):
        # 部分 desc 把内容包在 data 里
        inner = desc.get("data")
        flows = inner.get("flows") if isinstance(inner, dict) else None
    if not isinstance(flows, dict):
        raise ActivityError("活动描述格式异常，无法解析 flows")

    info: Any = flows.get(str(flow_id))
    if isinstance(info, dict):
        token = info.get("sIdeToken")
        if token:
            return str(token)
    # 兜底：按 sFlowId/iFlowId 匹配
    for flow in flows.values():
        if isinstance(flow, dict) and str(
            flow.get("sFlowId") or flow.get("iFlowId") or ""
        ) == str(flow_id):
            token = flow.get("sIdeToken")
            if token:
                return str(token)
    raise ActivityError(f"活动描述中未找到 flow {flow_id} 的 sIdeToken")


class _DescCache:
    """进程内活动描述缓存（desc 接口免登录）。"""

    def __init__(self, http: HttpClient, cache_seconds: int = _DESC_CACHE_SECONDS):
        self.http = http
        self.cache_seconds = cache_seconds
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def get_ide_token(self, flow_id: str) -> str:
        now = time.time()
        cached = self._cache.get(ACTIVITY_ID)
        if cached is None or now - cached[0] > self.cache_seconds:
            desc = self.http.get_json(_DESC_URL)
            self._cache[ACTIVITY_ID] = (now, desc)
        else:
            desc = cached[1]
        return _extract_ide_token(desc, flow_id)


def _is_ok_or_raise(
    res: dict[str, Any], ctx_desc: str, details: list[str] | None = None
) -> dict[str, Any]:
    if not _is_ok(res):
        msg = res.get("sMsg") or res.get("msg") or res.get("message") or str(res)[:200]
        code = next(
            (f"{key}={res[key]}" for key in ("iRet", "ret", "code", "ecode") if key in res),
            "",
        )
        suffix = f" [{code}]" if code else ""
        raise ActivityError(f"{ctx_desc}失败: {msg}{suffix}", details=details)
    return res


@register
class DnfBindPhoneActivity(Activity):
    code = "dnf_bind_phone"
    name = "绑定手机活动"
    description = "已绑定手机账号：领首次绑定奖励、每月积分，并用代币券兑换增肥器"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        token_cache = _DescCache(ctx.http)
        # 设备指纹优先用 runner 注入的账号级稳定值；缺失时退回一次性随机值
        device_id = ctx.device_id or make_device_id()

        def op(
            flow_id: str, label: str, extra: dict[str, str] | None = None
        ) -> dict[str, Any]:
            token = token_cache.get_ide_token(flow_id)
            eas_url = ACT_URL
            eas_refer = f"{eas_url}?reqid={uuid.uuid4()}&version=24"
            data: dict[str, str] = {
                "e_code": "0",
                "g_code": "0",
                "iChartId": flow_id,
                "iSubChartId": flow_id,
                "sIdeToken": token,
                "eas_url": _double_quote_plus(eas_url),
                "eas_refer": _double_quote_plus(eas_refer),
            }
            if extra:
                data.update(extra)
            headers = build_headers(ctx.uin, ctx.skey, device_id)
            res = ctx.http.post_form(_IDE_URL, data, headers=headers)
            return _is_ok_or_raise(res, label, details)

        def op_expect_limit_as_done(
            flow_id: str,
            label: str,
            done_detail: str,
            already_detail: str,
            extra: dict[str, str] | None = None,
        ) -> None:
            """执行领取动作；服务器返回已达成态或模糊重复错误时跳过。"""

            try:
                op(flow_id, label, extra)
                details.append(done_detail)
            except ActivityError as exc:
                text = str(exc)
                done_tokens = (
                    "上限", "领完", "error num", "已领取", "已发放", "已结算", "10001"
                )
                if any(token in text for token in done_tokens):
                    details.append(already_detail)
                else:
                    raise

        try:
            query_res = op(_FLOW_QUERY, "查询信息")
        except ActivityError as exc:
            if "绑定大区" in str(exc) or "绑定角色" in str(exc):
                return ActivityResult(
                    True,
                    "账号尚未绑定大区/角色，请先在活动页完成绑定后再运行",
                    details=details,
                )
            raise

        try:
            if "jData" not in query_res:
                raise KeyError("jData")
            raw = query_res["jData"]
            if not isinstance(raw, dict):
                raise KeyError("jData")
            is_get_bind_gift = int(raw.get("isGetReward", 0)) == 1
            bind_phone = int(raw.get("bindFlag", 1)) == 0
            tickets = int(raw.get("iIntegral", 0))
            is_settlement = int(raw.get("isMonthDo", 0)) == 1
        except (KeyError, TypeError, ValueError) as exc:
            raise ActivityError(
                f"查询信息响应解析失败: {exc}", kind=ErrorKind.SERVER, details=details
            ) from exc

        if not bind_phone:
            # 短路返回：未绑定手机属账号状态，不是执行失败
            return ActivityResult(
                True,
                "账号尚未绑定手机，请先在活动页绑定手机（绑定后每月可领积分）",
                details=details,
            )

        if not is_get_bind_gift:
            op_expect_limit_as_done(
                _FLOW_FIRST_REWARD,
                "领取首次绑定奖励",
                "已领取首次绑定奖励",
                "首次绑定奖励已领取过（服务端返回已领取）",
            )
        else:
            details.append("首次绑定奖励已领取过")

        if not is_settlement:
            op_expect_limit_as_done(
                _FLOW_SEND_POINT,
                "发送本月积分",
                "已发送本月积分",
                "本月发送积分已达上限（服务器已结算），跳过",
            )
        else:
            details.append("本月积分已领取过")

        if tickets >= 2:
            op_expect_limit_as_done(
                _FLOW_EXCHANGE,
                "兑换增肥器",
                f"已用 {tickets} 代币券兑换增肥器",
                "增肥器兑换已达上限，跳过",
                extra={"iIndex": "2"},
            )
        else:
            details.append(f"代币券不足 2（当前 {tickets}），跳过兑换")

        return ActivityResult(True, "绑定手机活动执行完成", details=details)
