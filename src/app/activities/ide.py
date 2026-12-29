"""腾讯 IDE 活动通用封装：活动描述、sIdeToken、表单请求与已领取态处理。"""

from __future__ import annotations

import time
import uuid
from typing import Any
from urllib.parse import quote_plus

from app.activities.errors import ActivityError, ErrorKind
from app.http.client import HttpClient
from app.http.qc_ams import AmsAuth, ide_extra_params, resolve_ams_auth
from app.http.tencent import build_headers

_IDE_URL = "https://comm.ams.game.qq.com/ide/"

# 长期 skey 探测桩：绑定手机活动 3_Rsi2sk / flow 414203，
# sIdeToken 预置 HL2qNl（接口注释：活动预计结束 2029-03-31）。
# 实测：过期 skey → ret=101/请先登录；不同于业务 amesvr flow 可能返回 88888 无法判定。
SKEY_PROBE_ACTIVITY_ID = "3_Rsi2sk"
SKEY_PROBE_FLOW_ID = "414203"
SKEY_PROBE_IDE_TOKEN = "HL2qNl"
SKEY_PROBE_ACT_URL = "https://dnf.qq.com/cp/a20200716wgmhz/index.html"

_DONE_TOKENS = (
    "上限",
    "领完",
    "error num",
    "已领取",
    "已发放",
    "已结算",
    "未满足领取条件",
    "未加入过小队",
    "10001",
    "8001",
)
# 需要提前结束整组循环（而不是继续下一档）的服务端提示
_STOP_TOKENS = ("未满足领取条件", "未加入过小队", "8001")
# 服务端限频：iRet=1004「请求过于频繁，请稍后再试」等。
# 实测奖励可能已在服务端扣减/发放，只是响应被限频拦下，属于可重试的瞬态失败。
_FREQUENT_CODES = {"1004"}
_FREQUENT_WORDS = (
    "请求过于频繁",
    "访问频率过快",
    "操作过于频繁",
    "请求过快",
    "请稍候重试",
)
_RATE_LIMIT_WAITS = (2.0, 4.0, 8.0)
# 模块级 sleeper，便于测试替换而不真实等待
sleeper = time.sleep


def is_rate_limit(res: dict[str, Any]) -> bool:
    """判断响应是否为服务端限频（可退避重试，不是业务条件不满足）。"""
    code = ""
    for key in ("iRet", "ret", "code", "ecode"):
        if key in res:
            code = str(res[key])
            break
    msg = str(res.get("sMsg") or res.get("msg") or res.get("message") or "")
    return code in _FREQUENT_CODES or any(word in msg for word in _FREQUENT_WORDS)


def double_quote_plus(value: str) -> str:
    """对 eas_url/eas_refer 做双重 quote_plus。"""
    return quote_plus(quote_plus(value))


def is_ok(res: dict[str, Any]) -> bool:
    """腾讯接口通用成功判定。"""
    for key in ("ret", "iRet", "code", "ecode"):
        if key in res:
            try:
                return int(res[key]) == 0
            except (TypeError, ValueError):
                return False
    if "status" in res:
        val = res["status"]
        if isinstance(val, str) and not val.isdigit():
            return False
        try:
            return int(val) in (0, 1, 200)
        except (TypeError, ValueError):
            return False
    return False


def extract_ide_token(desc: dict[str, Any], flow_id: str) -> str:
    """从活动描述中提取指定 flow 的 sIdeToken。"""
    flows: Any = desc.get("flows")
    if not isinstance(flows, dict):
        inner = desc.get("data")
        flows = inner.get("flows") if isinstance(inner, dict) else None
    if not isinstance(flows, dict):
        raise ActivityError("活动描述格式异常，无法解析 flows")

    info: Any = flows.get(str(flow_id))
    if isinstance(info, dict) and info.get("sIdeToken"):
        return str(info["sIdeToken"])

    for flow in flows.values():
        if isinstance(flow, dict) and str(
            flow.get("sFlowId") or flow.get("iFlowId") or ""
        ) == str(flow_id):
            token = flow.get("sIdeToken")
            if token:
                return str(token)
    raise ActivityError(f"活动描述中未找到 flow {flow_id} 的 sIdeToken")


def is_done_message(exc: ActivityError) -> bool:
    """服务端返回的“已结算/重复请求”类错误。"""
    text = str(exc)
    return any(token in text for token in _DONE_TOKENS)


def is_stop_message(exc: ActivityError) -> bool:
    """服务端提示后续档位也不必再试（未满足条件/未组队）。"""
    text = str(exc)
    return any(token in text for token in _STOP_TOKENS)


def probe_skey(
    http: HttpClient, uin: str, skey: str, device_id: str
) -> dict[str, Any]:
    """用长期 IDE 活动探测 skey 是否过期（只读，无活动 desc 依赖）。

    ``sIdeToken`` 直接预置，避免查询活动描述失败导致探测中断。
    返回服务端原始响应；调用方按 ``ret`` 判定（101=过期，0=有效，其它=无法判定）。
    """
    eas_url = SKEY_PROBE_ACT_URL
    eas_refer = f"{eas_url}?reqid={uuid.uuid4()}&version=24"
    data = {
        "e_code": "0",
        "g_code": "0",
        "iChartId": SKEY_PROBE_FLOW_ID,
        "iSubChartId": SKEY_PROBE_FLOW_ID,
        "sIdeToken": SKEY_PROBE_IDE_TOKEN,
        "eas_url": double_quote_plus(eas_url),
        "eas_refer": double_quote_plus(eas_refer),
    }
    headers = build_headers(uin, skey, device_id)
    return http.post_form(_IDE_URL, data, headers=headers)


