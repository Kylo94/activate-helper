"""配置驱动的通用 HTTP 步骤客户端。

把配置里的 ``requests`` 映射当作「flow 表」：每个 flow_id 对应一条 HTTP 请求
（url/method/params/body/headers/auth），对外暴露与 ``IdeClient`` 相同的
``op`` / ``op_expect_done`` 接口，因此可以被配置引擎的步骤执行器直接驱动。

预置变量（配置里用 ``{name}`` 引用）：

- 账号：``uin`` / ``skey`` / ``openid`` / ``access_token`` / ``device_id`` / ``cookies``
- 扩展凭证：``ctx.credentials`` 的所有键（如 ``helper_token``、``bbs_cookie``）
- 角色：``role_id`` / ``role_name`` / ``service_id`` / ``area_id``（require_role 时注入）

认证方式（``auth``）：

- ``none``：只带配置里显式写的 headers
- ``skey``：腾讯 AMS 请求头（uin/skey）
- ``qc``：道聚城 QC 登录态
- ``djc_sign``：QC 登录态 + sDjcSign 查询参数
- ``xinyue``：心悦 t-* 票据头（引用 ``xy_openid`` / ``xy_token`` 凭证）

响应判定：

- ``ok_field`` / ``ok_values``：从响应 JSON 字段判定成功（默认复用通用判定）
- ``bad_field`` / ``bad_values``：字段值命中任一失败标记则判失败，优先于 ok_field
- ``done_tokens``：错误文案命中关键词视为「已达成」，供 expect_done 跳过
- ``text_mode``：``json`` / ``jsonp`` / ``regex`` / ``raw``
"""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any, cast
from urllib.parse import unquote_plus

from app.activities import auth_plugins, templating
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.activities.ide import is_ok
from app.activities.sign_errors import is_signature_error, signature_message
from app.activities.xinyue_wpe_common import WPE_APPIDS, is_appid_error, wpe_headers
from app.core.timeutil import local_today
from app.crypto import make_djc_sign, make_djc_sign_v2
from app.http.qc_ams import resolve_ams_auth
from app.http.tencent import (
    app_version,
    build_djc_headers,
    build_headers,
    calc_g_tk,
    qq_number,
    qq_plain,
)

_DONE_TOKENS = (
    "上限",
    "领完",
    "已领取",
    "已发放",
    "已结算",
    "已签到",
    "已参与",
    "未满足领取条件",
    "重复",
    "10001",
    "8001",
)

_SKEY_HEADERS = ("uin", "skey", "openid", "access_token", "device_id", "cookies")
WPE_AUTHS = ("xinyue", "wpe", "ceiba")

# 单步调试的请求快照要能安全展示在网页上，按 key 脱敏
_SENSITIVE_KEYS = ("skey", "token", "cookie", "secret", "authorization", "password")

