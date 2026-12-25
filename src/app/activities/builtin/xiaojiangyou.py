"""小酱油周礼包/生日礼包（Python 适配器）。

走 xyapi.game.qq.com 的 JSONP 问答接口领取每周礼包与生日礼包。关键链路（2026-12 实测）：

1. 用账号**完整 QQ Cookie**（含 ``p_skey`` / ``pt4_token``，仅 uin+skey 会被判游客）
   请求 ``user.game.qq.com/php/helper/xychat/open/redirect/1/2``，从 302 的
   ``Set-Cookie`` 取服务端下发的加密 ``xychat_lumen_role``。旧版手工拼明文 PHP
   serialize 串已被服务端废弃，会返回 ``err_code=11001 lumen api params is invalid``。
2. 带完整 QQ Cookie + 加密 lumen_role 调 ``/xiaoyue/service/async`` 取真实 certificate。
3. 调 ``/xiaoyue/service/ask``，从 ``tpl_type=="package"`` 的 answer 节点解析礼包参数。
4. 调 ``/xiaoyue/helper/package/get`` 领取，并严格校验 ``err_code``（0 成功、
   24002 已领取），杜绝「失败也报处理完成」的假成功。
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.http.client import HttpError

_XY_ROLE_URL = "https://user.game.qq.com/php/helper/xychat/open/redirect/1/2"
_XY_API = "https://xyapi.game.qq.com"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/92.0.4515.159 Safari/537.36 Edg/92.0.902.78"
)
_JSONP_CALLBACK = "jQuery171004811813596127945_{ts}"
_ERR_ALREADY_RECEIVED = 24002
_PACKAGE_KEYS = ("token", "ams_id", "package_group_id", "tool_id")


def _qq_cookie_dict(ctx: ActivityContext) -> dict[str, str]:
    """从 ctx.cookies（完整 QQ cookie JSON）还原字典。

    若老数据缺失或非 JSON，回退到 uin/skey——此时小酱油大概率只能拿到游客态，
    后续问答会明确报登录态失效，不再静默假装成功。
    """
    if ctx.cookies:
        try:
            data = json.loads(ctx.cookies)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if v is not None}
        except (ValueError, TypeError):
            pass
    return {"uin": ctx.uin, "skey": ctx.skey}


def _cookie_header(cookies: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def _jsonp_to_dict(text: str) -> dict[str, Any]:
    import re

    match = re.search(r"^[^(]+\((.*)\);?\s*$", text, re.DOTALL)
    payload = match.group(1) if match else text
    try:
        data = json.loads(payload)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError as exc:
        raise ActivityError(f"小酱油响应解析失败: {exc}") from exc


def _check_err(data: dict[str, Any], label: str, details: list[str]) -> Any:
    """校验 xyapi 的 err_code；0 才成功，24002 归已领取，其余一律显式失败。"""
    code = data.get("err_code")
    try:
        code_int = int(code) if code is not None else -1
    except (TypeError, ValueError):
        code_int = -1
    if code_int == 0:
        return data.get("result")
    msg = str(data.get("err_msg") or "未知错误")
    if code_int == _ERR_ALREADY_RECEIVED:
        raise ActivityError(f"{label}已领取", kind=ErrorKind.ALREADY_DONE, details=details)
    kind = ErrorKind.LOGIN_INVALID if code_int in (11001, 10001) else ErrorKind.SERVER
    raise ActivityError(
        f"{label}失败（err_code={code_int}）：{msg}", kind=kind, details=details
    )


def _extract_package(answer_result: Any) -> dict[str, str] | None:
    """从 ask 的 result.answer 里提取礼包参数。

    线上现用结构：``answer[i].tpl_type == "package"`` 且 ``content`` 是含
    ``token`` / ``ams_id`` / ``package_group_id`` / ``tool_id`` 的 dict；
    兼容旧版 ``content`` 为 JSON 字符串形态。
    """
    if not isinstance(answer_result, dict):
        return None
    items = answer_result.get("answer")
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        content = item.get("content")
        candidate: Any = None
        if item.get("tpl_type") == "package" and isinstance(content, dict):
            candidate = content
        elif isinstance(content, str) and content.strip().startswith("{"):
            try:
                candidate = json.loads(content)
            except json.JSONDecodeError:
                continue
        if isinstance(candidate, dict):
            package = {k: str(candidate[k]) for k in _PACKAGE_KEYS if candidate.get(k) is not None}
            if len(package) == len(_PACKAGE_KEYS):
                return package
    return None


@register
class XiaojiangyouActivity(Activity):
    required_sessions = ("skey",)  # 完整 QQ Cookie（p_skey/pt4_token）同属主态
    # 小酱油周礼包，长期周常，官方无结束日期（常驻/无官方时间窗，不设起止日期）。
    """小酱油每周礼包与生日礼包。"""

    code = "xiaojiangyou"
    name = "小酱油周礼包"
    description = "从道聚城角色领取小酱油每周礼包与生日礼包"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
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
            device_id=ctx.device_id or "xjy",
            details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过活动", details=details)
        details.append(f"使用角色：{role.service_name}-{role.role_name}")

        # 1. 完整 QQ Cookie（含 p_skey/pt4_token）+ 302 下发加密 lumen_role
        qq_cookies = _qq_cookie_dict(ctx)
        base_headers = {
            "Cookie": _cookie_header(qq_cookies),
            "User-Agent": _UA,
            "Referer": "https://tool.helper.qq.com/",
        }
        try:
            xy_cookies = ctx.http.get_redirect_cookies(
                _XY_ROLE_URL,
                params={"areaId": role.service_id, "roleName": role.role_name},
                headers=base_headers,
            )
        except ActivityError as exc:
            raise ActivityError(
                f"查询小酱油角色凭证失败: {exc}", kind=ErrorKind.NETWORK, details=details
            ) from exc
        lumen_role = xy_cookies.get("xychat_lumen_role", "")
        if not lumen_role:
            raise ActivityError(
                "小酱油未下发角色凭证（xychat_lumen_role），请重新导入完整 QQ Cookie",
                kind=ErrorKind.LOGIN_INVALID,
                details=details,
            )
        headers = {**base_headers, "Cookie": _cookie_header({**qq_cookies, **xy_cookies})}
        details.append("已获取小酱油加密角色凭证")

        def get(path: str, params: dict[str, Any] | None = None) -> Any:
            ts = str(int(time.time() * 1000))
            query = {**(params or {}), "_": ts, "callback": _JSONP_CALLBACK.format(ts=ts)}
            try:
                text = ctx.http.get_text(f"{_XY_API}{path}", params=query, headers=headers)
            except HttpError as exc:
                raise ActivityError(
                    f"小酱油请求 {path} 失败: {exc}", kind=ErrorKind.NETWORK, details=details
                ) from exc
            return _check_err(_jsonp_to_dict(text), path, details)

        # 2. async 取真实 certificate（不再使用硬编码默认值）
        try:
            info = get("/xiaoyue/service/async")
        except ActivityError:
            raise
        certificate = str((info or {}).get("certificate") or "")
        if not certificate:
            raise ActivityError(
                "小酱油未返回有效 certificate", kind=ErrorKind.SERVER, details=details
            )
        details.append("已获取小酱油登录凭证")

        # 3. 逐个礼包问答 + 领取
        claimed: list[str] = []
        skipped: list[str] = []
        for label, question, question_id in (
            ("每周礼包", "每周礼包", "11175574"),
            ("生日礼包", "生日礼包", "11090757"),
        ):
            try:
                answer = get(
                    "/xiaoyue/service/ask",
                    {
                        "question": question,
                        "question_id": question_id,
                        "robot_type": "0",
                        "option_type": "0",
                        "filter": question,
                        "rec_more": "",
                        "certificate": certificate,
                    },
                )
            except ActivityError as exc:
                if exc.kind == ErrorKind.ALREADY_DONE:
                    skipped.append(label)
                    continue
                raise
            if (
                isinstance(answer, dict)
                and answer.get("answer_need_login")
                and answer.get("xy_guest")
            ):
                raise ActivityError(
                    f"{label}需要重新登录小酱油（游客态）",
                    kind=ErrorKind.LOGIN_INVALID,
                    details=details,
                )
            package = _extract_package(answer)
            if package is None:
                skipped.append(label)
                details.append(f"{label}：当前无礼包（已领取或不在领取期）")
                continue
            try:
                get("/xiaoyue/helper/package/get", {**package, "certificate": certificate})
            except ActivityError as exc:
                if exc.kind == ErrorKind.ALREADY_DONE:
                    skipped.append(label)
                    details.append(f"{label}：已领取")
                    continue
                raise
            claimed.append(label)
            details.append(f"{label}：领取成功")

        if claimed:
            return ActivityResult(
                True,
                f"小酱油领取成功：{'、'.join(claimed)}"
                + (f"（跳过 {'、'.join(skipped)}）" if skipped else ""),
                details=details,
            )
        return ActivityResult.skip(
            f"小酱油无可领取礼包（{'、'.join(skipped) or '无有效问答'}）", details=details
        )
