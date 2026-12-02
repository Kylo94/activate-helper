"""活动注册表测试：确保内置活动被正确发现与实例化。"""

from app.activities import all_activities, get_activity
from app.activities.registry import available_activities


def test_builtin_activity_registered() -> None:
    codes = [cls.code for cls in all_activities()]
    assert "dnf_bind_phone" in codes
    assert "djc_daily_sign" in codes


def test_get_activity_instantiates() -> None:
    activity = get_activity("dnf_bind_phone")
    assert activity.name == "绑定手机活动"
    assert activity.description


def test_available_activities_excludes_unavailable() -> None:
    """不可用活动仍应被注册（界面要展示原因），但不能出现在可运行列表里。"""
    available = {cls.code for cls in available_activities()}
    assert "dnf_bind_phone" in available
    assert "djc_daily_sign" not in available

    djc = get_activity("djc_daily_sign")
    assert type(djc).is_available() is False
    assert djc.unavailable_reason
