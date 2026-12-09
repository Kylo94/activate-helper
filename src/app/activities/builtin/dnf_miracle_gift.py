"""DNF 神迹冒险家专属见面礼（gbot / Ceiba 活动）。

页面：`https://act.gbot.qq.com/gbot/act/a28ce67a73a8847e6ac715be7ae1b1a74/index.html`，
act_id=30404，biz_id=gbot。资格与领取都走心悦 WPE 网关
``/amp2.WPESrv/WPEIndex``，按 flow_id 区分业务动作。

鉴权优先用道聚城票据映射的心悦三件套（xy_openid/xy_token，appid 1101958653），
缺失时回退到 QQ 主态 uin/skey。四个领奖按钮都无需绑定角色，资格由 flow 506314
的 holdList 返回；每个礼包用 remain/giftQualified 判断是否领取。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.xinyue_wpe_common import WPE_APPIDS, WPE_DONE_WORDS
from app.http.tencent import qq_plain

WPE_URL = "https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
ACT_ID = 30404
BIZ_ID = "gbot"
GID = "1"
QUALIFICATION_FLOW = 506314

# 页面上四个 c-button-reward；前两个是主视觉按钮，后两个在多状态容器子槽位里。
GIFT_FLOWS = (506461, 506464, 506645, 506646)
GIFT_LABELS = {
    506461: "见面礼 A",
    506464: "见面礼 B",
    506645: "抽奖礼包 A",
    506646: "抽奖礼包 B",
}

_LOGIN_WORDS = (
    "access token is expired",
    "无效的登录态",
    "登录态过期",
    "login status verification failed",
)
_ALREADY_WORDS = WPE_DONE_WORDS + ("已领取过", "已经领取过", "领取次数已达上限")


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _inner_data(response: dict[str, Any]) -> dict[str, Any]:
    data = response.get("data")
    if isinstance(data, dict):
        return data
    if isinstance(data, str):
        try:
            parsed = json.loads(data or "{}")
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _message(response: dict[str, Any], inner: dict[str, Any]) -> str:
    return str(inner.get("msg") or response.get("msg") or "")


def _error_kind(response: dict[str, Any], inner: dict[str, Any]) -> ErrorKind:
    text = f"{response.get('ret', '')} {_message(response, inner)}".lower()
    if _as_int(response.get("ret")) in range(7000, 8000) or any(
        word in text for word in _LOGIN_WORDS
    ):
        return ErrorKind.LOGIN_INVALID
    return ErrorKind.SERVER


def _headers(ctx: ActivityContext) -> dict[str, str] | None:
    headers = {
        "Content-Type": "application/json",
        "T-MODE": "true",
        "X-Request-Source": "ceiba",
        "T-DEVICE-TYPE": "pc",
        "x-request-id": uuid.uuid4().hex,
    }
    openid = ctx.credentials.get("xy_openid", "")
    token = ctx.credentials.get("xy_token", "")
    if openid and token:
        headers.update(
            {
                "T-ACCOUNT-TYPE": "qc",
                "T-APPID": WPE_APPIDS[0],
                "T-OPENID": openid,
                "T-ACCESS-TOKEN": token,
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


def _payload(flow_id: int) -> dict[str, Any]:
    data = {
        "ceiba_plat_id": "android",
        "gid": GID,
        "c_bind_club_id": "",
        "user_attach": json.dumps({"nickName": "", "avatar": "", "avatarUrl": ""}),
        "c_frontend_context": json.dumps({"via": "", "via_source": ""}),
    }
    return {
        "biz_id": BIZ_ID,
        "act_id": ACT_ID,
        "flow_id": flow_id,
        "gid": GID,
        "role": {},
        "data": json.dumps(data, ensure_ascii=False),
    }


def _request(
    ctx: ActivityContext, headers: dict[str, str], flow_id: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    response = ctx.http.post_json(
        WPE_URL,
        json=_payload(flow_id),
        headers=headers,
        params={"flowId": flow_id, "actId": ACT_ID},
    )
    return response, _inner_data(response)


@register
class DnfMiracleGiftActivity(Activity):
    one_time = True  # 四个见面礼只领一次，重复执行只会对已领项跳过

    # 用户核实的官方活动日期：2026-09-30 ~ 2026-12-29（业务时区）。
    # 页面自身未公开可解析的时间字段，窗口外直接跳过，避免对已下线活动发无效请求。
    start_time = "2026-09-30 00:00:00"
    end_time = "2026-12-29 23:59:59"
    """按资格列表领取 gbot 神迹冒险家活动的四个礼包。"""

    code = "dnf_miracle_gift"
    homepage = (
        "https://act.gbot.qq.com/gbot/act/a28ce67a73a8847e6ac715be7ae1b1a74/index.html"
    )
    name = "神迹冒险家见面礼"
    description = "gbot「DNF神迹冒险家专属见面礼」自动领取四个礼包；需心悦/道聚城票据或 QQ 登录态"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        headers = _headers(ctx)
        if headers is None:
            return ActivityResult.skip(
                "未配置心悦/道聚城票据或 QQ 登录态，跳过神迹冒险家见面礼",
                details=details,
            )

        query, inner = _request(ctx, headers, QUALIFICATION_FLOW)
        if _as_int(query.get("ret")) != 0 or _as_int(inner.get("ret")) != 0:
            kind = _error_kind(query, inner)
            message = _message(query, inner) or "查询活动资格失败"
            emit("查询活动资格", "failed", message)
            raise ActivityError(f"查询活动资格失败: {message}", kind=kind, details=details)

        hold_list = inner.get("holdList")
        if not isinstance(hold_list, dict):
            raise ActivityError(
                "活动资格数据为空（可能已下线）",
                kind=ErrorKind.SERVER,
                details=details,
            )
        details.append(f"资格列表包含 {len(hold_list)} 个 flow")
        emit("查询活动资格", "success", f"拿到 {len(hold_list)} 项礼包资格")

        claimed = 0
        skipped = 0
        for flow_id in GIFT_FLOWS:
            label = f"领取-{GIFT_LABELS[flow_id]}"
            hold = hold_list.get(str(flow_id)) or {}
            if isinstance(hold, dict):
                qualified = _as_int(hold.get("giftQualified")) == 1
                remain = _as_int(hold.get("remain"))
            else:
                qualified, remain = False, 0
            if remain <= 0:
                detail = "已领取或剩余次数为 0，跳过"
                details.append(f"{GIFT_LABELS[flow_id]}：{detail}")
                emit(label, "skipped", detail)
                skipped += 1
                continue
            if not qualified:
                detail = "暂不符合领取条件，跳过"
                details.append(f"{GIFT_LABELS[flow_id]}：{detail}")
                emit(label, "skipped", detail)
                skipped += 1
                continue

            emit(label, "running")
            response, result = _request(ctx, headers, flow_id)
            message = _message(response, result)
            if _as_int(response.get("ret")) != 0 or _as_int(result.get("ret")) != 0:
                if any(word in message for word in _ALREADY_WORDS):
                    detail = f"已领取，跳过（{message}）"
                    details.append(f"{GIFT_LABELS[flow_id]}：{detail}")
                    emit(label, "skipped", detail)
                    skipped += 1
                    continue
                kind = _error_kind(response, result)
                detail = message or "礼包领取失败"
                details.append(f"{GIFT_LABELS[flow_id]}：{detail}")
                emit(label, "failed", detail)
                raise ActivityError(
                    f"{GIFT_LABELS[flow_id]}领取失败: {detail}",
                    kind=kind,
                    details=details,
                )

            claimed += 1
            detail = message or "领取成功"
            details.append(f"{GIFT_LABELS[flow_id]}：{detail}")
            emit(label, "success", detail)

        summary = f"神迹冒险家见面礼领取 {claimed} 项，跳过 {skipped} 项"
        details.append(summary)
        return ActivityResult(True, summary, details=details, skipped=claimed == 0)
