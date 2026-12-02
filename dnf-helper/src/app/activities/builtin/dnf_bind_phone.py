"""Lv1 代表活动：绑定手机活动（腾讯 IDE 体系）。

旧代码同名活动（djc_helper.dnf_bind_phone）的从 0 重构实现。
依赖：腾讯 skey 登录态（uin/skey）。需账号已绑定手机。
"""

from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.ide import IdeClient
from app.activities.registry import register
from app.http.tencent import make_device_id

ACTIVITY_ID = "3_Rsi2sk"
ACT_URL = "https://dnf.qq.com/cp/a20230817info/"

_FLOW_QUERY = "414203"  # 查询信息
_FLOW_FIRST_REWARD = "415395"  # 首次绑定奖励（一次性）
_FLOW_SEND_POINT = "415262"  # 每月发送积分
_FLOW_EXCHANGE = "415424"  # 兑换增肥器（需 iIndex=2）


@register
class DnfBindPhoneActivity(Activity):
    code = "dnf_bind_phone"
    name = "绑定手机活动"
    description = "已绑定手机账号：领首次绑定奖励、每月积分，并用代币券兑换增肥器"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        client = IdeClient(
            http=ctx.http,
            activity_id=ACTIVITY_ID,
            act_url=ACT_URL,
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or make_device_id(),
            details=details,
        )

        try:
            query_res = client.op(_FLOW_QUERY, "查询信息")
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
            raw: Any = query_res["jData"]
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
            return ActivityResult(
                True,
                "账号尚未绑定手机，请先在活动页绑定手机（绑定后每月可领积分）",
                details=details,
            )

        if not is_get_bind_gift:
            client.op_expect_done(
                _FLOW_FIRST_REWARD,
                "领取首次绑定奖励",
                "已领取首次绑定奖励",
                "首次绑定奖励已领取过（服务端返回已领取）",
            )
        else:
            details.append("首次绑定奖励已领取过")

        if not is_settlement:
            client.op_expect_done(
                _FLOW_SEND_POINT,
                "发送本月积分",
                "已发送本月积分",
                "本月发送积分已达上限（服务器已结算），跳过",
            )
        else:
            details.append("本月积分已领取过")

        if tickets >= 2:
            client.op_expect_done(
                _FLOW_EXCHANGE,
                "兑换增肥器",
                f"已用 {tickets} 代币券兑换增肥器",
                "增肥器兑换已达上限，跳过",
                extra={"iIndex": "2"},
            )
        else:
            details.append(f"代币券不足 2（当前 {tickets}），跳过兑换")

        return ActivityResult(True, "绑定手机活动执行完成", details=details)