class IdeClient:
    """单个 IDE 活动执行期间的通用请求客户端。"""

    def __init__(
        self,
        *,
        http: HttpClient,
        activity_id: str,
        act_url: str,
        uin: str,
        skey: str,
        device_id: str,
        details: list[str] | None = None,
        cache_seconds: int = 600,
        trace: list[dict[str, Any]] | None = None,
        openid: str = "",
        access_token: str = "",
    ) -> None:
        self.http = http
        self.trace = trace
        self.activity_id = activity_id
        self.act_url = act_url
        self.uin = uin
        self.skey = skey
        self.openid = openid
        self.access_token = access_token
        self.device_id = device_id
        self.details = details if details is not None else []
        self.desc_url = f"https://comm.ams.game.qq.com/ide/page/{activity_id}"
        self.cache_seconds = cache_seconds
        self._desc_cache: tuple[float, dict[str, Any]] | None = None

    def _auth(self) -> AmsAuth:
        """按 skey 优先、QC 托管降级的口径解析当前登录态。

        QC Cookie 使用发放票据的道聚城 appid（1101958653）：实测 AMS/IDE/ACI
        托管通道会用票据签发时的 appid 校验登录态，传官网 101491592 会返回 101。
        """
        return resolve_ams_auth(
            uin=self.uin,
            skey=self.skey,
            device_id=self.device_id,
            openid=self.openid,
            access_token=self.access_token,
        )

    def desc(self) -> dict[str, Any]:
        now = time.time()
        if self._desc_cache is None or now - self._desc_cache[0] > self.cache_seconds:
            self._desc_cache = (now, self.http.get_json(self.desc_url))
        return self._desc_cache[1]

    def _token(self, flow_id: str) -> str:
        return extract_ide_token(self.desc(), flow_id)

    def bind_config(self) -> dict[str, str] | None:
        """从活动描述中取 bind_area 模板的 query/bind flow。"""
        templates = self.desc().get("default_tpls")
        if not isinstance(templates, list):
            return None
        for template in templates:
            if isinstance(template, dict) and template.get("tpl") == "bind_area":
                query_flow = str(template.get("query_map_id") or "")
                bind_flow = str(template.get("bind_map_id") or "")
                if query_flow and bind_flow:
                    return {"query_flow": query_flow, "bind_flow": bind_flow}
        return None

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        eas_url = self.act_url
        eas_refer = f"{eas_url}?reqid={uuid.uuid4()}&version=24"
        data: dict[str, str] = {
            "e_code": "0",
            "g_code": "0",
            "iChartId": flow_id,
            "iSubChartId": flow_id,
            "sIdeToken": self._token(flow_id),
            "eas_url": double_quote_plus(eas_url),
            "eas_refer": double_quote_plus(eas_refer),
        }
        auth = self._auth()
        if not auth.ready:
            raise ActivityError(
                "缺少 QQ 主态 skey 或 QC 互联登录态，无法调用 IDE 活动接口",
                kind=ErrorKind.LOGIN_INVALID,
                details=self.details,
            )
        data = ide_extra_params(auth, {**data, **(extra or {})})
        headers = auth.headers
        entry: dict[str, Any] | None = None
        if self.trace is not None:
            entry = {
                "flow_id": flow_id,
                "label": label,
                "method": "POST_FORM",
                "url": _IDE_URL,
                "params": {key: value for key, value in data.items() if key != "sIdeToken"},
                "headers": {key: "***" for key in headers},
            }
            self.trace.append(entry)
        for attempt in range(len(_RATE_LIMIT_WAITS) + 1):
            res = self.http.post_form(_IDE_URL, data, headers=headers)
            if entry is not None:
                entry["response"] = res
            if not is_ok(res):
                if is_rate_limit(res) and attempt < len(_RATE_LIMIT_WAITS):
                    if entry is not None:
                        entry["rate_limited"] = True
                    sleeper(_RATE_LIMIT_WAITS[attempt])
                    continue
                msg = (
                    res.get("sMsg")
                    or res.get("msg")
                    or res.get("message")
                    or str(res)[:200]
                )
                code = next(
                    (
                        f"{key}={res[key]}"
                        for key in ("iRet", "ret", "code", "ecode")
                        if key in res
                    ),
                    "",
                )
                suffix = f" [{code}]" if code else ""
                error = f"{label}失败: {msg}{suffix}"
                if entry is not None:
                    entry.update(ok=False, error=error)
                raise ActivityError(error, details=self.details)
            if entry is not None:
                entry["ok"] = True
            return res
        raise ActivityError(f"{label}失败: 限频重试耗尽", details=self.details)  # pragma: no cover

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        try:
            self.op(flow_id, label, extra)
            self.details.append(done_detail)
        except ActivityError as exc:
            if is_done_message(exc):
                self.details.append(already_detail)
            else:
                raise
