"""START 云游戏活动页（my.start.qq.com）公共协议层。

前端入口 ``my.start.qq.com/act/my_activity_v2`` 的活动配置与领奖流程：
- ``POST /capi/svip/act/query-act``：拉活动配置（免登录也能读），返回页面模块、
  任务元数据、AMS 抽奖 flow_id；
- ``POST /capi/paas/flow``：AMS 统一网关。任务状态、任务领取、抽奖券查询、
  抽奖都走这个接口，鉴权靠 ``start_token``（浏览器 ``.start.qq.com`` Cookie）。

任务状态值：1=未完成，2=可领取，3=已领取，4=无法完成，5=无法领取。
通用 AMS flow 在正式环境是「查询任务状态 1/559、通用领取 provide 1/558」；
任务领取另优先取任务自身 ``ams_cfg``。抽奖券与抽奖 flow 从活动配置
``ams_flow_id1`` / ``ams_flow_id2`` 动态读取，避免把 flow_id 硬编码进活动。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, unquote_plus, urlparse

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.http.client import HttpError

MY_BASE_URL = "https://my.start.qq.com"
QUERY_ACT_PATH = "/capi/svip/act/query-act"
PAAS_FLOW_PATH = "/capi/paas/flow"

# my_activity_v2 的 webpc 客户端类型；前端 platform 映射 windows/mac=1/2、webpc=5。
ACT_CLIENT_TYPE = 5
QUERY_STATUS_ACTIVITY_ID = 1
# 前端 main-182f79bf 的 7820 模块：正式环境 isProdApi() 时
# query_status=1/559、provide=1/558（测试环境两者对调）。写反会返回
# 31999 "system error"。
QUERY_STATUS_FLOW_ID = 559
PROVIDE_ACTIVITY_ID = 1
PROVIDE_FLOW_ID = 558

TASK_STATUS_NO = 1
TASK_STATUS_YES = 2
TASK_STATUS_RECEIVED = 3
TASK_STATUS_CANNOT_COMPLETE = 4
TASK_STATUS_CANNOT_PROVIDE = 5

_LOGIN_INVALID_CODES = {22001}
_GIFT_LIMIT_CODES = {-4004}
_BIND_CODES = {99998, 22060, 22061, 22069, 22076, 22077, 22078, 22079}
_RISK_WORDS = ("频繁", "过快", "风控", "操作太急")


def parse_start_token(raw: str) -> str:
    """从 token 原文 / Cookie 串 / 带 token 的 URL 中提取 ``start_token``。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if ";" in text and "=" in text and "start_token=" not in text:
        # 明显是 Cookie 串但没有 start_token，不能把整串当成 token 用。
        return ""
    if "start_token=" in text:
        if "://" in text:
            values = parse_qs(urlparse(text).query).get("start_token") or []
            if values:
                return values[0].strip().strip("\"'")
        for part in text.split(";"):
            key, sep, value = part.strip().partition("=")
            if sep and key.strip() == "start_token":
                return value.strip().strip("\"'")
        return ""
    return text.strip("\"'")


def require_start_token(ctx: ActivityContext) -> str:
    """取账号扩展凭证 start_token；缺失时抛 ``ValueError`` 供活动短路。"""
    token = parse_start_token(ctx.credentials.get("start_token", ""))
    if not token:
        raise ValueError(
            "未配置 START 云游戏 start_token，请在账号页「START 云游戏 → QQ 官方登录」"
            "扫码获取（或手工导入 Token）"
        )
    return token


def _headers(token: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "start_token": token,
    }


def json_object(value: Any) -> dict[str, Any]:
    """把可能是 JSON 字符串的字段解析成 dict。"""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _normalize_response(response: dict[str, Any]) -> dict[str, Any]:
    """展开 AMS 的 ``jData`` 包装，并把 code/message 归一到顶层。"""
    result = dict(response)
    data = json_object(response.get("data"))
    jdata = json_object(data.get("jData"))
    if jdata:
        code = jdata.get("code")
        if code is not None:
            result["code"] = code
        message = jdata.get("sMsg") or jdata.get("message")
        if message:
            result["message"] = message
        result["data"] = json_object(jdata.get("data"))
    elif data:
        result["data"] = data
    return result


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _error_kind(code: int, message: str) -> ErrorKind:
    if code in _LOGIN_INVALID_CODES or "登录态" in message or "login" in message.lower():
        return ErrorKind.LOGIN_INVALID
    if code in _GIFT_LIMIT_CODES or "已达上限" in message or "领取过" in message:
        return ErrorKind.ALREADY_DONE
    if code in _BIND_CODES or "绑定" in message:
        return ErrorKind.NOT_ELIGIBLE
    if any(word in message for word in _RISK_WORDS):
        return ErrorKind.RISK_CONTROL
    return ErrorKind.SERVER


def ensure_success(response: dict[str, Any], *, context: str) -> dict[str, Any]:
    """把 START/AMS 响应归一为 data；业务失败按错误分类抛 ``ActivityError``。"""
    normalized = _normalize_response(response)
    code = _as_int(normalized.get("code"))
    data = normalized.get("data")
    data_dict = data if isinstance(data, dict) else {}
    iret = _as_int(normalized.get("iRet")) or _as_int(data_dict.get("iRet"))
    if code == 0 and iret == 0:
        return data_dict
    message = (
        unquote_plus(
            str(normalized.get("message") or normalized.get("sMsg") or data_dict.get("sMsg") or "")
        )
        or f"{context}失败（code={code}, iRet={iret}）"
    )
    raise ActivityError(f"{context}失败：{message}", kind=_error_kind(code, message))


