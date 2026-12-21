"""Milo（AMS 白模板）活动公共协议层。

``dnf.qq.com/cp/`` 下的白模板活动页面不直接写死 flow_id，而是在
``Milo.emit({actId, token, sData})`` 里用短 token 从活动描述文件
``//<host>/comm-htdocs/js/ams/actDesc/<actId 后三位>/<actId>/act.desc.js``
换出真实 ``iFlowId``，再向活动描述中的 ``sAmeMobileUrl`` POST 表单。

本模块封装这条链路里与具体活动无关的部分：cookie/g_tk、公共请求参数、
响应解码与错误分级。具体活动的 actId/token→flow 映射放在各自适配器里。
"""

from __future__ import annotations

import random
import string
import time
from typing import Any

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.http.client import HttpError
from app.http.tencent import calc_g_tk, triple_quote


def _encode_proof(value: str) -> str:
    """对应 Milo ``encodeURIComponent``（POST form 里的校验串）。"""
    from urllib.parse import quote

    return quote(value, safe="")

# 默认参数取自 a20261102wegame 的 act.desc.js；具体活动可显式覆盖。
DEFAULT_AMS_URL = "https://x6m5.ams.game.qq.com/ams/ame/amesvr"
DEFAULT_SERVICE_TYPE = "dnf"
DEFAULT_DEPARTMENT = "group_3_5"
DEFAULT_TARGET_APPID = "wx59d0befe3cd8bedb"

_PAGE_URL = "https://dnf.qq.com/cp/a20261102wegame/index.html"

_LOGIN_WORDS = ("请先登录", "请重新登录", "登录失效", "登录态过期", "登录信息已失效")
_BIND_WORDS = ("请先绑定角色", "未绑定角色", "没有绑定角色", "绑定角色")
_NOT_ELIGIBLE_WORDS = (
    "未完成",
    "尚未完成",
    "未达到",
    "未满足",
    "条件不足",
    "次数不足",
    "次数已用完",
    "资格不足",
    "不符合条件",
    "活动已结束",
    "领取已结束",
    # 分周/分期开放的奖励：未到开放时间属可预期跳过，不能当成硬失败
    # 中断整批领取（否则后续任务与领取列表全部不执行）。
    "暂未开放",
    "尚未开放",
    "未开放领取",
    "暂不可领",
    "未到领取时间",
)
_RISK_WORDS = (
    "操作频繁",
    "操作过于频繁",
    "请求频繁",
    "请求过于频繁",
    "访问频繁",
    "操作过快",
    "请求过快",
)
_DONE_WORDS = ("已领取", "已兑换", "已参加", "重复领取", "已达上限")


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _message(response: dict[str, Any]) -> str:
    for key in ("sMsg", "msg"):
        value = response.get(key)
        if value:
            return str(value)
    return ""


def _serial_num(service_type: str, activity_id: str, flow_id: str) -> str:
    """对应 Milo ``Tg.util.serialNum``：AMS-业务-MMDDHHMMSS-6 随机-活动-流程。"""
    suffix = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(6))
    return f"AMS-{service_type}-{time.strftime('%m%d%H%M%S')}-{suffix}-{activity_id}-{flow_id}"


def _auth(ctx: ActivityContext) -> tuple[str, int]:
    """返回 (cookie 串, g_tk)。优先 QQ 主态 uin/skey，其次 QC 互联凭证。"""
    if ctx.skey:
        return (
            f"uin={ctx.uin}; skey={ctx.skey};",
            calc_g_tk(ctx.skey),
        )
    if ctx.openid and ctx.access_token:
        # Milo SDK 在缺少 skey时用默认的 "a1b2c3" 算 g_tk，这里保持一致。
        return (
            f"acctype=qc; appid=101491592; openid={ctx.openid}; "
            f"access_token={ctx.access_token};",
            calc_g_tk("a1b2c3"),
        )
    raise ActivityError("缺少 QQ 主态 skey 或 QC 互联登录态", kind=ErrorKind.LOGIN_INVALID)


