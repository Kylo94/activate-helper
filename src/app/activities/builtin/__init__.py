"""内置免费活动包：只保留 free_list.FREE_CODES 中的活动。

其他活动由授权服务端下发（付费），通过 plugin_api 动态加载；
同 code 的修复包可覆盖这里的免费活动。
"""

from app.activities.builtin import (  # noqa: F401
    djc_balance,
    djc_daily_sign,
    dnf_chronicle,
    dnf_column_subscribe,
    start_dnf_cloud_welfare,
    xiaojiangyou,
    xinyue_escort,
    xinyue_wpe,
)
from app.activities.configured_http import register_configured_http_activities
from app.activities.configured_ide import register_configured_activities

register_configured_activities()
register_configured_http_activities()
