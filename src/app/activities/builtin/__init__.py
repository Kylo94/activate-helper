"""内置免费活动包：只保留 free_list.FREE_CODES 中的活动。

免费活动全部以 JSON 定义（definitions/*.json）提供，由 configured_http /
configured_ide 按 engine 注册；收费活动由授权服务端下发，通过 plugin_api
动态加载；同 code 的修复包可覆盖这里的免费活动。
"""

from app.activities.configured_http import register_configured_http_activities
from app.activities.configured_ide import register_configured_activities

register_configured_activities()
register_configured_http_activities()
