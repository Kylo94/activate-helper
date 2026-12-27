"""平台连接器注册表（实验）。

把分散在 ``*_common.py`` 与 ``auth_plugins`` 里的平台知识整理成可查询的元数据：

- 平台识别（按域名 + 路径特征，长前缀优先）；
- 需要哪些凭证、默认用哪种认证、默认请求头 / 方法；
- 是否必须浏览器（如 COLG 的 EdgeOne 风控）；
- 平台备注（例如卡赞需要先换 token）。

连接器只做**描述**，不改变运行期执行路径；模板库与生成向导据此给出默认值，
避免每个活动重复抄 headers 与鉴权名。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Connector:
    """一个可复用平台的元数据描述。"""

    name: str
    label: str
    domains: tuple[str, ...] = ()
    path_hints: tuple[str, ...] = ()
    # 活动/请求需要的账号凭证：主态 skey、道聚城 openid/access_token、扩展凭证键名等
    credentials: tuple[str, ...] = ()
    # 录制参数里敏感/账号相关字段 -> 定义中的占位符（如 token -> {helper_token}）；
    # 生成草稿时按这里的映射替换，未登记的敏感参数直接丢弃，避免把真实凭证写进定义
    param_placeholders: dict[str, str] = field(default_factory=dict)
    default_auth: str = "none"
    request_defaults: dict[str, Any] = field(default_factory=dict)
    # 该平台无法用纯 HTTP 稳定探测/调用（需要浏览器原语或人工前置）
    requires_browser: bool = False
    notes: str = ""


_CONNECTORS: dict[str, Connector] = {}


def register(connector: Connector) -> Connector:
    """登记一个连接器；同名重复登记直接报错，避免静默覆盖。"""
    if connector.name in _CONNECTORS:
        raise ValueError(f"连接器重复登记: {connector.name}")
    _CONNECTORS[connector.name] = connector
    return connector


def unregister(name: str) -> None:
    """移除连接器（主要供测试构造临时平台）。"""
    _CONNECTORS.pop(name, None)


def get(name: str) -> Connector | None:
    return _CONNECTORS.get(name)


def names() -> list[str]:
    return sorted(_CONNECTORS)


def all_connectors() -> list[Connector]:
    return [_CONNECTORS[name] for name in names()]


def detect(url: str) -> Connector:
    """按 URL 判定所属平台；未命中任何已知平台时返回 ``generic`` 连接器。"""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    best: tuple[int, str] | None = None
    for connector in _CONNECTORS.values():
        if connector.name == "generic":
            continue
        score = 0
        for domain in connector.domains:
            if host == domain or host.endswith("." + domain):
                score = max(score, 2 + len(domain))
                break
        for hint in connector.path_hints:
            if hint and hint in path:
                score += 1
        if score <= 0:
            continue
        if best is None or score > best[0]:
            best = (score, connector.name)
    if best is None:
        return _CONNECTORS["generic"]
    return _CONNECTORS[best[1]]


def required_credentials(connector: Connector) -> tuple[str, ...]:
    """连接器声明的必需凭证键名。"""
    return connector.credentials


# ---------------------------------------------------------------------------
# 内置连接器（与现有 *_common.py / auth_plugins.py 对齐）
# ---------------------------------------------------------------------------

register(
    Connector(
        name="generic",
        label="通用 HTTP",
        default_auth="skey",
        request_defaults={"headers": {"User-Agent": _BROWSER_UA}},
    )
)

register(
    Connector(
        name="ide",
        label="腾讯 IDE 网关",
        domains=("comm.ams.game.qq.com",),
        path_hints=("/ide/",),
        credentials=("skey",),
        default_auth="skey",
        request_defaults={"headers": {"User-Agent": _BROWSER_UA}},
        notes="IDE 活动以 flow_id + sIdeToken 调 comm.ams.game.qq.com/ide/，配置需用 engine=ide。",
    )
)

register(
    Connector(
        name="milo",
        label="Milo / AMS 白模板",
        domains=("dnf.qq.com", "x6m5.ams.game.qq.com", "s.ams.game.qq.com"),
        path_hints=("/cp/", "/ams/"),
        credentials=("skey",),
        default_auth="milo",
        request_defaults={
            "method": "POST_FORM",
            "auth": "milo",
            "headers": {"User-Agent": _BROWSER_UA},
        },
        notes="dnf.qq.com/cp 白模板：短 token 换 iFlowId 后 POST 表单；"
        "auth=milo 自动补 g_tk/Referer/eas_url。",
    )
)

register(
    Connector(
        name="start",
        label="START 云游戏",
        domains=("my.start.qq.com",),
        path_hints=("/capi/",),
        credentials=("start_token",),
        default_auth="start",
        request_defaults={
            "method": "POST_JSON",
            "auth": "start",
            "headers": {"Content-Type": "application/json"},
        },
        notes="my.start.qq.com/capi 统一走 start_token 头；任务状态 1/2/3/4/5。",
    )
)

register(
    Connector(
        name="xinyue_wpe",
        label="心悦 WPE",
        domains=("agw.xinyue.qq.com",),
        credentials=("xy_openid", "xy_token"),
        default_auth="xinyue",
        request_defaults={
            "method": "POST_JSON",
            "headers": {"Content-Type": "application/json"},
        },
        notes="WPE 网关用 t-* 票据头；appid 不匹配时由 http_client 自动切换两个 appid。",
    )
)

register(
    Connector(
        name="kazan",
        label="卡赞活动后台",
        domains=("kazan-api.qq.com",),
        credentials=("xy_openid", "xy_token"),
        default_auth="none",
        request_defaults={"headers": {"User-Agent": _BROWSER_UA}},
        notes="先用 QQ 互联票据调 /kazan-act/official-web/api/login 换 x-auth-token，"
        "再带 x-auth-token 调业务接口。",
    )
)

register(
    Connector(
        name="zangyi",
        label="DNF 助手藏易活动（zangyi）",
        domains=("dzhu.qq.com",),
        path_hints=("/zangyi/",),
        credentials=("helper_userId", "helper_token", "helper_roleId"),
        default_auth="helper_hmac",
        param_placeholders={
            "token": "{helper_token}",
            "userId": "{helper_userId}",
            "uin": "{uin}",
            "areaId": "{service_id}",
            "serverId": "{service_id}",
            "originalRoleId": "{role_id}",
            "serverName": "{service_name}",
            "roleName": "{role_name}",
        },
        request_defaults={"headers": {"User-Agent": _BROWSER_UA}},
        notes="dzhu.qq.com 藏易/分享活动接口；助手三件套凭证 + Clsq-Verify 头"
        "（auth=helper_hmac），写请求需角色参数（模板 require_role 解析）。",
    )
)

register(
    Connector(
        name="wechat_acs",
        label="微信游戏圈 ACS",
        domains=("game.weixin.qq.com",),
        path_hints=("/cgi-bin/gameacsplatformwap",),
        credentials=("wechat_game_url",),
        default_auth="none",
        request_defaults={"headers": {"User-Agent": _BROWSER_UA}},
        notes="鉴权参数来自微信内活动页地址（uin/key/pass_ticket），领奖可能仅限微信客户端。",
    )
)

register(
    Connector(
        name="forum",
        label="DNF 官方论坛",
        domains=("dnf.gamebbs.qq.com",),
        credentials=("bbs_cookie",),
        default_auth="none",
        request_defaults={
            "headers": {
                "Cookie": "{bbs_cookie}",
                "User-Agent": _BROWSER_UA,
                "Referer": "https://dnf.gamebbs.qq.com/",
            }
        },
        notes="论坛使用独立 Cookie（bbs_cookie），不跟随 QQ 主态 skey 失效。",
    )
)

register(
    Connector(
        name="colg",
        label="COLG 论坛",
        domains=("bbs.colg.cn", "hub.bbs.colg.cn"),
        credentials=("colg_cookie",),
        default_auth="none",
        requires_browser=True,
        request_defaults={
            "headers": {
                "Cookie": "{colg_cookie}",
                "User-Agent": _BROWSER_UA,
            }
        },
        notes="bbs.colg.cn 有 EdgeOne 风控，纯 HTTP 请求即使带完整 Cookie 也可能返回 567；"
        "需浏览器原语或专用适配器。",
    )
)
