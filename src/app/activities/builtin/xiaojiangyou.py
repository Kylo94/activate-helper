"""小酱油周礼包/生日礼包（Python 适配器）。

走 xyapi.game.qq.com 的 JSONP 问答接口：先带角色查询 certificate，再问"每周礼包"/
"生日礼包"，从 answer 里取 token/ams_id 等参数领取。角色通过 xychat_lumen_role
序列化串注入 Cookie，那段格式是旧版逆向所得，原样复刻。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register

_CERTIFICATE_DEFAULT = "600eac0a8be98459477c30971c23f25cd63de6cc"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/92.0.4515.159 Safari/537.36 Edg/92.0.902.78"
)
_JSONP_CALLBACK = "jQuery171004811813596127945_{ts}"


def _utf8len(text: str) -> int:
    return len(text.encode("utf-8"))


def _encode_str(text: str) -> str:
    return f's${_utf8len(text)}$"{text}";'


def _build_lumen_role(role_id: str, role_name: str, partition_id: str) -> str:
    raw = (
        "a$10${"
        's$6$"source";s$8$"xy_games";'
        's$7$"game_id";s$1$"1";'
        f's$7$"role_id";{_encode_str(role_id)}'
        f's$9$"role_name";{_encode_str(role_name)}'
        's$9$"system_id";s$1$"2";'
        's$9$"region_id";s$1$"1";'
        's$7$"area_id";s$1$"1";'
        's$7$"plat_id";s$1$"1";'
        f's$12$"partition_id";{_encode_str(partition_id)}'
        's$7$"acctype";s$0$"";'
        "}"
    )
    return quote(raw.replace("$", ":"))


def _jsonp_to_dict(text: str) -> dict[str, Any]:
    match = re.search(r"^[^(]+\((.*)\);?\s*$", text, re.DOTALL)
    payload = match.group(1) if match else text
    try:
        data = json.loads(payload)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError as exc:
        raise ActivityError(f"小酱油响应解析失败: {exc}") from exc


def _extract_certificate(info: dict[str, Any]) -> str:
    """从 async 响应提取凭证，兼容 result 为字符串/缺失的异常回包。

    小酱油在维护或风控时会把 ``result`` 返回成字符串（如「系统繁忙」），
    直接 ``info['result'].get(...)`` 会抛 AttributeError 并被记为 internal。
    此处统一降级为内置默认凭证，让后续问答步骤自行判定是否可领。
    """
    result = info.get("result")
    if isinstance(result, dict):
        return str(result.get("certificate", _CERTIFICATE_DEFAULT))
    return _CERTIFICATE_DEFAULT


def _extract_answer_content(answer: dict[str, Any], index: int) -> str:
    """从 ask 响应提取指定 answer 的 content，兼容异常回包。

    服务端维护/风控时 ``result`` 会返回成字符串（如「系统繁忙」），旧代码
    ``answer['result']['answer'][i]['content']`` 会抛 ``TypeError:
    string indices must be integers``，被外层 except 吞掉后误记为「已领取」。
    这里逐层做类型判断，任何非预期形态统一返回空串，由调用方跳过该礼包。
    """
    result = answer.get("result")
    if not isinstance(result, dict):
        return ""
    items = result.get("answer")
    if not isinstance(items, list) or index >= len(items):
        return ""
    item = items[index]
    if not isinstance(item, dict):
        return ""
    content = item.get("content")
    return content if isinstance(content, str) else ""


@register
class XiaojiangyouActivity(Activity):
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

        lumen_role = _build_lumen_role(role.role_id, role.role_name, role.service_id)
        cookie = (
            f"uin={ctx.uin}; skey={ctx.skey}; "
            f"xychat_login_type=qq; xychat_lumen_role={lumen_role}"
        )
        headers = {"Cookie": cookie, "User-Agent": _UA, "Referer": "https://tool.helper.qq.com/"}

        def get(path: str, params: dict[str, str]) -> dict[str, Any]:
            ts = str(int(time.time() * 1000))
            query = {
                **params,
                "_": ts,
                "callback": _JSONP_CALLBACK.format(ts=ts),
            }
            url = f"https://xyapi.game.qq.com{path}"
            text = ctx.http.get_text(url, params=query, headers=headers)
            return _jsonp_to_dict(text)

        try:
            info = get("/xiaoyue/service/async", {})
            certificate = _extract_certificate(info)
            details.append("已获取小酱油凭证")
        except ActivityError as exc:
            raise ActivityError(
                f"查询小酱油信息失败: {exc}", kind=ErrorKind.SERVER, details=details
            ) from exc

        for label, question, question_id, robot_type, answer_index in (
            ("每周礼包", "每周礼包", "11175574", "0", 1),
            ("生日礼包", "生日礼包", "11090757", "0", 0),
        ):
            try:
                answer = get(
                    "/xiaoyue/service/ask",
                    {
                        "question": quote(question),
                        "question_id": question_id,
                        "robot_type": robot_type,
                        "option_type": "0",
                        "filter": quote(question),
                        "certificate": certificate,
                    },
                )
                content = _extract_answer_content(answer, answer_index)
                if not content:
                    details.append(f"{label}礼包无有效问答内容（异常回包或已领取），跳过")
                    continue
                try:
                    package = json.loads(content)
                except json.JSONDecodeError:
                    details.append(f"{label}礼包内容非 JSON，跳过")
                    continue
                if not isinstance(package, dict):
                    details.append(f"{label}礼包内容格式异常，跳过")
                    continue
                get(
                    "/xiaoyue/helper/package/get",
                    {
                        "token": str(package.get("token", "")),
                        "ams_id": str(package.get("ams_id", "")),
                        "package_group_id": str(package.get("package_group_id", "")),
                        "tool_id": str(package.get("tool_id", "")),
                        "certificate": certificate,
                    },
                )
                details.append(f"{label}已处理")
            except (
                ActivityError,
                AttributeError,
                KeyError,
                IndexError,
                json.JSONDecodeError,
                TypeError,
            ) as exc:
                details.append(f"{label}跳过或已领取（{type(exc).__name__}）")

        return ActivityResult(True, "小酱油礼包处理完成", details=details)
