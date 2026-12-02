"""活动注册表：按 code 注册/查找活动实现。"""

from app.activities.base import Activity

__all__ = [
    "all_activities",
    "available_activities",
    "get_activity",
    "register",
]

_REGISTRY: dict[str, type[Activity]] = {}
_builtin_loaded = False


def _ensure_builtin_loaded() -> None:
    """首次访问时加载内置活动包（延迟避免模块循环导入）。"""
    global _builtin_loaded
    if not _builtin_loaded:
        import app.activities.builtin  # noqa: F401

        _builtin_loaded = True


def register(activity_cls: type[Activity]) -> type[Activity]:
    """类装饰器：注册活动。"""
    code = activity_cls.code
    if not code:
        raise ValueError(f"活动 {activity_cls.__name__} 缺少 code")
    if code in _REGISTRY:
        raise ValueError(f"活动 code 重复: {code}")
    _REGISTRY[code] = activity_cls
    return activity_cls


def get_activity(code: str) -> Activity:
    """按 code 实例化活动；未知活动抛 ValueError。"""
    _ensure_builtin_loaded()
    try:
        return _REGISTRY[code]()
    except KeyError as exc:
        raise ValueError(f"未知活动: {code}") from exc


def all_activities() -> list[type[Activity]]:
    """所有已注册活动（含当前不可用的，便于界面展示状态）。"""
    _ensure_builtin_loaded()
    return sorted(_REGISTRY.values(), key=lambda cls: cls.code)


def available_activities() -> list[type[Activity]]:
    """只返回当前可运行的活动（用于运行入口的下拉选项）。"""
    return [cls for cls in all_activities() if cls.is_available()]
