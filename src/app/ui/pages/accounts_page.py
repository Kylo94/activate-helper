"""账号与凭证管理：左右分栏的紧凑布局。

左栏：账号列表（一行一个，点击切换）+ 添加账号入口（弹窗）。
右栏：当前账号的凭证表格、登录/导入操作、登录态验证。
扫码登录在宿主机弹有头浏览器，容器内改用二维码投屏。

所有函数先行定义，UI 元素用 holder 承载，避免回调前向引用。
"""

from __future__ import annotations

import base64
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from nicegui import context, run, ui

from app.accounts import (
    default_config_account_id,
    list_accounts,
    order_accounts,
    reorder_account_ids,
    save_account_order,
)
from app.config import Settings
from app.session_verify import (
    LOGIN_STATE_ORDER,
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
)
from app.sessions.login_cancel import LoginCancel, LoginCancelled
from app.ui import services, session_check_card, share_relay, state
from app.ui.async_utils import spawn
from app.ui.dialogs import root_dialog

_LOGGER = logging.getLogger(__name__)
COLG_NO_KERNEL_HINT = (
    "如果想要扫码的话，需要先安装浏览器内核：桌面版在启动器「浏览器内核」页下载，"
    "无启动器环境（源码 / 容器）执行 browser-kernel --install。"
)


def _in_container() -> bool:
    return os.path.exists("/.dockerenv") or bool(os.environ.get("DNF_IN_DOCKER"))


def _headed_browser_available() -> bool:
    """有头浏览器窗口能否弹出：容器内与无显示服务的 Linux 都不可用。

    不可用时隐藏有头浏览器备用入口，避免用户点了才报错；
    纯 HTTP 扫码、无头二维码投屏与手工导入 Cookie 仍然可用。
    """
    if _in_container():
        return False
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def _header(text: str, icon: str = "") -> None:
    ui.label(f"{icon} {text}" if icon else text).classes("ah-section-title q-mb-sm")


# ---- 账号卡片拖拽排序（HTML5 DnD） ----
# 拖拽源是卡片左侧手柄本身：HTML5 dragstart 的事件目标是可拖拽元素，
# 若把 draggable 放在整张卡片上，事件目标永远是卡片本身，无法用 target
# 判断是否按在手柄上（旧实现因此恒为「非手柄」而被 preventDefault，拖不动）。
def drag_start_js(account_id: int) -> str:
    return (
        "(e) => {"
        " const card = e.target && e.target.closest"
        " ? e.target.closest('.ah-account-tab') : null;"
        " if (e.dataTransfer) {"
        " e.dataTransfer.effectAllowed = 'move';"
        f" e.dataTransfer.setData('text/plain', '{int(account_id)}');"
        " if (card) { try { e.dataTransfer.setDragImage(card, 24, 24); } catch (err) {} }"
        " }"
        " if (card) card.classList.add('is-dragging');"
        " }"
    )


def drag_end_js() -> str:
    return (
        "(e) => {"
        " const card = e.target && e.target.closest"
        " ? e.target.closest('.ah-account-tab') : null;"
        " if (card) card.classList.remove('is-dragging');"
        " document.querySelectorAll('.ah-account-tab.is-drop-target')"
        " .forEach(function (el) { el.classList.remove('is-drop-target'); });"
        " }"
    )


def drag_over_js() -> str:
    return (
        "(e) => {"
        " e.preventDefault();"
        " if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';"
        " const card = e.target && e.target.closest"
        " ? e.target.closest('.ah-account-tab') : null;"
        " if (card) card.classList.add('is-drop-target');"
        " }"
    )


def drag_leave_js() -> str:
    return (
        "(e) => {"
        " const card = e.target && e.target.closest"
        " ? e.target.closest('.ah-account-tab') : null;"
        " if (card && !(e.relatedTarget && card.contains(e.relatedTarget)))"
        " card.classList.remove('is-drop-target');"
        " }"
    )


def drop_js() -> str:
    return (
        "(e) => {"
        " e.preventDefault();"
        " const card = e.target && e.target.closest"
        " ? e.target.closest('.ah-account-tab') : null;"
        " if (card) card.classList.remove('is-drop-target');"
        " document.querySelectorAll('.ah-account-tab.is-dragging')"
        " .forEach(function (el) { el.classList.remove('is-dragging'); });"
        " const raw = e.dataTransfer ? e.dataTransfer.getData('text/plain') : '';"
        " const id = parseInt(raw, 10);"
        " emit({ dragged: Number.isFinite(id) ? id : 0 });"
        " }"
    )


def verification_marks(
    result: SessionCheckResult | None,
) -> dict[str, tuple[str, str, str, str, str]]:
    """把各渠道探测结果映射到渠道行：图标、颜色、短文案、文字类、悬停详情。

    「已就绪」只表示凭证填全；有效性必须看这里的结果，不能混为一谈。
    """
    if result is None:
        return {}
    probes = {
        "qq": (result.skey_status, result.skey_detail),
        "djc": (result.qc_status, result.qc_detail),
        "helper": (result.helper_status, result.helper_detail),
        "xinyue": (result.xinyue_status, result.xinyue_detail),
        "colg": (result.colg_status, result.colg_detail),
        "bbs": (result.bbs_status, result.bbs_detail),
        "start": (result.start_status, result.start_detail),
    }
    marks: dict[str, tuple[str, str, str, str, str]] = {}
    for key, (status, detail) in probes.items():
        if status == STATUS_INVALID and key == "qq":
            # QQ 主态为可选登录态：仅小酱油周礼包强制需要，失效不显示红色异常
            marks[key] = (
                "remove_circle_outline",
                "optional",
                "已配置 · 可选（失效不影响领取）",
                "text-caption ah-muted",
                detail,
            )
        elif status == STATUS_INVALID:
            marks[key] = (
                "error", "negative", "已配置 · 登录态失效", "text-caption text-negative", detail,
            )
        elif status == STATUS_OK:
            marks[key] = (
                "check_circle", "positive", "已就绪 · 已验证", "text-caption text-positive", detail,
            )
        elif status == STATUS_UNKNOWN:
            marks[key] = (
                "help_outline", "warning", "已就绪 · 未验证", "text-caption ah-muted", detail,
            )
    return marks


def verification_summary(result: SessionCheckResult | None, ready: int, total: int) -> str:
    """顶部摘要：配置就绪数与登录态验证结论分开写，与工作台共用判定口径。"""
    base = f"配置 {ready}/{total} 就绪"
    if result is None:
        return f"{base} · 登录态未验证"
    statuses = result.statuses()
    # QQ 主态为可选登录态（仅小酱油周礼包强制需要），不计入失效提示
    invalid = [
        label
        for key, label in (
            ("qc", "道聚城"),
            ("helper", "助手"),
            ("xinyue", "心悦"),
            ("colg", "COLG"),
            ("bbs", "DNF 论坛"),
            ("start", "云游戏"),
        )
        if result.status_for(key) == STATUS_INVALID
    ]
    if invalid:
        return f"{base} · 登录态失效：{'、'.join(invalid)}"
    if STATUS_OK in statuses:
        return f"{base} · 登录态已验证"
    if result.skey_status == STATUS_INVALID:
        return f"{base} · 主态可选（失效不影响领取）"
    return f"{base} · 登录态未验证"


def channel_card_view(
    ready: bool, mark: tuple[str, str, str, str, str] | None
) -> tuple[str, str, str, str, str]:
    """渠道卡片展示状态：(图标, 颜色, 徽章文案, 徽章类, 卡片状态类)。

    配置就绪（凭证填全）不等于登录态有效：失效时徽章与卡片都必须是红色，
    未验证时显示中性「待验证」，不能再出现绿色「已就绪」配红色登录态。
    """
    if not ready:
        return (
            "radio_button_unchecked",
            "grey",
            "",
            "ah-channel-badge",
            "",
        )
    if mark is not None:
        icon, color = mark[0], mark[1]
        if color == "negative":
            return icon, color, "登录态失效", "ah-channel-badge is-bad", "is-bad"
        if color == "positive":
            return icon, color, "登录态有效", "ah-channel-badge is-ok", "is-ready"
        if color == "optional":
            return icon, color, "可选 · 失效不影响", "ah-channel-badge is-optional", "is-optional"
        return icon, color, "待验证", "ah-channel-badge is-pending", "is-pending"
    return "help_outline", "warning", "待验证", "ah-channel-badge is-pending", "is-pending"


def channel_row_view(
    key: str,
    ready: bool,
    marks: dict[str, tuple[str, str, str, str, str]],
    ready_text: str,
    unready_hint: str,
) -> tuple[str, str, str, str]:
    """「其他登录」行的展示状态：(图标, 颜色, 文案, 文字类)。"""
    if not ready:
        return "radio_button_unchecked", "grey", unready_hint, "text-caption ah-muted"
    mark = marks.get(key)
    if mark is None:
        return "help_outline", "warning", f"{ready_text}（待验证）", "text-caption ah-muted"
    if mark[1] == "negative":
        return mark[0], "negative", "登录态失效，请重新登录", "text-caption text-negative"
    if mark[1] == "optional":
        return mark[0], "grey", f"{ready_text}（可选，失效不影响）", "text-caption ah-muted"
    if mark[1] == "positive":
        return mark[0], "positive", ready_text, "text-caption text-positive"
    return mark[0], mark[1], f"{ready_text}（待验证）", "text-caption ah-muted"


# 登录说明弹窗的文案：只描述本机行为与各码用途，给用户一个可随时查看的入口。
LOGIN_GUIDE_INTRO = (
    "所有扫码都在本机完成：二维码由本机程序生成与显示，扫码结果只保存在本机数据库，"
    "不经过作者服务器，也不上传任何第三方。"
    "（登录本身需要访问各官方站点的接口，这是腾讯/道聚城的登录服务，与本软件的授权服务器无关。）"
)
# 每个扫码用途与「本机/联网」边界，逐条列清，避免新手分不清该扫哪个码。
# 顺序按「必扫 → 按需 → 派生」排列：先讲最常用的道聚城/助手，再讲可选的 QQ 主态，
# 最后是用才扫的 START 与自动补齐的派生渠道。
LOGIN_GUIDE_SECTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "道聚城 QC 登录（必扫）",
        "覆盖活动最多：聚豆签到、角色查询/绑定都依赖它；心悦凭证随此登录自动补齐。",
        "本机扫码，凭证存本机",
    ),
    (
        "助手扫码（必扫，跑编年史时）",
        "编年史、栏目订阅等助手签名活动必需；同一二维码的 OAuth 票据会保存用于静默续期。",
        "本机扫码，凭证存本机",
    ),
    (
        "QQ 主态扫码（可选）",
        "仅小酱油周礼包必须 QQ 主态；其他活动都能改用道聚城态/助手态，主态失效不用重新登录。",
        "本机生成二维码，凭证存本机",
    ),
    (
        "START 云游戏（按需）",
        "云游戏活动专用，需要在 my.start.qq.com 取 Token 后回填。",
        "Token 由用户粘贴回填",
    ),
    (
        "DNF 论坛（派生）",
        "论坛签到用；通常由 QQ 主态登录后自动补齐，一般无需手动扫。",
        "派生凭证，自动写入",
    ),
    (
        "心悦（派生）",
        "心悦 VIP 礼包等活动用；通常由道聚城登录后自动补齐。",
        "派生凭证，自动写入",
    ),
)


