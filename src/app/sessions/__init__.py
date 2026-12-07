"""本地登录态获取模块。"""

from app.sessions.bbs_login import collect_bbs_cookies, cookie_is_valid
from app.sessions.password_login import collect_by_password
from app.sessions.qc_login import collect_qc_cookies
from app.sessions.qr_login import collect_cookies
from app.sessions.xinyue_login import collect_xinyue_tickets

__all__ = [
    "collect_bbs_cookies",
    "cookie_is_valid",
    "collect_by_password",
    "collect_cookies",
    "collect_qc_cookies",
    "collect_xinyue_tickets",
]
