"""错误分级：活动执行失败的类型化表达。

框架层提供统一错误分类；runner 依据分类落库，Web 端据此展示徽标。
"""

from enum import StrEnum


class ErrorKind(StrEnum):
    ALREADY_DONE = "already_done"  # 已达成/已领取/已达上限（非错误）
    LOGIN_INVALID = "login_invalid"  # 登录态缺失或失效
    RISK_CONTROL = "risk_control"  # 风控（访问频繁/环境异常）
    NOT_ELIGIBLE = "not_eligible"  # 条件未满足（如未绑定角色）
    SERVER = "server"  # 服务端返回的业务失败
    NETWORK = "network"  # 网络/HTTP 层异常
    INTERNAL = "internal"  # 未知异常


KIND_LABELS: dict[ErrorKind, str] = {
    ErrorKind.ALREADY_DONE: "已达成",
    ErrorKind.LOGIN_INVALID: "登录态失效（请重新导入）",
    ErrorKind.RISK_CONTROL: "风控",
    ErrorKind.NOT_ELIGIBLE: "条件未满足",
    ErrorKind.SERVER: "服务端失败",
    ErrorKind.NETWORK: "网络异常",
    ErrorKind.INTERNAL: "内部错误",
}


def kind_label(value: str) -> str:
    """把分类字符串映射为用户可读文案（未知值原样返回）。"""
    try:
        return KIND_LABELS[ErrorKind(value)]
    except ValueError:
        return value


class ActivityError(Exception):
    """活动执行过程中可预期的业务错误（携带用户可读信息与分类）。"""

    def __init__(
        self,
        message: str,
        *,
        kind: ErrorKind = ErrorKind.SERVER,
        details: list[str] | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        # 失败前已完成的步骤，供 runner 一并落库（可选）
        self.details: list[str] = details if details is not None else []
