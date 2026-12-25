"""dnf-helper：本地运行的 DNF 活动领取 CLI。"""

from app import playwright_runtime as _playwright_runtime
from app.core.constants import APP_VERSION

# 打包版精简包不含 playwright 驱动；用户点「下载内核」后运行时落到用户目录，
# 进程启动时在此注入 sys.path，让所有 from playwright... 命中该运行时。
_playwright_runtime.ensure_importable()

__version__ = APP_VERSION
