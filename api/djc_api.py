"""道聚城 (djcapp.game.qq.com) 签名与常量

旧版蚊子腿助手的 DNF 角色列表并不是来自 dnf.qq.com 的网页接口，
而是来自道聚城 App 的 `app.role.bind_list` 接口。该接口需要：

1. **sDjcSign** —— 对原文 ``QQ号+设备ID+毫秒时间戳+app版本`` 做 AES/ECB 加密，
   再用 RSA(PKCS1_v1_5) 加密后转 hex（见 :func:`build_sdjc_sign`）。
2. **sDeviceID** —— 客户端设备ID，36 位 UUID，需保持稳定。
3. **openid / access_token** —— 登录道聚城(daoju.qq.com)后由 QQ OAuth 下发的票据，
   需要在扫码登录主流程之后，让浏览器再跳转道聚城页面做一次 OAuth 自动登录来捕获
   （见 ``auth/qq_login.py`` 的二次登录逻辑）。

这里的常量与签名算法完全参照旧版 ``蚊子腿助手/sign.py``、``const.py``、``urls.py``。
"""

import logging
import time
import uuid
from pathlib import Path

from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA

from config import UserSession

logger = logging.getLogger(__name__)

# ---------- 道聚城常量（参照旧版 djc App） ----------
DJC_APP_VERSION = 149
DJC_SVERSION_NAME = "v4.7.3.0"
# 从 djc App 反编译得到：签名用 AES 密钥
DJC_AES_KEY = "se35d32s63r7m23m"
# 道聚城 OAuth 登录的 appid
DJC_APPID = "1101958653"
DJC_REFERER = "https://daoju.qq.com/index.shtml"
# RSA 公钥文件（参照旧版 utils/reference_data/public_key.der）
PUBLIC_KEY_FILE = Path(__file__).parent / "reference_data" / "public_key.der"

# 道聚城 App 的 User-Agent（需带上 sDeviceID）
DJC_USER_AGENT = (
    f"TencentDaojucheng={DJC_SVERSION_NAME}&appSource=android&appVersion={DJC_APP_VERSION}"
    "&ch=10000&sDeviceID={sDeviceID}&firmwareVersion=9&phoneBrand=Xiaomi"
    "&phoneVersion=MIX+2&displayMetrics=1080 * 2030"
    "&cpu=AArch64 Processor rev 1 (aarch64)&net=wifi"
    f"&sVersionName={DJC_SVERSION_NAME} Mobile GameHelper_1006/2103050005"
)

# 查询道聚城绑定的各游戏角色列表（DNF 角色信息从此接口获取）
# 注意：请求鉴权完全靠 Cookie 里的 openid/access_token，与 uin/skey 无关
BIND_ROLE_LIST_URL = (
    "https://djcapp.game.qq.com/daoju/igw/main/?_service=app.role.bind_list"
    "&appVersion={appVersion}&sDeviceID={sDeviceID}&sDjcSign={sDjcSign}"
    "&weexVersion=0.9.4&platform=android&deviceModel=MIX%202&type=1"
    "&output_format=json&osVersion=Android-28&ch=10000"
    "&sVersionName={sVersionName}&appSource=android"
)


def get_mill_seconds() -> int:
    """当前毫秒级时间戳"""
    return int(time.time() * 1000)


def compute_g_tk(skey: str) -> int:
    """由 skey 计算 g_tk（腾讯通用鉴权签名，参照旧版 getACSRFTokenForAMS）"""
    token = 5381
    for byte in skey.encode():
        token += byte + ((token << 5) & 0x7FFFFFFF)
    return token & 0x7FFFFFFF


def _aes_encrypt(key: str, raw: str) -> bytes:
    """AES/ECB/PKCS5Padding 加密"""
    key_bytes = key.encode()
    raw_bytes = raw.encode()
    pad_len = AES.block_size - (len(raw_bytes) % AES.block_size)
    padded = raw_bytes + bytes([pad_len]) * pad_len
    return AES.new(key_bytes, AES.MODE_ECB).encrypt(padded)


def _rsa_encrypt(public_key_file: Path | str, data: bytes) -> bytes:
    """RSA/PKCS1_v1_5 加密"""
    with open(public_key_file, "rb") as f:
        rsa_key = RSA.import_key(f.read())
    return PKCS1_v1_5.new(rsa_key).encrypt(data)


def build_sdjc_sign(
    qq_number: str,
    s_device_id: str,
    app_version: int = DJC_APP_VERSION,
    aes_key: str = DJC_AES_KEY,
    public_key_file: Path | str = PUBLIC_KEY_FILE,
    now_milliseconds: int | None = None,
) -> str:
    """构建道聚城 sDjcSign 签名

    签名原文 = ``QQ号+设备ID+毫秒时间戳+app版本``，
    先 AES/ECB/PKCS5Padding 加密，再 RSA(PKCS1_v1_5) 加密，最后转 hex。

    Args:
        qq_number: QQ 号
        s_device_id: 36 位设备ID
        app_version: djc App 版本号
        aes_key: 签名用 AES 密钥
        public_key_file: RSA 公钥文件路径
        now_milliseconds: 可覆盖当前毫秒时间戳（便于测试）

    Returns:
        sDjcSign 十六进制字符串
    """
    now = now_milliseconds if now_milliseconds is not None else get_mill_seconds()
    data_to_sign = f"{qq_number}+{s_device_id}+{now}+{app_version}"
    encrypted = _aes_encrypt(aes_key, data_to_sign)
    encrypted = _rsa_encrypt(public_key_file, encrypted)
    return encrypted.hex()


def build_bind_role_list_url(s_device_id: str, s_djc_sign: str) -> str:
    """拼装查询绑定角色列表的完整 URL"""
    return BIND_ROLE_LIST_URL.format(
        appVersion=DJC_APP_VERSION,
        sDeviceID=s_device_id,
        sDjcSign=s_djc_sign,
        sVersionName=DJC_SVERSION_NAME,
    )


def build_djc_cookie_string(openid: str, access_token: str) -> str:
    """道聚城接口请求的 Cookie（参照旧版 djc_set_custom_cookies）

    该接口鉴权完全依赖 openid/access_token，不带 uin/skey。
    """
    return (
        f"djc_appSource=android; djc_appVersion={DJC_APP_VERSION}; acctype=qc; "
        f"appid={DJC_APPID}; openid={openid}; access_token={access_token}"
    )


def ensure_device_id(session: UserSession) -> str:
    """确保会话中存在稳定的设备ID

    首次调用时按 QQ 号生成确定性的 UUID（uuid5），并写回会话。
    使用确定性生成是为了避免同一账号在重启后拿到不同的设备ID，
    导致道聚城服务端缓存/风控状态失效。

    Args:
        session: 用户会话（可能原地写入 device_id）

    Returns:
        36 位设备ID字符串
    """
    if not session.device_id:
        seed = session.qq_number or "anonymous"
        session.device_id = str(uuid.uuid5(uuid.NAMESPACE_OID, seed))
    return session.device_id
