"""QC/AMS 托管登录态公共层：skey 优先、QC 降级与多域 Cookie 镜像。

腾讯游戏 AMS/IDE/ACI 支持两套并行鉴权：

- 传统 QQ 网站登录态 ``uin + skey``（用 skey 派生 g_tk）；
- QQ Connect 托管登录态 ``openid + access_token``（``acctype=qc``，
  由 AMS 服务端代验票并映射游戏侧身份，``sAMSTrusteeship=1``）。
  票据由道聚城扫码按 appid ``1101958653`` 发放，Cookie 必须带同一 appid。

本模块只负责按统一口径构造请求头 / g_tk / 参数，不做网络请求，也不抛活动层异常；
调用方拿到 ``mode="none"`` 时自行按业务语义短路或报错。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.http.tencent import (
    AMS_COOKIE_DOMAINS,
    DNF_DJC_APPID,
    MOCK_G_TK_SKEY,
    build_headers,
    build_qc_cookie,
    build_qc_headers,
    calc_g_tk,
)

AUTH_SKEY = "skey"
AUTH_QC = "qc"
AUTH_NONE = "none"


@dataclass(frozen=True)
class QCAuth:
    """QQ Connect 互联票据（道聚城扫码发放，appid 1101958653）。"""

    openid: str
    access_token: str
    appid: str = DNF_DJC_APPID

    @property
    def ready(self) -> bool:
        return bool(self.openid and self.access_token)

    @property
    def cookie(self) -> str:
        return build_qc_cookie(self.openid, self.access_token, appid=self.appid)

    def mirror_cookies(self) -> dict[str, str]:
        """返回需要镜像到各腾讯游戏域的 Cookie 串（按域名索引）。"""
        if not self.ready:
            return {}
        return {domain: self.cookie for domain in AMS_COOKIE_DOMAINS}


@dataclass(frozen=True)
class AmsAuth:
    """一次 AMS/IDE/ACI 请求所选用的登录态。"""

    mode: str
    headers: dict[str, str]
    g_tk: int
    cookie: str
    qc: QCAuth | None = None

    @property
    def ready(self) -> bool:
        return self.mode != AUTH_NONE


def resolve_ams_auth(
    *,
    uin: str,
    skey: str,
    device_id: str,
    openid: str = "",
    access_token: str = "",
    appid: str = DNF_DJC_APPID,
) -> AmsAuth:
    """按 skey 优先、QC 兜底的顺序构造 AMS 鉴权。

    skey 存在时保持历史行为完全不变，避免影响既有线上活动；
    skey 缺失但 QC 票据齐全时切到托管通道，g_tk 与 Milo SDK 的默认值一致。
    """
    if uin and skey:
        return AmsAuth(
            mode=AUTH_SKEY,
            headers=build_headers(uin, skey, device_id),
            g_tk=calc_g_tk(skey),
            cookie=f"uin={uin}; skey={skey};",
        )
    qc = QCAuth(
        openid=openid,
        access_token=access_token,
        appid=appid or DNF_DJC_APPID,
    )
    if qc.ready:
        return AmsAuth(
            mode=AUTH_QC,
            headers=build_qc_headers(
                qc.openid, qc.access_token, device_id, appid=qc.appid
            ),
            g_tk=calc_g_tk(MOCK_G_TK_SKEY),
            cookie=qc.cookie,
            qc=qc,
        )
    return AmsAuth(mode=AUTH_NONE, headers={}, g_tk=0, cookie="")


def ide_extra_params(
    auth: AmsAuth, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """IDE 表单参数；QC 托管模式补 ``needGopenid`` / ``isPreengage``。"""
    params = dict(extra or {})
    if auth.mode == AUTH_QC:
        params.setdefault("needGopenid", "1")
        params.setdefault("isPreengage", "1")
    return params


def mirror_cookie_domains(
    openid: str, access_token: str, *, appid: str = DNF_DJC_APPID
) -> dict[str, str]:
    """构造多域镜像 Cookie（供内置浏览器 / WebView 注入使用）。"""
    return QCAuth(openid, access_token, appid).mirror_cookies()
