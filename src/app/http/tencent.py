"""腾讯系（道聚城/AMS）请求指纹：UA、cookie 构造、g_tk 派生与登录态探针。"""

import secrets
from urllib.parse import quote_plus

# 道聚城 Android 客户端版本（2026-12 Android 模拟器抓包：v5.0.7.38 / versionCode=5007038）。
# 该值会进入 sDjcSign 的 AES 明文参与签名，且出现在 UA/Cookie/URL，服务端按此验签。
_APP_VERSION = "5007038"
_S_VERSION_NAME = "v5.0.7.38"
_OS_VERSION = "Android-34"

# 道聚城 igw 网关与 AMS 活动平台（旧仓 urls.py 同源）
DJC_IGW_BASE = "https://djcapp.game.qq.com/daoju/igw/main/"
AMS_BASE = "https://comm.ams.game.qq.com/ams/ame/amesvr"
ACI_ROLE_URL = "https://comm.aci.game.qq.com/main"
# 余额查询：只读接口，旧仓用它判断道聚城鉴权是否有效
DJC_BALANCE_SERVICE = "app.bean.balance"

# 腾讯 DNF 业务的公开 AppID（业务标识，非密钥，无需自行申请）：
# - DNF 助手 App 的 QQ 互联 client_id，扫码 OAuth 换取 openid/access_token
# - 道聚城 QQ 互联 client_id，道聚城扫码（qc-login）发放的 openid/access_token 属于该 appid
# - DNF 官网 QQ Connect AppID（历史常量；实测 AMS/IDE/ACI 的 QC 托管通道会
#   校验票据 appid 与来源是否一致，用 101491592 会返回 101 请先登录）
# - AMS 托管目标 QQ AppID，用于 sAMSTrusteeship=1 换取游戏侧 openid
DNF_HELPER_APPID = "1105742785"
DNF_DJC_APPID = "1101958653"
DNF_QQ_CONNECT_APPID = "101491592"
DNF_AMS_TARGET_APPID = "1107991855"
# Milo/AMS SDK 在缺少 skey 时用来派生 g_tk 的默认串
MOCK_G_TK_SKEY = "a1b2c3"
# 托管登录态需要镜像到的腾讯游戏域
AMS_COOKIE_DOMAINS = (".dnf.qq.com", ".game.qq.com", ".dzhu.qq.com")


def make_device_id() -> str:
    """生成一次运行的设备指纹（新版 APK 为 64 位 hex）。"""
    return secrets.token_hex(32)


def is_valid_device_id(value: str) -> bool:
    """新版道聚城要求 64 位 hex；旧会话的 32 位设备号需要重新生成。"""
    return len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def qq_number(uin: str) -> str:
    """去掉 cookie uin 的 o/d 前缀，得到纯数字 QQ 号（sDjcSign 用）。

    保留数字前导 0：签名串必须与历史一致，改这里会破坏 sDjcSign 契约。
    """
    return uin.lstrip("oOdD")


def qq_plain(uin: str) -> str:
    """归一化成无字母前缀、无数字前导 0 的 QQ 号，仅用于账号一致性比较。

    cookie uin 常写成 ``o0903467977``，而扫码/助手返回的是 ``903467977``；
    比较时必须去掉前导 0 才算同一个号。签名场景请用 ``qq_number``。
    """
    return uin.lstrip("oOdD").lstrip("0") or "0"


def build_cookie(uin: str, skey: str) -> str:
    """构造腾讯 AMS 请求所需的 cookie 串（uin/skey 体系）。"""
    return (
        f"djc_appSource=android; djc_appVersion={_APP_VERSION}; "
        f"acctype=; uin={uin}; skey={skey};"
    )


def build_djc_cookie(openid: str, access_token: str) -> str:
    """构造道聚城 igw 接口所需的 QC 登录 cookie 串。"""
    return (
        f"djc_appSource=android; djc_appVersion={_APP_VERSION}; "
        f"acctype=qc; appid={DNF_DJC_APPID}; openid={openid}; access_token={access_token}"
    )


def _build_ua(device_id: str) -> str:
    return (
        f"TencentDaojucheng={_S_VERSION_NAME}&appSource=android&appVersion={_APP_VERSION}"
        f"&ch=10000&sDeviceID={device_id}&firmwareVersion=9&phoneBrand=Xiaomi"
        f"&phoneVersion=MIX+2&displayMetrics=1080 * 2030&cpu=AArch64 Processor rev 1 (aarch64)"
        f"&net=wifi&sVersionName={_S_VERSION_NAME} Mobile GameHelper_1006/2103050005"
    )


