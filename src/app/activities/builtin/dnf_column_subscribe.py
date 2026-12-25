"""专栏订阅有礼（DNF 助手 App 内活动）。

页面：`dzhu.qq.com/fe/dnf/column-subscribtion/dz_share/...`，act_id=1049。
链路：分享页公开查询专栏与任务 → 订阅未订阅专栏 → 领取已达成里程碑奖励。
查询/领取走 ``/zangyi/*``，订阅走 ``/yoyo/subinfocolumn``（HMAC-SHA1 签名）。
活动在 App 内打开时会传入 userId/token/uin，复用账号的助手三件套即可。
"""

from __future__ import annotations

import base64
import time
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.chronicle_sign import sign_params

INFO_URL = "https://dzhu.qq.com/zangyi/share/subcolumn"
APP_URL = "https://dzhu.qq.com/zangyi/dnf/subcloumn"
SUBSCRIBE_URL = "https://dzhu.qq.com/yoyo/subinfocolumn"
ACTIVITY_ID = "1049"
SOURCE = "dz"
SUB_GAME_ID = "10014"
CURRENT_GAME_ID = "20014"

STATUS_UNREACHED = 0
STATUS_CLAIMABLE = 1
STATUS_CLAIMED = 2
_DONE_WORDS = ("已领取", "已订阅", "已关注", "已达成", "领取成功", "订阅成功", "已经领取过")
_LOGIN_WORDS = ("登录态失效", "auth verification failed", "请重新登录")


def _is_ok(res: dict[str, Any]) -> bool:
    return str(res.get("result", "-1")) == "0" and str(res.get("returnCode", 0)) in ("0", "")


def _message(res: dict[str, Any]) -> str:
    return str(res.get("returnMsg") or res.get("msg") or "")


def _login_invalid(res: dict[str, Any]) -> bool:
    text = f"{res.get('result', '')} {_message(res)}".lower()
    return "30003" in text or any(word.lower() in text for word in _LOGIN_WORDS)


def _headers(ctx: ActivityContext) -> dict[str, str]:
    token = ctx.credentials.get("helper_token", "")
    user_id = ctx.credentials.get("helper_userId", "")
    verify = base64.b64encode(f"{token};{ctx.uin};{user_id}".encode()).decode()
    return {
        "Content-Type": "application/x-www-form-urlencoded",
        "Clsq-Verify": verify,
    }


def _app_params(ctx: ActivityContext, role: Any) -> dict[str, str]:
    params: dict[str, str] = {
        "userId": ctx.credentials.get("helper_userId", ""),
        "token": ctx.credentials.get("helper_token", ""),
        "activityId": ACTIVITY_ID,
        "source": SOURCE,
        "cCurrentGameId": CURRENT_GAME_ID,
    }
    if role is not None:
        params.update(
            {
                "areaId": str(role.area_id or role.service_id or ""),
                "serverId": str(role.service_id or ""),
                "originalRoleId": str(role.role_id or ""),
            }
        )
    return params


