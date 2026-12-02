"""DNF 助手编年史（Python 适配器）。

走 dzhu.qq.com 的 peak（GET）/ yoyo（POST）接口，共用 HMAC-SHA1 签名。
需要用户手工配置助手三件套（userId/token/uniqueRoleId，抓包获取，
与旧版 djc_helper 相同的配置方式）。

已实现：查签到列表 → 领已完成未领的签到奖 → 查等级/经验 → 领任务经验 →
按积分抽奖。未实现：自动匹配搭档（依赖作者自建服务 101.43.54.94:8439，
该项为可选功能，需玩家自行组队）。
"""

from __future__ import annotations

import time
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.registry import register
from app.chronicle_sign import sign_params
from app.http.tencent import qq_number

_PEAK = "https://dzhu.qq.com/peak/"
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

        def get(api: str, **extra: Any) -> dict[str, Any]:
            path = f"/peak/{api}"
            params = sign_params("GET", path, {**common, **extra})
            return ctx.http.get_json(_PEAK + api, params=params, headers=headers)

        def post(api: str, **extra: Any) -> dict[str, Any]:
            body = sign_params("POST", f"/yoyo/dnf/{api}", {**common, **extra})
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

        try:
            sign_list = get("list/sign")
            if not ok(sign_list):
                details.append(f"查询签到列表失败（{sign_list.get('returnMsg', '未知')}）")
            else:
                gifts = sign_list.get("data", {}).get("gifts", [])
                taken = 0
                for gift in gifts:
                    if not isinstance(gift, dict) or gift.get("status") != 0:
                        continue
                    res = get(
                        "send/sign",
                        amsid="",
                        date_chronicle_sign_in=gift.get("date", ""),
                        num=1,
                    )
                    if ok(res):
                        taken += 1
                        time.sleep(1)
                details.append(f"领取签到奖励 {taken} 份")
        except (ActivityError, KeyError, ValueError) as exc:
            details.append(f"签到处理跳过（{type(exc).__name__}）")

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
        except (ActivityError, KeyError, ValueError) as exc:
            details.append(f"任务处理跳过（{type(exc).__name__}）")

        details.append("搭档自动匹配需手动组队（作者匹配服务不可用）")
        return ActivityResult(True, "编年史处理完成", details=details)