def _base_headers(device_id: str, cookie: str) -> dict[str, str]:
    return {
        "User-Agent": _build_ua(device_id),
        "Charset": "UTF-8",
        "Referer": "https://daoju.qq.com/index.shtml",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "Cookie": cookie,
    }


def build_headers(uin: str, skey: str, device_id: str) -> dict[str, str]:
    """构造腾讯 AMS 请求头（uin/skey）。"""
    return _base_headers(device_id, build_cookie(uin, skey))


def build_djc_headers(openid: str, access_token: str, device_id: str) -> dict[str, str]:
    """构造道聚城 igw/amesvr 请求头（QC 登录态）。"""
    return _base_headers(device_id, build_djc_cookie(openid, access_token))


def build_qc_cookie(
    openid: str,
    access_token: str,
    *,
    appid: str = DNF_DJC_APPID,
) -> str:
    """构造 AMS/IDE/ACI 的 QC 托管 Cookie。

    票据由道聚城扫码按 appid=1101958653 发放；实测托管通道必须携带同一
    appid，否则服务端按「未登录」拒绝（101 / retCode=-1001）。
    """
    return (
        f"acctype=qc; appid={appid}; openid={openid}; "
        f"access_token={access_token};"
    )


def build_qc_headers(
    openid: str,
    access_token: str,
    device_id: str,
    *,
    appid: str = DNF_DJC_APPID,
) -> dict[str, str]:
    """构造腾讯 AMS/IDE/ACI 请求头（QC 托管登录态，无 skey）。"""
    return _base_headers(device_id, build_qc_cookie(openid, access_token, appid=appid))


def calc_g_tk(skey: str) -> int:
    """由 skey 派生 g_tk（AMS 的 hash33 变体）。"""
    token = 5381
    for byte in skey.encode():
        token += byte + (token << 5 & 0x7FFFFFFF)
    return token & 0x7FFFFFFF


def app_version() -> str:
    """道聚城客户端版本号（签名与 URL 共用，勿随意改动）。"""
    return _APP_VERSION


def s_version_name() -> str:
    """道聚城客户端版本名（签名与 URL 共用，勿随意改动）。"""
    return _S_VERSION_NAME


def os_version() -> str:
    return _OS_VERSION


def build_igw_sign_url(
    service: str,
    device_id: str,
    djc_sign: str,
    request_id: str,
    p_tk: str,
    *,
    page_name: str = "home",
    extra: dict[str, str] | None = None,
) -> str:
    """构造新版道聚城 IGW 签到请求 URL（GET，参数全在 query）。

    抓包模板（app.sign.checkin / query / receive / record 同构）：
    ``djcapp.game.qq.com/daoju/igw/main/?_service=...&iAppId=1001&_app_id=1001
    &appSource=android&appVersion=5007038&ch=10000&sDeviceID=...&osVersion=Android-34
    &sVersionName=v5.0.7.38&djcFrom=kuikly&pageName=home&djcRequestId=...
    &p_tk=...&sDjcSign=...``
    """
    params = [
        ("_service", service),
        ("iAppId", "1001"),
        ("_app_id", "1001"),
        ("appSource", "android"),
        ("appVersion", _APP_VERSION),
        ("ch", "10000"),
        ("sDeviceID", device_id),
        ("osVersion", _OS_VERSION),
        ("sVersionName", _S_VERSION_NAME),
        ("djcFrom", "kuikly"),
        ("pageName", page_name),
        ("djcRequestId", request_id),
        ("p_tk", p_tk),
        ("sDjcSign", djc_sign),
    ]
    if extra:
        params.extend(extra.items())
    query = "&".join(f"{key}={value}" for key, value in params)
    return f"{DJC_IGW_BASE}?{query}"


def build_balance_url(
    device_id: str,
    djc_sign: str,
    request_id: str,
    p_tk: str,
    *,
    page_name: str = "bean_view",
) -> str:
    """道聚城聚豆余额查询 URL（新版 IGW GET 格式）。"""
    return build_igw_sign_url(
        DJC_BALANCE_SERVICE,
        device_id,
        djc_sign,
        request_id,
        p_tk,
        page_name=page_name,
        extra={"method": "balance", "page": "0"},
    )


