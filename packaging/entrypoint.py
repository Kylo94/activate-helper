"""PyInstaller 单文件入口：必须在任何业务导入前调用 multiprocessing.freeze_support。

NiceGUI/uvicorn 在部分平台会派生子进程（reload / resource_tracker），
冻结环境里子进程会重新执行入口脚本；没有 freeze_support 时 sys.argv 会被
当成 CLI 参数解析，报「invalid choice: 'from multiprocessing...'」。

双击 exe（无参数）时先显示原生桌面设置面板，点「启动主程序」才打开 Web UI；
带参数时仍走原 CLI 路径（定时任务用 `run --all`）。启动失败打印完整 traceback
并在交互终端等待回车，避免控制台一闪而过看不到报错。
"""

from __future__ import annotations

import multiprocessing
import os
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

# src 由 spec 的 pathex 注入；显式兜底便于直接调试本文件。
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def configure_bundled_browser() -> None:
    """完整版解压后，exe 同目录的 browsers/ 即内置 Chromium，指向它。"""
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return
    bundled = Path(sys.executable).resolve().parent / "browsers"
    if bundled.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(bundled)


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


def _show_error_dialog(message: str) -> None:
    """GUI 启动路径下用弹窗展示错误，避免无终端时窗口一闪而过看不到原因。"""
    if sys.argv[1:]:
        return
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("DNF 蚊子腿助手", message)
        root.destroy()
    except Exception:  # noqa: BLE001  无 GUI 环境（如服务器）不能因弹窗失败掩盖原错误
        pass


def run(argv: Sequence[str] | None = None) -> int:
    """无参数双击显示桌面设置面板；确认后启动 Web UI，带参数走 CLI。"""
    # 必须在任何 app 模块导入之前挂载热更新覆盖层（缺失/损坏时自动回退内置代码）。
    from app_update_boot import apply_data_dir_pref, install_overlay

    apply_data_dir_pref()
    install_overlay()
    from app.cli import main

    args = list(argv) if argv is not None else list(sys.argv[1:])
    if not args:
        from app.desktop.launcher import show_launcher

        # 面板自己以后台子进程管理 Web UI，退出面板后直接结束入口进程。
        show_launcher()
        return 0
    return main(args)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    configure_bundled_browser()
    try:
        code = run()
    except SystemExit as exc:
        # argparse 的 --help / 参数错误会走到这里；非零退出保留窗口。
        if exc.code not in (None, 0):
            _pause_on_error()
        raise
    except Exception as exc:
        traceback.print_exc()
        _show_error_dialog(f"启动失败：{exc}")
        _pause_on_error()
        raise SystemExit(1) from None
    else:
        if code not in (None, 0):
            _show_error_dialog(f"运行结束，退出码 {code}")
        raise SystemExit(code)
