"""内置活动包：特殊活动用 Python，普通活动由 definitions/*.json 注册。"""

from app.activities.builtin import (  # noqa: F401
    djc_daily_sign,
    dnf_bind_phone,
)
from app.activities.configured_ide import register_configured_activities

register_configured_activities()
