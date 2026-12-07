"""DNF 心悦赏光杯（tgclub / Ceiba 活动）。

页面：`https://act.xinyue.qq.com/tgclub/act/a7877647d51d64ca89201267262319f7c/index.html`，
activity_id=31743，biz_id=tgclub，``flow=1`` 走心悦 WPE 网关。

前端在 ``canvasConfig.quaFlowId=540244`` 上查询资格，返回的 ``holdList`` 以
flow_id 为 key；脚本按 ``remain`` 和 ``giftQualified`` 逐项领取，不硬编码礼包
flow。鉴权用 ``xy_openid``/``xy_token``，缺失时回退 QQ 主态 uin/skey；若能解析
道聚城绑定角色则随请求带上，未绑定时按活动页默认行为继续。
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.xinyue_wpe_common import (
    WPE_APPIDS,
    WPE_DONE_WORDS,
    is_appid_error,
    parse_wpe_data,
)
from app.http.tencent import qq_plain

WPE_URL = "https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
ACT_URL = (
    "https://act.xinyue.qq.com/tgclub/act/"
    "a7877647d51d64ca89201267262319f7c/index.html?closeTgclubTopBar=1"
)
BIZ_ID = "tgclub"
ACT_ID = 31743
GID = "1"
QUALIFICATION_FLOW = 540244

MAX_CLAIMS_PER_FLOW = 50
CLAIM_INTERVAL = 0.3
sleep = time.sleep

_LOGIN_WORDS = (
    "access token is expired",
    "login status verification failed",
    "登录态过期",
    "无效的登录态",
    "tourist mode",
    "游客模式",
)
_NOT_ELIGIBLE_CODES = {42001, 300011}
_NOT_ELIGIBLE_WORDS = (
    "不在白名单",
    "未绑定角色",
    "请先绑定角色",
    "没有绑定角色",
    "角色不存在",
)
_RISK_WORDS = ("操作过于频繁", "请求过于频繁", "请求过快", "访问频繁")


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _b64(text: str) -> str:
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def _inner_data(response: dict[str, Any]) -> dict[str, Any]:
    return parse_wpe_data(response.get("data"))


def _message(response: dict[str, Any], inner: dict[str, Any]) -> str:
    return str(inner.get("msg") or response.get("msg") or "")


def _error_kind(response: dict[str, Any], inner: dict[str, Any]) -> ErrorKind:
    text = f"{_as_int(response.get('ret'))} {_message(response, inner)}".lower()
    codes = (_as_int(response.get("ret")), _as_int(inner.get("ret")))
    if any(7000 <= code <= 7999 for code in codes) or any(
        word in text for word in _LOGIN_WORDS
    ):
        return ErrorKind.LOGIN_INVALID
    if any(code in _NOT_ELIGIBLE_CODES for code in codes) or any(
        word in text for word in _NOT_ELIGIBLE_WORDS
    ):
        return ErrorKind.NOT_ELIGIBLE
    if any(word in text for word in _RISK_WORDS):
        return ErrorKind.RISK_CONTROL
    return ErrorKind.SERVER


def _base_headers() -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "T-MODE": "true",
        "T-ACT-ENV": "production",
        "T-DEVICE-TYPE": "pc",
        "X-Request-Source": "ceiba",
        "x-request-id": uuid.uuid4().hex,
    }


def _has_xy_credential(ctx: ActivityContext) -> bool:
    return bool(
        ctx.credentials.get("xy_openid", "") and ctx.credentials.get("xy_token", "")
    )


def _headers(ctx: ActivityContext, appid: str = WPE_APPIDS[0]) -> dict[str, str] | None:
    headers = _base_headers()
    if _has_xy_credential(ctx):
        headers.update(
            {
                "T-ACCOUNT-TYPE": "qc",
                "T-APPID": appid,
                "T-OPENID": ctx.credentials.get("xy_openid", ""),
                "T-ACCESS-TOKEN": ctx.credentials.get("xy_token", ""),
            }
        )
        return headers
    uin = qq_plain(ctx.uin)
    if uin and ctx.skey:
        headers.update(
            {
                "T-ACCOUNT-TYPE": "qq",
                "T-APPID": "",
                "T-OPENID": uin,
                "T-ACCESS-TOKEN": ctx.skey,
            }
        )
        return headers
    return None


def _role_payload(ctx: ActivityContext, details: list[str]) -> dict[str, Any]:
    if not (ctx.openid and ctx.access_token):
        return {}
    from app.activities.ide import IdeClient
    from app.services.role_binding import RoleBindingService

    try:
        probe = IdeClient(
            http=ctx.http,
            activity_id=str(ACT_ID),
            act_url=ACT_URL,
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "xinyue",
            details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
    except Exception as exc:  # noqa: BLE001 - 角色解析失败不应阻断活动查询
        details.append(f"道聚城角色解析失败，按未绑定角色继续（{type(exc).__name__}）")
        return {}
    if role is None:
        details.append("道聚城未绑定 DNF 角色，按活动页默认角色继续")
        return {}
    details.append(f"使用道聚城绑定角色：{role.service_name}-{role.role_name}")
    service_id = _as_int(role.service_id)
    return {
        "game_open_id": qq_plain(ctx.uin),
        "game_app_id": "",
        "area_id": service_id,
        "plat_id": 2,
        "partition_id": service_id,
        "partition_name": _b64(role.service_name),
        "role_id": role.role_id,
        "role_name": _b64(role.role_name),
        "device": "pc",
        "flag": 0,
    }


def _flow_data() -> dict[str, Any]:
    return {
        "ceiba_plat_id": "pc",
        "gid": GID,
        "c_bind_club_id": "",
        "user_attach": json.dumps(
            {"nickName": "", "avatar": "", "avatarUrl": ""}, ensure_ascii=False
        ),
        "c_frontend_context": json.dumps({"via": "", "via_source": ""}, ensure_ascii=False),
        "cExtData": {},
    }


def _payload(flow_id: int, role: dict[str, Any]) -> dict[str, Any]:
    return {
        "biz_id": BIZ_ID,
        "act_id": ACT_ID,
        "flow_id": flow_id,
        "gid": GID,
        "role": role,
        "data": json.dumps(_flow_data(), ensure_ascii=False),
    }


def _request(
    ctx: ActivityContext, role: dict[str, Any], flow_id: int
) -> dict[str, Any]:
    params = {"flowId": flow_id, "actId": ACT_ID}
    payload = _payload(flow_id, role)
    response: dict[str, Any] = {}
    if _has_xy_credential(ctx):
        for appid in WPE_APPIDS:
            headers = _headers(ctx, appid)
            if headers is None:  # pragma: no cover - xy 凭证存在时必返回 headers
                break
            response = ctx.http.post_json(
                WPE_URL, json=payload, headers=headers, params=params
            )
            if not is_appid_error(response):
                return response
        return response
    headers = _headers(ctx)
    if headers is None:  # pragma: no cover - run() 已提前校验
        return {"ret": 7006, "msg": "tourist mode", "data": {}}
    return ctx.http.post_json(WPE_URL, json=payload, headers=headers, params=params)


def _hold_list(response: dict[str, Any]) -> dict[str, Any]:
    holds = _inner_data(response).get("holdList")
    if isinstance(holds, str):
        try:
            holds = json.loads(holds)
        except (TypeError, ValueError):
            return {}
    return holds if isinstance(holds, dict) else {}


def _claimable(holds: dict[str, Any]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for key, raw in holds.items():
        if not str(key).strip().isdigit():
            continue
        flow_id = int(key)
        if flow_id == QUALIFICATION_FLOW or not isinstance(raw, dict):
            continue
        remain = _as_int(raw.get("remain"))
        if remain <= 0:
            continue
        qualified = raw.get("giftQualified")
        if qualified is not None and _as_int(qualified) != 1:
            continue
        result.append((flow_id, remain))
    return sorted(result)


@register
class XinyueShangguangCupActivity(Activity):
    start_time = "2026-12-04 00:00:00"
    end_time = "2026-12-25 23:59:59"
    """按 WPE 资格列表领取心悦赏光杯的全部可领礼包。"""

    code = "xinyue_shangguang_cup"
    name = "心悦赏光杯"
    description = (
        "心悦 tgclub「DNF赏光杯」：从资格 flow 动态领取 holdList 中的可领礼包；"
        "需 xy_openid/xy_token 或 QQ 登录态，可选道聚城绑定角色"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        if _headers(ctx) is None:
            return ActivityResult.skip(
                "未配置心悦票据 xy_openid/xy_token 或 QQ 登录态，跳过心悦赏光杯",
                details=details,
            )

        role = _role_payload(ctx, details)
        role_detail = (
            f"已解析道聚城角色（{len(role)} 字段）"
            if role
            else "未解析道聚城角色，按活动页默认角色继续"
        )
        _emit(ctx, "道聚城绑定角色", "success" if role else "skipped", role_detail)

        query = _request(ctx, role, QUALIFICATION_FLOW)
        inner = _inner_data(query)
        if _as_int(query.get("ret")) != 0 or _as_int(inner.get("ret")) != 0:
            kind = _error_kind(query, inner)
            message = _message(query, inner) or "查询活动资格失败"
            details.append(f"查询活动资格失败：{message}")
            if kind is ErrorKind.NOT_ELIGIBLE:
                _emit(ctx, "查询活动资格", "skipped", message)
                return ActivityResult.skip(
                    f"心悦赏光杯当前不符合参与条件（{message}）", details=details
                )
            _emit(ctx, "查询活动资格", "failed", message)
            raise ActivityError(
                f"查询活动资格失败: {message}", kind=kind, details=details
            )

        holds = _hold_list(query)
        flows = _claimable(holds)
        details.append(f"资格列表包含 {len(holds)} 项，其中可领取 {len(flows)} 项")
        _emit(
            ctx,
            "查询活动资格",
            "success" if flows else "skipped",
            f"资格 {len(holds)} 项，可领取 {len(flows)} 项",
        )
        if not flows:
            return ActivityResult.skip(
                "心悦赏光杯当前没有可领取礼包", details=details
            )

        claimed = 0
        skipped = 0
        for flow_id, remain in flows:
            label = f"领取-flow:{flow_id}"
            times = min(remain, MAX_CLAIMS_PER_FLOW)
            for index in range(times):
                _emit(ctx, label, "running", f"第 {index + 1}/{times} 次")
                response = _request(ctx, role, flow_id)
                result = _inner_data(response)
                message = _message(response, result)
                success = (
                    _as_int(response.get("ret")) == 0
                    and _as_int(result.get("ret")) == 0
                )
                if success:
                    claimed += 1
                    detail = message or "领取成功"
                    details.append(f"flow {flow_id}：{detail}")
                    _emit(ctx, label, "success", detail)
                elif (
                    any(word in message for word in WPE_DONE_WORDS)
                    or _error_kind(response, result) is ErrorKind.NOT_ELIGIBLE
                ):
                    skipped += 1
                    detail = message or "当前不可领取，跳过"
                    details.append(f"flow {flow_id}：{detail}")
                    _emit(ctx, label, "skipped", detail)
                    break
                else:
                    kind = _error_kind(response, result)
                    detail = message or "礼包领取失败"
                    details.append(f"flow {flow_id}：{detail}")
                    _emit(ctx, label, "failed", detail)
                    raise ActivityError(
                        f"flow {flow_id} 领取失败: {detail}",
                        kind=kind,
                        details=details,
                    )
                if index + 1 < times:
                    sleep(CLAIM_INTERVAL)

        summary = f"心悦赏光杯领取 {claimed} 项，跳过 {skipped} 项"
        details.append(summary)
        return ActivityResult(
            True, summary, details=details, skipped=claimed == 0
        )
