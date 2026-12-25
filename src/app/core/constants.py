"""全局常量。"""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

APP_NAME = "dnf-helper"

# 官方用户群：额外活动同步拉取方式为加群私聊群主。
# 使用须知文案与启动器「授权」页一键加群按钮共用，避免两处硬编码走样。
SUPPORT_QQ_GROUP = "1109838425"

# 使用须知正文：Web 门槛与启动器只读查看共用同一份，避免两处文案漂移。
USAGE_NOTICE_PARAGRAPHS = [
    "软件性质：本软件为个人使用且免费。如果你从其他渠道付费获取了本软件，请尽快退款。",
    "脚本维护：软件内部提供了一些活动领取脚本，会随软件更新进行维护。"
    "如果内部脚本出现问题，请等待下一次软件更新。",
    "额外活动更新：如果需要额外的活动更新，需要进行同步拉取。"
    f"由于拉取需要在服务器上运行，为平摊服务器成本，"
    f"请加群 {SUPPORT_QQ_GROUP} 私聊群主获取拉取方式。",
    "账号限制说明：本软件激活后并无账号限制，一张激活码可在多台机器、多个 QQ 上使用。"
    "若你个人将账号委托给别人进行代登录，由此产生的账号问题（包括但不限于被盗、"
    "异常、封禁等）后果自负。",
    "数据敏感性：QQ 登录票据（skey / pskey / Cookie 等）与账号凭证仅保存在你本机，"
    "不会上传到任何云端；授权服务器只用于校验激活码与下发活动包，"
    "不接收你的账号密码或登录票据。本机缓存的登录态与活动数据可能被同机其他程序读取，"
    "请妥善保管设备与数据目录。不同意以上说明将无法使用本工具。",
]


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