def classify_error(response: dict[str, Any]) -> ErrorKind:
    """按 Milo 解码后的 ``flowRet`` / ``modRet`` 判定错误类型。"""
    flow = response.get("flowRet") or {}
    module = response.get("modRet") or {}
    flow_code = _as_int(flow.get("iRet", response.get("ret", -1)))
    module_code = _as_int(module.get("ret", module.get("iRet", -1)))
    text = " ".join(
        filter(
            None,
            (
                _message(flow),
                _message(module),
                str(response.get("msg") or ""),
                str(module.get("sMsg") or ""),
            ),
        )
    )
    if flow_code == 3 and "actid or flowid" in text.lower():
        return ErrorKind.SERVER  # 活动/流程配置不匹配，不是登录态问题
    if module_code == 101 or any(word in text for word in _LOGIN_WORDS):
        return ErrorKind.LOGIN_INVALID
    if (
        module_code in (-9998, 99998)
        or any(word in text for word in _BIND_WORDS)
        or any(word in text for word in _NOT_ELIGIBLE_WORDS)
    ):
        return ErrorKind.NOT_ELIGIBLE
    if any(word in text for word in _RISK_WORDS):
        return ErrorKind.RISK_CONTROL
    if any(word in text for word in _DONE_WORDS):
        return ErrorKind.ALREADY_DONE
    return ErrorKind.SERVER


def response_message(response: dict[str, Any]) -> str:
    """取用户可读的服务端文案，优先业务层 modRet。"""
    module = response.get("modRet") or {}
    return (
        _message(module)
        or _message(response.get("flowRet") or {})
        or _message(response)
        or "未知响应"
    )


def ok(response: dict[str, Any]) -> bool:
    """flowRet 与 modRet 同时为 0 才算业务成功。"""
    flow = response.get("flowRet") or {}
    module = response.get("modRet") or {}
    return _as_int(flow.get("iRet", response.get("ret", -1))) == 0 and (
        not module or _as_int(module.get("ret", module.get("iRet", -1))) == 0
    )


def jdata(response: dict[str, Any]) -> dict[str, Any]:
    """业务数据：按各 AMS 网关的实际返回位置取 ``jData``。

    已见三种形态：初始化/抽奖在 ``modRet.jData``（a20261126covers 等新网关）
    或 ``details.jData``（旧网关），绑定查询在顶层 ``jData``。逐个非空的
    dict 才是有效业务数据，不能取第一个空 dict 就返回。
    """
    candidates = (
        (response.get("modRet") or {}).get("jData"),
        (response.get("details") or {}).get("jData"),
        response.get("jData"),
    )
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate:
            return candidate
    return {}


def _hold_int(hold: dict[str, Any], key: str, default: int = 0) -> int:
    try:
        return int(hold.get(key, default))
    except (TypeError, ValueError):
        return default


def is_used(hold: Any) -> bool:
    """资格是否已被用尽：iUsedNum>0 或 iLeftNum<=0（缺失时用 iTotalNum 兜底）。"""
    if not isinstance(hold, dict):
        return False
    if _hold_int(hold, "iUsedNum") > 0:
        return True
    # 只有明确给出剩余/总次数时才按次数判断；缺失时不能当作「已用尽」。
    if "iLeftNum" not in hold and "iTotalNum" not in hold:
        return False
    key = "iLeftNum" if "iLeftNum" in hold else "iTotalNum"
    return _hold_int(hold, key) <= 0


def left_num(hold: Any) -> int:
    if not isinstance(hold, dict):
        return 0
    key = "iLeftNum" if "iLeftNum" in hold else "iTotalNum"
    return _hold_int(hold, key)


def call(
    ctx: ActivityContext,
    *,
    label: str,
    flow_id: str | int,
    activity_id: str,
    sdata: dict[str, Any] | None = None,
    service_type: str = DEFAULT_SERVICE_TYPE,
    department: str = DEFAULT_DEPARTMENT,
    sdid: str = "",
    target_appid: str = DEFAULT_TARGET_APPID,
    extra: dict[str, str] | None = None,
    page_url: str = _PAGE_URL,
) -> dict[str, Any]:
    """调用一个 Milo AMS 流程；失败时抛 ``ActivityError``。"""
    cookie, g_tk = _auth(ctx)
    flow = str(flow_id)
    common = {
        "sServiceType": service_type,
        "iActivityId": activity_id,
        "sServiceDepartment": department,
    }
    params = {**common, **({"sSDID": sdid} if sdid else {})}
    data: dict[str, str] = {
        **common,
        "iFlowId": flow,
        "g_tk": str(g_tk),
        "e_code": "0",
        "g_code": "0",
        "eas_url": page_url,
        "eas_refer": "",
        "sMiloTag": _serial_num(service_type, activity_id, flow),
        "needGopenid": "1",
        "isPreengage": "1",
        "ams_targetappid": target_appid,
    }
    for key, value in (sdata or {}).items():
        data[key] = str(value)
    if extra:
        data.update(extra)

    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": page_url,
        "Origin": "https://dnf.qq.com",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
    }
    try:
        response = ctx.http.post_form(
            DEFAULT_AMS_URL, data, cookies=cookie, headers=headers, params=params
        )
    except HttpError as exc:
        raise ActivityError(f"{label}网络异常: {exc}", kind=ErrorKind.NETWORK) from exc

    _emit(ctx, label, "success" if ok(response) else "failed", response_message(response))
    if not ok(response):
        raise ActivityError(
            f"{label}失败: {response_message(response)}",
            kind=classify_error(response),
            details=[f"iFlowId={flow}"],
        )
    return response


