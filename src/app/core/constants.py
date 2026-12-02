"""全局常量。"""

from importlib.metadata import PackageNotFoundError, version

APP_NAME = "dnf-helper"


def _detect_version() -> str:
    """从已安装包的元数据读取版本，避免与 pyproject.toml 二次维护而漂移。

    源码未安装（如直接跑脚本）时回退到下面的兜底值，需与 pyproject.toml 同步。
    """
    try:
        return version(APP_NAME)
    except PackageNotFoundError:
        return "0.18.0"


APP_VERSION = _detect_version()