def login_guide_sections() -> tuple[str, tuple[tuple[str, str, str], ...]]:
    """返回登录说明弹窗的（总述, 各扫码条目）文案，供界面渲染与测试共用。"""
    return LOGIN_GUIDE_INTRO, LOGIN_GUIDE_SECTIONS


def _cleanup_and_close(cleanup: Callable[[], None], dialog: ui.dialog) -> None:
    """扫码弹窗「取消」：先停会话/定时器，再真正关闭弹窗。

    ``dlg.on('close')`` 仍会调用同一个幂等的 cleanup，不会重复起会话。
    """
    cleanup()
    dialog.close()


def browser_kernel_available() -> bool:
    """静默检测浏览器内核；任何异常一律按「不可用」处理，避免点击后静默无反应。

    内核检测只读文件系统，不启动 Playwright；但在异常环境（驱动元数据损坏等）
    仍可能抛错，这里兜底保证登录弹窗总能打开（退回手工导入 Cookie）。
    """
    try:
        from app.desktop.browser_manager import chromium_installed

        return bool(chromium_installed())
    except Exception:  # noqa: BLE001
        _LOGGER.exception("浏览器内核检测失败，按未安装处理")
        return False


def kernel_install_command() -> str:
    """无启动器环境下的内核安装命令（源码 / Docker / Linux 无桌面通用）。"""
    return "uv run python -m app.cli browser-kernel --install"


def kernel_install_hint(system_browser: str = "") -> str:
    """内核缺失时的安装指引：桌面打包版走启动器，无启动器环境走 CLI 命令。"""
    from app.paths import is_frozen

    if is_frozen():
        if system_browser:
            return (
                f"已检测到系统浏览器（{system_browser}），但还缺少 Playwright 驱动"
                "（约 50MB），所以扫码窗口暂时打不开。请回到启动窗口（登录器）的"
                "「管理内核」页点「安装驱动」补齐驱动即可，不需要下载 Chromium 内核。"
            )
        return "请回到启动窗口（登录器）的「管理内核」页下载安装内核。"

    cmd = kernel_install_command()
    if system_browser:
        return (
            f"已检测到系统浏览器（{system_browser}），但还缺少 Playwright 驱动"
            f"（约 50MB），所以扫码窗口暂时打不开。请在项目目录执行 `{cmd}` "
            "补齐驱动即可，不需要下载 Chromium 内核。"
        )
    return (
        f"请在项目目录执行 `{cmd}` 安装浏览器内核；"
        "也可以直接把 Chrome/Edge 当作内核，无需下载。"
    )


def browser_kernel_ready() -> bool:
    """检测本机浏览器内核；缺失时弹窗提示安装方式，绝不自动下载。"""
    from app.desktop.browser_manager import system_browser_label
    from app.sessions.browser import KERNEL_MISSING_HINT

    if browser_kernel_available():
        return True
    try:
        sys_browser = system_browser_label()
    except Exception:  # noqa: BLE001 - 探测失败只影响提示文案
        sys_browser = ""
    with root_dialog() as dlg, ui.card().classes(
        "ah-card q-pa-lg items-center"
    ).style("min-width:440px"):
        ui.icon("warning_amber", size="42px", color="warning").classes("q-mb-sm")
        if sys_browser:
            # 系统 Chrome/Edge 已就绪，只差 Playwright 驱动：说明白下一步只补驱动
            ui.label("缺少浏览器驱动").classes("ah-title q-mb-sm")
            ui.label(kernel_install_hint(sys_browser)).classes(
                "ah-muted text-caption text-center"
            )
        else:
            ui.label("未安装浏览器内核").classes("ah-title q-mb-sm")
            ui.label(KERNEL_MISSING_HINT).classes("ah-muted text-caption text-center")
            ui.label(
                "也可以直接把 Chrome/Edge 当作内核，无需下载；"
                "纯 HTTP 扫码（QQ 主态 / 道聚城 / 助手）始终无需内核。"
            ).classes("ah-muted text-caption text-center q-mt-sm")
        from app.paths import is_frozen

        if not is_frozen():
            cmd = kernel_install_command()

            def copy_install_command() -> None:
                ui.clipboard.write(cmd)
                ui.notify("已复制安装命令，到终端执行即可", type="positive")

            ui.button(
                "复制安装命令", icon="content_copy", on_click=copy_install_command
            ).classes("ah-btn q-mt-md").props("outline color=primary")
            from app.ui.pages import kernel_page

            def open_kernel() -> None:
                dlg.close()
                kernel_page.open_kernel_dialog()

            ui.button(
                "管理内核",
                icon="dns",
                on_click=open_kernel,
            ).classes("ah-btn q-mt-md").props("outline color=primary")
        ui.button("知道了", on_click=dlg.close).classes("ah-btn q-mt-md").props("color=primary")
    dlg.open()
    return False


