"""活动层：Activity 抽象、注册表与内置活动。"""

from app.activities.registry import all_activities, get_activity

__all__ = ["all_activities", "get_activity"]
