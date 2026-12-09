"""活动注册表：按 code 注册/查找活动实现。"""

from app.activities.base import Activity

__all__ = [
    "all_activities",
    "available_activities",
    "get_activity",
    "paid_codes",
    "register",
    "register_paid",
    "unregister_paid",
]

_REGISTRY: dict[str, type[Activity]] = {}
_CONFIGURED_CODES: set[str] = set()  # 由 definitions/*.json 动态注册的活动
_PAID_CODES: set[str] = set()  # 由服务端下发、缓存到 paid_activities/ 的收费活动
_OVERRIDDEN: dict[str, type[Activity]] = {}  # 修复包覆盖前的原始活动，卸载时还原
_builtin_loaded = False


def _ensure_builtin_loaded() -> None:
    """首次访问时加载内置活动包（延迟避免模块循环导入）。"""
    global _builtin_loaded
    if not _builtin_loaded:
        import app.activities.builtin  # noqa: F401

        _builtin_loaded = True


def register(activity_cls: type[Activity], *, configured: bool = False) -> type[Activity]:
    """类装饰器：注册活动。

    ``configured=True`` 标记该类来自 JSON 配置，便于编辑后热重载时精确移除，
    不影响 Python 内置活动。
    """
    code = activity_cls.code
    if not code:
        raise ValueError(f"活动 {activity_cls.__name__} 缺少 code")
    if code in _REGISTRY:
        raise ValueError(f"活动 code 重复: {code}")
    _REGISTRY[code] = activity_cls
    if configured:
        _CONFIGURED_CODES.add(code)
    return activity_cls


def unregister_configured() -> None:
    """移除所有配置驱动的活动（热重载第一步）。

    不触碰 ``_PAID_CODES``：收费活动缓存在独立目录，与内置副本的编辑热重载隔离。
    """
    for code in _CONFIGURED_CODES:
        _REGISTRY.pop(code, None)
    _CONFIGURED_CODES.clear()


def configured_codes() -> set[str]:
    """当前由 JSON 配置注册的 code 集合。"""
    return set(_CONFIGURED_CODES)


def register_paid(
    activity_cls: type[Activity], *, replace: bool = False
) -> type[Activity]:
    """注册服务端下发的收费活动，打独立标记。

    与 ``configured=True`` 的区别：不会被 ``unregister_configured()`` 清掉；
    重新同步时由 ``unregister_paid()`` 精确卸载旧版本。默认拒绝重复 code
    （提示服务端定义错误）；``replace=True`` 用于「修复包」场景——同 code
    覆盖内置活动，从 configured/paid 集合移除，避免热重载误伤修复版本。
    """
    code = activity_cls.code
    if not code:
        raise ValueError(f"收费活动 {activity_cls.__name__} 缺少 code")
    if code in _REGISTRY:
        if not replace:
            raise ValueError(f"活动 code 重复: {code}")
        # 只保留最初被覆盖的实现，连续换包不会把旧 paid 当成"原始"版本。
        _OVERRIDDEN.setdefault(code, _REGISTRY[code])
        _REGISTRY.pop(code, None)
        _CONFIGURED_CODES.discard(code)
        _PAID_CODES.discard(code)
    _REGISTRY[code] = activity_cls
    _PAID_CODES.add(code)
    return activity_cls


def unregister_paid() -> None:
    """移除所有收费/修复活动，并还原被覆盖的内置实现。"""
    for code in _PAID_CODES:
        original = _OVERRIDDEN.pop(code, None)
        if original is not None:
            _REGISTRY[code] = original
        else:
            _REGISTRY.pop(code, None)
    _PAID_CODES.clear()


def paid_codes() -> set[str]:
    """当前由服务端下发的收费活动 code 集合。"""
    return set(_PAID_CODES)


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
