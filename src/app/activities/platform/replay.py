"""离线回放（实验）：用录制样本驱动生成的定义，不发出真实请求。

``replay_activity`` 复用正式步骤引擎与 ``ConfiguredHttpClient``，只把传输层
替换为 ``ReplayHttp``（按 URL/方法/参数匹配录制响应）。支持两种模式：

- 默认完整回放：查询与领取都执行；
- ``readonly_only=True``：只读试跑，``op`` 写操作记为跳过（仅 query 与声明了
  ``readonly: true`` 的请求执行）。

这使「生成的活动定义是否可用」可以在不冒真实领奖风险的情况下验证。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

from app.activities import configured_ide as engine
from app.activities.base import ActivityContext
from app.activities.config_loader import validate_config_data
from app.activities.errors import ActivityError
from app.activities.http_client import ConfiguredHttpClient, context_variables


@dataclass
class ReplayResult:
    ok: bool
    message: str
    details: list[str] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    skipped: bool = False
    kind: str = ""


def _normalize_params(params: Any) -> dict[str, str]:
    if not isinstance(params, dict):
        return {}
    return {str(key): str(value) for key, value in params.items()}


# 这些参数在定义里由占位符/认证插件按账号现填，回放时只要求键存在，不比较值
_VOLATILE_PARAM_KEYS = frozenset(
    {
        "token",
        "userid",
        "user_id",
        "uin",
        "areaid",
        "serverid",
        "originalroleid",
        "servername",
        "rolename",
        "openid",
        "access_token",
        "skey",
        "ticket",
        # 账号/设备相关或运行时生成的参数：值随账号与时间变化，回放只校验键存在
        "roleid",
        "role_id",
        "cuin",
        "crand",
        "cdeviceid",
        "g_tk",
        "smilotag",
        # 登仙录「测一测本命法宝」的图片编号由前端随机生成
        "itemid",
    }
)


def _params_match(recorded: dict[str, str], wanted: dict[str, str]) -> bool:
    """定义渲染出的参数必须与录制样本一致；录制里的页面噪音参数可多出来。"""
    for key, value in wanted.items():
        if key.lower() in _VOLATILE_PARAM_KEYS:
            continue
        if key not in recorded or recorded[key] != value:
            return False
    return True


class ReplayHttp:
    """按录制样本回放响应；找不到匹配样本时抛 ``ActivityError``。"""

    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self._calls = [dict(call) for call in calls]
        self._used = [False] * len(self._calls)
        self.calls: list[dict[str, Any]] = []

    def _consume(
        self, method: str, url: str, params: Any = None
    ) -> dict[str, Any]:
        wanted = _normalize_params(params)
        candidates: list[int] = []
        for index, call in enumerate(self._calls):
            if str(call.get("url") or "") != url:
                continue
            recorded_method = str(call.get("method") or "").upper()
            if recorded_method and recorded_method != method:
                continue
            recorded_params = _normalize_params(call.get("params"))
            if recorded_params and wanted and not _params_match(recorded_params, wanted):
                continue
            candidates.append(index)
        # 优先消费未用过的样本；同一请求被重复调用（如多次查询状态）时复用已用样本
        chosen = next((index for index in candidates if not self._used[index]), None)
        if chosen is None and candidates:
            chosen = candidates[0]
        if chosen is not None:
            self._used[chosen] = True
            self.calls.append(
                {"method": method, "url": url, "params": _normalize_params(params)}
            )
            return self._calls[chosen]
        raise ActivityError(f"回放样本缺少匹配响应: {method} {url}")

    def _response_json(self, call: dict[str, Any]) -> dict[str, Any]:
        response = call.get("response")
        if isinstance(response, dict):
            return response
        if isinstance(response, str):
            try:
                parsed = json.loads(response)
            except ValueError:
                return {"raw": response}
            if isinstance(parsed, dict):
                return parsed
            return {"raw": response}
        return {"raw": ""}

    def _response_text(self, call: dict[str, Any]) -> str:
        if "text" in call and call["text"] is not None:
            return str(call["text"])
        response = call.get("response")
        if isinstance(response, str):
            return response
        return json.dumps(response or {}, ensure_ascii=False)

    def get_json(self, url: str, params: Any = None, **_kwargs: Any) -> dict[str, Any]:
        return self._response_json(self._consume("GET", url, params))

    def get_text(self, url: str, params: Any = None, **_kwargs: Any) -> str:
        return self._response_text(self._consume("GET_TEXT", url, params))

    def post_form(self, url: str, data: Any = None, **_kwargs: Any) -> dict[str, Any]:
        return self._response_json(self._consume("POST_FORM", url, data))

    def post_form_text(self, url: str, data: Any = None, **_kwargs: Any) -> str:
        return self._response_text(self._consume("POST_FORM_TEXT", url, data))

    def post_json(
        self, url: str, json: Any = None, params: Any = None, **_kwargs: Any
    ) -> dict[str, Any]:
        return self._response_json(self._consume("POST_JSON", url, params))

    def close(self) -> None:
        pass


def replay_activity(
    config: dict[str, Any],
    fixture: dict[str, Any] | list[dict[str, Any]],
    *,
    credentials: dict[str, str] | None = None,
    variables: dict[str, Any] | None = None,
    readonly_only: bool = False,
) -> ReplayResult:
    """离线回放一份活动定义；``fixture`` 可传 ``{"calls": [...]}`` 或 calls 列表。"""
    raw_calls = fixture.get("calls") if isinstance(fixture, dict) else fixture
    calls = [dict(call) for call in (raw_calls or [])]
    resolved = validate_config_data(copy.deepcopy(config), "回放配置")
    creds = {
        str(key): f"replay-{key}"
        for key in (resolved.get("required_credentials") or [])
        if str(key)
    }
    creds.update(credentials or {})
    http = ReplayHttp(calls)
    ctx = SimpleNamespace(
        account=SimpleNamespace(id=1, name="回放账号"),
        uin="o123456",
        skey="replay_skey",
        openid="replay_openid",
        access_token="replay_token",
        cookies="",
        djc_skey="",
        credentials=creds,
        device_id="replay-device",
        http=http,
        platform="qq",
        timezone="Asia/Shanghai",
    )
    variables_map = context_variables(cast(ActivityContext, ctx), "replay")
    # 配置声明的专属设置默认值先注入，fixture / 调用方 variables 可再覆盖（便于测不同设置分支）
    from app.activities.config_settings import setting_variables

    variables_map.update(
        setting_variables(
            resolved.get("settings_schema") or [], ctx.credentials
        )
    )
    if isinstance(fixture, dict) and isinstance(fixture.get("variables"), dict):
        variables_map.update(fixture["variables"])
    variables_map.update(variables or {})
    details: list[str] = []
    trace: list[dict[str, Any]] = []
    client = ConfiguredHttpClient(
        ctx=ctx,  # type: ignore[arg-type]
        requests=resolved.get("requests") or {},
        variables=variables_map,
        details=details,
        trace=trace,
        replay_mode=True,
    )
    label = "（只读试跑）" if readonly_only else ""
    try:
        windows = engine._active_windows(resolved, ctx.timezone)
        if not windows:
            return ReplayResult(
                True,
                "当前不在活动开放时间，跳过",
                details=details,
                variables=variables_map,
                trace=trace,
                skipped=True,
                kind="not_open",
            )
        for window_vars in windows:
            variables_map.update(window_vars)
            client.set_variables(variables_map)
            engine._execute_steps(
                resolved["steps"],
                variables_map,
                client,
                details,
                readonly_only=readonly_only,
            )
    except engine._SkipActivity as exc:
        return ReplayResult(
            True,
            str(exc),
            details=details,
            variables=variables_map,
            trace=trace,
            skipped=True,
        )
    except ActivityError as exc:
        return ReplayResult(
            False,
            str(exc),
            details=details,
            variables=variables_map,
            trace=trace,
            kind=str(exc.kind),
        )
    name = str(resolved.get("name") or "活动")
    if readonly_only and not trace:
        return ReplayResult(
            True,
            f"{name}（只读试跑）：没有可执行的只读请求，写操作已全部跳过",
            details=details,
            variables=variables_map,
            trace=trace,
            skipped=True,
            kind="readonly_skipped",
        )
    return ReplayResult(
        True,
        f"{name}{label}回放完成",
        details=details,
        variables=variables_map,
        trace=trace,
    )