# 测试可替换为 no-op，避免限频重试真实等待
sleeper = time.sleep


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): (
                "***"
                if any(k in str(key).lower() for k in _SENSITIVE_KEYS)
                else _redact(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and len(value) > 12:
        return value[:4] + "***" + value[-2:]
    return value


def _render(value: str, variables: dict[str, Any]) -> str:
    return templating.render_text(value, variables)


def _render_tree(value: Any, variables: dict[str, Any]) -> Any:
    """递归渲染请求定义；整串单个占位符保留原始类型（嵌套对象/数字）。

    与 ``templating.render_tree`` 的差别：``"{role_obj}"`` 渲染为真实 dict 而非
    字符串化表示，用于在 POST_JSON body 里保留嵌套对象与整数类型。
    """
    if isinstance(value, str):
        match = re.fullmatch(r"\{([^{}]+)\}", value)
        if match:
            key = match.group(1)
            if key in variables:
                return variables[key]
            try:
                return templating.get_path(variables, key)
            except (KeyError, ValueError, TypeError):
                return value
        return templating.render_text(value, variables)
    if isinstance(value, dict):
        return {str(key): _render_tree(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_tree(item, variables) for item in value]
    return value


def _maybe_json(value: Any) -> Any:
    """WPE 等接口的 data 常是 JSON 字符串，能解析则解析，否则原样返回。"""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def _field_value(response: dict[str, Any], path: str) -> Any:
    """按点号路径取字段，途经的 JSON 字符串自动解析。

    无点号的简单字段行为与 ``response.get(path)`` 完全一致，保证既有配置
    不受影响。支持 ``data.ret`` 这类双层 WPE 成功码判定。
    """
    if "." not in path:
        return response.get(path)
    current: Any = response
    for part in path.split("."):
        current = _maybe_json(current)
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _qq_cookie_header(cookies: str, uin: str, skey: str) -> str:
    """完整 QQ Cookie JSON 转请求头串；非 JSON 时回退 uin/skey。"""
    if cookies:
        try:
            data = json.loads(cookies)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            return "; ".join(
                f"{key}={value}" for key, value in data.items() if value is not None
            )
    parts = []
    if uin:
        parts.append(f"uin={uin}")
    if skey:
        parts.append(f"skey={skey}")
    return "; ".join(parts)


def context_variables(ctx: ActivityContext, device_id: str) -> dict[str, str]:
    """把账号信息与扩展凭证整理成可渲染变量。"""
    variables: dict[str, str] = {
        "uin": ctx.uin,
        "skey": ctx.skey,
        "openid": ctx.openid,
        "access_token": ctx.access_token,
        "cookies": ctx.cookies,
        "cookies_header": _qq_cookie_header(ctx.cookies, ctx.uin, ctx.skey),
        "device_id": device_id,
        "qq": qq_number(ctx.uin),
        "qq_plain": qq_plain(ctx.uin),
    }
    variables.update(ctx.credentials)
    # 心悦战场等可选组队凭证缺省为空串，避免模板把 {xy_team_mode} 当普通文本
    # 导致 coalesce 拿到字面量而误判组队模式；当前账号 ID 供本地队伍缓存读写。
    for optional_key in ("xy_team_mode", "xy_team_code", "xy_team_partner"):
        variables.setdefault(optional_key, "")
    account = getattr(ctx, "account", None)
    variables.setdefault("account_id", str(getattr(account, "id", "") or ""))
    # 卡赞等平台使用道聚城签发的 QQ 互联票据，缺失时回退 QQ 主态 QC 登录态
    variables["qc_openid"] = str(
        ctx.credentials.get("xy_openid", "") or ctx.openid or ""
    )
    variables["qc_token"] = str(
        ctx.credentials.get("xy_token", "") or ctx.access_token or ""
    )
    try:
        variables["today"] = local_today(ctx.timezone).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001  非法时区名回退本机日期
        variables["today"] = time.strftime("%Y-%m-%d")
    return variables


class ConfiguredHttpClient:
    """用配置里的请求定义执行 HTTP 步骤，接口与 ``IdeClient`` 一致。"""

    def __init__(
        self,
        *,
        ctx: ActivityContext,
        requests: dict[str, dict[str, Any]],
        variables: dict[str, Any] | None = None,
        details: list[str] | None = None,
        trace: list[dict[str, Any]] | None = None,
        transport: Any | None = None,
        replay_mode: bool = False,
    ) -> None:
        self.ctx = ctx
        self.requests = requests
        self.variables: dict[str, Any] = variables or {}
        self.details = details if details is not None else []
        self.device_id = ctx.device_id or "http-activity"
        self.trace = trace
        # 浏览器传输层（配置带 browser 块时由 ConfiguredHttpActivity 注入）；
        # 为 None 时请求仍走 ctx.http（普通 HTTP 或回放传输）。
        self.transport = transport
        # 离线回放没有真实浏览器：配置里的 browser 页面步骤记为跳过。
        self.replay_mode = replay_mode

    def set_variables(self, variables: dict[str, Any]) -> None:
        """在窗口切换/变量更新后替换渲染上下文。"""
        self.variables = variables

    def is_readonly(self, flow_id: str) -> bool:
        """该请求是否声明为只读；只读试跑据此决定是否跳过写操作。"""
        spec = self.requests.get(flow_id) or {}
        return spec.get("readonly") is True

    def _dynamic_variables(self) -> dict[str, str]:
        """每次请求前重算的运行时变量（时间戳、道聚城签名、p_tk、业务日期）。

        道聚城 IGW 的 sDjcSign 与 djcRequestId 必须每次请求重新生成（旧值过期
        会验签失败），因此不能只在活动开始时填一次。
        """
        ctx = self.ctx
        now_ms = int(time.time() * 1000)
        now_us = int(time.time() * 1_000_000)
        version = app_version()
        variables: dict[str, str] = {
            "now_ms": str(now_ms),
            "now_us": str(now_us),
            "djc_request_id": f"{self.device_id}-{now_us}-{random.randint(0, 999)}",
            "app_version": version,
            "p_tk": (
                str(calc_g_tk(ctx.djc_skey or ctx.skey))
                if (ctx.djc_skey or ctx.skey)
                else ""
            ),
        }
        if ctx.uin:
            variables["djc_sign"] = make_djc_sign(
                qq_number(ctx.uin), self.device_id, version, now_ms
            )
        if ctx.openid:
            variables["djc_sign_v2"] = make_djc_sign_v2(
                ctx.openid, self.device_id, version, now_ms
            )
        try:
            variables["today"] = local_today(ctx.timezone).strftime("%Y-%m-%d")
        except Exception:  # noqa: BLE001  非法时区名回退本机日期
            variables["today"] = time.strftime("%Y-%m-%d")
        return variables

    def _headers(self, auth: str, appid: str | None = None) -> dict[str, str]:
        ctx = self.ctx
        if auth == "skey":
            resolved = resolve_ams_auth(
                uin=ctx.uin,
                skey=ctx.skey,
                device_id=self.device_id,
                openid=ctx.openid,
                access_token=ctx.access_token,
            )
            return resolved.headers or build_headers(ctx.uin, ctx.skey, self.device_id)
        if auth in ("qc", "skey_qc", "djc_sign"):
            return build_djc_headers(ctx.openid, ctx.access_token, self.device_id)
        if auth in WPE_AUTHS:
            openid = ctx.credentials.get("xy_openid", "")
            token = ctx.credentials.get("xy_token", "")
            if openid and token:
                return wpe_headers(openid, token, appid or WPE_APPIDS[0])
            uin = qq_plain(ctx.uin)
            if uin and ctx.skey:
                return {
                    "T-ACCOUNT-TYPE": "qq",
                    "T-APPID": "",
                    "T-OPENID": uin,
                    "T-ACCESS-TOKEN": ctx.skey,
                }
            return {}
        return {}

    def _error_message(self, response: Any, spec: dict[str, Any] | None = None) -> str:
        text = self._raw_error_message(response, spec)
        if (spec or {}).get("unquote_error"):
            return unquote_plus(text)
        return text

    def _raw_error_message(self, response: Any, spec: dict[str, Any] | None = None) -> str:
        if not isinstance(response, dict):
            return str(response)[:200]
        # 请求可显式声明错误文案字段顺序（如道聚城 modRet.sMsg/flowRet.sMsg 优先于
        # 外层通用 msg），用于正确识别嵌套在业务块里的「已领取/条件不满足」原因。
        fields = (spec or {}).get("error_message_fields")
        if isinstance(fields, list):
            for name in fields:
                value = _field_value(response, str(name))
                if value not in (None, "") and str(value).strip().lower() not in (
                    "ok",
                    "success",
                ):
                    return str(value)
        # 逐层找非 "ok" 的文案：兼容 WPE 的 data JSON 字符串、Milo 的
        # modRet/flowRet、卡赞的 message 等嵌套响应，避免把真实的
        # 「已领取/未预约」错误吞成外层 ok 文案。
        queue: list[Any] = [response]
        seen = 0
        while queue and seen < 20:
            current = queue.pop(0)
            seen += 1
            if not isinstance(current, dict):
                continue
            for key in ("sMsg", "msg", "message", "sErrorMsg", "errmsg", "error"):
                value = current.get(key)
                if value and str(value).strip().lower() not in ("ok", "success"):
                    return str(value)
            for key in ("modRet", "flowRet", "jData", "data"):
                nested = current.get(key)
                if isinstance(nested, str):
                    nested = _maybe_json(nested)
                if isinstance(nested, dict):
                    queue.append(nested)
        return str(response)[:200]

    def _check_ok(self, response: Any, spec: dict[str, Any]) -> bool:
        if not isinstance(response, dict):
            return False
        # ok_checks：多个字段同时满足（如 Milo 的 flowRet.iRet 与 modRet.ret，
        # 或 WPE 外层 ret 与 data 内层 ret）；optional=true 时字段缺失视为通过。
        checks = spec.get("ok_checks")
        if isinstance(checks, list) and checks:
            for item in checks:
                if not isinstance(item, dict):
                    continue
                fields = item.get("fields")
                if isinstance(fields, list) and fields:
                    names = [str(name) for name in fields]
                else:
                    names = [str(item.get("field") or "")]
                names = [name for name in names if name]
                if not names:
                    continue
                actual = None
                for name in names:
                    value = _field_value(response, name)
                    if value not in (None, ""):
                        actual = value
                        break
                if actual is None:
                    if item.get("optional"):
                        continue
                    return False
                values = item.get("values", [0])
                if not isinstance(values, list):
                    values = [values]
                if "__nonempty__" in values:
                    if actual == "":
                        return False
                    continue
                if not any(str(actual) == str(value) for value in values):
                    return False
            return True
        # bad_field/bad_values：命中任一失败标记即判失败，优先级高于 ok_field。
        # 用于「成功/失败都返回同一容器」的场景（如论坛 plugin_jryq 已签到
        # vs plugin_groupontallow 权限不足，二者都在 messagetext 里）。
        bad_field = spec.get("bad_field")
        if bad_field:
            bad_values = spec.get("bad_values", [])
            if not isinstance(bad_values, list):
                bad_values = [bad_values]
            actual = _field_value(response, str(bad_field))
            if actual is not None and any(
                str(v) in str(actual) for v in bad_values
            ):
                return False
        ok_field = spec.get("ok_field")
        if ok_field:
            ok_values = spec.get("ok_values", [0])
            if not isinstance(ok_values, list):
                ok_values = [ok_values]
            actual = _field_value(response, str(ok_field))
            if "__nonempty__" in ok_values:
                return actual is not None and actual != ""
            return any(str(actual) == str(v) for v in ok_values)
        if "raw" in response and len(response) == 1:
            # 原始文本没有统一成功码，交给 regex/extract 判断
            return True
        if isinstance(spec.get("code_fields"), list) and spec.get("code_fields"):
            # 多字段业务码（首个存在者生效，如 returnCode 优先于 iRet）
            code = self._spec_code(response, spec)
            return self._as_code(code) == 0
        return is_ok(response)

    def _transport_for(self, spec: dict[str, Any]) -> Any:
        """按请求级 transport 覆盖选择传输层：browser（默认）/ http。"""
        override = str(spec.get("transport") or "").lower()
        if override == "http":
            return self.ctx.http
        if override == "browser":
            if self.transport is None:
                raise ActivityError(
                    "请求声明了 transport=browser，但配置缺少 browser 块或浏览器未启动",
                    details=self.details,
                )
            return self.transport
        return self.transport or self.ctx.http

    def browser_action(self, action: str, params: dict[str, Any] | None = None) -> Any:
        """执行配置里 ``kind: browser`` 的页面动作（转发给浏览器传输层）。"""
        transport = self.transport
        if transport is None or not hasattr(transport, "page_action"):
            raise ActivityError(
                "当前活动未启用浏览器页面能力（配置缺少 browser 块）",
                details=self.details,
            )
        return transport.page_action(action, params or {})

    def _send(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
        body: Any,
        spec: dict[str, Any],
        label: str,
    ) -> dict[str, Any]:
        """按 method 发出一次请求；心悦 appid 回退由 ``op`` 在外层控制。"""
        http = self._transport_for(spec)
        if method == "GET":
            return cast(dict[str, Any], http.get_json(url, params=params, headers=headers))
        if method == "GET_TEXT":
            text = http.get_text(url, params=params, headers=headers)
            return self._parse_text(text, spec)
        if method == "POST_FORM":
            return cast(
                dict[str, Any],
                http.post_form(
                    url,
                    data={str(k): str(v) for k, v in params.items()},
                    headers=headers,
                ),
            )
        if method == "POST_FORM_TEXT":
            text = http.post_form_text(
                url,
                data={str(k): str(v) for k, v in params.items()},
                headers=headers,
            )
            return self._parse_text(text, spec)
        if method == "POST_JSON":
            return cast(
                dict[str, Any],
                http.post_json(
                    url,
                    json=body if body is not None else params,
                    params=params,
                    headers=headers,
                ),
            )
        if method == "GET_COOKIES":
            if not hasattr(http, "get_redirect_cookies"):
                raise ActivityError(
                    "当前传输层不支持 GET_COOKIES（仅普通 HTTP 传输可用）",
                    details=self.details,
                )
            return {"cookies": http.get_redirect_cookies(url, params=params, headers=headers)}
        raise ActivityError(f"不支持的请求方法 {method}", details=self.details)

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        spec = self.requests.get(flow_id)
        if spec is None:
            raise ActivityError(f"配置中没有请求定义: {flow_id}", details=self.details)

        rendered = _render_tree(spec, {**self.variables, **self._dynamic_variables()})
        params = dict(rendered.get("params") or {})
        if extra:
            params.update(extra)

        url = str(rendered.get("url") or "")
        if not url:
            raise ActivityError(f"请求 {flow_id} 缺少 url", details=self.details)
        method = str(rendered.get("method", "GET")).upper()
        auth = str(rendered.get("auth", "none"))
        body = rendered.get("body")

        if auth == "djc_sign" and self.ctx.openid and self.ctx.access_token:
            sign = make_djc_sign(
                qq_number(self.ctx.uin), self.device_id, app_version()
            )
            params["sDjcSign"] = sign

        plugin_headers, params, body = auth_plugins.apply(
            auth,
            self.ctx,
            rendered,
            params,
            dict(rendered.get("headers") or {}),
            body,
        )
        headers_ready = {str(key): str(value) for key, value in plugin_headers.items()}

        # 心悦票据与 appid 强绑定：先用当前 appid，仅服务端明确报不匹配时回退。
        appids: tuple[str | None, ...] = WPE_APPIDS if auth in WPE_AUTHS else (None,)
        entry: dict[str, Any] | None = None
        response: dict[str, Any] = {}
        raw_words = spec.get("retry_on_words")
        if isinstance(raw_words, list):
            words: list[Any] = raw_words
        elif raw_words:
            words = [raw_words]
        else:
            words = []
        retry_words = [str(word).lower() for word in words]
        retry_max = int(self._as_code(spec.get("retry_max", 0)) or 0)
        retry_base = float(spec.get("retry_base_delay") or 0)
        code = ""
        error_text = ""
        ok = False
        for attempt in range(retry_max + 1):
            for appid in appids:
                headers = {**self._headers(auth, appid), **headers_ready}
                if entry is None:
                    entry = {
                        "flow_id": flow_id,
                        "label": label,
                        "method": method,
                        "url": url,
                        "params": _redact(params),
                        "headers": _redact(headers),
                        "body": _redact(body),
                    }
                    if self.trace is not None:
                        self.trace.append(entry)
                elif self.trace is not None:
                    entry["headers"] = _redact(headers)

                try:
                    response = self._send(
                        method, url, params, headers, body, spec, label
                    )
                except ActivityError as exc:
                    if entry is not None:
                        entry.update(ok=False, error=str(exc))
                    raise
                except Exception as exc:  # noqa: BLE001  网络层异常归为服务错误
                    message = f"{label}请求失败: {type(exc).__name__}: {exc}"
                    if entry is not None:
                        entry.update(ok=False, error=message)
                    raise ActivityError(message, details=self.details) from exc

                if auth in WPE_AUTHS and is_appid_error(response):
                    continue
                break

            if entry is not None:
                entry["response"] = response
            if self._check_ok(response, spec):
                ok = True
                break
            code = self._spec_code(response, spec)
            error_text = self._error_message(response, spec)
            if (
                attempt < retry_max
                and retry_words
                and any(word in error_text.lower() for word in retry_words)
            ):
                if retry_base > 0:
                    sleeper(retry_base * (2**attempt))
                continue
            break

        if not ok:
            suffix = (
                f" [{self._code_label(spec)}={code}]" if code not in (None, "") else ""
            )
            message = (
                signature_message(label, f"{error_text}{suffix}")
                if is_signature_error(error_text)
                else f"{label}失败: {error_text}{suffix}"
            )
            if entry is not None:
                entry.update(ok=False, error=message)
            raise ActivityError(
                message,
                kind=self._classify_error(response, spec, code, error_text),
                details=self.details,
            )
        if entry is not None:
            entry["ok"] = True
        return response

    @staticmethod
    def _as_code(value: Any) -> int | None:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _code_label(spec: dict[str, Any]) -> str:
        fields = spec.get("code_fields")
        if isinstance(fields, list) and fields:
            return str(fields[0])
        return str(spec.get("code_field", "iRet"))

    def _spec_code(self, response: Any, spec: dict[str, Any]) -> Any:
        """按 code_fields / code_field 顺序取第一个非空业务码。"""
        fields = spec.get("code_fields")
        names = (
            [str(item) for item in fields]
            if isinstance(fields, list) and fields
            else [str(spec.get("code_field", "iRet"))]
        )
        for name in names:
            value = _field_value(response, name) if isinstance(response, dict) else None
            if value not in (None, ""):
                return value
        return ""

    def _classify_error(
        self, response: Any, spec: dict[str, Any], code: Any, message: str = ""
    ) -> ErrorKind:
        """按请求声明给失败分级：登录失效 / 风控 / 未满足条件 / 服务端失败。"""
        numeric = self._as_code(code)
        text = f"{code or ''} {message or ''}".lower()

        def codes(key: str) -> set[int]:
            parsed = {
                item
                for item in (self._as_code(entry) for entry in (spec.get(key) or []))
                if item is not None
            }
            return parsed

        def words(key: str) -> list[str]:
            raw = spec.get(key)
            if isinstance(raw, str):
                raw = [raw]
            return [str(word).lower() for word in (raw or []) if str(word)]

        if any(word in text for word in words("login_invalid_words")):
            return ErrorKind.LOGIN_INVALID
        if numeric is not None:
            if numeric in codes("login_invalid_codes"):
                return ErrorKind.LOGIN_INVALID
            for item in spec.get("login_invalid_ranges") or []:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    low = self._as_code(item[0])
                    high = self._as_code(item[1])
                    if (
                        low is not None
                        and high is not None
                        and low <= numeric <= high
                    ):
                        return ErrorKind.LOGIN_INVALID
            if numeric in codes("risk_control_codes"):
                return ErrorKind.RISK_CONTROL
            if numeric < 0 and bool(spec.get("negative_risk_control")):
                return ErrorKind.RISK_CONTROL
            if numeric in codes("not_eligible_codes"):
                return ErrorKind.NOT_ELIGIBLE
        if any(word in text for word in words("risk_control_words")):
            return ErrorKind.RISK_CONTROL
        if any(word in text for word in words("not_eligible_words")):
            return ErrorKind.NOT_ELIGIBLE
        if numeric is not None and numeric in codes("done_codes"):
            return ErrorKind.ALREADY_DONE
        done_tokens = spec.get("done_tokens")
        tokens = done_tokens if isinstance(done_tokens, list) and done_tokens else _DONE_TOKENS
        if any(str(token) and str(token) in message for token in tokens):
            return ErrorKind.ALREADY_DONE
        return ErrorKind.SERVER

    def _parse_text(self, text: str, spec: dict[str, Any]) -> dict[str, Any]:
        mode = spec.get("text_mode", "json")
        if mode == "raw":
            return {"raw": text}
        if mode == "jsonp":
            match = re.search(r"^[^(]+\((.*)\);?\s*$", text, re.DOTALL)
            payload = match.group(1) if match else text
            try:
                parsed = json.loads(payload)
                return parsed if isinstance(parsed, dict) else {"raw": text}
            except json.JSONDecodeError:
                return {"raw": text}
        if mode == "regex":
            result: dict[str, Any] = {"raw": text}
            for name, pattern in (spec.get("regex") or {}).items():
                match = re.search(str(pattern), text)
                if match:
                    result[name] = match.group(1) if match.groups() else match.group(0)
            return result
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {"raw": text}
        except json.JSONDecodeError:
            return {"raw": text}

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        spec = self.requests.get(flow_id, {})
        tokens = tuple(spec.get("done_tokens", _DONE_TOKENS))
        try:
            self.op(flow_id, label, extra)
            self.details.append(done_detail)
        except ActivityError as exc:
            if any(token in str(exc) for token in tokens):
                self.details.append(already_detail)
            else:
                raise
