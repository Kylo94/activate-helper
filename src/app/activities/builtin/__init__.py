"""内置免费活动包：只保留 free_list.FREE_CODES 中的活动。

除少数 Python 适配器外，免费活动以 JSON 定义（definitions/*.json）提供，
由 configured_http / configured_ide 按 engine 注册；其他活动由授权服务端
下发（付费），通过 plugin_api 动态加载；同 code 的修复包可覆盖这里的免费活动。
"""

from app.activities.configured_http import register_configured_http_activities
from app.activities.configured_ide import register_configured_activities

register_configured_activities()
register_configured_http_activities()
