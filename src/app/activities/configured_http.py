"""配置驱动的通用 HTTP 活动：由 JSON 描述请求与步骤，复用 IDE 的步骤引擎。

与 ``ConfiguredIdeActivity`` 共享 ``_execute_steps`` 的全部步骤语义
（op/query/skip/repeat、when、extract、on_error、delay），只是把传输层从
AMS IDE flow 换成任意 HTTP 请求（见 ``http_client.py``）。
"""

from __future__ import annotations

from typing import Any

from app.activities import configured_ide as engine
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.http_client import (
    WPE_AUTHS,
    ConfiguredHttpClient,
    context_variables,
)
from app.activities.registry import register
from app.services.role_binding import RoleBindingService


class ConfiguredHttpActivity(Activity):
    """由 JSON 配置定义的 HTTP 活动；实例由 register_configured_activities 生成。"""

    config: dict[str, Any] = {}

    @classmethod
    def session_requirements(cls) -> tuple[str, ...]:
        """按配置里实际使用的 auth 推导预检渠道，避免 skey 失效误拦论坛/心悦活动。"""
        config = cls.config
        auths: set[str] = set()

        def walk(steps: Any) -> None:
            for step in steps or []:
                if not isinstance(step, dict):
                    continue
                if step.get("auth"):
                    auths.add(str(step["auth"]))
                for key in ("then", "else", "steps"):
                    if isinstance(step.get(key), list):
                        walk(step[key])

        walk(config.get("steps"))
        requests = config.get("requests")
        if isinstance(requests, dict):
            for req in requests.values():
                if isinstance(req, dict) and req.get("auth"):
                    auths.add(str(req["auth"]))
        reqs: list[str] = []
        if "skey" in auths:
            reqs.append("skey")
        if auths & {"qc", "skey_qc", "djc_sign"}:
            reqs.append("qc")
        if auths & set(WPE_AUTHS):
            reqs.append("skey|qc")
        return tuple(reqs)

    def run(self, ctx: ActivityContext) -> ActivityResult:
        config = self.config
        details: list[str] = []
        # 缺扩展凭证时短路：不发出任何无效请求，明确告诉用户该导入什么
        required = config.get("required_credentials") or []
        missing = [key for key in required if not ctx.credentials.get(key)]
        if missing:
            return ActivityResult(
                True,
                f"未配置扩展凭证 {', '.join(missing)}，请用 credential-set 导入后重试",
                details=details,
            )

        variables = context_variables(ctx, ctx.device_id or "http-activity")
        client = ConfiguredHttpClient(
            ctx=ctx,
            requests=config.get("requests") or {},
            variables=variables,
            details=details,
        )

        role_keys = {
            "role_id": "",
            "role_name": "",
            "service_id": "",
            "service_name": "",
            "area_id": "",
            "area_name": "",
        }
        optional_role = bool(config.get("optional_role"))
        if config.get("require_role") or optional_role:
            variables.update(role_keys)
            if not (ctx.openid and ctx.access_token):
                if optional_role:
                    details.append("未导入 QC 登录态，按活动页默认角色继续")
                else:
                    return ActivityResult(
                        True, "未导入 QC 登录态，无法读取道聚城绑定角色", details=details
                    )
            else:
                # RoleBindingService 需要 IdeClient.bind_config，这里只借 resolve_role
                from app.activities.ide import IdeClient

                dummy = IdeClient(
                    http=ctx.http,
                    activity_id="",
                    act_url=config.get("url", ""),
                    uin=ctx.uin,
                    skey=ctx.skey,
                    device_id=ctx.device_id or "http-activity",
                    details=details,
                )
                role = None
                try:
                    role = RoleBindingService(ctx, dummy).resolve_role()
                except ActivityError as exc:
                    if not optional_role and (
                        "绑定大区" in str(exc) or "绑定角色" in str(exc)
                    ):
                        return ActivityResult(
                            True, "道聚城未绑定 DNF 角色，跳过活动", details=details
                        )
                    details.append(f"道聚城角色解析失败，按默认角色继续（{exc}）")
                if role is None:
                    if not optional_role:
                        return ActivityResult.skip(
                            "道聚城未绑定 DNF 角色，跳过活动", details=details
                        )
                    details.append("道聚城未绑定 DNF 角色，按活动页默认角色继续")
                else:
                    variables.update(
                        {
                            "role_id": role.role_id,
                            "role_name": role.role_name,
                            "service_id": role.service_id,
                            "service_name": role.service_name,
                            "area_id": role.area_id,
                            "area_name": role.area_name,
                        }
                    )
                    details.append(f"使用道聚城角色：{role.service_name}-{role.role_name}")
            client.set_variables(variables)

        windows = engine._active_windows(config, ctx.timezone)
        if not windows:
            return ActivityResult.skip("当前不在活动开放时间，跳过", details=details)

        for window_vars in windows:
            variables.update(window_vars)
            client.set_variables(variables)
            try:
                engine._execute_steps(
                    config["steps"],
                    variables,
                    client,
                    details,
                    on_step=getattr(ctx, "on_step", None),
                    readonly_only=bool(config.get("readonly_only")),
                )
            except engine._SkipActivity as exc:
                return ActivityResult.skip(str(exc), details=details)

        return ActivityResult(True, f"{self.name}执行完成", details=details)


def register_configured_http_activities() -> None:
    """把 engine=http 的 definitions/*.json 注册为运行期活动。"""
    from app.activities.config_loader import load_activity_configs

    for config in load_activity_configs():
        if config.get("engine") != "http":
            continue
        class_name = f"ConfiguredHttp{config['code']}"
        # disabled=true 与 unavailable_reason 任一生效即不可用（runner 执行前拦截）。
        reason = str(config.get("unavailable_reason") or "")
        if config.get("disabled") is True and not reason:
            reason = "已手动禁用（disabled=true）"
        activity_class = type(
            class_name,
            (ConfiguredHttpActivity,),
            {
                "code": config["code"],
                "name": config["name"],
                "description": config.get("description", ""),
                "one_time": bool(config.get("one_time")),
                "manual_notes": str(config.get("manual_notes") or ""),
                # 注册但标记不可用，让看板能显示原因，执行前由 runner 拦截
                "unavailable_reason": reason,
                "config": config,
            },
        )
        register(activity_class, configured=True)
