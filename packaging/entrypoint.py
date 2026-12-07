"""PyInstaller 单文件入口：必须在任何业务导入前调用 multiprocessing.freeze_support。

NiceGUI/uvicorn 在部分平台会派生子进程（reload / resource_tracker），
冻结环境里子进程会重新执行入口脚本；没有 freeze_support 时 sys.argv 会被
当成 CLI 参数解析，报「invalid choice: 'from multiprocessing...'」。
"""

from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path

# src 由 spec 的 pathex 注入；显式兜底便于直接调试本文件。
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from app.cli import main

    raise SystemExit(main())