def render(settings: Settings) -> None:
    # 账号选择跟随顶部全局选择器（四页联动）；selected 作为局部快捷引用保留
    selected: dict[str, int | None] = {"id": state.selected_account_id()}
    qr_session: dict[str, services.QrSession | None] = {"obj": None}
    helper_qr_session: dict[str, services.HelperQrSession | None] = {"obj": None}
    main_qr_session: dict[str, services.MainQrSession | None] = {"obj": None}
    djc_qr_session: dict[str, services.DjcQrSession | None] = {"obj": None}
    start_qr_session: dict[str, services.StartQrSession | None] = {"obj": None}
    start_browser_qr_session: dict[str, Any] = {"obj": None}
    holder: dict[str, object] = {}
    # 按账号记录进行中的探测，避免切换账号或其它页面通知把在途状态清掉
    verifying_ids: set[int] = set()
    # 当前活跃登录的取消器：有头登录（账密/浏览器扫码）用它中断 wait_for_* 轮询，
    # 避免用户关闭网页/取消后后台线程仍等到 300 秒超时、浏览器迟迟不关。
    active_login: dict[str, LoginCancel | None] = {"cancel": None}

    def current_health() -> services.AccountHealth | None:
        """从工作台/顶部共用的缓存取当前账号登录态，保证两页结论一致。"""
        aid = selected["id"]
        if aid is None:
            return None
        healths, _ = session_check_card.load_cached_healths(settings)
        return next((h for h in healths if h.account_id == aid), None)

    def current_verify_result() -> SessionCheckResult | None:
        health = current_health()
        return health.session if health is not None else None

    def ready_channel_keys(aid: int) -> set[str]:
        """当前已配置凭证的渠道 key（含 COLG）。"""
        ready = {st.key for st in services.channel_statuses(aid, settings) if st.ready}
        if services.list_credential_values(aid, settings).get(services.COLG_COOKIE_KEY):
            ready.add("colg")
        return ready

    def pending_channels(aid: int) -> list[str] | None:
        """找出凭证已变化或待验证的渠道，供增量复检；None 表示需全量复检。"""
        health = current_health()
        if health is None or health.stale or health.session is None:
            return None
        changed = session_check_card.stale_channels(aid, settings)
        if changed is None:
            return None  # 旧缓存无逐渠道指纹，按全量复检升级缓存
        ready = ready_channel_keys(aid)
        keys = set(changed)
        for key in LOGIN_STATE_ORDER:
            if key in ready and health.session.status_for(key) == STATUS_UNKNOWN:
                keys.add(key)
        return [key for key in LOGIN_STATE_ORDER if key in keys]

    def cancel_active_login() -> None:
        cancel = active_login["cancel"]
        if cancel is not None:
            cancel.cancel("页面已关闭，登录已取消")

    # 页面/浏览器标签页关闭时取消正在进行的登录与投屏会话，避免后台线程悬挂。
    # on_disconnect 在标签页关闭时立即触发（on_delete 会延迟到会话过期），是主要钩子。
    context.client.on_disconnect(cancel_active_login)
    context.client.on_disconnect(lambda: qr_session["obj"].stop() if qr_session["obj"] else None)
    context.client.on_disconnect(
        lambda: helper_qr_session["obj"].stop() if helper_qr_session["obj"] else None
    )
    context.client.on_disconnect(
        lambda: main_qr_session["obj"].stop() if main_qr_session["obj"] else None
    )
    context.client.on_disconnect(
        lambda: djc_qr_session["obj"].stop() if djc_qr_session["obj"] else None
    )
    context.client.on_disconnect(
        lambda: start_qr_session["obj"].stop() if start_qr_session["obj"] else None
    )
    context.client.on_disconnect(
        lambda: start_browser_qr_session["obj"].stop()
        if start_browser_qr_session["obj"]
        else None
    )

    def sync_selected() -> None:
        """顶部或账号标签切换后同步本页状态并刷新各区（含选中高亮）。"""
        new_id = state.selected_account_id()
        changed = new_id != selected["id"]
        selected["id"] = new_id
        refresh_accounts()
        refresh_credentials()
        refresh_role_area()
        refresh_accounts_meta()
        # 仅真正的账号切换才触发自动探测；工作台勾选运行账号等通知不再打断在途检测
        if changed:
            spawn(auto_verify())

    def sync_meta_only() -> None:
        """凭证变更后只刷新顶部就绪度提示（通过订阅者通知）。"""
        state.notify_account_changed()

    def refresh_from_shared() -> None:
        """共享缓存更新后只刷新显示，不触发新的探测（避免循环）。"""
        refresh_accounts_meta()
        refresh_credentials(trigger_verify=False)

    def sync_credentials_changed() -> None:
        """凭证变更后自动复检受影响的渠道，结果回写共享缓存。"""
        aid = selected["id"]
        if aid is None or aid in verifying_ids:
            return
        channels = pending_channels(aid)
        if channels is None or channels:
            spawn(auto_verify())

    def refresh_accounts_meta() -> None:
        """刷新账号列表区的读信息（当前账号名 / 登录态摘要）。"""
        area = holder.get("account_meta")
        if not isinstance(area, ui.label):
            return
        aid = selected["id"]
        if not aid:
            area.text = "未选择账号"
            return
        account = next((a for a in list_accounts() if a.id == aid), None)
        statuses = services.channel_statuses(aid, settings)
        ready = sum(1 for s in statuses if s.ready)
        name = account.name if account else f"#{aid}"
        health = current_health()
        result = health.session if health is not None else None
        area.text = (
            f"当前配置账号：#{aid} {name} · "
            f"{verification_summary(result, ready, len(statuses))}"
        )
        status = (
            session_check_card.health_status(health) if health is not None else STATUS_UNKNOWN
        )
        css = {
            STATUS_OK: "text-positive",
            STATUS_INVALID: "text-negative",
        }.get(status, "ah-muted")
        area.classes(
            replace=f"text-caption q-ml-xs {css}",
        )

    # ---------- 渠道卡片 + 高级凭证 ----------
    def primary_channel_buttons(key: str) -> list[tuple[str, str, Callable[..., Any]]]:
        """主渠道的两个登录入口：官方登录 + 备用网页/回填登录。"""
        spec = services.PRIMARY_CHANNEL_ACTIONS.get(key)
        if spec is None:
            return []
        first, second = spec
        buttons: list[tuple[str, str, Callable[[], Any]]]
        if key == "qq":
            buttons = [(*first, lambda: open_channel("qq")), (*second, do_qr_browser)]
        elif key == "djc":
            buttons = [(*first, lambda: open_channel("djc")), (*second, do_djc_browser)]
        elif key == "helper":
            buttons = [(*first, lambda: open_channel("helper")), (*second, open_relay_dialog)]
        else:
            return []
        # 无图形界面（容器 / 无显示 Linux）时隐藏有头浏览器备用入口，只留纯 HTTP 主入口
        if not _headed_browser_available() and buttons[-1][2] in (
            do_qr_browser,
            do_djc_browser,
        ):
            return buttons[:-1]
        return buttons

    def refresh_credentials(*, trigger_verify: bool = True) -> None:
        """主渠道就绪度卡片：三个主码各含官方登录与备用入口；论坛/心悦/云游戏在折叠区。

        ``trigger_verify=False`` 用于响应共享缓存更新后的纯显示刷新：此时结果本身
        来自一次刚完成的探测，不能再反向触发 auto_verify，否则会形成
        「探测 → 通知 → 重建 → 再探测」死循环，界面按钮被反复销毁重建导致悬停提示闪烁。
        """
        area = holder.get("cred_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        aid = selected["id"]
        if not aid:
            with area:
                ui.label("请先在顶部选择账号").classes("ah-muted text-caption")
            refresh_extra_credentials()
            return
        statuses = services.channel_statuses(aid, settings)
        marks = verification_marks(current_verify_result())
        def render_card(
            *,
            title: str,
            ready: bool,
            purpose: str,
            actions: list[tuple[str, str, Callable[..., Any]]],
            note: str = "",
            status_icon: str | None = None,
            status_color: str | None = None,
            badge_text: str = "",
            badge_cls: str = "ah-channel-badge",
            state_cls: str = "",
        ) -> None:
            """四张卡片共用的统一结构：状态+标题 → 说明 → 操作按钮（底对齐）。"""
            cls = "ah-channel-cell ah-channel-primary ah-channel-card"
            if state_cls:
                cls += f" {state_cls}"
            elif ready:
                cls += " is-ready"
            icon_name = status_icon or ("check_circle" if ready else "radio_button_unchecked")
            icon_color = status_color or ("positive" if ready else "grey")
            with ui.element("div").classes(cls):
                with ui.row().classes("ah-channel-head w-full no-wrap"):
                    ui.icon(icon_name, color=icon_color, size="18px").tooltip(purpose)
                    ui.label(title).classes(
                        "text-sm font-bold ellipsis ah-channel-title"
                    ).tooltip(purpose)
                    if badge_text:
                        ui.label(badge_text).classes(badge_cls)
                ui.label(purpose).classes("ah-channel-desc").tooltip(purpose)
                if note:
                    ui.label(note).classes("ah-channel-note")
                with ui.row().classes("ah-channel-actions w-full no-wrap"):
                    for index, (btn_label, btn_icon, handler) in enumerate(actions):
                        # 未就绪时主操作高亮为实心主色，次操作为描边；就绪后统一描边
                        props = (
                            "unelevated size=sm color=primary"
                            if index == 0 and not ready
                            else "outline size=sm"
                        )
                        ui.button(
                            btn_label, icon=btn_icon, on_click=handler
                        ).classes("ah-btn ah-channel-action").props(props).tooltip(
                            f"{btn_label}：{title}｜{purpose}"
                        )

        with area:
            with ui.element("div").classes("ah-channel-grid w-full"):
                for st in statuses:
                    if not services.is_primary_channel(st.key):
                        continue
                    mark = marks.get(st.key) if st.ready else None
                    icon_name, icon_color, badge_text, badge_cls, state_cls = (
                        channel_card_view(st.ready, mark)
                    )
                    purpose = services.channel_purpose(st.key)
                    actions = [
                        (btn_label, btn_icon, handler)
                        for btn_label, btn_icon, handler in primary_channel_buttons(st.key)
                    ]
                    render_card(
                        title=st.label,
                        ready=st.ready,
                        purpose=purpose,
                        actions=actions,
                        note=services.HELPER_LOGIN_NOTE if st.key == "helper" else "",
                        status_icon=icon_name,
                        status_color=icon_color,
                        badge_text=badge_text,
                        badge_cls=badge_cls,
                        state_cls=state_cls,
                    )
                # COLG 论坛 Cookie：同一网格里的第四张卡片，版式与三个主渠道完全一致
                creds = services.list_credential_values(aid, settings)
                colg_ready = bool(creds.get(services.COLG_COOKIE_KEY))
                colg_purpose = "COLG 活动帖登录态，保存后监控脚本可直接读取"
                colg_mark = marks.get("colg") if colg_ready else None
                c_icon, c_color, c_badge, c_badge_cls, c_state = channel_card_view(
                    colg_ready, colg_mark
                )
                render_card(
                    title="COLG 论坛 Cookie",
                    ready=colg_ready,
                    purpose=colg_purpose,
                    actions=[
                        ("浏览器登录", "language", open_colg_cookie_dialog)
                    ],
                    status_icon=c_icon,
                    status_color=c_color,
                    badge_text=c_badge,
                    badge_cls=c_badge_cls,
                    state_cls=c_state,
                )
        refresh_extra_credentials()
        if trigger_verify:
            sync_credentials_changed()

    def refresh_extra_credentials() -> None:
        """「其他」区：START 云游戏（按需）与 DNF 论坛 / 心悦（派生渠道）。"""
        area = holder.get("extra_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        aid = selected["id"]
        if not aid:
            with area:
                ui.label("请先在左侧选择账号").classes("ah-muted text-caption")
            return

        statuses = {st.key: st for st in services.channel_statuses(aid, settings)}
        marks = verification_marks(current_verify_result())

        def render_row(
            label: str,
            ready: bool,
            hint: str,
            buttons: list[tuple[str, str, Callable[..., Any]]],
            status_icon: str | None = None,
            status_color: str | None = None,
            hint_cls: str | None = None,
        ) -> None:
            with area:
                with ui.row().classes("w-full items-center gap-3 q-px-sm q-py-sm ah-channel-row"):
                    ui.icon(
                        status_icon
                        or ("check_circle" if ready else "radio_button_unchecked"),
                        color=status_color or ("positive" if ready else "grey"),
                        size="20px",
                    )
                    with ui.column().classes("gap-0 flex-1"):
                        ui.label(label).classes("text-sm font-bold")
                        ui.label(hint).classes(
                            hint_cls
                            or (
                                "text-caption text-positive"
                                if ready
                                else "text-caption ah-muted"
                            )
                        )
                    for text, icon_name, action in buttons:
                        ui.button(text, icon=icon_name, on_click=action).classes("ah-btn").props(
                            "flat size=sm color=primary"
                        )

        # 按需渠道在前：START 云游戏用才扫；派生渠道（论坛/心悦）自动补齐，放最后。
        start = statuses.get("start")
        start_ready = bool(start and start.ready)
        start_actions: list[tuple[str, str, Callable[..., Any]]] = [
            ("QQ 官方登录", "qr_code_2", open_start_qr_dialog)
        ]
        if _headed_browser_available():
            start_actions.append(
                ("浏览器登录", "language", open_start_browser_qr_dialog)
            )
        icon_name, icon_color, hint_text, hint_cls = channel_row_view(
            "start",
            start_ready,
            marks,
            "已就绪（Token 已保存）",
            "未就绪（点右侧扫码获取，或手工导入 Token）",
        )
        render_row(
            "START 云游戏",
            start_ready,
            hint_text,
            start_actions,
            status_icon=icon_name,
            status_color=icon_color,
            hint_cls=hint_cls,
        )

        with area:
            ui.label("派生渠道（随主态 / 道聚城登录自动补齐，一般无需手动扫）").classes(
                "text-caption ah-muted q-mt-sm"
            )

        # 论坛/心悦为派生渠道：主态/道聚城登录后通常自动补齐，无需常驻主卡片。
        for key, hint in (
            ("bbs", "QQ 主态登录后自动补齐，一般无需手动扫"),
            ("xinyue", "道聚城登录后自动补齐，一般无需手动扫"),
        ):
            st = statuses.get(key)
            ready = bool(st and st.ready)
            action_label, action_icon = services.channel_action(key)
            if ready and "扫码" in action_label:
                action_label = "重新扫码"
            icon_name, icon_color, hint_text, hint_cls = channel_row_view(
                key, ready, marks, "已就绪（派生渠道）", hint
            )
            render_row(
                services.CHANNEL_LABELS[key],
                ready,
                hint_text,
                [(action_label, action_icon, lambda k=key: open_channel(k))],
                status_icon=icon_name,
                status_color=icon_color,
                hint_cls=hint_cls,
            )

    # ---------- 弹窗：START 云游戏 start_token 导入 ----------
    def open_start_token_dialog() -> None:
        from app.activities.start_common import parse_start_token

        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        cached = services.list_credential_values(aid, settings).get("start_token", "")
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:560px"):
            ui.label("导入 START 云游戏 Token").classes("ah-title q-mb-sm")
            ui.label(
                "优先使用「QQ 官方登录 / 浏览器登录」自动获取；也可以手工导入："
                "在电脑浏览器登录 https://my.start.qq.com/ ，从开发者工具 / Cookie 里复制"
                " start_token 的值（也支持粘贴整段 Cookie）。START 活动任务与领奖都用这个"
                " 登录态，QQ 主态不能替代。"
            ).classes("ah-muted text-caption")
            ui.label(
                "Token 会随 START 登录态变化，失效后重新扫码或导入即可；只保存在本机加密凭证库。"
            ).classes("text-caption text-warning")
            token_input = ui.textarea("start_token", value=cached).classes("w-full").props("rows=3")

            def do_import() -> None:
                raw = (token_input.value or "").strip()
                token = parse_start_token(raw)
                if not token:
                    ui.notify("请粘贴 start_token 或包含它的 Cookie", type="warning")
                    return
                services.set_credential_value(aid, "start_token", token, settings)
                ui.notify("START 云游戏 Token 已保存", type="positive")
                dlg.close()
                refresh_credentials()

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("关闭", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_import).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：START 云游戏 QQ 官方登录（纯 HTTP 扫码） ----------
    def open_start_qr_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        account = next((a for a in list_accounts() if a.id == aid), None)
        name = account.name if account else f"#{aid}"
        expected_uin = account.uin if account else ""
        timer_holder: dict[str, ui.timer | None] = {"obj": None}
        last_image: dict[str, str] = {"value": ""}
        old_session = start_qr_session["obj"]
        if old_session:
            old_session.stop()

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = start_qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = start_qr_session["obj"]
            if session is None:
                return
            image, _age = session.get_qr()
            if image:
                encoded = base64.b64encode(image).decode()
                if encoded != last_image["value"]:
                    last_image["value"] = encoded
                    qr_image.set_source(f"data:image/png;base64,{encoded}")
            message = session.get_message() if hasattr(session, "get_message") else ""
            if message:
                status_label.text = message
            done, token, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and token:
                try:
                    services.do_start_token_import(aid, token, settings)
                    ui.notify(
                        f"START 云游戏 Token 已写入账号「{name}」（#{aid}）", type="positive"
                    )
                    refresh_credentials()
                    sync_meta_only()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"写入失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        def switch_to_import() -> None:
            _cleanup_and_close(on_close, dlg)
            open_start_token_dialog()

        with (
            ui.dialog() as dlg,
            ui.card().classes("ah-card q-pa-lg items-center").style("min-width:380px"),
        ):
            ui.label("START 云游戏 QQ 官方登录").classes("ah-title q-mb-sm")
            ui.label(
                f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认，"
                "start_token 会自动写入当前账号（无需打开浏览器、无需复制 Token）。"
            ).classes("ah-muted text-caption text-center")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在获取二维码…").classes("ah-muted text-caption")
            with ui.row().classes("gap-2 q-mt-sm"):
                ui.button("手工导入 Token", icon="key", on_click=switch_to_import).classes(
                    "ah-btn"
                ).props("flat size=sm")
                ui.button("取消", on_click=lambda: _cleanup_and_close(on_close, dlg)).classes(
                    "ah-btn"
                ).props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.StartQrSession(
            timeout=180,
            expected_uin=expected_uin,
            trust_env=settings.helper_qr_trust_env,
        )
        start_qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 弹窗：START 浏览器登录（浏览器扫码兜底） ----------
    def open_start_browser_qr_dialog() -> None:
        if not browser_kernel_available():
            ui.notify("未安装浏览器内核，已切换为 QQ 官方登录（纯 HTTP 扫码）", type="warning")
            open_start_qr_dialog()
            return
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        from app.sessions.start_login import StartBrowserQrSession

        account = next((a for a in list_accounts() if a.id == aid), None)
        name = account.name if account else f"#{aid}"
        expected_uin = account.uin if account else ""
        timer_holder: dict[str, ui.timer | None] = {"obj": None}
        last_image: dict[str, str] = {"value": ""}
        old_session = start_browser_qr_session["obj"]
        if old_session:
            old_session.stop()

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = start_browser_qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = start_browser_qr_session["obj"]
            if session is None:
                return
            image, _age = session.get_qr()
            if image:
                encoded = base64.b64encode(image).decode()
                if encoded != last_image["value"]:
                    last_image["value"] = encoded
                    qr_image.set_source(f"data:image/png;base64,{encoded}")
            message = session.get_message() if hasattr(session, "get_message") else ""
            if message:
                status_label.text = message
            done, token, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and token:
                try:
                    services.do_start_token_import(aid, token, settings)
                    ui.notify(
                        f"START 云游戏 Token 已写入账号「{name}」（#{aid}）", type="positive"
                    )
                    refresh_credentials()
                    sync_meta_only()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"写入失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        def switch_to_import() -> None:
            _cleanup_and_close(on_close, dlg)
            open_start_token_dialog()

        with (
            ui.dialog() as dlg,
            ui.card().classes("ah-card q-pa-lg items-center").style("min-width:380px"),
        ):
            ui.label("START 云游戏浏览器登录").classes("ah-title q-mb-sm")
            ui.label(
                f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认，"
                "授权完成后会自动写入 start_token；若需重新出码可关闭后重开。"
            ).classes("ah-muted text-caption text-center")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在准备登录页面…").classes("ah-muted text-caption")
            with ui.row().classes("gap-2 q-mt-sm"):
                ui.button("手工导入 Token", icon="key", on_click=switch_to_import).classes(
                    "ah-btn"
                ).props("flat size=sm")
                ui.button("取消", on_click=lambda: _cleanup_and_close(on_close, dlg)).classes(
                    "ah-btn"
                ).props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = StartBrowserQrSession(
            timeout=180,
            expected_uin=expected_uin,
            trust_env=settings.helper_qr_trust_env,
        )
        start_browser_qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 弹窗：COLG 论坛 QQ 扫码（有内核才出码，否则仅导入 Cookie） ----------
    def open_colg_cookie_dialog() -> None:
        """打开 COLG 弹窗；任何异常都提示出来，不静默失败。"""
        try:
            build_colg_cookie_dialog()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.exception("打开 COLG 登录弹窗失败")
            ui.notify(f"打开 COLG 登录窗口失败：{exc}", type="negative")

    def build_colg_cookie_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        has_kernel = browser_kernel_available()
        cached = services.list_credential_values(aid, settings).get(services.COLG_COOKIE_KEY, "")
        account = next((a for a in list_accounts() if a.id == aid), None)
        name = account.name if account else f"#{aid}"
        colg_qr: dict[str, Any] = {"session": None, "timer": None}

        def stop_qr() -> None:
            timer = colg_qr["timer"]
            if timer:
                timer.deactivate()
                colg_qr["timer"] = None
            session = colg_qr["session"]
            if session:
                session.stop()
                colg_qr["session"] = None

        def poll_qr() -> None:
            session = colg_qr["session"]
            if session is None:
                return
            image, age = session.get_qr()
            if image and qr_image is not None:
                qr_image.set_source(
                    f"data:image/png;base64,{base64.b64encode(image).decode()}"
                )
                if status_label is not None:
                    status_label.text = (
                        f"二维码已加载（{age:.0f} 秒前刷新），手机 QQ 扫码并在手机上确认"
                    )
            done, cookie, error = session.get_result()
            if error:
                if status_label is not None:
                    status_label.text = f"错误：{error}"
                timer = colg_qr["timer"]
                if timer:
                    timer.deactivate()
            elif done and cookie:
                try:
                    services.set_credential_value(
                        aid, services.COLG_COOKIE_KEY, cookie, settings
                    )
                    cookie_input.value = cookie
                    ui.notify("COLG 登录态已保存", type="positive")
                    stop_qr()
                    dlg.close()
                    refresh_credentials()
                    sync_meta_only()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")

        def start_qr() -> None:
            from app.sessions.colg_login import ColgQrSession

            stop_qr()
            if qr_image is not None:
                qr_image.set_source("")
            if status_label is not None:
                status_label.text = "正在获取 COLG 的 QQ 登录二维码…"
            session = ColgQrSession(timeout=180)
            colg_qr["session"] = session
            session.start()
            colg_qr["timer"] = ui.timer(0.5, poll_qr)

        with root_dialog() as dlg, ui.card().classes(
            "ah-card q-pa-lg items-center"
        ).style("min-width:520px"):

            async def do_qr_browser() -> None:
                if not _headed_browser_available():
                    ui.notify("当前环境没有图形界面，请用手机扫码登录", type="warning")
                    return
                stop_qr()
                dlg.close()
                cancel = LoginCancel()
                active_login["cancel"] = cancel
                ui.notify("已打开浏览器，请扫描或在 QQ 登录页点击头像完成登录…", type="info")
                try:
                    await run.io_bound(
                        lambda: services.do_colg_login(aid, 300.0, settings, cancel)
                    )
                    if cancel.is_cancelled():
                        return
                    ui.notify("COLG 登录态已保存", type="positive")
                    state.notify_account_changed()
                    refresh_credentials()
                except LoginCancelled as exc:
                    ui.notify(exc.reason, type="warning")
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"COLG 扫码失败：{exc}", type="negative")
                finally:
                    active_login["cancel"] = None

            ui.label(
                "COLG 论坛登录态（QQ 扫码）" if has_kernel else "COLG 论坛登录态（导入 Cookie）"
            ).classes("ah-title q-mb-sm")
            if has_kernel:
                ui.label(
                    f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认，"
                    "colg_cookie 会自动写入当前账号（无需打开浏览器、无需复制 Cookie）。"
                ).classes("ah-muted text-caption text-center")
                qr_image: ui.image | None = (
                    ui.image()
                    .classes("w-64 h-64 rounded q-my-sm")
                    .style("border:1px solid var(--ah-border)")
                )
                status_label: ui.label | None = ui.label(
                    "正在获取二维码…"
                ).classes("ah-muted text-caption")
                with ui.row().classes("gap-2 q-mt-sm"):
                    ui.button("刷新二维码", icon="refresh", on_click=start_qr).classes(
                        "ah-btn"
                    ).props("flat size=sm")
                    if _headed_browser_available():
                        ui.button(
                            "备用：打开浏览器扫码",
                            icon="open_in_browser",
                            on_click=do_qr_browser,
                        ).classes("ah-btn").props("flat size=sm")
                ui.label(
                    "这份 Cookie 仅用于读取 COLG 活动与活动汇总帖；与 DNF 论坛的 bbs_cookie "
                    "分开存放，不会覆盖游戏内论坛登录态。也可手工粘贴 Cookie 作备用："
                ).classes("text-caption text-warning q-mt-md self-start")
            else:
                ui.label(
                    f"账号：{name}。当前未安装浏览器内核，暂不支持扫码登录，"
                    "请在下方手工粘贴 bbs.colg.cn 的 Cookie 导入。"
                ).classes("ah-muted text-caption text-center")
                with ui.column().classes(
                    "w-64 h-64 rounded q-my-sm items-center justify-center text-center q-pa-md"
                ).style("border:1px dashed var(--ah-border); background:var(--ah-surface-2)"):
                    ui.icon("qr_code_2", size="48px", color="grey-6").classes("q-mb-sm")
                    ui.label(COLG_NO_KERNEL_HINT).classes("text-caption ah-muted")
                qr_image = None
                status_label = None
                ui.label(
                    "这份 Cookie 仅用于读取 COLG 活动与活动汇总帖；与 DNF 论坛的 bbs_cookie "
                    "分开存放，不会覆盖游戏内论坛登录态。"
                ).classes("text-caption text-warning q-mt-md self-start")
            cookie_input = ui.textarea("Cookie 原文", value=cached).classes("w-full").props(
                "rows=3"
            )

            def do_import() -> None:
                from app.cookie_utils import COLG_COOKIE_DOMAINS, normalize_cookie_header

                raw = (cookie_input.value or "").strip()
                if not raw:
                    ui.notify("请先粘贴 Cookie 原文", type="warning")
                    return
                normalized = normalize_cookie_header(raw, COLG_COOKIE_DOMAINS)
                if not normalized:
                    ui.notify("没有识别到可用的 colg/qq Cookie", type="negative")
                    return
                services.set_credential_value(
                    aid, services.COLG_COOKIE_KEY, normalized, settings
                )
                ui.notify(
                    f"COLG 论坛 Cookie 已保存（{len(normalized.split('; '))} 项）",
                    type="positive",
                )
                stop_qr()
                dlg.close()
                refresh_credentials()
                sync_meta_only()

            def do_clear() -> None:
                if services.clear_credential_value(aid, services.COLG_COOKIE_KEY):
                    ui.notify("COLG 论坛 Cookie 已删除", type="positive")
                else:
                    ui.notify("当前没有已保存的 COLG Cookie", type="info")
                stop_qr()
                dlg.close()
                refresh_credentials()
                sync_meta_only()

            with ui.row().classes("w-full justify-between q-mt-md gap-2"):
                with ui.row().classes("gap-2"):
                    ui.button("清除", icon="delete", on_click=do_clear).classes(
                        "ah-btn"
                    ).props("flat color=negative")
                    ui.button("关闭", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_import).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.on("close", lambda: stop_qr())
        if has_kernel:
            start_qr()
        dlg.open()

    async def open_channel(key: str) -> None:
        """渠道卡片的操作入口：打开对应的登录/导入弹窗。

        登录动作都是 coroutine，必须 await；否则 NiceGUI 只会拿到一个从未执行的
        coroutine，表现为「点了没反应」。
        """
        if key == "qq":
            await do_qr()
        elif key == "djc":
            # 主用：纯 HTTP 扫码（无需浏览器内核）；弹窗内保留网页扫码降级
            open_djc_qr_dialog()
        elif key in {"bbs", "xinyue"}:
            if not browser_kernel_ready():
                return
            # 容器内无图形界面：有头浏览器会直接失败，改用二维码投屏
            if _in_container() and selected["id"]:
                current = {a.id: a.name for a in list_accounts()}
                open_qr_dialog(selected["id"], current.get(selected["id"], ""), key)
                return
            actions = {
                "bbs": services.do_bbs_login,
                "xinyue": services.do_xinyue_login,
            }
            await with_account(actions[key])
        elif key == "helper":
            # 主用：纯 HTTP 扫码（无需手机跳转助手）；网页回填保留在备用区
            open_helper_qr_dialog()
        elif key == "start":
            open_start_qr_dialog()

    # ---------- 账号列表 ----------
    def confirm_delete(aid: int) -> None:
        name = next((a.name for a in list_accounts() if a.id == aid), f"#{aid}")

        def do_delete() -> None:
            # 先落库再关弹窗：失败时保留现场，成功时立即给出反馈
            try:
                deleted = services.delete_account(aid)
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"删除失败：{exc}", type="negative")
                return
            dlg.close()
            if not deleted:
                ui.notify(f"账号「{name}」不存在或已删除", type="warning")
                refresh_accounts()
                return
            ui.notify(f"账号「{name}」（#{aid}）已删除", type="positive")
            if selected["id"] == aid:
                state.set_selected_account_id(default_config_account_id())
            else:
                # 删除非当前账号也要刷新顶部选择器与就绪度
                state.notify_account_changed()
            refresh_accounts()
            refresh_accounts_meta()

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg"):
            ui.label("删除账号？").classes("ah-title q-mb-sm")
            ui.label("该账号的登录态、凭证、运行记录都会一并删除，且不可恢复。").classes(
                "ah-muted text-caption"
            )
            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("确认删除", color="negative", on_click=do_delete).classes("ah-btn")
        dlg.open()

    def refresh_accounts() -> None:
        area = holder.get("account_area")
        if not isinstance(area, ui.element):
            return
        area.clear()
        rows = order_accounts(list_accounts())
        if not rows:
            with area:
                ui.label("暂无账号，点上方「添加账号」创建").classes(
                    "ah-muted text-caption q-pa-sm"
                )
            return

        def on_pick(aid: int) -> None:
            # 走全局 state：其他页面与顶部状态灯同步；本页由 sync_selected 刷新
            state.set_selected_account_id(aid)

        def dragged_id(evt: Any) -> int:
            args = getattr(evt, "args", None)
            if isinstance(args, dict):
                try:
                    return int(args.get("dragged") or 0)
                except (TypeError, ValueError):
                    return 0
            return 0

        def on_drop(target_id: int, evt: Any) -> None:
            """拖拽结束：把被拖账号移动到目标账号的位置并持久化顺序。"""
            dragged = dragged_id(evt)
            if not dragged or dragged == target_id:
                return
            current = [a.id for a in order_accounts(list_accounts())]
            reordered = reorder_account_ids(current, dragged, target_id)
            if reordered == current:
                return
            save_account_order(reordered)
            refresh_accounts()
            # 工作台登录态总览与账号页共用同一顺序
            state.notify_session_health_changed()

        with area:
            for a in rows:
                is_sel = a.id == selected["id"]
                item_cls = "ah-account-tab" + (" is-selected" if is_sel else "")
                card = ui.element("div").classes(item_cls)
                card.on("dragover", js_handler=drag_over_js())
                card.on("dragleave", js_handler=drag_leave_js())
                card.on(
                    "drop",
                    lambda evt, tid=a.id: on_drop(tid, evt),
                    js_handler=drop_js(),
                )
                with card:
                    handle = ui.element("div").classes("ah-account-drag").props(
                        'draggable="true"'
                    ).tooltip("按住拖拽调整标签顺序")
                    handle.on("dragstart", js_handler=drag_start_js(a.id))
                    handle.on("dragend", js_handler=drag_end_js())
                    with handle:
                        ui.icon("drag_indicator", size="16px")
                    with ui.element("div").classes("ah-account-tab-pick").on(
                        "click", lambda _, aid=a.id: on_pick(aid)
                    ):
                        ui.label((str(a.name).strip()[:1] or "号").upper()).classes(
                            "ah-account-tab-avatar"
                        )
                        ui.label(a.name).classes("ah-account-item-name").tooltip(
                            "当前配置账号" if is_sel else "点此切换到该账号"
                        )
                        ui.label(f"#{a.id}").classes("ah-account-item-id")
                    ui.button(
                        icon="delete", on_click=lambda aid=a.id: confirm_delete(aid)
                    ).classes("ah-account-item-del ah-btn").props(
                        "flat dense round color=negative size=xs"
                    ).tooltip("删除账号")

    # ---------- 弹窗：添加账号 ----------
    def open_add_dialog() -> None:
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:420px"):
            ui.label("添加账号").classes("ah-title q-mb-sm")
            ui.label(
                "只需填写账号备注称呼，登录态可稍后通过扫码补充（QQ 号无需现在填写）。"
            ).classes("ah-muted text-caption q-mb-md")
            name = ui.input("账号备注", placeholder="如：大号").classes("w-full")

            def do_add() -> None:
                account_name = (name.value or "").strip()
                if not account_name:
                    ui.notify("请填写账号备注称呼", type="warning")
                    return
                # 只把落库失败归为“添加失败”，避免 UI 刷新异常误报
                try:
                    aid = services.create_empty_account(account_name, settings)
                    message = (
                        f"账号「{account_name}」已创建（#{aid}），"
                        "可点「QQ 官方登录」补充登录态"
                    )
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"添加失败：{exc}", type="negative")
                    return
                dlg.close()
                ui.notify(message, type="positive")
                try:
                    state.set_selected_account_id(aid)
                    refresh_accounts()
                    refresh_accounts_meta()
                except Exception:  # noqa: BLE001 - 账号已创建，刷新失败只记日志
                    _LOGGER.exception("账号创建后刷新 UI 失败")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("添加", icon="add", on_click=do_add).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：统一登录设置（模式 + 密码 + 立即登录） ----------
    def open_login_guide_dialog() -> None:
        """登录说明：本机处理边界 + 每个扫码的用途，随时可查。"""
        intro, sections = login_guide_sections()
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:560px"):
            ui.label("登录说明").classes("ah-title q-mb-sm")
            ui.label(intro).classes("text-body2 q-mb-md")
            with ui.column().classes("w-full gap-1"):
                for title, purpose, boundary in sections:
                    with ui.row().classes("w-full items-start gap-2 q-py-xs ah-guide-row"):
                        ui.icon("qr_code", size="18px", color="primary")
                        with ui.column().classes("gap-0 flex-1"):
                            ui.label(title).classes("text-sm font-bold")
                            ui.label(purpose).classes("text-caption ah-muted")
                        ui.label(boundary).classes("text-caption ah-guide-boundary")
            ui.label(
                "提示：完整客户端（内置浏览器）可尝试网页回填等辅助方式；失败时以本机扫码为准。"
            ).classes("ah-muted text-caption q-mt-md")
            with ui.row().classes("w-full justify-end q-mt-md"):
                ui.button("知道了", on_click=dlg.close).classes("ah-btn").props("color=primary")
        dlg.open()

    def open_login_dialog() -> None:
        from app.sessions.relogin import (
            AUTO_PASSWORD_RELOGIN_ENABLED,
            MODES,
            clear_login_password,
            get_login_mode,
            has_login_password,
            set_login_mode,
            set_login_password,
        )

        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        if AUTO_PASSWORD_RELOGIN_ENABLED:
            mode_labels = {
                "hybrid": "级联重登（默认）：先后台账密，失败自动弹二维码",
                "qr_login": "扫码重登：失效时直接弹二维码，不存密码",
                "auto_login": "账密自动重登：失效时后台账密，失败只提示",
                "by_hand": "手动导入：只给提示，不自动重登",
            }
        else:
            mode_labels = {
                "hybrid": "级联重登（兼容旧配置）：当前按扫码处理",
                "qr_login": "扫码重登：失效时直接弹二维码",
                "auto_login": "账密自动重登（暂不可用）：当前按扫码处理",
                "by_hand": "手动导入（暂不可用）：当前按扫码处理",
            }
        target_labels = {
            "normal": "QQ（写入 uin / skey）",
            "djc": "道聚城 QC（写入 openid / access_token）",
            "xinyue": "心悦（写入 xy_openid / xy_token）",
        }
        current_mode = get_login_mode(aid, settings)
        has_pwd = has_login_password(aid, settings)
        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:520px"):
            ui.label("登录设置").classes("ah-title q-mb-sm")
            ui.label(
                "自动账密重登暂未启用：QQ 主态过期时统一弹二维码扫码。"
                "当前设置与密码仅保留给后续恢复自动登录使用。"
            ).classes("ah-muted text-caption q-mb-md")

            ui.label("① 默认重登方式").classes("ah-muted text-caption")
            mode_select = ui.select({m: mode_labels[m] for m in MODES}, value=current_mode).classes(
                "w-full"
            )

            ui.label("② QQ 密码（保留给后续自动重登，当前不用于后台登录）").classes(
                "ah-muted text-caption q-mt-md"
            )
            password = (
                ui.input("密码", placeholder="留空则不修改已存密码")
                .classes("w-full")
                .props("type=password")
            )
            ui.label(
                "⚠ 风险：密码经 DNF_SECRET_KEY 加密后存本地数据库，但本机可解密；"
                "泄露密钥/数据库即泄露密码。后台账密仍需有头浏览器，容器内不可用。"
            ).classes("ah-badge ah-badge-warning q-mt-xs")
            pwd_status = ui.label(f"当前状态：{'已保存密码' if has_pwd else '未保存密码'}").classes(
                "ah-muted text-caption q-mt-xs"
            )

            with ui.expansion("③ 立即账密登录（可选，不保存密码）", icon="login").classes(
                "ah-form-section w-full q-mt-md"
            ):
                if _in_container():
                    ui.label("容器内无图形界面，账密登录不可用；请改用「扫码登录」。").classes(
                        "ah-badge ah-badge-warning q-mb-sm"
                    )
                else:
                    ui.label("密码用上方输入框填写，不会因「保存」以外的动作入库。").classes(
                        "ah-muted text-caption q-mb-sm"
                    )
                target_select = ui.select(target_labels, value="normal").classes("w-full")
                qq = ui.input("QQ 号", placeholder="纯数字").classes("w-full")

                async def do_login() -> None:
                    qq_value = (qq.value or "").strip()
                    if not qq_value or not password.value:
                        ui.notify("请填写 QQ 号与密码（上方输入框）", type="warning")
                        return
                    if _in_container():
                        ui.notify("容器内不支持账密登录，请改用扫码登录", type="warning")
                        return
                    dlg.close()
                    if not browser_kernel_ready():
                        return
                    cancel = LoginCancel()
                    active_login["cancel"] = cancel
                    ui.notify("即将打开浏览器，请按页面提示完成登录…")
                    try:
                        await run.io_bound(
                            services.do_password_login,
                            aid,
                            qq_value,
                            password.value,
                            str(target_select.value),
                            settings,
                            cancel,
                        )
                        if cancel.is_cancelled():
                            return
                        await refresh_after_login(aid, "登录态已更新")
                    except LoginCancelled as exc:
                        ui.notify(exc.reason, type="warning")
                        return
                    except Exception as exc:  # noqa: BLE001
                        ui.notify(f"登录失败：{exc}", type="negative")
                    finally:
                        active_login["cancel"] = None

                ui.button("立即登录", icon="login", on_click=do_login).classes("ah-btn").props(
                    "color=primary"
                )

            def do_save() -> None:
                try:
                    set_login_mode(aid, str(mode_select.value), settings)
                    if password.value:
                        set_login_password(aid, password.value, settings)
                        pwd_status.text = "当前状态：已保存密码"
                    ui.notify("登录设置已保存", type="positive")
                    dlg.close()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")

            def do_delete_password() -> None:
                clear_login_password(aid, settings)
                pwd_status.text = "当前状态：未保存密码"
                ui.notify("已删除密码", type="positive")

            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                if has_pwd:
                    ui.button(
                        "删除已存密码",
                        icon="delete_outline",
                        on_click=do_delete_password,
                    ).classes("ah-btn").props("flat color=negative")
                ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
                ui.button("保存", icon="save", on_click=do_save).classes("ah-btn").props(
                    "color=primary"
                )
        dlg.open()

    # ---------- 弹窗：助手凭证扫码（纯 HTTP 主用） ----------
    def open_helper_qr_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        account = next((a for a in list_accounts() if a.id == aid), None)
        if account is None:
            ui.notify("账号不存在", type="negative")
            return
        name = account.name
        timer_holder: dict[str, ui.timer | None] = {"obj": None}

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = helper_qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = helper_qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(f"data:image/png;base64,{base64.b64encode(image).decode()}")
                status_label.text = f"二维码已加载（{age:.0f} 秒前获取）"
            done, tickets, error = session.get_result()
            if error:
                status_label.text = error
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and tickets:
                try:
                    keys = services.do_helper_http_qr_import(aid, tickets, settings)
                    ui.notify(
                        f"助手凭证已写入账号「{name}」（#{aid}）：{', '.join(keys)}",
                        type="positive",
                    )
                    refresh_credentials()
                    state.notify_account_changed()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"写入失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        with (
            ui.dialog() as dlg,
            ui.card().classes("ah-card q-pa-lg items-center").style("min-width:360px"),
        ):
            ui.label("助手凭证扫码登录").classes("ah-title q-mb-sm")
            ui.label(
                f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认登录，"
                "凭证会自动写入当前账号（无需打开助手 App）。"
            ).classes("ah-muted text-caption text-center")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在获取二维码…").classes("ah-muted text-caption")
            ui.button(
                "取消", on_click=lambda: _cleanup_and_close(on_close, dlg)
            ).classes("ah-btn q-mt-sm").props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.HelperQrSession(
            timeout=180,
            expected_uin=account.uin or "",
            trust_env=settings.helper_qr_trust_env,
        )
        helper_qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 弹窗：QQ 主态扫码（纯 HTTP 主用） ----------
    def open_main_qr_dialog(account_id: int | None, name: str) -> None:
        """主态扫码投屏：手机 QQ 扫码后直接写入 uin/skey，无需浏览器。"""
        timer_holder: dict[str, ui.timer | None] = {"obj": None}
        expected_uin = ""
        if account_id is not None:
            account = next((a for a in list_accounts() if a.id == account_id), None)
            expected_uin = account.uin if account else ""

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = main_qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = main_qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(f"data:image/png;base64,{base64.b64encode(image).decode()}")
                status_label.text = f"二维码已加载（{age:.0f} 秒前刷新）"
            done, cookies, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and cookies:
                try:
                    uin = cookies.get("uin") or cookies.get("p_uin", "")
                    if not uin:
                        raise ValueError("扫码完成但未获取到 uin")
                    if account_id is None:
                        aid = services.save_account_cookies(name, uin, cookies, settings)
                    else:
                        aid = services.save_cookies_to_account(account_id, uin, cookies, settings)
                    ui.notify(f"QQ 扫码成功，登录态已写入账号「{name}」（#{aid}）", type="positive")
                    state.set_selected_account_id(aid)
                    state.notify_account_changed()
                    refresh_credentials()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        with (
            ui.dialog() as dlg,
            ui.card().classes("ah-card q-pa-lg items-center").style("min-width:360px"),
        ):
            ui.label("QQ 主态扫码登录").classes("ah-title q-mb-sm")
            ui.label(
                f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认，"
                "uin/skey 会自动写入当前账号（无需打开浏览器）。"
            ).classes("ah-muted text-caption text-center")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在获取二维码…").classes("ah-muted text-caption")
            ui.button(
                "取消", on_click=lambda: _cleanup_and_close(on_close, dlg)
            ).classes("ah-btn q-mt-sm").props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.MainQrSession(
            timeout=180,
            expected_uin=expected_uin,
            trust_env=settings.helper_qr_trust_env,
        )
        main_qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 弹窗：道聚城 QC 扫码（纯 HTTP 主用） ----------
    def open_djc_qr_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        account = next((a for a in list_accounts() if a.id == aid), None)
        if account is None:
            ui.notify("账号不存在", type="negative")
            return
        name = account.name
        timer_holder: dict[str, ui.timer | None] = {"obj": None}

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = djc_qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = djc_qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(f"data:image/png;base64,{base64.b64encode(image).decode()}")
                status_label.text = f"二维码已加载（{age:.0f} 秒前获取）"
            done, tickets, error = session.get_result()
            if error:
                status_label.text = error
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and tickets:
                try:
                    keys = services.do_djc_http_qr_import(aid, tickets, settings)
                    ui.notify(
                        f"道聚城凭证已写入账号「{name}」（#{aid}）：{', '.join(keys)}",
                        type="positive",
                    )
                    refresh_credentials()
                    state.notify_account_changed()
                    # 道聚城登录成功后自动展示绑定角色
                    spawn(query_role_silent(aid))
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"写入失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        with (
            ui.dialog() as dlg,
            ui.card().classes("ah-card q-pa-lg items-center").style("min-width:360px"),
        ):
            ui.label("道聚城扫码登录").classes("ah-title q-mb-sm")
            ui.label(
                f"账号：{name}。用手机 QQ 扫描下方二维码并在手机上确认，"
                "openid/access_token 会自动写入当前账号；已有的道域 skey 不会被覆盖。"
            ).classes("ah-muted text-caption text-center")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在获取二维码…").classes("ah-muted text-caption")
            ui.button(
                "取消", on_click=lambda: _cleanup_and_close(on_close, dlg)
            ).classes("ah-btn q-mt-sm").props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        session = services.DjcQrSession(
            timeout=180,
            expected_uin=account.uin or "",
            trust_env=settings.helper_qr_trust_env,
        )
        djc_qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 弹窗：扫码回填（备用，网页跳转助手） ----------
    def open_relay_dialog() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        account = next((a.name for a in list_accounts() if a.id == aid), f"#{aid}")
        url = share_relay.build_relay_url(aid, settings)
        client_id = context.client.id
        closed = {"done": False}

        def on_relay_done(done_account: int) -> None:
            # 手机端提交成功后自动收起弹窗（页面刷新与提示由全局通知完成）
            if done_account != aid or closed["done"]:
                return
            closed["done"] = True
            dlg.close()

        def on_close() -> None:
            closed["done"] = True
            state.unsubscribe_relay_done(client_id, on_relay_done)

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:420px"):
            ui.label("扫码回填助手凭证").classes("ah-title q-mb-sm")
            ui.label(f"账号：{account}").classes("ah-muted text-caption")
            ui.label(
                "手机扫码打开页面 → 第 1 步打开助手分享链接 → 第 2 步粘贴链接提交，"
                "凭证自动写入当前账号并刷新登录态，本弹窗会自动关闭。二维码 30 分钟内有效。"
            ).classes("ah-muted text-caption")
            ui.html(share_relay.qrcode_svg(url)).classes("self-center q-my-sm").style(
                "width:240px;height:240px"
            )
            with ui.row().classes("w-full items-center gap-2"):
                ui.input("手机访问地址", value=url).classes("flex-1").props("readonly")
                ui.button(
                    icon="content_copy",
                    on_click=lambda: ui.run_javascript(f"navigator.clipboard.writeText({url!r})"),
                ).props("flat dense round").tooltip("复制地址")
            if url.startswith("http://127.0.0.1"):
                ui.label(
                    "当前探测到回环地址：请确认手机与电脑连接同一局域网，"
                    "或设 DNF_SHARE_RELAY_HOST=192.168.x.x:回填端口 后重启助手"
                    "（回填端口默认是 UI 端口 + 1，可用 DNF_SHARE_RELAY_PORT 指定）。"
                ).classes("text-caption text-warning")
            with ui.row().classes("w-full justify-end q-mt-md"):
                ui.button("关闭", on_click=dlg.close).classes("ah-btn").props("flat")
        dlg.on("close", on_close)
        state.subscribe_relay_done(on_relay_done)
        dlg.open()

    # ---------- 二维码投屏 ----------
    def open_qr_dialog(account_id: int | None, name: str, channel: str = "qq") -> None:
        from app.sessions.headless_qr import CHANNELS

        spec = CHANNELS.get(channel)
        if spec is None:
            ui.notify(f"不支持的投屏渠道：{channel}", type="negative")
            return
        timer_holder: dict[str, ui.timer | None] = {"obj": None}

        def on_close() -> None:
            timer = timer_holder["obj"]
            if timer:
                timer.deactivate()
            session = qr_session["obj"]
            if session:
                session.stop()

        def poll_qr() -> None:
            session = qr_session["obj"]
            if session is None:
                return
            image, age = session.get_qr()
            if image:
                qr_image.set_source(f"data:image/png;base64,{base64.b64encode(image).decode()}")
                status_label.text = f"二维码已加载（{age:.0f} 秒前刷新）"
            done, cookies, error = session.get_result()
            if error:
                status_label.text = f"错误：{error}"
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
            elif done and cookies:
                try:
                    if channel == "qq" and account_id is None:
                        uin = cookies.get("uin") or cookies.get("p_uin", "")
                        if not uin:
                            raise ValueError("扫码完成但未获取到 uin，请手动导入")
                        aid = services.save_account_cookies(name, uin, cookies, settings)
                    else:
                        if account_id is None:
                            raise ValueError("请先在左侧选择账号")
                        services.save_channel_qr_result(account_id, channel, cookies, settings)
                        aid = account_id
                    ui.notify(
                        f"{spec.label}扫码成功，登录态已写入账号「{name}」（#{aid}）",
                        type="positive",
                    )
                    state.set_selected_account_id(aid)
                    state.notify_account_changed()
                except Exception as exc:  # noqa: BLE001
                    ui.notify(f"保存失败：{exc}", type="negative")
                timer = timer_holder["obj"]
                if timer:
                    timer.deactivate()
                dlg.close()

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg items-center"):
            ui.label(f"{spec.label}扫码登录（二维码投屏）").classes("ah-title q-mb-sm")
            ui.label(
                f"用手机 QQ 扫描下方二维码登录{spec.label}；二维码会自动刷新。"
                + ("若页面未显示二维码，请稍候或点「取消」重试。" if channel != "qq" else "")
            ).classes("ah-muted text-caption")
            qr_image = (
                ui.image()
                .classes("w-64 h-64 rounded q-my-sm")
                .style("border:1px solid var(--ah-border)")
            )
            status_label = ui.label("正在加载二维码…").classes("ah-muted text-caption")
            ui.button(
                "取消", on_click=lambda: _cleanup_and_close(on_close, dlg)
            ).classes("ah-btn q-mt-sm").props("flat")
        dlg.on("close", lambda: on_close())
        timer_holder["obj"] = ui.timer(0.5, poll_qr)
        expected_uin = ""
        if channel == "xinyue" and account_id is not None:
            account = next((a for a in list_accounts() if a.id == account_id), None)
            expected_uin = account.uin if account else ""
        session = services.QrSession(timeout=300, channel=channel, expected_uin=expected_uin)
        qr_session["obj"] = session
        session.start()
        dlg.open()

    # ---------- 登录动作 ----------
    async def with_account(
        fn: Callable[[int, float, Settings, LoginCancel | None], None],
    ) -> None:
        if not selected["id"]:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        aid = selected["id"]
        cancel = LoginCancel()
        active_login["cancel"] = cancel
        ui.notify("已在后台启动，请按浏览器提示完成登录…")
        try:
            await run.io_bound(fn, aid, 300.0, settings, cancel)
            if cancel.is_cancelled():
                return
            await refresh_after_login(aid, "登录态已更新")
        except LoginCancelled as exc:
            ui.notify(exc.reason, type="warning")
            return
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"登录失败：{exc}", type="negative")
        finally:
            active_login["cancel"] = None

    async def do_qr() -> None:
        """QQ 主态扫码：主用纯 HTTP 投屏，浏览器流程保留为备用入口。"""
        current = list_accounts()
        aid = selected["id"]
        label = next((a.name for a in current if a.id == aid), "") if aid else ""
        if not label:
            label = f"账号{len(current) + 1}"
            aid = None
        open_main_qr_dialog(aid, label)

    async def do_qr_browser() -> None:
        """备用：有头浏览器扫码（无图形界面 / 容器内不提供，需先检测内核）。"""
        if not _headed_browser_available():
            ui.notify("当前环境没有图形界面，请用「扫码登录」", type="warning")
            return
        if not browser_kernel_ready():
            return
        current = list_accounts()
        aid = selected["id"]
        label = next((a.name for a in current if a.id == aid), "") if aid else ""
        if not label:
            label = f"账号{len(current) + 1}"
            aid = None
        cancel = LoginCancel()
        active_login["cancel"] = cancel
        ui.notify("已打开浏览器，请扫码或在 QQ 登录页点击头像完成登录…", type="info")
        try:
            account_id = await run.io_bound(
                services.do_qr_login, label, 300.0, settings, aid, cancel
            )
            if cancel.is_cancelled():
                return
            await refresh_after_login(
                account_id, f"扫码成功，登录态已写入账号「{label}」（#{account_id}）"
            )
        except LoginCancelled as exc:
            ui.notify(exc.reason, type="warning")
            return
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"扫码失败：{exc}", type="negative")
        finally:
            active_login["cancel"] = None

    async def do_djc_browser() -> None:
        """道聚城备用：有头浏览器登录（无图形界面 / 容器内不可用，需先检测内核）。"""
        if not _headed_browser_available():
            ui.notify("当前环境无图形界面，请用手机扫码登录", type="warning")
            return
        if not browser_kernel_ready():
            return
        await with_account(services.do_qc_login)

    def apply_verify_result(
        aid: int, result: SessionCheckResult, *, channels: list[str] | None = None
    ) -> None:
        """探测结果写回共享缓存，并同步工作台总览与顶部状态灯。"""
        account = next((a for a in list_accounts() if a.id == aid), None)
        health = services.AccountHealth(
            account_id=aid,
            name=account.name if account else f"#{aid}",
            session=result,
        )
        session_check_card.merge_cached_healths(
            [health], settings=settings, channels=channels
        )
        # 通知已订阅本页的 refresh_from_shared 与工作台/顶部状态灯，无需再本地重复刷新
        state.notify_session_health_changed()

    async def refresh_after_login(aid: int, message: str) -> None:
        """浏览器/扫码登录成功后的统一收尾。

        1. 切到该账号并立即刷新账号页、徽章与渠道卡片并提示成功；
        2. 只对凭证刚变化的渠道做只读探测并回写共享缓存，其他渠道沿用既有结论，
           避免新增/重登一个登录态就把全部渠道一起打成「待验证」再全量重验。
        """
        verifying_ids.add(aid)
        try:
            state.set_selected_account_id(aid)
            refresh_accounts()
            refresh_accounts_meta()
            refresh_credentials(trigger_verify=False)
            ui.notify(message, type="positive")
            if selected["id"] != aid:
                return
            channels = pending_channels(aid)
            baseline = current_verify_result()
            try:
                result = await run.io_bound(
                    services.verify_session,
                    aid,
                    settings,
                    channels=channels,
                    baseline=baseline,
                )
            except Exception:  # noqa: BLE001 - 登录已成功，复检失败保留待验证
                return
            if selected["id"] == aid:
                apply_verify_result(aid, result, channels=channels)
                if result.qc_status == STATUS_OK:
                    # 道聚城登录成功后自动展示绑定角色
                    await query_role_silent(aid)
        finally:
            verifying_ids.discard(aid)

    async def auto_verify() -> None:
        """进页 / 切账号 / 凭证变更后自动做一次只读增量探测，结果共享给工作台。

        只探测凭证已变化或仍待验证的渠道（首次检测、旧缓存则全量），其他渠道
        沿用既有结论；探测失败静默保留「未检测」。工作台正在批量检测时跳过，
        避免并发覆盖。
        """
        aid = selected["id"]
        if aid is None or aid in verifying_ids:
            return
        if session_check_card.check_in_progress():
            return
        channels = pending_channels(aid)
        if channels is not None and not channels:
            return
        verifying_ids.add(aid)
        fp_before = session_check_card.credential_fingerprint(aid, settings)
        try:
            result = await run.io_bound(
                services.verify_session,
                aid,
                settings,
                channels=channels,
                baseline=current_verify_result(),
            )
        except Exception:  # noqa: BLE001 - 自动探测是非关键路径
            return
        finally:
            verifying_ids.discard(aid)
        if selected["id"] != aid:
            return
        # 探测期间用户刚扫码/导入了新凭证：旧结果作废，立刻重测
        if session_check_card.credential_fingerprint(aid, settings) != fp_before:
            spawn(auto_verify())
            return
        apply_verify_result(aid, result, channels=channels)

    async def manual_verify() -> None:
        """「登录渠道」卡片的手动检测：全部已登录渠道只读探测 + 明确反馈。

        与进页自动探测、工作台检测共用同一套 verify_session 和同一份缓存；
        具体哪个渠道失效由下方渠道行的图标与颜色呈现（本页才显示明细）。
        """
        aid = selected["id"]
        if aid is None:
            ui.notify("请先选择账号", type="warning")
            return
        if aid in verifying_ids or session_check_card.check_in_progress():
            ui.notify("正在检测中，请稍候", type="warning")
            return
        verifying_ids.add(aid)
        btn = holder.get("verify_btn")
        if isinstance(btn, ui.button):
            btn.props("loading")
        fp_before = session_check_card.credential_fingerprint(aid, settings)
        try:
            result = await run.io_bound(services.verify_session, aid, settings)
        except Exception as exc:  # noqa: BLE001 - 检测失败给出可读原因
            ui.notify(f"检测失败：{type(exc).__name__}", type="negative")
            return
        finally:
            verifying_ids.discard(aid)
            if isinstance(btn, ui.button):
                btn.props(remove="loading")
        if selected["id"] != aid:
            return
        if session_check_card.credential_fingerprint(aid, settings) != fp_before:
            ui.notify("凭证已更新，正在重新检测…", type="info")
            spawn(auto_verify())
            return
        apply_verify_result(aid, result)
        if result.qc_status == STATUS_OK:
            # 登录态检测通过时同步显示道聚城绑定角色
            await query_role_silent(aid)
        statuses = result.statuses()
        if STATUS_INVALID in statuses:
            invalid = [
                label
                for key, label in (
                    ("skey", "QQ"),
                    ("qc", "道聚城"),
                    ("helper", "助手"),
                    ("xinyue", "心悦"),
                    ("colg", "COLG"),
                    ("bbs", "DNF 论坛"),
                    ("start", "云游戏"),
                )
                if result.status_for(key) == STATUS_INVALID
            ]
            ui.notify(
                f"登录态失效：{'、'.join(invalid) or '未知渠道'}，请在下方渠道重新登录",
                type="warning",
            )
        elif STATUS_OK in statuses:
            ui.notify("登录态已验证，结果已同步到工作台与顶部状态灯", type="positive")
        else:
            ui.notify("未检测到有效登录态，请按下方渠道登录", type="warning")

    # ---------- 道聚城绑定角色 ----------
    def refresh_role_area(view: services.BoundRoleView | None = None) -> None:
        area = holder.get("role_area")
        if not isinstance(area, ui.column):
            return
        area.clear()
        with area:
            if view is None:
                ui.label("道聚城登录或检测后自动显示").classes(
                    "text-caption ah-muted"
                )
                return
            color = "text-positive" if view.found else "text-negative"
            icon = "🎮" if view.found else "⚠"
            ui.label(f"{icon} {view.text}").classes(
                f"text-sm q-mb-xs {color}"
            ).style("white-space:normal")
            for line in view.details:
                ui.label(f"· {line}").classes("ah-muted text-caption").style(
                    "white-space:normal"
                )

    async def query_role_silent(aid: int) -> None:
        """登录/检测确认道聚城有效后，后台查绑定角色并显示（失败不打断主流程）。"""
        if selected["id"] != aid:
            return
        try:
            view = await run.io_bound(services.query_bound_dnf_role, aid, settings)
        except Exception as exc:  # noqa: BLE001
            view = services.BoundRoleView(False, f"查询失败：{exc}")
        if selected["id"] != aid:
            return
        refresh_role_area(view)

    async def do_query_role() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        refresh_role_area(services.BoundRoleView(False, "⏳ 正在查询绑定角色…"))
        query_btn = holder.get("role_query_btn")
        if isinstance(query_btn, ui.button):
            query_btn.props("loading")
        try:
            view = await run.io_bound(services.query_bound_dnf_role, aid, settings)
            if selected["id"] == aid:
                refresh_role_area(view)
        except Exception as exc:  # noqa: BLE001
            if selected["id"] == aid:
                refresh_role_area(services.BoundRoleView(False, f"查询失败：{exc}"))
        finally:
            query_btn = holder.get("role_query_btn")
            if isinstance(query_btn, ui.button):
                query_btn.props(remove="loading")

    def _open_role_picker() -> None:
        aid = selected["id"]
        if not aid:
            ui.notify("请先在左侧选择账号", type="warning")
            return
        from app.ui.role_picker_dialog import open_role_picker_dialog

        open_role_picker_dialog(
            aid,
            settings,
            on_saved=lambda: refresh_role_area(
                services.BoundRoleView(False, "已更新账号默认大区/角色")
            ),
        )

    # ================= 页面结构 =================
    with ui.row().classes("w-full items-center gap-2 q-mb-md flex-wrap"):
        ui.label("👤 账号与登录态").classes("ah-title")

    # 首次引导创建账号后跳到这里：给出一条简短的下一步提示（不再固定扫码步骤）
    from app.ui.pages import onboarding_page

    welcome_name = onboarding_page.consume_welcome_name()
    if welcome_name:
        with ui.card().classes("ah-card q-pa-sm w-full q-mb-sm"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.icon("celebration", color="primary", size="22px")
                with ui.column().classes("gap-0 flex-1"):
                    ui.label(f"账号「{welcome_name}」已创建").classes(
                        "text-sm font-bold"
                    )
                    ui.label(
                        "在下方「登录渠道」按需完成登录即可：先扫「道聚城 / 助手」"
                        "（必扫），QQ 主态只在小酱油周礼包时必须；已登录的渠道可到"
                        "工作台点「一键检测」查看登录态。"
                    ).classes("text-caption ah-muted")

    if _in_container():
        ui.label("🐳 容器模式：扫码走二维码投屏，账密登录不可用").classes(
            "ah-muted text-caption q-mb-sm"
        )

    # 账号切换：浏览器标签式，选中标签高亮并与下方「登录渠道」面板连成一体
    with ui.row().classes("w-full items-center gap-2 flex-wrap q-mb-xs"):
        ui.label("配置账号").classes("ah-section-title")
        holder["account_meta"] = (
            ui.label("")
            .classes("text-caption ah-muted q-ml-xs")
            .style("white-space:normal")
            .tooltip(
                "下方凭证、登录与登录态检测都作用于选中的账号；点账号标签切换，"
                "拖拽标签左侧的手柄可调整顺序（工作台登录态总览同步按此排序）"
            )
        )
        ui.space()
        ui.button("添加账号", icon="add", on_click=open_add_dialog).classes("ah-btn").props(
            "size=sm"
        )
    holder["account_area"] = ui.element("div").classes("w-full ah-account-tabbar")

    # 卡片 1：登录渠道（主码在前；其他方式收进同一卡片内的折叠区）
    with ui.card().classes("ah-card ah-account-panel q-pa-md w-full q-mb-md"):
        with ui.row().classes("w-full items-center gap-3 flex-wrap"):
            _header("登录渠道", "🔑")
            # 道聚城绑定角色紧跟标题「登录渠道」右侧，不与右侧操作按钮混在一起
            with ui.row().classes("items-center gap-2 flex-1 min-w-0 ah-role-inline"):
                holder["role_query_btn"] = ui.button(
                    "查询绑定角色", icon="person_search", on_click=do_query_role
                ).classes("ah-btn").props("outline size=sm").tooltip(
                    "只读查询当前账号在道聚城绑定的 DNF 角色"
                )
                ui.button(
                    "自选大区",
                    icon="travel_explore",
                    on_click=lambda: _open_role_picker(),
                ).classes("ah-btn").props("outline size=sm").tooltip(
                    "解析官方区服树、并发扫描全服角色，设为账号默认角色；"
                    "活动绑角优先使用它，不依赖道聚城绑定"
                )
                holder["role_area"] = ui.column().classes("gap-0 flex-1 min-w-0")
            with ui.row().classes("items-center gap-2"):
                holder["verify_btn"] = ui.button(
                    "登录态检测", icon="verified_user", on_click=manual_verify
                ).classes("ah-btn").props("outline size=sm").tooltip(
                    "只读检测当前账号已登录渠道的登录态；具体哪项失效在下方渠道行与工作台圆点显示，结果同步"
                )
                ui.button(
                    "登录说明", icon="help_outline", on_click=open_login_guide_dialog
                ).classes("ah-btn").props("outline size=sm").tooltip(
                    "扫码是否联网/保存、每个扫码的用途，一次讲清楚"
                )
                ui.button("登录设置", icon="settings", on_click=open_login_dialog).classes(
                    "ah-btn"
                ).props("outline size=sm").tooltip(
                    "设置默认重登方式（含级联）、保存 QQ 密码、立即账密登录"
                )
        ui.label(
            "登录优先级：先扫「道聚城」「助手」（必扫，覆盖多数活动）；「QQ 主态」是可选，"
            "只有小酱油周礼包必须，其他活动都能改用道聚城态/助手态。"
            "各主码的「QQ 官方登录」走纯 HTTP "
            "扫码，「浏览器登录 / 扫码回填」为备用方式（其中浏览器登录需要浏览器内核）。"
            "START 云游戏需扫码获取，DNF 论坛、心悦会随主态/道聚城登录自动补齐，"
            "都已收进下方「其他登录」。"
        ).classes("text-caption ah-muted")
        # COLG 论坛作为第四张同版式卡片紧跟助手凭证，渲染在 cred_area 网格内
        holder["cred_area"] = ui.column().classes("w-full q-mt-sm")

        # 放在同一张卡片内，避免“其他”凭证排到页面底部。
        with ui.expansion("其他登录 / 导入方式", icon="more_horiz").classes(
            "ah-form-section w-full q-mt-sm"
        ):
            _header("按需 / 派生渠道", "🎮")
            ui.label(
                "START 云游戏用才扫码，也可手工导入 Token；"
                "DNF 论坛、心悦通常由 QQ 主态 / 道聚城登录后自动补齐，一般无需手动扫。"
            ).classes("ah-muted text-caption q-mb-sm")
            holder["extra_area"] = ui.column().classes("w-full q-mb-sm")

    # 两页共用同一份登录态缓存：本页负责明细与重处理，工作台负责总览，
    # 任一侧检测或凭证变更都会同步另一侧与顶部状态灯。
    state.subscribe(sync_selected)
    state.subscribe_session_health(refresh_from_shared)
    refresh_accounts()
    refresh_credentials()
    refresh_accounts_meta()
    refresh_role_area()
    # 进页即自动探测一次（只读），结果同步到共享缓存
    ui.timer(0.3, lambda: spawn(auto_verify()), once=True)
