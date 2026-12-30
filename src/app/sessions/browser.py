"""Playwright 浏览器内核的共享检测与持久化登录态逻辑。

内核只由桌面启动器统一下载与安装；Web / CLI 登录路径一律只检测，不自动下载。
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.sessions.login_cancel import LoginCancel

KERNEL_MISSING_HINT = (
    "未检测到浏览器内核：桌面版请回到启动窗口（登录器）的「管理内核」页下载安装；"
    "命令行 / 无启动器环境请执行 `python -m app.cli browser-kernel --install`。"
)


class BrowserKernelMissing(RuntimeError):
    """需要浏览器内核但本机尚未安装；提示用户回启动器安装。"""

    def __init__(self, hint: str = KERNEL_MISSING_HINT) -> None:
        super().__init__(hint)

# 固定 profile：扫码/账密登录成功后 QQ 把 pt_recent_uins 等写进这里，
# 下次打开登录页即可显示头像，点一下就能登录，不必每次扫码。
# 前提是本机 PC QQ 正在运行（它监听 localhost:4301，ptlogin 通过它读取
# 最近登录的账号头像）；若浏览器拦截网页访问回环地址，头像不会出现，
# 因此登录窗口统一带上 ALLOW_LOOPBACK_ARGS 放行。
BROWSER_PROFILE_DIR = Path.home() / ".dnf-helper" / "browser-profile"

# 允许 QQ 登录页访问本机回环地址（localhost:4301/pt_get_uins 取头像）。
# 新版 Chromium 默认按 Local Network Access 规则拦截这类请求；关闭检查后
# 登录框才会显示「点击头像快捷登录」。仅用于有头登录窗口，不放宽证书校验。
ALLOW_LOOPBACK_ARGS = [
    "--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,"
    "PrivateNetworkAccessSendPreflights"
]

# 登录页统一 viewport：保证 QQ ptlogin 的滑动验证码 iframe 完整可见，
# 避免默认 1280x720 下验证码被裁切、用户无法完成验证。
LOGIN_VIEWPORT = {"width": 1440, "height": 960}
# 道聚城 OAuth 授权页本身就是一个居中的登录框，不需要大窗口；
# 小窗口只容纳登录框，避免整页留白与"打开一个大浏览器"的观感。
OAUTH_VIEWPORT = {"width": 560, "height": 680}
# QQ 扫码 style=34 本身就是居中的小登录框，窗口无需 1440×960
QR_VIEWPORT = {"width": 560, "height": 680}


@dataclass(frozen=True)
class BrowserTarget:
    """一次有头/无头浏览器启动使用的目标（Playwright 内置或系统 Chrome/Edge）。"""

    label: str
    channel: str = ""
    executable_path: str = ""

    def launch_kwargs(self) -> dict[str, Any]:
        if self.channel:
            return {"channel": self.channel}
        if self.executable_path:
            return {"executable_path": self.executable_path}
        return {}


def _first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def detect_all_system_browsers() -> list[BrowserTarget]:
    """检测本机全部已安装的 Chrome / Edge / Chromium，供「管理内核」切换使用。

    精简版不再强迫用户下载近 400MB 的 Chromium：Windows 10/11 自带 Edge、
    多数 macOS/Linux 用户装有 Chrome，Playwright 可通过 ``channel`` 直接
    驱动它们（含持久化 profile 与无头模式）。返回顺序固定为
    Chrome → Edge → Chromium，与旧版 ``detect_system_browser`` 的首选优先级一致。
    """
    targets: list[BrowserTarget] = []
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", "")
        pf86 = os.environ.get("ProgramFiles(x86)", "")
        chrome = [
            Path(pf) / "Google/Chrome/Application/chrome.exe",
            Path(pf86) / "Google/Chrome/Application/chrome.exe",
        ]
        edge = [
            Path(pf86) / "Microsoft/Edge/Application/msedge.exe",
            Path(pf) / "Microsoft/Edge/Application/msedge.exe",
        ]
        if local:
            chrome.append(Path(local) / "Google/Chrome/Application/chrome.exe")
            edge.append(Path(local) / "Microsoft/Edge/Application/msedge.exe")
        for label, channel, paths in (
            ("Google Chrome", "chrome", chrome),
            ("Microsoft Edge", "msedge", edge),
        ):
            if _first_existing(paths) is not None:
                targets.append(BrowserTarget(label=label, channel=channel))
        return targets

    if sys.platform == "darwin":
        home = Path.home() / "Applications"
        for label, channel, paths in (
            (
                "Google Chrome",
                "chrome",
                [
                    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                    home / "Google Chrome.app/Contents/MacOS/Google Chrome",
                ],
            ),
            (
                "Microsoft Edge",
                "msedge",
                [
                    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                    home / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                ],
            ),
        ):
            if _first_existing(paths) is not None:
                targets.append(BrowserTarget(label=label, channel=channel))
        chromium = _first_existing(
            [
                Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
                home / "Chromium.app/Contents/MacOS/Chromium",
            ]
        )
        if chromium is not None:
            targets.append(BrowserTarget(label="Chromium", executable_path=str(chromium)))
        return targets

    for label, channel, names in (
        ("Google Chrome", "chrome", ("google-chrome", "google-chrome-stable")),
        ("Microsoft Edge", "msedge", ("microsoft-edge", "microsoft-edge-stable")),
    ):
        for name in names:
            if shutil.which(name):
                targets.append(BrowserTarget(label=label, channel=channel))
                break
    for name in ("chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            targets.append(BrowserTarget(label="Chromium", executable_path=found))
            break
    return targets


def detect_system_browser() -> BrowserTarget | None:
    """返回首选的系统浏览器（兼容旧调用）。"""
    targets = detect_all_system_browsers()
    return targets[0] if targets else None


def _bundled_browser_ready(playwright: Any) -> bool:
    """Playwright Chromium（下载到数据目录 browsers/ 或复用系统浏览器）是否可用。"""
    try:
        return Path(playwright.chromium.executable_path).is_file()
    except Exception:  # noqa: BLE001
        return False


def _launch_target(playwright: Any, *, headless: bool) -> dict[str, Any]:
    """选择启动目标：优先用户「管理内核」的选择；未选择时沿用内置优先级。

    headless 时对 Playwright Chromium 显式走 ``channel="chromium"``（新无头
    模式），因此不再需要额外下载约 200MB 的 chromium-headless-shell。
    """
    from app.browser_kernel import resolve_launch_kwargs

    return resolve_launch_kwargs(
        playwright, headless=headless, bundled_ready=_bundled_browser_ready(playwright)
    )


def launch_headless(playwright: Any) -> Any:
    """启动无头浏览器（供 COLG 投屏 / 容器内扫码会话复用）。"""
    return playwright.chromium.launch(
        headless=True, **_launch_target(playwright, headless=True)
    )


def new_login_context(
    playwright: Any,
    viewport: dict[str, int] | None = None,
    *,
    persistent: bool = True,
) -> tuple[Any | None, Any]:
    """启动有头浏览器并返回 (browser, context)。

    默认使用持久化 profile（BROWSER_PROFILE_DIR），登录态跨运行保留，
    QQ ptlogin 会显示已登录头像，可点头像快捷登录而非每次扫码——前提是
    本机 PC QQ 在线且浏览器允许访问回环地址（已通过 ALLOW_LOOPBACK_ARGS
    放行）；不满足时登录框仍会正常显示二维码，扫码即可。

    persistent=False 时退回一次性上下文（测试/排障用）。

    注意：persistent 模式下 Playwright 直接返回 BrowserContext，
    因此 browser 为 None；关闭时用 close_login_context()。
    """
    size = viewport or LOGIN_VIEWPORT
    launch_kwargs = dict(_launch_target(playwright, headless=False))
    launch_kwargs["args"] = [*launch_kwargs.get("args", []), *ALLOW_LOOPBACK_ARGS]
    if persistent:
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        context = playwright.chromium.launch_persistent_context(
            str(BROWSER_PROFILE_DIR), headless=False, viewport=size, **launch_kwargs
        )
        return None, context
    browser = playwright.chromium.launch(headless=False, **launch_kwargs)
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
    """关闭登录浏览器；persistent 模式下 browser 为 None，只关 context。

    关闭前先摘掉「窗口关闭 = 用户取消」监听：登录成功后代码自己关闭浏览器
    不应被误判为取消，否则 UI 会走取消分支静默返回，表现为「点头像登录后
    页面没有任何反馈、要手动点登录态检测才发现已导入」。
    """
    handler = getattr(context, "_ah_close_cancel_handler", None)
    if handler is not None:
        try:
            context.remove_listener("close", handler)
        except Exception:  # noqa: BLE001  测试桩/旧版 Playwright 无此方法
            pass
        try:
            delattr(context, "_ah_close_cancel_handler")
        except Exception:  # noqa: BLE001
            pass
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
    ``close_login_context()`` 会先摘掉该监听，避免成功后的主动关闭误触发取消。
    """
    if cancel is None:
        return

    def _on_close() -> None:
        cancel.cancel("浏览器窗口已关闭，登录已取消")

    try:
        context.on("close", _on_close)
        try:
            context._ah_close_cancel_handler = _on_close
        except Exception:  # noqa: BLE001  测试替身不允许挂属性时退回原行为
            pass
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
    """把腾讯验证码容器居中并确保完整可见。

    关键（真实账号端到端实测）：新版验证码 ``#tcaptcha_iframe_dy``（点选/滑动）
    的 iframe 自然尺寸是 300×230，内部按 **2 倍**（600×460）高清渲染，图片与
    「确定」按钮都在内部画布内，由腾讯组件自己缩放显示。强行把 iframe 撑大到
    560×440 会让内部画布暴涨到 2880×1920，图片被裁、按钮被挤出视口——这正是
    「图片只显示一半、看不到提交按钮」的成因。因此这里 **不改 iframe 的
    width/height**，只把外层容器 fixed 居中、清掉父级 transform/overflow 裁切，
    让腾讯组件按自然尺寸完整呈现。
    """
    selectors = (
        "#tcaptcha_iframe_dy",
        "#tcaptcha_iframe",
        "iframe[src*='captcha']",
        "iframe[src*='tcaptcha']",
        ".tcaptcha-transform iframe",
    )

    def reveal(locator: Any) -> None:
        try:
            page.set_viewport_size(LOGIN_VIEWPORT)
        except Exception:  # noqa: BLE001
            pass
        try:
            locator.first.scroll_into_view_if_needed(timeout=5000)
        except Exception:  # noqa: BLE001  验证码 iframe 可能尚在动画中
            pass
        # 居中外层容器（newVcodeIframe / wrapper），不动 iframe 自身的尺寸，
        # 保持腾讯内部 2x 渲染与缩放不变。
        locator.first.evaluate(
            """el => {
                const box = el.closest('#newVcodeIframe') ||
                            el.closest('#tcaptcha_wrapper_transform_dy') || el;
                const r = box.getBoundingClientRect();
                box.style.position = 'fixed';
                box.style.left = `${Math.max(0, (window.innerWidth - r.width) / 2)}px`;
                box.style.top = `${Math.max(0, (window.innerHeight - r.height) / 2)}px`;
                box.style.marginLeft = '0';
                box.style.transform = 'none';
                box.style.zIndex = '2147483647';
                // 只清裁切，不改尺寸
                box.style.overflow = 'visible';
                box.parentElement && (box.parentElement.style.overflow = 'visible');
            }"""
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
    """检测 Chromium 内核是否已就绪；缺失时提示回启动器下载，绝不自动下载。

    Web / CLI 中所有需要内核的登录路径（QQ 主态备用浏览器扫码、道聚城备用
    浏览器扫码、论坛/心悦/COLG 等）共用这一份检测，统一给出可执行的引导。
    内核安装统一由桌面启动器「管理内核」页负责，那里才有下载源、
    速度与进度显示。
    """
    if Path(playwright.chromium.executable_path).is_file():
        return
    if detect_system_browser() is not None:
        return
    raise BrowserKernelMissing()
