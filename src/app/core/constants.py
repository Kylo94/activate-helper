"""全局常量。"""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

APP_NAME = "dnf-helper"

# 官方用户群：额外活动同步拉取方式为加群私聊群主。
# 使用须知文案与「授权与更新」页一键加群按钮共用，避免两处硬编码走样。
SUPPORT_QQ_GROUP = "1109838425"


def _detect_version() -> str:
    """确定版本号，保证打包版与源码版都读到真实版本。

    打包版（PyInstaller）没有 dist-info，``importlib.metadata.version`` 抛
    PackageNotFoundError；早期兜底硬编码 "0.18.0"，导致新版客户端一直显示
    旧版本。现在优先级：

    1. 包内 pyproject.toml（spec 把它作为资源打进 ``app/``）——权威来源；
    2. 已安装包元数据（源码版 uv sync 后可读）；
    3. 兜底 "unknown"，绝不显示一个看似真实实则过时的版本号。
    """
    try:
        import tomllib

        from app.paths import app_overlay_root, is_frozen, resource_root

        candidates: list[Path] = []
        overlay = app_overlay_root()
        if overlay is not None:
            candidates.append(overlay / "app" / "pyproject.toml")
        if is_frozen():
            candidates.append(resource_root() / "app" / "pyproject.toml")
        for packaged in candidates:
            if packaged.is_file():
                with packaged.open("rb") as file:
                    value = tomllib.load(file)["project"]["version"]
                if value:
                    return str(value)
    except (ImportError, KeyError, OSError, ValueError):
        pass  # 资源缺失/损坏时继续走元数据路径

    try:
        return version(APP_NAME)
    except PackageNotFoundError:
        return "unknown"


APP_VERSION = _detect_version()