def build_djc_role_list_url(
    device_id: str,
    djc_sign: str,
    request_id: str,
    p_tk: str,
    *,
    biz_code: str | None = None,
) -> str:
    """道聚城已绑定角色列表 URL（新版 IGW 格式，需要 QC 登录态）。

    抓包模板（2026-12-03 Android v5.0.7.38）：
    ``_service=app.role.bind_list&sDeviceID=...&djcRequestId=...&appVersion=5007038
    &p_tk=...&output_format=json&osVersion=Android-34&ch=10000
    &sVersionName=v5.0.7.38&[&_biz_code=lol]&appSource=android&sDjcSign=...``

    注意：与 app.sign.* 不同，这里没有 iAppId/_app_id/djcFrom/pageName，
    且 djcRequestId 第二段是 13 位毫秒时间戳。
    """
    params = [
        ("_service", "app.role.bind_list"),
        ("sDeviceID", device_id),
        ("djcRequestId", request_id),
        ("appVersion", _APP_VERSION),
        ("p_tk", p_tk),
        ("output_format", "json"),
        ("osVersion", _OS_VERSION),
        ("ch", "10000"),
        ("sVersionName", _S_VERSION_NAME),
    ]
    if biz_code:
        params.append(("_biz_code", biz_code))
    params.append(("appSource", "android"))
    params.append(("sDjcSign", djc_sign))
    query = "&".join(f"{key}={value}" for key, value in params)
    return f"{DJC_IGW_BASE}?{query}"


def triple_quote(value: str) -> str:
    """对大区名/角色名做三重 quote_plus。"""
    return quote_plus(quote_plus(quote_plus(value)))


def build_game_role_list_url(
    *, area_id: str, area_name: str, service_id: str, service_name: str, callback: str
) -> str:
    """DNF 角色信息与校验串查询 URL（uin/skey）。"""
    return (
        f"{ACI_ROLE_URL}?game=dnf"
        "&sCloudApiName=ams.gameattr.role"
        f"&tempArea={area_id}&tempAreaname={quote_plus(area_name)}"
        f"&area={service_id}&sAreaName={triple_quote(service_name)}"
        f"&sAMSTargetAppId=&platid=&partition="
        f"&callback={callback}&_={callback}"
    )


def build_aci_trusteeship_url(
    *,
    area_id: str,
    area_name: str,
    service_id: str,
    service_name: str,
    callback: str,
    openid: str,
    access_token: str,
    source_appid: str = DNF_DJC_APPID,
    target_appid: str = DNF_AMS_TARGET_APPID,
) -> str:
    """DNF 角色信息与校验串查询 URL（QC/AMS 托管模式，无需 skey）。

    带 ``sAMSTrusteeship=1`` 时由 AMS 服务端校验 ``sAMSAccessToken`` /
    ``sAMSAppOpenId`` 并映射出游戏侧 openid；``openid/uin`` 由服务端按
    ``<sAMSGameOpenId>`` 占位符替换，不依赖本地 QQ 主态登录态。
    """
    base = build_game_role_list_url(
        area_id=area_id,
        area_name=area_name,
        service_id=service_id,
        service_name=service_name,
        callback=callback,
    ).replace("&sAMSTargetAppId=&", f"&sAMSTargetAppId={target_appid}&")
    from urllib.parse import urlencode

    extra = urlencode(
        {
            "needGopenid": "1",
            "isPreengage": "1",
            "sAMSTrusteeship": "1",
            "sAMSAcctype": "qq",
            "sAMSAccessToken": access_token,
            "sAMSAppOpenId": openid,
            "sAMSSourceAppId": source_appid,
            "openid": "<sAMSGameOpenId>",
            "iUin": "<sAMSGameOpenId>",
            "uin": "<sAMSGameOpenId>",
        }
    )
    return f"{base}&{extra}"


def build_ams_probe_url(activity_id: str, flow_id: str, device_id: str) -> str:
    """AMS amesvr 请求 URL（旧仓 urls.amesvr 同构）。

    ``flow_id`` 是必填项：缺失时服务端返回 ``ret=3 error actid or flowid``，
    因此不能拿它当「免登录连通性检查」用。
    """
    return (
        f"{AMS_BASE}?ameVersion=0.3&appVersion={_APP_VERSION}&iActivityId={activity_id}"
        f"&sServiceType=dj&sServiceDepartment=djc&iFlowId={flow_id}"
        f"&osVersion=Android-28&sVersionName={_S_VERSION_NAME}&appSource=android"
        f"&sDeviceID={device_id}"
    )
