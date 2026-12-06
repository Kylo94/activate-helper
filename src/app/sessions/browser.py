"""Playwright 浏览器内核的共享检测与安装逻辑。"""

from __future__ import annotations

from typing import Any

# 登录页统一 viewport：保证 QQ ptlogin 的滑动验证码 iframe 完整可见，
# 避免默认 1280x720 下验证码被裁切、用户无法完成验证。
LOGIN_VIEWPORT = {"width": 1440, "height": 960}


def new_login_context(playwright: Any) -> tuple[Any, Any]:
    """启动有头浏览器并创建带统一 viewport 的上下文，返回 (browser, context)。"""
    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context(viewport=LOGIN_VIEWPORT)
    return browser, context


def reveal_captcha(page: Any) -> bool:
    """若页面（含嵌套 iframe）出现腾讯滑动验证码，滚动到可视区域，返回是否发现。"""
    selector = "#tcaptcha_iframe_dy"
    try:
        locator = page.locator(selector)
        if locator.count() > 0:
            locator.first.scroll_into_view_if_needed(timeout=5000)
            locator.first.evaluate("el => el.scrollIntoView({block: 'center'})")
            return True
    except Exception:  # noqa: BLE001
        pass
    # 验证码 iframe 常嵌在 ptlogin iframe 内，逐个 frame 搜索
    try:
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            locator = frame.locator(selector)
            if locator.count() > 0:
                locator.first.scroll_into_view_if_needed(timeout=5000)
                locator.first.evaluate("el => el.scrollIntoView({block: 'center'})")
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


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
