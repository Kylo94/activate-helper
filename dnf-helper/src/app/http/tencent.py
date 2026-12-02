"""腾讯系（道聚城/AMS）请求指纹：UA、cookie 构造、g_tk 派生与登录态探针。"""

import secrets
from urllib.parse import quote_plus

# 旧版道聚城客户端自报版本（与旧仓 const.py 一致：appVersion=149、sVersionName=v4.7.3.0）。
# 该值会进入 sDjcSign 的 AES 明文参与签名，且出现在 UA/Cookie/URL/body，服务端按此验签，勿随意改动。
_APP_VERSION = "149"
_S_VERSION_NAME = "v4.7.3.0"

# 道聚城 igw 网关与 AMS 活动平台（旧仓 urls.py 同源）
DJC_IGW_BASE = "https://djcapp.game.qq.com/daoju/igw/main/"
AMS_BASE = "https://comm.ams.game.qq.com/ams/ame/amesvr"
# 余额查询：只读接口，旧仓用它判断道聚城鉴权是否有效
DJC_BALANCE_SERVICE = "app.bean.balance"


def make_device_id() -> str:
    """生成一次运行的设备指纹。"""
    return secrets.token_hex(16)


def qq_number(uin: str) -> str:
    """去掉 cookie uin 的 o/d 前缀，得到纯数字 QQ 号（sDjcSign 用）。"""
    return uin.lstrip("oOdD")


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
        f"acctype=qc; appid=1101958653; openid={openid}; access_token={access_token}"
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


def calc_g_tk(skey: str) -> int:
    """由 skey 派生 g_tk（AMS 的 hash33 变体，算法与旧版一致）。"""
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


def build_balance_url(device_id: str, djc_sign: str, request_id: str) -> str:
    """道聚城聚豆余额查询 URL（只读；旧仓 urls.balance 同构）。"""
    return (
        f"{DJC_IGW_BASE}?_service={DJC_BALANCE_SERVICE}"
        f"&appVersion={_APP_VERSION}&sDeviceID={device_id}&sDjcSign={djc_sign}"
        f"&iAppId=1001&_app_id=1001&method=balance&page=0&w_ver=23&w_id=45"
        f"&djcRequestId={request_id}&osVersion=Android-28&ch=10000"
        f"&sVersionName={_S_VERSION_NAME}&appSource=android"
    )


def build_djc_role_list_url(device_id: str, djc_sign: str) -> str:
    """道聚城已绑定角色列表 URL（需要 QC 登录态）。"""
    return (
        f"{DJC_IGW_BASE}?_service=app.role.bind_list"
        f"&appVersion={_APP_VERSION}&sDeviceID={device_id}&sDjcSign={djc_sign}"
        f"&weexVersion=0.9.4&platform=android&deviceModel=MIX%202&type=1"
        f"&output_format=json&osVersion=Android-28&ch=10000"
        f"&sVersionName={_S_VERSION_NAME}&appSource=android"
    )


def triple_quote(value: str) -> str:
    """旧项目对大区名/角色名使用的三重 quote_plus。"""
    return quote_plus(quote_plus(quote_plus(value)))


def build_game_role_list_url(
    *, area_id: str, area_name: str, service_id: str, service_name: str, callback: str
) -> str:
    """DNF 角色信息与校验串查询 URL（uin/skey）。"""
    return (
        "https://comm.aci.game.qq.com/main?game=dnf"
        "&sCloudApiName=ams.gameattr.role"
        f"&tempArea={area_id}&tempAreaname={quote_plus(area_name)}"
        f"&area={service_id}&sAreaName={triple_quote(service_name)}"
        f"&sAMSTargetAppId=&platid=&partition="
        f"&callback={callback}&_={callback}"
    )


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