@register
class DnfColumnSubscribeActivity(Activity):
    required_sessions = ("helper", "qc")  # 助手凭证 + 道聚城角色；不依赖 skey
    one_time = True  # 订阅与里程碑奖励均为一次性，活动页日期只存不用

    """按订阅数与全站订阅里程碑领取奖励。"""

    # 长期入口：分享页 query 的 activityInfo 虽带 startTime/endTime（对应
    # 2026-06-12 / 2026-08-26），但前端只保存到状态、不展示也不拦截；过了该
    # 字段 endTime 后接口仍返回 status=0 与可领任务。以服务端资格为准，不设窗口。

    code = "dnf_column_subscribe"
    homepage = (
        "https://dzhu.qq.com/fe/dnf/column-subscribtion/dz_share/dz_5gjp1z9o5igv/"
        "?share=1&subGameId=10014&fromSource=3&gameId=1006"
    )
    name = "专栏订阅有礼"
    description = "订阅 DNF 助手专栏并领取里程碑奖励；需助手三件套与道聚城绑定角色"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        if not (
            ctx.credentials.get("helper_userId") and ctx.credentials.get("helper_token")
        ):
            return ActivityResult.skip(
                "未配置助手凭证 helper_userId/helper_token，请先用扫码登录补齐",
                details=details,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult.skip("未导入 QC 登录态，无法读取道聚城绑定角色", details=details)

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http,
            activity_id="",
            act_url="",
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "column-subscribe",
            details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过活动", details=details)
        role_text = f"{role.service_name}-{role.role_name}"
        details.append(f"使用角色：{role_text}")
        emit("道聚城绑定角色", "success", role_text)

        info = ctx.http.post_form(
            INFO_URL,
            data={
                "userId": ctx.credentials.get("helper_userId", ""),
                "token": ctx.credentials.get("helper_token", ""),
                "activityId": ACTIVITY_ID,
                "r": "getInfo",
            },
        )
        if not _is_ok(info):
            raise ActivityError(
                f"读取活动失败: {_message(info) or '接口异常'}",
                kind=ErrorKind.SERVER,
                details=details,
            )
        data = info.get("data") or {}
        columns = [c for c in (data.get("userinfo") or []) if isinstance(c, dict)]
        tasks = [t for t in (data.get("tasklist") or []) if isinstance(t, dict)]
        if not columns or not tasks:
            raise ActivityError(
                "活动数据为空（可能已下线）", kind=ErrorKind.SERVER, details=details
            )
        emit("读取活动", "success", f"{len(columns)} 个专栏 / {len(tasks)} 个任务")

        user_res = ctx.http.post_form(
            APP_URL,
            data={**_app_params(ctx, role), "r": "getUserInfo"},
            headers=_headers(ctx),
        )
        user_tasks: dict[str, dict[str, Any]] = {}
        if _is_ok(user_res):
            user_data = user_res.get("data") or {}
            user_tasks = {
                str(t.get("id")): t
                for t in (user_data.get("tasklist") or [])
                if isinstance(t, dict)
            }
            emit("查询订阅进度", "success", f"拿到 {len(user_tasks)} 项任务状态")
        else:
            emit("查询订阅进度", "skipped", "App 内接口不可用，按分享页数据推断")

        subscribed = 0
        for column in columns:
            column_id = str(column.get("columnId") or "")
            label = f"订阅-{column.get('name') or column_id}"
            if not column_id or str(column.get("isSub")) == "1":
                emit(label, "skipped", "已订阅")
                continue
            res = ctx.http.post_form(
                SUBSCRIBE_URL,
                data=sign_params(
                    "POST",
                    "/yoyo/subinfocolumn",
                    {
                        "userId": ctx.credentials.get("helper_userId", ""),
                        "token": ctx.credentials.get("helper_token", ""),
                        "gameId": SUB_GAME_ID,
                        "type": "1",
                        "columnId": column_id,
                    },
                ),
                headers=_headers(ctx),
            )
            text = _message(res)
            if _is_ok(res):
                subscribed += 1
                detail = "订阅成功"
                status = "success"
            elif any(word in text for word in _DONE_WORDS):
                detail = "已订阅，跳过"
                status = "skipped"
            else:
                detail = f"订阅失败：{text[:60]}"
                status = "failed"
            details.append(f"{label}：{detail}")
            emit(label, status, detail)
            time.sleep(0.3)

        already = sum(1 for c in columns if str(c.get("isSub")) == "1")
        sub_count = already + subscribed
        max_global = max(
            (int(c.get("subCount") or 0) for c in columns if str(c.get("subCount", "")).isdigit()),
            default=0,
        )

        for task in tasks:
            task_id = str(task.get("id") or "")
            title = str(task.get("title") or f"任务{task_id}")
            current = user_tasks.get(task_id, task)
            status_value = current.get("status", task.get("status", STATUS_UNREACHED))
            try:
                claim_status = int(status_value) if status_value is not None else 0
            except (TypeError, ValueError):
                claim_status = STATUS_UNREACHED
            if not user_tasks:
                condition = int(task.get("conditionVal") or 0)
                count = sub_count if task.get("tags") == "user_sub_count" else max_global
                claim_status = STATUS_CLAIMABLE if count >= condition else STATUS_UNREACHED
            if claim_status == STATUS_CLAIMED:
                detail = f"{title}已领取，跳过"
                details.append(detail)
                emit(title, "skipped", detail)
                continue
            if claim_status == STATUS_UNREACHED:
                detail = f"{title}里程碑未达成，跳过"
                details.append(detail)
                emit(title, "skipped", detail)
                continue
            if not task_id:
                detail = f"{title}缺少任务 ID，跳过"
                details.append(detail)
                emit(title, "skipped", detail)
                continue

            res = ctx.http.post_form(
                APP_URL,
                data={**_app_params(ctx, role), "r": "pickUp", "taskId": task_id},
                headers=_headers(ctx),
            )
            text = _message(res)
            if _is_ok(res):
                detail = f"{title}领取成功"
                emit(title, "success", detail)
            elif _login_invalid(res):
                raise ActivityError(
                    f"{title}失败: 助手登录态已失效，请重新扫码登录助手凭证",
                    kind=ErrorKind.LOGIN_INVALID,
                    details=details,
                )
            elif any(word in text for word in _DONE_WORDS):
                detail = f"{title}已领取过，跳过（{text[:60]}）"
                emit(title, "skipped", detail)
            else:
                detail = f"{title}未领取成功（{text[:60]}）"
                emit(title, "failed", detail)
            details.append(detail)
            time.sleep(0.5)

        return ActivityResult(True, "专栏订阅有礼处理完成", details=details)
