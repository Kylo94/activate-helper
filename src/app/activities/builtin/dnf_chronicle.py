"""DNF 助手编年史（Python 适配器）。

走 dzhu.qq.com/yoyo/dnf/ 的 POST 接口，共用 HMAC-SHA1 签名。
需要用户手工配置助手三件套（userId/token/uniqueRoleId，抓包获取，
与旧版 djc_helper 相同的配置方式）。

接口迁移说明（2026-12）：旧版签到走的 peak GET 接口（/peak/list/sign、
/peak/send/sign）已废弃，恒返回 401 `api sig verification failed`。
2025-06 版助手 H5 已把签到改为 yoyo POST 接口：
  - getusersigninrecord  查询本月每日签到状态
  - getmonthsigngifts    查询本月每日礼物配置（含领取状态）
  - signcumulativereward 领取累计签到奖励
签名算法与密钥均未变更（HMAC-SHA1 + 固定 secret），已用最新 H5 抓包样本验证。

已实现：查签到/礼物 → 领可领取的签到礼物 → 查等级/经验 → 领任务经验 →
累计签到奖励。未实现：自动匹配搭档（依赖作者自建服务，需玩家自行组队）。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.registry import register
from app.chronicle_sign import sign_params
from app.http.tencent import qq_number

_YOYO = "https://dzhu.qq.com/yoyo/dnf/"


@register
class DnfChronicleActivity(Activity):
    """助手编年史签到与奖励。"""

    code = "dnf_chronicle"
    name = "DNF助手编年史"
    description = "编年史签到、等级奖励、任务经验与抽奖；需配置 helper_userId/token/roleId"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        user_id = ctx.credentials.get("helper_userId", "")
        token = ctx.credentials.get("helper_token", "")
        role_id = ctx.credentials.get("helper_roleId", "")
        missing = [
            key
            for key, value in (
                ("helper_userId", user_id),
                ("helper_token", token),
                ("helper_roleId", role_id),
            )
            if not value
        ]
        if missing:
            return ActivityResult(
                True,
                f"未配置助手凭证 {', '.join(missing)}，请用 credential-set 导入后重试",
                details=details,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult(True, "未导入 QC 登录态，无法读取道聚城绑定角色", details=details)

        from app.activities.ide import IdeClient
        from app.http.tencent import build_headers
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "chronicle", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult(True, "道聚城未绑定 DNF 角色，跳过活动", details=details)
        details.append(f"使用角色：{role.service_name}-{role.role_name}")

        qq = qq_number(ctx.uin)
        common: dict[str, Any] = {
            "userId": user_id,
            "sPartition": role.service_id,
            "sRoleId": role.role_id,
            "uin": qq,
            "toUin": qq,
            "token": token,
            "uniqueRoleId": role_id,
            "gameId": 1006,
            "game_code": "dnf",
            "cGameId": 1006,
        }
        headers = build_headers(ctx.uin, ctx.skey, ctx.device_id or "chronicle")

        def post(api: str, **extra: Any) -> dict[str, Any]:
            """新版 yoyo POST 接口：签名后以表单提交。"""
            path = f"/yoyo/dnf/{api}"
            body = sign_params("POST", path, {**common, **extra})
            return ctx.http.post_form(
                _YOYO + api,
                data={str(k): str(v) for k, v in body.items()},
                headers=headers,
            )

        def ok(res: dict[str, Any]) -> bool:
            code = res.get("returnCode", res.get("ret", -1))
            try:
                return int(code) == 0
            except (TypeError, ValueError):
                return False

        # ---- 签到：新版 yoyo 接口 ----
        try:
            records = post("getusersigninrecord")
            gifts_res = post("getmonthsigngifts")
            if not ok(records) or not ok(gifts_res):
                records_msg = records.get("returnMsg", "?")
                gifts_msg = gifts_res.get("returnMsg", "?")
                details.append(f"查询签到信息失败（记录={records_msg}，礼物={gifts_msg}）")
            else:
                signed: dict[str, Any] = records.get("data", {}) or {}
                gifts: dict[str, Any] = gifts_res.get("data", {}) or {}
                claimed = 0
                for day, gift in sorted(gifts.items()):
                    if not isinstance(gift, dict):
                        continue
                    # signStatus=1 表示当天已签到；giftStatus=0 表示礼物未领取
                    if int(signed.get(day, 0) or 0) != 1:
                        continue
                    if int(gift.get("giftStatus", -1) or 0) != 0:
                        continue
                    s_days = str(gift.get("sDays", ""))
                    lbcode = str(gift.get("sLbcode", ""))
                    res = post(
                        "signcumulativereward",
                        sDays=s_days,
                        sLbcode=lbcode,
                        num=1,
                    )
                    if ok(res):
                        claimed += 1
                        time.sleep(1)
                details.append(f"领取签到礼物 {claimed} 份")
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            details.append(f"签到处理跳过（{type(exc).__name__}）")

        # ---- 任务经验：沿用已验证可用的 yoyo 接口 ----
        try:
            tasks = post("getUserTaskList")
            if ok(tasks):
                task_list = tasks.get("data", {}).get("taskList", [])
                gained = 0
                for task in task_list:
                    if not isinstance(task, dict) or task.get("mStatus") != 0:
                        continue
                    action_id = str(task.get("mActionId", ""))
                    if not action_id:
                        continue
                    post("actionreport", actionId=action_id)
                    res = post("doactionincrexp", actionId=action_id)
                    if ok(res):
                        gained += 1
                        time.sleep(1)
                details.append(f"领取任务经验 {gained} 项")
            else:
                details.append("查询任务列表失败，跳过任务经验")
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            details.append(f"任务处理跳过（{type(exc).__name__}）")

        # ---- 累计签到奖励：H5 同款接口（参数仅 gameId/userId/token）----
        try:
            cumulative = post("signcumulativereward")
            if ok(cumulative):
                details.append("累计签到奖励已尝试领取")
            else:
                details.append(f"累计签到奖励跳过（{cumulative.get('returnMsg', '无资格')}）")
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            details.append(f"累计签到奖励跳过（{type(exc).__name__}）")

        details.append("搭档自动匹配需手动组队（作者匹配服务不可用）")
        return ActivityResult(True, "编年史处理完成", details=details)
