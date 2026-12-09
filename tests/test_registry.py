"""活动注册表测试：确保内置活动被正确发现与实例化。"""

import pytest

import app.activities.configured_ide as configured_ide
from app.activities import all_activities, get_activity
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.registry import available_activities, register


def test_builtin_activity_registered() -> None:
    codes = [cls.code for cls in all_activities()]
    assert "dnf_bind_phone" in codes
    assert "djc_daily_sign" in codes


def test_get_activity_instantiates() -> None:
    activity = get_activity("dnf_bind_phone")
    assert activity.name == "绑定手机活动"
    assert activity.description


def test_get_unknown_activity_raises_value_error() -> None:
    """未知活动必须是 ValueError，CLI 才能转成友好提示而非裸 traceback。"""
    with pytest.raises(ValueError, match="未知活动: not_exist_act"):
        get_activity("not_exist_act")


def test_available_activities_excludes_unavailable() -> None:
    """不可用活动仍应被注册（界面要展示原因），但不能出现在可运行列表里。"""
    available = {cls.code for cls in available_activities()}
    assert "dnf_bind_phone" in available
    assert "djc_daily_sign" in available

    # 用一个临时类验证过滤逻辑本身仍然有效
    class _Unavailable(Activity):
        code = "__test_unavailable__"
        name = "测试不可用"
        unavailable_reason = "测试原因"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            return ActivityResult(True, "")

    register(_Unavailable)
    assert "__test_unavailable__" not in {cls.code for cls in available_activities()}
    assert "__test_unavailable__" in {cls.code for cls in all_activities()}


def test_recall_guide_is_available_without_time_window() -> None:
    """回流引导秘籍右侧挂件为常驻奖励，无官方截止日期，恢复可用。"""
    from app.activities.config_loader import load_activity_configs

    cls = next(c for c in all_activities() if c.code == "dnf_recall_guide")
    assert cls.is_available() is True
    assert cls.unavailable_reason == ""
    assert cls.window_status() == "长期有效"
    assert "dnf_recall_guide" in {c.code for c in available_activities()}
    config = next(c for c in load_activity_configs() if c["code"] == "dnf_recall_guide")
    assert "time_windows" not in config


def test_player_prerequisite_steps_have_soft_skip() -> None:
    """玩家前置行为相关的步骤必须配 on_error，避免 2003 类错误中断整个活动。"""
    from app.activities.config_loader import load_activity_configs

    configs = {c["code"]: c for c in load_activity_configs()}
    expectations = {
        "dnf_recall_guide": ["553425", "553424"],
        "dnf_lucky_coin": ["领登录任务奖励", "领分享任务奖励"],
        "dnf_luodiye": ["每日活跃好礼领取", "记录浏览指定页面"],
    }
    for code, keys in expectations.items():
        steps = configs[code]["steps"]
        for key in keys:
            step = next(s for s in steps if s.get("flow_id") == key or s.get("label") == key)
            assert "参与条件尚未达成" in (step.get("on_error") or {}), f"{code} {key} 缺少软跳过"


def test_disabled_config_marks_activity_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """配置 disabled=true 时活动注册为不可用（runner 执行前拦截）。"""
    from app.activities import config_loader

    cfg = {
        "code": "__test_disabled__", "name": "测试禁用", "engine": "ide",
        "activity_id": "", "url": "", "disabled": True, "steps": [],
    }
    monkeypatch.setattr(config_loader, "load_activity_configs", lambda: [cfg])
    monkeypatch.setattr(configured_ide, "load_activity_configs", lambda: [cfg])
    configured_ide.register_configured_activities()
    cls = next(c for c in all_activities() if c.code == "__test_disabled__")
    assert cls.is_available() is False
    assert "禁用" in cls.unavailable_reason