def _bind_query_has_role(data: dict[str, Any]) -> bool:
    """判定 bindQuery 返回里是否真有绑定角色，与前端 ``applyRole`` 对齐。

    根因回归：真实 bindQuery 的 jData 恒带 ``iRet``/``sMsg`` 状态字段，
    未绑定时是 ``{"iRet":"0","sMsg":"ok","bindarea":null}``——非空但没有角色。
    旧实现用「jData 非空」判已绑定，导致登仙录未绑大区时跳过 commit，
    领奖接口全报「请刷新页面，先绑定大区」。

    前端 ``ACT.fun.applyRole`` 的唯一标准是 ``roleName`` 非空，且兼容
    ``data.role.roleName`` / ``data.roleName`` / ``sRoleName``；
    ``RoleBindingService.ensure_bound`` 则认 ``bindarea`` 字典里的
    ``FroleId``/``Farea``。这里把两种真实形态都覆盖：
    - ``bindarea`` + ``FroleId``/``Farea``/``FroleName``（封面挑战/wegame 狂欢实测）
    - ``roleName``/``sRoleName``（顶层或 ``role``/``data`` 子对象）

    仅 ``iRet``/``sMsg``、空 dict、``bindarea: null`` 一律判未绑定。
    """
    if not isinstance(data, dict) or not data:
        return False
    bindarea = data.get("bindarea")
    if isinstance(bindarea, dict) and bindarea:
        if bindarea.get("FroleId") or bindarea.get("Farea") or bindarea.get("FroleName"):
            return True
    for holder in (data, data.get("role"), data.get("data")):
        if isinstance(holder, dict):
            for key in ("roleName", "sRoleName", "FroleName"):
                if str(holder.get(key) or "").strip():
                    return True
    return False


def ensure_role_bound(
    ctx: ActivityContext,
    *,
    details: list[str],
    query_flow: str,
    commit_flow: str,
    activity_id: str,
    sdid: str = "",
    page_url: str = _PAGE_URL,
) -> bool:
    """确保 Milo 活动已绑定道聚城 DNF 角色。

    前端 ``bindArea()`` 用托管弹层选角色，弹层回调把 ``md5str/checkparam``
    改名成 ``ams_md5str/ams_checkparam`` 后提交。这两个校验串来自 AMS 角色查询
    接口 ``comm.aci.game.qq.com/main?game=dnf&sCloudApiName=ams.gameattr.role``，
    项目里 ``RoleBindingService._fetch_proof()`` 已经能纯 HTTP 拿到，因此绑定
    完全可脚本化，不需要浏览器弹层。

    返回是否完成绑定检查；道聚城未绑定角色时返回 False 并由调用方跳过。
    """
    from app.services.role_binding import RoleBindingService

    query = call(
        ctx,
        label="查询绑定角色",
        flow_id=query_flow,
        activity_id=activity_id,
        sdid=sdid,
        sdata={"query": "true"},
        page_url=page_url,
    )
    # 不能只看 jData 非空：未绑定时 jData 带 iRet/sMsg 但 bindarea=null，
    # 必须按真实角色信息判定（见 _bind_query_has_role），否则会跳过 commit。
    if _bind_query_has_role(jdata(query)):
        details.append("活动角色已绑定")
        _emit(ctx, "绑定角色", "skipped", "已绑定")
        return True

    service = RoleBindingService(ctx)
    role = service.resolve_role_with_proof(details)
    if role is None:
        message = "道聚城未绑定 DNF 角色，无法自动绑定活动角色"
        details.append(message)
        _emit(ctx, "绑定角色", "skipped", message)
        return False

    extra = {
        "sRoleId": role.role_id,
        "sRoleName": triple_quote(role.role_name),
        "sArea": role.service_id,
        "sPartition": role.area_id,
        "sAreaName": triple_quote(role.service_name),
        "ams_md5str": _encode_proof(role.md5str),
        "ams_checkparam": _encode_proof(role.checkparam),
    }
    call(
        ctx,
        label="自动绑定活动角色",
        flow_id=commit_flow,
        activity_id=activity_id,
        sdid=sdid,
        sdata={"query": "false"},
        extra=extra,
        page_url=page_url,
    )
    detail = f"已自动绑定活动角色：{role.service_name}-{role.role_name}"
    details.append(detail)
    _emit(ctx, "绑定角色", "success", detail)
    return True