def _post(
    ctx: ActivityContext,
    path: str,
    *,
    token: str,
    body: dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        return ctx.http.post_json(
            f"{MY_BASE_URL}{path}",
            json=body,
            params=params,
            headers=_headers(token),
        )
    except HttpError as exc:
        raise ActivityError(f"START 云游戏请求失败：{exc}", kind=ErrorKind.NETWORK) from exc


def query_act(ctx: ActivityContext, token: str, group_id: int, act_id: int) -> dict[str, Any]:
    """拉活动配置；这个接口即使不登录也会返回静态配置。"""
    response = _post(
        ctx,
        QUERY_ACT_PATH,
        token=token,
        body={"group_id": str(group_id), "act_id": str(act_id), "start_token": token},
    )
    return ensure_success(response, context="查询 START 活动配置")


def paas_flow(
    ctx: ActivityContext,
    token: str,
    *,
    activity_id: int,
    flow_id: int,
    ext_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调用 AMS 统一网关；``ext_data`` 对应前端 Body 里的同名参数。"""
    response = _post(
        ctx,
        PAAS_FLOW_PATH,
        token=token,
        body={
            "activity_id": activity_id,
            "flow_id": flow_id,
            "start_token": token,
            "ext_data": ext_data or {},
        },
        params={"act_client_type": ACT_CLIENT_TYPE, "act_adtag": ""},
    )
    return ensure_success(response, context=f"AMS 流程 {activity_id}/{flow_id}")


def parse_activity_config(
    act_data: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """从配置里提取 DNF 元素参数与任务元数据（按 task_id 去重）。"""
    dnf_config: dict[str, Any] = {}
    tasks: dict[str, dict[str, Any]] = {}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            element_type = value.get("type")
            if element_type == "dnf":
                parsed = json_object(value.get("value"))
                if parsed:
                    dnf_config.update(parsed)
            for task in value.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                task_id = str(task.get("task_id") or "")
                if task_id:
                    tasks[task_id] = task
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(act_data.get("page") or act_data)
    return dnf_config, tasks


def task_ids(tasks: dict[str, dict[str, Any]]) -> list[str]:
    """稳定的任务 ID 列表，保证查询参数每次一致。"""
    return sorted(tasks)


def query_task_status(
    ctx: ActivityContext, token: str, ids: list[str]
) -> dict[str, dict[str, Any]]:
    """查询任务状态；返回 task_id -> 状态对象。"""
    if not ids:
        return {}
    data = paas_flow(
        ctx,
        token,
        activity_id=QUERY_STATUS_ACTIVITY_ID,
        flow_id=QUERY_STATUS_FLOW_ID,
        ext_data={"act_version": 1, "act_list": ",".join(ids)},
    )
    parsed = json_object(data)
    result: dict[str, dict[str, Any]] = {}
    for key, value in parsed.items():
        if isinstance(value, dict):
            result[str(key)] = value
    return result


def task_status_code(status: dict[str, Any]) -> int:
    """取任务状态数值，兼容字符串。"""
    return _as_int(status.get("task_status"))


def task_flow(task: dict[str, Any]) -> tuple[int, int]:
    """决定任务领取 flow：普通/会员任务用自身 ams_cfg，其余走通用 provide。"""
    if _as_int(task.get("present_type")) in (0, 1):
        return PROVIDE_ACTIVITY_ID, PROVIDE_FLOW_ID
    cfg = json_object(task.get("ams_cfg"))
    activity_id = _as_int(cfg.get("activity_id"))
    flow_id = _as_int(cfg.get("flow_id"))
    if activity_id and flow_id:
        return activity_id, flow_id
    return PROVIDE_ACTIVITY_ID, PROVIDE_FLOW_ID


def claim_task(
    ctx: ActivityContext, token: str, task_id: str, task: dict[str, Any]
) -> dict[str, Any]:
    """领取单个任务奖励。"""
    activity_id, flow_id = task_flow(task)
    return paas_flow(
        ctx,
        token,
        activity_id=activity_id,
        flow_id=flow_id,
        ext_data={"act_list": task_id},
    )


def query_ticket(ctx: ActivityContext, token: str, activity_id: int, flow_id: int) -> int:
    """查询 AMS 抽奖券数量；部分 flow 用 ``Used`` 字段表示剩余次数。"""
    data = paas_flow(ctx, token, activity_id=activity_id, flow_id=flow_id)
    value = data.get("ticket")
    if value is None:
        value = data.get("Used")
    return max(0, _as_int(value))


def lottery(ctx: ActivityContext, token: str, activity_id: int, flow_id: int) -> dict[str, Any]:
    """执行一次 AMS 抽奖，返回奖品 ID 与名称。"""
    data = paas_flow(ctx, token, activity_id=activity_id, flow_id=flow_id)
    return {
        "iPackageId": str(data.get("iPackageId") or ""),
        "sPackageName": str(data.get("sPackageName") or data.get("sMsg") or ""),
    }
