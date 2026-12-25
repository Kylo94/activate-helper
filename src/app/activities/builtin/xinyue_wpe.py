"""心悦特权专区（WPE 通道适配器）。

走 agw.xinyue.qq.com 的 WPE 接口，需要心悦专用票据（xy_openid/xy_token）。
流程：查心悦等级 → 按等级领周/月礼包 → 领返利勇士币。角色由道聚城绑定角色
按 WPE 格式构造（base64 名字、分区名）。

注意：心悦票据与 QQ/QC 登录态不同，需用户通过 credential-set 单独导入；
票据有效性服务端判定，失效时活动会给出明确提示。
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any
from urllib.parse import quote

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.xinyue_wpe_common import (
    WPE_ACT_ID,
    WPE_BIZ_ID,
    WPE_DONE_WORDS,
    WPE_URL,
    parse_wpe_data,
    post_wpe,
)
from app.http.tencent import qq_plain

# 131053 返回的 value 是 xytype，不是 VIP 等级
_XIN_YUE_MIN_LEVEL = 3
_SPECIAL_MEMBER_LEVEL = 10
_LEVEL_NAMES = {
    1: "游戏家",
    2: "游戏家PRO",
    3: "心悦VIP1",
    4: "心悦VIP2",
    5: "心悦VIP3",
    6: "心悦VIP4",
    7: "心悦VIP5",
    _SPECIAL_MEMBER_LEVEL: "特邀会员",
}
_NO_REWARD_WORDS = ("暂无可领取", "没有可领取")
# WPE 网关对连续写操作有频率限制：维护检测（131143）与紧随其后的周礼包如果
# 间隔为 0，周礼包会被服务端用「礼包领取失败，请稍后重试」挡回；手机端点按
# 按钮天然有间隔，所以不会触发。这里统一节流并在限频时退避重试。
_WPE_MIN_INTERVAL = 2.0
_WPE_RETRY_WAITS = (2.0, 4.0, 8.0)
_RETRYABLE_WORDS = ("操作过于频繁", "请稍后重试", "稍后再试")


def _is_retryable(text: str) -> bool:
    return any(word in text for word in _RETRYABLE_WORDS)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


@register
class XinyueBattleGroundActivity(Activity):
    required_sessions = ("qc",)  # 心悦票据 + 道聚城角色；不依赖 skey
    # 心悦特权专区，长期入口，官方无结束日期（常驻/无官方时间窗，不设起止日期）。
    """心悦特权专区礼包。"""

    code = "xinyue_battle_ground"
    name = "心悦特权专区"
    description = "按心悦等级领周/月礼包与返利勇士币；需导入心悦票据 xy_openid/xy_token"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        openid = ctx.credentials.get("xy_openid", "")
        token = ctx.credentials.get("xy_token", "")
        if not (openid and token):
            return ActivityResult(
                True,
                "未配置心悦票据 xy_openid/xy_token，请用 credential-set 导入后重试",
                details=details,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult.skip("未导入 QC 登录态，无法读取道聚城绑定角色", details=details)

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "xinyue", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过活动", details=details)

        role_dict: dict[str, Any] = {
            # 必须去前导 0：o0903467977 -> 0903467977(错) / 903467977(对)。
            # 带 0 时服务端无法匹配角色，回模糊的「礼包领取失败，请稍后重试」。
            "game_open_id": qq_plain(ctx.uin),
            "game_app_id": "",
            "area_id": int(role.service_id or 0),
            "plat_id": 2,
            "partition_id": int(role.service_id or 0),
            "partition_name": _b64(role.service_name),
            "role_id": role.role_id,
            "role_name": _b64(role.role_name),
            "device": "pc",
            "flag": 0,
        }
        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        details.append(f"使用角色：{role.service_name}-{role.role_name}")
        emit("道聚城绑定角色", "success", f"{role.service_name}-{role.role_name}")

        last_call = [0.0]

        def wpe(
            flow_id: int, label: str, p_num: int = 1, *, check_business: bool = True
        ) -> dict[str, Any]:
            payload = {
                "biz_id": WPE_BIZ_ID,
                "act_id": WPE_ACT_ID,
                "flow_id": flow_id,
                "role": role_dict,
                "data": json.dumps(
                    {
                        "pNum": p_num,
                        "ceiba_plat_id": "ios",
                        "user_attach": json.dumps({"nickName": quote(role.role_name)}),
                        "cExtData": {},
                    },
                    ensure_ascii=False,
                ),
            }
            for attempt in range(len(_WPE_RETRY_WAITS) + 1):
                # 所有 WPE 调用统一节流，避免维护检测与紧随其后的周礼包贴在一起。
                if last_call[0]:
                    elapsed = time.monotonic() - last_call[0]
                    if elapsed < _WPE_MIN_INTERVAL:
                        time.sleep(_WPE_MIN_INTERVAL - elapsed)
                last_call[0] = time.monotonic()
                res = post_wpe(
                    ctx.http, WPE_URL, payload, openid=openid, token=token
                )
                outer_msg = str(res.get("msg", ""))
                data = parse_wpe_data(res.get("data"))
                inner_ret = data.get("ret")
                inner_msg = str(data.get("msg") or "")
                combined = f"{outer_msg} {inner_msg}".strip()

                if str(res.get("ret", "-1")) != "0":
                    if _is_retryable(combined) and attempt < len(_WPE_RETRY_WAITS):
                        time.sleep(_WPE_RETRY_WAITS[attempt])
                        continue
                    raise ActivityError(
                        f"{label}失败: {combined or outer_msg}",
                        kind=ErrorKind.SERVER,
                        details=details,
                    )
                # 维护是硬状态，任何 flow 都要识别；131143 同时用于维护检测和返利领取，
                # 「暂无可领取的返利」是正常业务跳过，不能在维护检测阶段报错。
                if "正在维护" in combined:
                    raise ActivityError(
                        f"{label}失败: {combined}",
                        kind=ErrorKind.SERVER,
                        details=details,
                    )
                # 限频可能只写在内层 data.msg，check_business=False 的维护检测也要退避，
                # 否则会把限频误判成「活动正常」，随后周礼包继续撞限频。
                if _is_retryable(combined) and attempt < len(_WPE_RETRY_WAITS):
                    time.sleep(_WPE_RETRY_WAITS[attempt])
                    continue
                if not check_business:
                    return res
                # 外层 ret=0 也可能把业务失败塞在 msg / data.ret 里，不能当成领取成功
                if inner_ret is not None and str(inner_ret) != "0":
                    text = inner_msg or outer_msg or f"ret={inner_ret}"
                    raise ActivityError(
                        f"{label}失败: {text}", kind=ErrorKind.SERVER, details=details
                    )
                return res
            raise ActivityError(f"{label}失败: 重试后仍限频", details=details)

        def query(flow_id: int) -> int:
            try:
                res = wpe(flow_id, f"查询 {flow_id}")
                data = parse_wpe_data(res.get("data"))
                return int(data.get("value", data.get("remain", 0)))
            except (ActivityError, KeyError, ValueError, TypeError):
                return 0

        # 131053 返回的是 xytype（3=心悦VIP1...7=心悦VIP5，10=特邀），不是 VIP 数字
        level = query(131053)
        level_name = _LEVEL_NAMES.get(level, "获取失败" if level == 0 else f"未知类型({level})")
        level_detail = f"心悦会员类型={level}（{level_name}）"
        details.append(level_detail)
        emit("查询心悦会员类型", "success" if level else "skipped", level_detail)

        try:
            wpe(131143, "维护检测", check_business=False)
            emit("维护检测", "success", "活动正常")
        except ActivityError as exc:
            text = str(exc)
            if "正在维护" in text:
                emit("维护检测", "skipped", "活动维护中")
                return ActivityResult.skip("心悦战场正在维护，跳过", details=details)
            emit("维护检测", "skipped", text[:60])
            details.append(f"维护检测异常（{text[:60]}）")

        # xytype < 3 或特邀走特邀礼包；3/4-5/6-7 对应 VIP1/2-3/4-5
        if level < _XIN_YUE_MIN_LEVEL or level == _SPECIAL_MEMBER_LEVEL:
            gift_flows = [(130718, "周礼包-特邀会员"), (130745, "月礼包-特邀会员")]
        elif level == 3:
            gift_flows = [(130742, "周礼包-心悦VIP1"), (130746, "月礼包-心悦VIP1")]
        elif level in (4, 5):
            gift_flows = [(130743, "周礼包-心悦VIP2-3"), (130785, "月礼包-心悦VIP2-3")]
        elif level in (6, 7):
            gift_flows = [(130744, "周礼包-心悦VIP4-5"), (130786, "月礼包-心悦VIP4-5")]
        else:
            gift_flows = []

        if not gift_flows:
            detail = f"未知会员类型 {level}，不盲领周/月礼包"
            details.append(detail)
            emit("周/月礼包", "skipped", detail)

        for flow_id, label in gift_flows:
            emit(label, "running")
            try:
                wpe(flow_id, label)
                detail = f"{label}已领取"
                details.append(detail)
                emit(label, "success", detail)
            except ActivityError as exc:
                text = str(exc)
                if any(word in text for word in WPE_DONE_WORDS):
                    detail = f"{label}已领取过，跳过（{text[:60]}）"
                    status = "skipped"
                else:
                    detail = f"{label}未领取成功（{text[:60]}）"
                    status = "failed"
                details.append(detail)
                emit(label, status, detail)

        emit("返利勇士币", "running")
        try:
            wpe(131143, "返利勇士币")
            detail = "返利勇士币已处理"
            details.append(detail)
            emit("返利勇士币", "success", detail)
        except ActivityError as exc:
            text = str(exc)
            if any(word in text for word in _NO_REWARD_WORDS):
                detail = "返利勇士币：暂无可领取的返利，跳过"
            else:
                detail = f"返利勇士币跳过（{text[:60]}）"
            details.append(detail)
            emit("返利勇士币", "skipped", detail)

        return ActivityResult(True, "心悦特权专区处理完成", details=details)
