"""Playwright 浏览器内核的共享检测与安装逻辑。"""

from __future__ import annotations

from typing import Any


def ensure_browser(playwright: Any) -> None:
    """确保 Chromium 内核已安装；缺失时自动下载，官方源失败则回退国内镜像。

    qc-login / bbs-login / xinyue-login 与扫码登录共用这一份逻辑，
    避免新增登录命令时漏掉自动安装导致裸 traceback。
    """
    import os
    import subprocess
    import sys
    from pathlib import Path

    if Path(playwright.chromium.executable_path).exists():
        return

    print("未检测到浏览器内核，正在自动下载（约 130MB，仅需一次）…")
    command = [sys.executable, "-m", "playwright", "install", "chromium"]
    try:
        subprocess.run(command, check=True)
        return
    except (subprocess.CalledProcessError, OSError):
        print("官方源下载失败，尝试国内镜像…")

    env = os.environ.copy()
    env["PLAYWRIGHT_DOWNLOAD_HOST"] = "https://npmmirror.com/mirrors/playwright"
    try:
        subprocess.run(command, check=True, env=env)
    except (subprocess.CalledProcessError, OSError) as exc:
        raise RuntimeError(
            "浏览器内核自动安装失败，请手动执行：\n"
            "  uv run playwright install chromium\n"
            "国内网络可改用镜像：\n"
            '  $env:PLAYWRIGHT_DOWNLOAD_HOST="https://npmmirror.com/mirrors/playwright"\n'
            "  uv run playwright install chromium"
        ) from exc
