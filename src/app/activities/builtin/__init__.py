"""内置活动包：特殊活动用 Python，普通活动由 definitions/*.json 注册。"""

from app.activities.builtin import (  # noqa: F401
    djc_balance,
    djc_daily_sign,
    dnf_chronicle,
    dnf_column_subscribe,
    dnf_cover_challenge,
    dnf_miracle_gift,
    dnf_wegame_carnival,
    kazan_milestone,
    start_dnf_cloud_welfare,
    wechat_circle_signin,
    xiaojiangyou,
    xinyue_escort,
    xinyue_shangguang_cup,
    xinyue_wpe,
)
from app.activities.configured_http import register_configured_http_activities
from app.activities.configured_ide import register_configured_activities

register_configured_activities()
register_configured_http_activities()
