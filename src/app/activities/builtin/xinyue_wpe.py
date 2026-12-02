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

_WPE_URL = "https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
_ACT_ID = "15488"
_BIZ_ID = "tgclub"


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


@register
class XinyueBattleGroundActivity(Activity):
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
            return ActivityResult(True, "未导入 QC 登录态，无法读取道聚城绑定角色", details=details)

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "xinyue", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult(True, "道聚城未绑定 DNF 角色，跳过活动", details=details)

        role_dict: dict[str, Any] = {
            "game_open_id": ctx.uin.lstrip("oOdD"),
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
        details.append(f"使用角色：{role.service_name}-{role.role_name}")

        headers = {
            "t-account-type": "qc",
            "t-mode": "true",
            "t-appid": "101478665",
            "t-openid": openid,
            "t-access-token": token,
            "Content-Type": "application/json",
        }

        def wpe(flow_id: int, label: str, p_num: int = 1) -> dict[str, Any]:
            payload = {
                "biz_id": _BIZ_ID,
                "act_id": _ACT_ID,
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
            res = ctx.http.post_json(_WPE_URL, json=payload, headers=headers)
            if str(res.get("ret", "-1")) != "0":
                msg = str(res.get("msg", ""))
                raise ActivityError(f"{label}失败: {msg}", kind=ErrorKind.SERVER, details=details)
            return res

        def query(flow_id: int) -> int:
            try:
                res = wpe(flow_id, f"查询 {flow_id}")
                data = json.loads(res["data"])
                return int(data.get("value", data.get("remain", 0)))
            except (ActivityError, KeyError, ValueError, TypeError):
                return 0

        try:
            level = query(131053)
            details.append(f"心悦等级类型={level}")
        except Exception:  # noqa: BLE001
            level = 0

        if "正在维护" in str(wpe(131143, "维护检测")):
            return ActivityResult(True, "心悦战场正在维护，跳过", details=details)

        # 按等级选礼包 flow：特邀/1/2-3/4-5
        if level == 0:
            gift_flows = [(130718, "周礼包-特邀"), (130745, "月礼包-特邀")]
        elif level == 1:
            gift_flows = [(130742, "周礼包-心悦1"), (130746, "月礼包-心悦1")]
        elif level in (2, 3):
            gift_flows = [(130743, "周礼包-心悦2-3"), (130785, "月礼包-心悦2-3")]
        else:
            gift_flows = [(130744, "周礼包-心悦4-5"), (130786, "月礼包-心悦4-5")]

        for flow_id, label in gift_flows:
            try:
                wpe(flow_id, label)
                details.append(f"{label}已领取")
            except ActivityError as exc:
                details.append(f"{label}跳过（{str(exc)[:40]}）")
            time.sleep(2)

        try:
            wpe(131143, "返利勇士币")
            details.append("返利勇士币已处理")
        except ActivityError as exc:
            details.append(f"返利勇士币跳过（{str(exc)[:40]}）")

        return ActivityResult(True, "心悦特权专区处理完成", details=details)
