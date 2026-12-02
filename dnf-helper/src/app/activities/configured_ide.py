"""配置驱动的 IDE 活动引擎：由 JSON 描述活动步骤，Python 只负责通用执行。"""

from __future__ import annotations

import datetime
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.config_loader import load_activity_configs
from app.activities.errors import ActivityError
from app.activities.ide import IdeClient
from app.activities.registry import register
from app.core.timeutil import now_in_tz, resolve_tz
from app.http.tencent import make_device_id
from app.services.role_binding import RoleBindingService


def _render(value: str, variables: dict[str, str]) -> str:
    result = value
    for key, item in variables.items():
        result = result.replace("{" + key + "}", str(item))
    return result


def _active_windows(config: dict[str, Any], timezone: str) -> list[dict[str, str]]:
    windows = config.get("time_windows")
    if not windows:
        return [{}]
    tz = resolve_tz(timezone)
    now = now_in_tz(tz)
    active: list[dict[str, str]] = []
    for window in windows:
        start = datetime.datetime.fromisoformat(window["start"]).replace(tzinfo=tz)
        end = datetime.datetime.fromisoformat(window["end"]).replace(tzinfo=tz)
        if start <= now <= end:
            variables = window.get("vars") or {}
            active.append({str(k): str(v) for k, v in variables.items()})
    return active


class ConfiguredIdeActivity(Activity):
    """由 JSON 配置定义的 IDE 活动；具体实例由 register_configured_activities 生成。"""

    config: dict[str, Any] = {}

    def run(self, ctx: ActivityContext) -> ActivityResult:
        config = self.config
        details: list[str] = []
        client = IdeClient(
            http=ctx.http,
            activity_id=config["activity_id"],
            act_url=config["url"],
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or make_device_id(),
            details=details,
        )

        if config.get("role_binding"):
            if not (ctx.openid and ctx.access_token):
                return ActivityResult(
                    True, "未导入 QC 登录态，无法自动绑定活动角色", details=details
                )
            try:
                bound = RoleBindingService(ctx, client).ensure_bound(details)
            except ActivityError as exc:
                if "绑定大区" in str(exc) or "绑定角色" in str(exc):
                    return ActivityResult(
                        True, "道聚城未绑定 DNF 角色，跳过活动", details=details
                    )
                raise
            if not bound:
                return ActivityResult(
                    True, "道聚城未绑定 DNF 角色，跳过活动", details=details
                )

        windows = _active_windows(config, ctx.timezone)
        if not windows:
            return ActivityResult(True, "当前不在活动开放时间，跳过", details=details)

        for variables in windows:
            for step in config["steps"]:
                label = _render(step["label"], variables)
                params = {
                    str(key): _render(str(value), variables)
                    for key, value in (step.get("params") or {}).items()
                }
                if step.get("expect_done"):
                    client.op_expect_done(
                        step["flow_id"],
                        label,
                        f"{label} 已完成",
                        f"{label} 已领取过/已结算，跳过",
                        extra=params or None,
                    )
                else:
                    client.op(step["flow_id"], label, extra=params or None)
                    details.append(f"{label} 已完成")

        return ActivityResult(True, f"{self.name}执行完成", details=details)


def register_configured_activities() -> None:
    """把 definitions/*.json 注册为运行期活动类。"""
    for config in load_activity_configs():
        if config.get("unavailable_reason"):
            continue
        class_name = f"Configured{config['code']}"
        activity_class = type(
            class_name,
            (ConfiguredIdeActivity,),
            {
                "code": config["code"],
                "name": config["name"],
                "description": config.get("description", ""),
                "config": config,
            },
        )
        register(activity_class)
