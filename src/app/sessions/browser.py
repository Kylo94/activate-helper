"""Playwright 浏览器内核的共享检测、安装与持久化登录态逻辑。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from app.sessions.login_cancel import LoginCancel

# 固定 profile：扫码/账密登录成功后 QQ 把 pt_recent_uins 等写进这里，
# 下次打开登录页即可显示头像，点一下就能登录，不必每次扫码。
BROWSER_PROFILE_DIR = Path.home() / ".dnf-helper" / "browser-profile"

# 登录页统一 viewport：保证 QQ ptlogin 的滑动验证码 iframe 完整可见，
# 避免默认 1280x720 下验证码被裁切、用户无法完成验证。
LOGIN_VIEWPORT = {"width": 1440, "height": 960}
# 道聚城 OAuth 授权页本身就是一个居中的登录框，不需要大窗口；
# 小窗口只容纳登录框，避免整页留白与"打开一个大浏览器"的观感。
OAUTH_VIEWPORT = {"width": 560, "height": 680}
# QQ 扫码 style=34 本身就是居中的小登录框，窗口无需 1440×960
QR_VIEWPORT = {"width": 560, "height": 680}


def new_login_context(
    playwright: Any,
    viewport: dict[str, int] | None = None,
    *,
    persistent: bool = True,
) -> tuple[Any | None, Any]:
    """启动有头浏览器并返回 (browser, context)。

    默认使用持久化 profile（BROWSER_PROFILE_DIR），登录态跨运行保留，
    QQ ptlogin 会显示已登录头像，可点头像快捷登录而非每次扫码。
    persistent=False 时退回一次性上下文（测试/排障用）。

    注意：persistent 模式下 Playwright 直接返回 BrowserContext，
    因此 browser 为 None；关闭时用 close_login_context()。
    """
    size = viewport or LOGIN_VIEWPORT
    if persistent:
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        context = playwright.chromium.launch_persistent_context(
            str(BROWSER_PROFILE_DIR), headless=False, viewport=size
        )
        return None, context
    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context(viewport=size)
    return browser, context


def add_cached_cookies(context: Any, cookies: dict[str, str], *, domain: str) -> None:
    """把已保存的渠道票据预注入浏览器，让页面直接识别为已登录。

    心悦/道聚城的 openid/access_token 是会话 Cookie，浏览器关闭即丢失；
    固定 profile 只能保留头像与长期 Cookie。这里从本地凭证表回灌，
    票据仍有效时无需再次扫码；失效则页面会自然回到登录态。
    """
    entries = [
        {"name": name, "value": value, "domain": domain, "path": "/"}
        for name, value in cookies.items()
        if name and value
    ]
    if not entries:
        return
    try:
        context.add_cookies(entries)
    except Exception:  # noqa: BLE001  预注入失败不影响正常扫码流程
        pass


def close_login_context(browser: Any | None, context: Any) -> None:
    """关闭登录浏览器；persistent 模式下 browser 为 None，只关 context。"""
    try:
        if browser is not None:
            browser.close()
        else:
            context.close()
    except Exception:  # noqa: BLE001  关闭失败不影响登录结果
        pass


def cancel_on_browser_close(context: Any, cancel: LoginCancel | None) -> None:
    """用户直接关闭有头浏览器窗口时，立即中断等待循环。

    浏览器关掉后 context.cookies() 仍可能返回旧值，wait_for_* 不会自然结束；
    监听 Playwright 的 context close 事件，把它当作一次带原因的取消。
    """
    if cancel is None:
        return
    try:
        context.on("close", lambda: cancel.cancel("浏览器窗口已关闭，登录已取消"))
    except Exception:  # noqa: BLE001  测试桩/旧版 Playwright 无事件时退回轮询检查
        pass


def reveal_login_frame(page: Any) -> bool:
    """若 QQ 登录/二维码 iframe 超出视口，放大窗口并滚动居中。

    论坛等页面的 ptlogin iframe 固定 400×400；小窗口下右半边会被裁掉，
    二维码因此扫不到。检测到 iframe 不完整可见时切到大 viewport 并居中。
    """
    selector = "iframe[src*='ptlogin']"
    try:
        locator = page.locator(selector)
        if locator.count() == 0:
            return False
        # 在页面内用浏览器实际视口判断，避免 Playwright viewport 与窗口不符。
        clipped = locator.first.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0 &&
                    (r.x < 0 || r.y < 0 ||
                     r.right > window.innerWidth || r.bottom > window.innerHeight);
            }"""
        )
        if not clipped:
            return False
        page.set_viewport_size(LOGIN_VIEWPORT)
        # ptlogin iframe 是 fixed 定位，scrollIntoView 不会移动它；
        # 直接改写 left/top 并取消 transform，确保二维码真正落在窗口中央。
        locator.first.evaluate(
            """el => {
                const r = el.getBoundingClientRect();
                el.style.position = 'fixed';
                el.style.left = `${Math.max(0, (window.innerWidth - r.width) / 2)}px`;
                el.style.top = `${Math.max(0, (window.innerHeight - r.height) / 2)}px`;
                el.style.transform = 'none';
                el.style.zIndex = '2147483647';
            }"""
        )
        return True
    except Exception:  # noqa: BLE001  页面结构未知时不阻断登录流程
        return False


