"""本地登录态获取模块。"""

from app.sessions.qc_login import collect_qc_cookies
from app.sessions.qr_login import collect_cookies

__all__ = ["collect_cookies", "collect_qc_cookies"]
