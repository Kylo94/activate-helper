"""PyInstaller 单文件入口：必须在任何业务导入前调用 multiprocessing.freeze_support。

NiceGUI/uvicorn 在部分平台会派生子进程（reload / resource_tracker），
冻结环境里子进程会重新执行入口脚本；没有 freeze_support 时 sys.argv 会被
当成 CLI 参数解析，报「invalid choice: 'from multiprocessing...'」。

双击 exe 时没有参数，这里默认启动 Web UI 并打开浏览器；启动失败则打印完整
traceback 并在交互终端等待回车，避免控制台一闪而过看不到报错。
"""

from __future__ import annotations

import multiprocessing
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

# src 由 spec 的 pathex 注入；显式兜底便于直接调试本文件。
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

_DEFAULT_ARGV: tuple[str, ...] = ("ui", "--show")


def _pause_on_error() -> None:
    """仅在有交互终端时等待回车，避免定时任务/CI 被永久挂起。"""
    if sys.stdin is None or not sys.stdin.isatty():
        return
    print("\n程序异常退出，按回车键关闭窗口...", file=sys.stderr)
    sys.stderr.flush()
    try:
        input()
    except (EOFError, KeyboardInterrupt, OSError):
        pass


def run(argv: Sequence[str] | None = None) -> int:
    """执行 CLI；打包版无参数双击时默认启动 Web UI。"""
    from app.cli import main

    args = list(argv) if argv is not None else list(sys.argv[1:])
    if not args:
        args = list(_DEFAULT_ARGV)
    return main(args)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        code = run()
    except SystemExit as exc:
        # argparse 的 --help / 参数错误会走到这里；非零退出保留窗口。
        if exc.code not in (None, 0):
            _pause_on_error()
        raise
    except Exception:
        traceback.print_exc()
        _pause_on_error()
        raise SystemExit(1) from None
    else:
        if code not in (None, 0):
            _pause_on_error()
        raise SystemExit(code)
