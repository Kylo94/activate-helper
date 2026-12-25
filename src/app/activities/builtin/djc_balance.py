"""道聚城聚豆余额查询（诊断型活动，P1-7）。

用 ``app.bean.balance`` 只读接口查询当前聚豆余额与历史累计获取量，
写入运行记录详情，便于在领取前后对账。

- 依赖 QC 登录态（openid/access_token）；未导入时软跳过。
- 只读，不修改任何服务端状态；不领取、不消费。
- 默认不启用（诊断用途），手动执行：
  ``uv run python -m app.cli run --account <id> --activity djc_balance``
  UI 执行页勾选「道聚城聚豆余额」即可。
"""

from __future__ import annotations

import random
import time
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.sign_errors import is_signature_error, signature_message
from app.crypto import make_djc_sign_v2
from app.http.client import HttpError
from app.http.tencent import (
    app_version,
    build_balance_url,
    build_djc_headers,
    calc_g_tk,
)

_QC_INVALID_CODES = frozenset({"-990301", "-9908"})


def _as_number(value: Any) -> str:
    """把余额字段规范化为可读字符串（接口可能返回字符串或数字）。"""
    if value is None or value == "":
        return "—"
    return str(value)


def _balance_info(res: dict[str, Any]) -> dict[str, Any]:
    """余额字段在 ``data`` 里；兼容旧接口把字段放在顶层的响应。"""
    info = res.get("data")
    if isinstance(info, dict):
        return info
    return res


@register
class DjcBalanceActivity(Activity):
    required_sessions = ("qc",)  # 只读 QC 余额查询，不依赖 QQ 主态 skey
    # 道聚城聚豆查询，常驻功能，官方无活动窗口（常驻/无官方时间窗，不设起止日期）。
    code = "djc_balance"
    name = "道聚城聚豆余额"
    description = "只读查询当前聚豆余额与历史累计获取量（诊断用，默认不启用）"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        if not (ctx.openid and ctx.access_token):
            return ActivityResult.skip(
                "未导入 QC 登录态，无法查询聚豆余额", details=details
            )

        device_id = ctx.device_id
        now_ms = int(time.time() * 1000)
        now_us = int(time.time() * 1_000_000)
        request_id = f"{device_id}-{now_us}-{random.randint(0, 999)}"
        p_tk = str(calc_g_tk(ctx.djc_skey or ctx.skey)) if (ctx.djc_skey or ctx.skey) else ""
        url = build_balance_url(
            device_id,
            make_djc_sign_v2(ctx.openid, device_id, app_version(), now_ms),
            request_id,
            p_tk,
        )
        headers = build_djc_headers(ctx.openid, ctx.access_token, device_id)
        try:
            res = ctx.http.get_json(url, headers=headers)
        except HttpError as exc:
            raise ActivityError(f"余额查询网络异常：{exc}", kind=ErrorKind.NETWORK) from exc

        ret = str(res.get("ret", ""))
        msg = str(res.get("msg") or res.get("message") or "").strip()
        if ret in _QC_INVALID_CODES:
            raise ActivityError(
                f"道聚城登录态已失效（{msg or ret}），请重新导入 QC 票据",
                kind=ErrorKind.LOGIN_INVALID,
            )
        if ret != "0":
            if is_signature_error(msg):
                raise ActivityError(signature_message("余额查询", f"ret={ret} {msg}".strip()))
            raise ActivityError(f"余额查询失败：ret={ret} {msg}".strip())

        info = _balance_info(res)
        balance_raw = info.get("balance")
        allin_raw = info.get("allin")
        if balance_raw is None and allin_raw is None:
            raise ActivityError(
                f"余额接口未返回 balance/allin 字段：{str(res)[:200]}",
                kind=ErrorKind.SERVER,
            )
        balance = _as_number(balance_raw)
        allin = _as_number(allin_raw)
        details.append(f"当前余额：{balance} 聚豆")
        details.append(f"历史累计获取：{allin} 聚豆")
        return ActivityResult(True, f"聚豆余额 {balance}", details=details)
