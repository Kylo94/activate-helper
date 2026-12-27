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
import re
from typing import Any

from app.activities import auth_plugins, templating
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError
from app.activities.ide import is_ok
from app.activities.sign_errors import is_signature_error, signature_message
from app.activities.xinyue_wpe_common import WPE_APPIDS, is_appid_error, wpe_headers
from app.crypto import make_djc_sign
from app.http.tencent import (
    app_version,
    build_djc_headers,
    build_headers,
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
    """递归渲染字符串（url/headers/params/body 里的 {变量}）。"""
    return templating.render_tree(value, variables)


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


def context_variables(ctx: ActivityContext, device_id: str) -> dict[str, str]:
    """把账号信息与扩展凭证整理成可渲染变量。"""
    variables: dict[str, str] = {
        "uin": ctx.uin,
        "skey": ctx.skey,
        "openid": ctx.openid,
        "access_token": ctx.access_token,
        "cookies": ctx.cookies,
        "device_id": device_id,
        "qq": qq_number(ctx.uin),
        "qq_plain": qq_plain(ctx.uin),
    }
    variables.update(ctx.credentials)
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
    ) -> None:
        self.ctx = ctx
        self.requests = requests
        self.variables: dict[str, Any] = variables or {}
        self.details = details if details is not None else []
        self.device_id = ctx.device_id or "http-activity"
        self.trace = trace

    def set_variables(self, variables: dict[str, Any]) -> None:
        """在窗口切换/变量更新后替换渲染上下文。"""
        self.variables = variables

    def is_readonly(self, flow_id: str) -> bool:
        """该请求是否声明为只读；只读试跑据此决定是否跳过写操作。"""
        spec = self.requests.get(flow_id) or {}
        return spec.get("readonly") is True

    def _headers(self, auth: str, appid: str | None = None) -> dict[str, str]:
        ctx = self.ctx
        if auth == "skey":
            return build_headers(ctx.uin, ctx.skey, self.device_id)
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

    def _error_message(self, response: Any) -> str:
        if isinstance(response, dict):
            for key in ("sMsg", "msg", "message", "sErrorMsg", "errmsg", "error"):
                if response.get(key):
                    return str(response[key])
            # WPE 等双层响应：外层 ret=0 只是网关成功，业务失败码与文案在
            # data（常为 JSON 字符串）里。顶层无文案时从内层兜底取，避免
            # 「已领取」被误判成成功。
            inner = _maybe_json(response.get("data"))
            if isinstance(inner, dict):
                for key in ("sMsg", "msg", "message", "sErrorMsg"):
                    if inner.get(key):
                        return str(inner[key])
        return str(response)[:200]

    def _check_ok(self, response: Any, spec: dict[str, Any]) -> bool:
        if not isinstance(response, dict):
            return False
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
        return is_ok(response)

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
        if method == "GET":
            return self.ctx.http.get_json(url, params=params, headers=headers)
        if method == "GET_TEXT":
            text = self.ctx.http.get_text(url, params=params, headers=headers)
            return self._parse_text(text, spec)
        if method == "POST_FORM":
            return self.ctx.http.post_form(
                url,
                data={str(k): str(v) for k, v in params.items()},
                headers=headers,
            )
        if method == "POST_FORM_TEXT":
            text = self.ctx.http.post_form_text(
                url,
                data={str(k): str(v) for k, v in params.items()},
                headers=headers,
            )
            return self._parse_text(text, spec)
        if method == "POST_JSON":
            return self.ctx.http.post_json(
                url,
                json=body if body is not None else params,
                params=params,
                headers=headers,
            )
        raise ActivityError(f"不支持的请求方法 {method}", details=self.details)

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        spec = self.requests.get(flow_id)
        if spec is None:
            raise ActivityError(f"配置中没有请求定义: {flow_id}", details=self.details)

        rendered = _render_tree(spec, self.variables)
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

        # 心悦票据与 appid 强绑定：先用当前 appid，仅服务端明确报不匹配时回退。
        appids: tuple[str | None, ...] = WPE_APPIDS if auth in WPE_AUTHS else (None,)
        entry: dict[str, Any] | None = None
        response: dict[str, Any] = {}
        for appid in appids:
            headers = {**self._headers(auth, appid), **plugin_headers}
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
                response = self._send(method, url, params, headers, body, spec, label)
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
        if not self._check_ok(response, spec):
            code_field = spec.get("code_field", "iRet")
            code = (
                _field_value(response, str(code_field)) if isinstance(response, dict) else ""
            )
            suffix = f" [{code_field}={code}]" if code not in (None, "") else ""
            error_text = self._error_message(response)
            message = (
                signature_message(label, f"{error_text}{suffix}")
                if is_signature_error(error_text)
                else f"{label}失败: {error_text}{suffix}"
            )
            if entry is not None:
                entry.update(ok=False, error=message)
            raise ActivityError(message, details=self.details)
        if entry is not None:
            entry["ok"] = True
        return response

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
