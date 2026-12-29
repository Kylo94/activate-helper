"""配置驱动的通用 HTTP 活动：由 JSON 描述请求与步骤，复用 IDE 的步骤引擎。

与 ``ConfiguredIdeActivity`` 共享 ``_execute_steps`` 的全部步骤语义
（op/query/skip/repeat、when、extract、on_error、delay），只是把传输层从
AMS IDE flow 换成任意 HTTP 请求（见 ``http_client.py``）。
"""

from __future__ import annotations

import json
from typing import Any

from app.activities import configured_ide as engine
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.config_settings import setting_variables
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
        configured_sessions = config.get("required_sessions")
        if isinstance(configured_sessions, (list, tuple)) and configured_sessions:
            return tuple(str(item) for item in configured_sessions)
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
            # 配置显式引用 {skey} 占位符（URL/参数/正文）时仍强依赖主态；
            # 仅用于请求头时可按 skey 优先、QC 托管降级。
            uses_placeholder = "{skey}" in json.dumps(config, ensure_ascii=False)
            reqs.append("skey" if uses_placeholder else "skey|qc")
        if "milo" in auths:
            reqs.append("skey|qc")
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
            return ActivityResult.skip(
                f"未配置扩展凭证 {', '.join(missing)}，请用 credential-set 导入后重试",
                details=details,
            )

        variables = context_variables(ctx, ctx.device_id or "http-activity")
        trace: list[dict[str, Any]] = []
        variables[engine._ACTION_TRACE_KEY] = trace
        # 配置声明的专属设置（settings_schema）按「已保存值或默认值」注入；步骤里
        # 直接用 {activity_extra.<key>} 读取，缺省即按声明的默认行为执行。
        variables.update(
            setting_variables(
                config.get("settings_schema") or [], ctx.credentials
            )
        )
        # 配置顶层 browser 块：所有请求默认走真实浏览器页面上下文（请求级
        # transport="http" 可回退普通 HTTP）。传输对象此处只构造不启动，
        # 角色解析/时间窗等前置短路时无需拉起浏览器。
        browser_transport = None
        if isinstance(config.get("browser"), dict):
            from app.activities.browser_client import build_transport_from_config

            try:
                browser_transport = build_transport_from_config(config, ctx)
            except Exception as exc:  # noqa: BLE001
                return ActivityResult(
                    False,
                    f"浏览器配置无效：{exc}",
                    details=details,
                    category="internal",
                )

        client = ConfiguredHttpClient(
            ctx=ctx,
            requests=config.get("requests") or {},
            variables=variables,
            details=details,
            transport=browser_transport,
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
                    return ActivityResult.skip(
                        "未导入 QC 登录态，无法读取道聚城绑定角色", details=details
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
                service = RoleBindingService(ctx, dummy)
                try:
                    if config.get("role_proof"):
                        # Milo 白模板自动绑定需要 ams_md5str / ams_checkparam 校验串
                        role = service.resolve_role_with_proof(details)
                    else:
                        role = service.resolve_role()
                except ActivityError as exc:
                    if not optional_role and (
                        "绑定大区" in str(exc) or "绑定角色" in str(exc)
                    ):
                        return ActivityResult.skip(
                            "道聚城未绑定 DNF 角色，跳过活动", details=details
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
                            "role_md5str": getattr(role, "md5str", "") or "",
                            "role_checkparam": getattr(role, "checkparam", "") or "",
                            "role_force_id": getattr(role, "force_id", "") or "",
                        }
                    )
                    details.append(f"使用道聚城角色：{role.service_name}-{role.role_name}")
            client.set_variables(variables)

        windows = engine._active_windows(config, ctx.timezone)
        if not windows:
            return ActivityResult.skip("当前不在活动开放时间，跳过", details=details)

        if browser_transport is not None:
            from app.activities.browser_client import BrowserUnavailableError

            try:
                browser_transport.start()
            except BrowserUnavailableError as exc:
                browser_transport.close()
                return ActivityResult(
                    False, str(exc), details=details, category="internal"
                )
            except Exception as exc:  # noqa: BLE001
                browser_transport.close()
                return ActivityResult(
                    False,
                    f"浏览器初始化失败：{type(exc).__name__}: {exc}",
                    details=details,
                    category="internal",
                )

        try:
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
        finally:
            if browser_transport is not None:
                browser_transport.close()

        return engine.finish_activity_result(
            self.name,
            details,
            trace,
            declared_reward_action=engine._declares_reward_action(config.get("steps")),
        )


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
                "manual_required": bool(config.get("manual_required")),
                "settings_schema": list(config.get("settings_schema") or []),
                "settings_meta": (
                    config.get("settings_meta")
                    if isinstance(config.get("settings_meta"), dict)
                    else {}
                ),
                # 注册但标记不可用，让看板能显示原因，执行前由 runner 拦截
                "unavailable_reason": reason,
                "config": config,
            },
        )
        register(activity_class, configured=True)
