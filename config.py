"""全局配置管理"""

import json
import logging
import os
import sys
from pathlib import Path
from pydantic import BaseModel, Field


def setup_logging(level: int = logging.INFO):
    """配置全局日志

    Args:
        level: 日志级别，默认 INFO
    """
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )
    # 降低第三方库日志噪音
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("playwright").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


# 项目根目录
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
SESSION_FILE = DATA_DIR / "session.json"


class GameRole(BaseModel):
    """游戏角色信息"""
    area_id: str = ""          # 大区ID
    area_name: str = ""        # 大区名称
    server_id: str = ""        # 服务器ID
    server_name: str = ""      # 服务器名称
    role_id: str = ""          # 角色ID
    role_name: str = ""        # 角色名称
    job_name: str = ""         # 职业名称
    level: int = 0             # 等级


class UserSession(BaseModel):
    """用户登录会话"""
    qq_number: str = ""        # QQ号
    openid: str = ""           # OpenID
    access_token: str = ""     # Access Token
    nick_name: str = ""        # QQ昵称
    roles: list[GameRole] = Field(default_factory=list)
    current_role: GameRole | None = None  # 当前选中的角色
    cookies: dict[str, str] = Field(default_factory=dict)  # 登录后保存的Cookie，用于API鉴权
    device_id: str = ""          # 道聚城签名用设备ID（36位UUID），首次生成后持久化

    def to_dict(self) -> dict:
        return self.model_dump()

    @classmethod
    def from_dict(cls, data: dict) -> "UserSession":
        return cls(**data)

    def cookie_string(self) -> str:
        """拼装 Cookie 字符串，用于 HTTP 请求头

        Returns:
            形如 "uin=o123; skey=@abc" 的 Cookie 字符串
        """
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())


def ensure_data_dir():
    """确保数据目录存在"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_session() -> UserSession | None:
    """从文件加载会话"""
    if not SESSION_FILE.exists():
        return None
    try:
        with open(SESSION_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return UserSession.from_dict(data)
    except Exception:
        return None


def save_session(session: UserSession):
    """保存会话到文件"""
    ensure_data_dir()
    with open(SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(session.to_dict(), f, ensure_ascii=False, indent=2)


def clear_session():
    """清除会话文件"""
    if SESSION_FILE.exists():
        os.remove(SESSION_FILE)


# ================== DNF 大区/服务器常量 ==================

# 常用大区映射（区服ID -> 名称）
AREA_MAP: dict[str, str] = {
    "1": "广东1区",
    "2": "广东2区",
    "3": "广东3区",
    "4": "广东4区",
    "5": "广东5区",
    "6": "广东6区",
    "7": "广东7区",
    "8": "广东8区",
    "9": "广东9区",
    "10": "广东10区",
    "11": "广东11区",
    "12": "广东12区",
    "13": "广西1区",
    "14": "广西2区",
    "15": "广西3区",
    "16": "广西4区",
    "17": "广西5区",
    "19": "广州1区",
    "21": "湖南1区",
    "22": "湖南2区",
    "23": "湖南3区",
    "24": "湖南4区",
    "25": "湖南5区",
    "26": "湖南6区",
    "27": "湖南7区",
    "31": "湖北1区",
    "32": "湖北2区",
    "33": "湖北3区",
    "34": "湖北4区",
    "35": "湖北5区",
    "36": "湖北6区",
    "37": "湖北7区",
    "38": "湖北8区",
    "41": "福建1区",
    "42": "福建2区",
    "43": "福建3区",
    "44": "福建4区",
    "71": "江苏1区",
    "72": "江苏2区",
    "73": "江苏3区",
    "74": "江苏4区",
    "75": "江苏5区",
    "76": "江苏6区",
    "77": "江苏7区",
    "78": "江苏8区",
    "81": "浙江1区",
    "82": "浙江2区",
    "83": "浙江3区",
    "84": "浙江4区",
    "85": "浙江5区",
    "86": "浙江6区",
    "87": "浙江7区",
    "51": "四川1区",
    "52": "四川2区",
    "53": "四川3区",
    "54": "四川4区",
    "55": "四川5区",
    "56": "四川6区",
    "61": "重庆1区",
    "62": "重庆2区",
    "91": "上海1区",
    "92": "上海2区",
    "93": "上海3区",
    "94": "上海4区",
    "101": "北京1区",
    "102": "北京2区",
    "103": "北京3区",
    "104": "北京4区",
    "111": "东北1区",
    "112": "东北2区",
    "113": "东北3区",
    "114": "东北4区",
    "115": "东北5区",
    "116": "东北6区",
    "117": "东北7区",
    "121": "华北1区",
    "122": "华北2区",
    "123": "华北3区",
    "124": "华北4区",
    "131": "西北1区",
    "132": "西北2区",
    "133": "西北3区",
    "141": "西南1区",
    "142": "西南2区",
    "143": "西南3区",
    "151": "江西1区",
    "152": "江西2区",
    "153": "江西3区",
    "161": "安徽1区",
    "162": "安徽2区",
    "163": "安徽3区",
    "171": "河南1区",
    "172": "河南2区",
    "173": "河南3区",
    "181": "山东1区",
    "182": "山东2区",
    "183": "山东3区",
    "184": "山东4区",
    "185": "山东5区",
    "186": "山东6区",
    "187": "山东7区",
    "191": "山西1区",
    "192": "山西2区",
    "201": "贵州1区",
    "202": "贵州2区",
    "211": "云南1区",
    "212": "云南2区",
    "221": "新疆1区",
    "222": "新疆2区",
    "231": "内蒙古1区",
    "232": "内蒙古2区",
    "241": "海南1区",
    "242": "海南2区",
    "251": "陕西1区",
    "252": "陕西2区",
    "253": "陕西3区",
    "261": "西藏1区",
}

# DNF活动常用API域名
DNF_API_BASE = "https://dnf.qq.com"
ACTIVITY_API_BASE = "https://act.dnf.qq.com"