def reveal_captcha(page: Any) -> bool:
    """若页面（含嵌套 iframe）出现腾讯验证码，放大窗口并把验证码完整居中。

    腾讯验证码有多种形态：滑动拼图（``#tcaptcha_iframe_dy``）与点选宫格
    （``#tcaptcha_iframe``）。宫格验证码内容宽于 iframe 默认尺寸，6 宫格会被
    裁成 2 列、确认按钮落在可视区外。这里除了 fixed 居中，还显式放大 iframe
    到至少 560×440，并清掉 iframe 内部的 transform/overflow 裁切。
    """
    selectors = (
        "#tcaptcha_iframe_dy",
        "#tcaptcha_iframe",
        "iframe[src*='captcha']",
        "iframe[src*='tcaptcha']",
        ".tcaptcha-transform iframe",
    )
    # 宫格验证码实测单列约 130px、3 列 + 间距超过 400px；留足余量。
    min_width, min_height = 560, 440

    def reveal(locator: Any) -> None:
        try:
            page.set_viewport_size(LOGIN_VIEWPORT)
        except Exception:  # noqa: BLE001
            pass
        try:
            locator.first.scroll_into_view_if_needed(timeout=5000)
        except Exception:  # noqa: BLE001  验证码 iframe 可能尚在动画中
            pass
        locator.first.evaluate(
            """(el, size) => {
                const [minWidth, minHeight] = size;
                const box = el.getBoundingClientRect();
                const width = Math.max(box.width, minWidth);
                const height = Math.max(box.height, minHeight);
                el.style.width = `${width}px`;
                el.style.height = `${height}px`;
                el.setAttribute('width', String(width));
                el.setAttribute('height', String(height));
                el.style.maxWidth = 'none';
                el.style.maxHeight = 'none';
                el.style.position = 'fixed';
                el.style.left = `${Math.max(0, (window.innerWidth - width) / 2)}px`;
                el.style.top = `${Math.max(0, (window.innerHeight - height) / 2)}px`;
                el.style.transform = 'none';
                el.style.zIndex = '2147483647';
            }""",
            [min_width, min_height],
        )

    def unclip_frame(frame: Any) -> None:
        """清除验证码 frame 内部可能的 transform/overflow 裁切。"""
        try:
            frame.evaluate(
                """() => {
                    const nodes = [document.documentElement, document.body];
                    for (const sel of ['#tcaptcha_transform', '.tcaptcha-transform',
                                       '#tcaptcha_wrap', '#tcaptcha']) {
                        nodes.push(...document.querySelectorAll(sel));
                    }
                    for (const el of nodes) {
                        el.style.transform = 'none';
                        el.style.overflow = 'visible';
                        el.style.maxWidth = 'none';
                        el.style.maxHeight = 'none';
                        el.style.clipPath = 'none';
                    }
                }"""
            )
        except Exception:  # noqa: BLE001  跨域/未就绪时不阻断
            pass

    def find_and_reveal(root: Any) -> Any | None:
        for selector in selectors:
            try:
                locator = root.locator(selector)
                if locator.count() > 0:
                    reveal(locator)
                    return root
            except Exception:  # noqa: BLE001
                continue
        return None

    found = find_and_reveal(page)
    if found is not None:
        unclip_frame(page.main_frame)
        return True
    # 验证码 iframe 常嵌在 ptlogin iframe 内，逐个 frame 搜索
    try:
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            found = find_and_reveal(frame)
            if found is not None:
                unclip_frame(frame)
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def trigger_captcha(page: Any) -> bool:
    """主动触发 QQ ptlogin 的风控验证码显示。

    ptlogin 检测到账号风控后只把 ``pt.plogin.needShowNewVc`` / ``needVc`` 置为
    true，并**不会自动弹出验证码**——验证码区 ``#newVcodeArea`` /
    ``#verifyArea`` 仍是 ``display:none``，页面只报「你还没有输入验证码！」。
    必须显式调用 ``pt.plogin.showNewVC()``（新版滑动/点选）或 ``showVC()``
    （传统字符）才会插入验证码 iframe。

    返回是否成功触发（供调用方记录；无论结果如何都不阻断登录流程）。
    """
    script = """() => {
        try {
            const plogin = window.pt && window.pt.plogin;
            if (!plogin) return false;
            // 已有验证码 iframe 时无需再触发，避免刷新掉用户正在做的验证
            if (document.getElementById('tcaptcha_iframe_dy') ||
                document.getElementById('tcaptcha_iframe')) return false;
            if (plogin.needShowNewVc || plogin.newVCFirst) {
                if (typeof plogin.showNewVC === 'function') { plogin.showNewVC(); return true; }
            }
            if (plogin.needVc || plogin.vcFlag) {
                if (typeof plogin.showVC === 'function') { plogin.showVC(); return true; }
            }
            return false;
        } catch (e) { return false; }
    }"""
    try:
        return bool(page.evaluate(script))
    except Exception:  # noqa: BLE001  非 ptlogin 页面/桩对象不支持时静默跳过
        return False


def wait_and_reveal_captcha(
    page: Any,
    *,
    timeout: float = 20.0,
    cancel: LoginCancel | None = None,
) -> bool:
    """主动触发并轮询放大验证码，等到它出现即返回 True。

    QQ 风控验证码默认隐藏（见 :func:`trigger_captcha`），因此这里每轮先尝试
    触发，再查找并放大；验证码 iframe 出现后 ``reveal_captcha`` 会把它放大到
    足以显示完整宫格/拼图与提交按钮，避免「只显示 2 张图、按钮缺失」。
    """
    deadline = time.monotonic() + timeout
    triggered = False
    while time.monotonic() < deadline:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if reveal_captcha(page):
            return True
        # 验证码默认不自动弹出，主动触发一次即可（触发后 continue 立即放大）
        if not triggered and trigger_captcha(page):
            triggered = True
            if reveal_captcha(page):
                return True
        if cancel is not None:
            cancel.wait(0.5)
        else:
            time.sleep(0.5)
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
