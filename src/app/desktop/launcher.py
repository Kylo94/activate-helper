"""tkinter + ttk 桌面设置面板。

设计原则：
- 只在本模块内部 import tkinter，避免无 GUI 环境导入主程序时报错；
- 所有耗时动作（环境检测、下载浏览器、启动/关闭主服务）放后台线程，结果通过队列回主线程刷新；
- Web UI 是阻塞服务，必须在独立子进程里运行；tkinter 主页面保持可响应，
  并提供启动、状态显示与关闭服务。

视觉：统一的浅色卡片式布局 + 醒目状态条。服务从「未启动」切到「后台运行中」
时，状态条变色、主按钮高亮为「打开应用主页」，并弹一次引导，避免用户找不到入口。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from app.desktop import browser_manager, environment, service, system_tasks

WINDOW_TITLE = "DNF 蚊子腿助手"
WINDOW_SUBTITLE = "轻量后台 · 定时领取 · 活动更新"
# 窗口禁止缩放，尺寸取一次静态值；分级标签页后各页内容都在高度内完整可见。
WINDOW_SIZE = "680x660"
PAD = 12

# 统一配色（浅色卡片式）。ttk 在 clam 主题下支持控件级配色，tk 原生状态条单独着色。
_COLOR_BG = "#f4f6fb"
_COLOR_CARD = "#ffffff"
_COLOR_PRIMARY = "#2563eb"
_COLOR_PRIMARY_DARK = "#1d4ed8"
_COLOR_SUCCESS = "#15803d"
_COLOR_SUCCESS_BG = "#e7f6ec"
_COLOR_MUTED = "#64748b"
_COLOR_TEXT = "#1f2937"
_COLOR_IDLE_BG = "#eaeef5"
_FONT = "TkDefaultFont"


def configure_window(root: Any, geometry: str = WINDOW_SIZE) -> None:
    """固定窗口尺寸并禁用缩放；root 可为真实 tk.Tk 或测试用替身。"""
    root.geometry(geometry)
    root.resizable(False, False)


def _checkbutton(
    parent: Any, text: str, variable: Any, command: Callable[[], None]
) -> Any:
    """带「✓」对号的勾选控件（ttk 默认主题画的是 × 叉号，这里自绘对号）。"""
    frame = tk.Frame(parent, background=_COLOR_CARD)
    box = tk.Label(
        frame,
        text="",
        width=2,
        relief="solid",
        bd=1,
        background="#ffffff",
        foreground=_COLOR_SUCCESS,
        font=(_FONT, 9, "bold"),
        cursor="hand2",
    )
    caption = tk.Label(
        frame,
        text=text,
        background=_COLOR_CARD,
        foreground=_COLOR_TEXT,
        font=(_FONT, 10),
        cursor="hand2",
    )
    box.pack(side=tk.LEFT)
    caption.pack(side=tk.LEFT, padx=(4, 0))

    def sync(*_args: Any) -> None:
        checked = bool(variable.get())
        box.configure(
            text="✓" if checked else "",
            background=_COLOR_SUCCESS_BG if checked else "#ffffff",
            foreground=_COLOR_SUCCESS if checked else _COLOR_MUTED,
        )

    def toggle(_event: Any = None) -> None:
        variable.set(not bool(variable.get()))
        command()

    variable.trace_add("write", sync)
    sync()
    for widget in (frame, box, caption):
        widget.bind("<Button-1>", toggle)
    return frame


class Launcher:
    """桌面设置面板主窗口。"""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        configure_window(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._status = tk.StringVar(value="就绪")
        self._hour = tk.StringVar(value=str(system_tasks.DEFAULT_HOUR))
        self._minute = tk.StringVar(value=str(system_tasks.DEFAULT_MINUTE))
        self._autostart = tk.BooleanVar(value=system_tasks.autostart_enabled())
        self._info = tk.StringVar(value="")
        self._browser_action_text = tk.StringVar(value="")
        self._service_status = tk.StringVar(value="主服务：未启动")
        self._service = service.MainService()
        self._service_was_running = False
        # 勾选「后台运行」时，退出面板会询问是否同时关闭后台服务；
        # 不勾选则退出时直接关闭后台服务并彻底退出，不再弹窗。
        self._background_var = tk.BooleanVar(value=service.load_background_pref())
        # 退出停服务是异步的：等 service 队列回传后才结束主循环，避免卡住 UI。
        self._quit_on_stop = False
        # 用户主动点「启动服务」后置位：本次启动成功时弹一次引导，避免找不到入口。
        self._notice_on_start = False
        self._browser_action_button: ttk.Button | None = None
        self._start_button: ttk.Button | None = None
        self._stop_button: ttk.Button | None = None
        self._service_label: ttk.Label | None = None
        # 更新检测与下载（客户端热更新 + 活动脚本包），全部在后台线程执行。
        self._update_status = tk.StringVar(value="尚未检查更新")
        self._update_check_button: ttk.Button | None = None
        self._update_apply_button: ttk.Button | None = None
        self._update_progress: ttk.Progressbar | None = None
        self._update_busy = False
        self._pending_updates: dict[str, int] = {}

        self._build_widgets()
        self._poll_queue()
        self._refresh_environment_async()
        self._check_updates_async()

    # ---- 界面构建 ----

    def _build_widgets(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        # 全局配色与字体：clam 主题下 ttk 控件配色生效，统一观感。
        style.configure(".", font=(_FONT, 10), background=_COLOR_CARD, foreground=_COLOR_TEXT)
        style.configure("Card.TLabelframe", background=_COLOR_CARD, bordercolor="#dbe2ea")
        style.configure(
            "Card.TLabelframe.Label",
            background=_COLOR_CARD,
            foreground=_COLOR_PRIMARY,
            font=(_FONT, 10, "bold"),
        )
        style.configure("Title.TLabel", font=(_FONT, 19, "bold"), foreground=_COLOR_TEXT)
        style.configure("Sub.TLabel", font=(_FONT, 9), foreground=_COLOR_MUTED)
        style.configure("Hint.TLabel", font=(_FONT, 9), foreground=_COLOR_MUTED)
        style.configure("Idle.TLabel", font=(_FONT, 10, "bold"), foreground=_COLOR_MUTED)
        style.configure(
            "Running.TLabel", font=(_FONT, 11, "bold"), foreground=_COLOR_SUCCESS
        )
        style.configure("Primary.TButton", font=(_FONT, 10, "bold"), foreground="#ffffff")
        style.map("Primary.TButton", background=[("!disabled", _COLOR_PRIMARY)])
        style.configure(
            "Success.TButton", font=(_FONT, 10, "bold"), foreground="#ffffff"
        )
        style.map("Success.TButton", background=[("!disabled", _COLOR_SUCCESS)])
        style.configure("Quiet.TFrame", background=_COLOR_CARD)

        self.root.configure(background=_COLOR_BG)
        main = ttk.Frame(self.root, padding=PAD, style="Quiet.TFrame")
        main.pack(fill=tk.BOTH, expand=True)

        # 顶部标题区（标题 + 副标题），与状态条分开，信息层级更清晰。
        title_box = ttk.Frame(main, style="Quiet.TFrame")
        title_box.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(title_box, text=WINDOW_TITLE, style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(title_box, text=WINDOW_SUBTITLE, style="Sub.TLabel").pack(
            anchor=tk.W, pady=(2, 0)
        )

        # 全局状态条：所有异步动作的一句话反馈。
        status = ttk.Label(main, textvariable=self._status, style="Hint.TLabel")
        status.pack(anchor=tk.W, pady=(0, PAD))

        # 分级目录：常用操作放首页，低频/只读内容收进二级标签，避免主页面堆砌。
        notebook = ttk.Notebook(main)
        notebook.pack(fill=tk.BOTH, expand=True, pady=(0, PAD))
        tab_service = ttk.Frame(notebook, padding=PAD, style="Quiet.TFrame")
        tab_env = ttk.Frame(notebook, padding=PAD, style="Quiet.TFrame")
        tab_settings = ttk.Frame(notebook, padding=PAD, style="Quiet.TFrame")
        notebook.add(tab_service, text="服务与更新")
        notebook.add(tab_env, text="环境信息")
        notebook.add(tab_settings, text="定时与设置")

        # 一级标签：主服务卡片 + 更新卡片（常用操作）。
        service_frame = ttk.LabelFrame(
            tab_service, text="主服务", padding=PAD, style="Card.TLabelframe"
        )
        service_frame.pack(fill=tk.X, pady=(0, PAD))
        self._service_label = ttk.Label(
            service_frame, textvariable=self._service_status, style="Idle.TLabel"
        )
        self._service_label.grid(row=0, column=0, columnspan=2, sticky=tk.W)
        self._start_button = ttk.Button(
            service_frame,
            text="启动服务",
            command=self._start_main_app,
            style="Primary.TButton",
        )
        self._start_button.grid(row=1, column=0, sticky=tk.EW, padx=(0, 6), pady=(10, 0))
        self._stop_button = ttk.Button(
            service_frame, text="关闭服务", command=self._stop_main_app
        )
        self._stop_button.grid(row=1, column=1, sticky=tk.EW, pady=(10, 0))
        self._stop_button.state(["disabled"])
        service_frame.columnconfigure(0, weight=1)
        service_frame.columnconfigure(1, weight=1)

        # 更新卡片：客户端热更新与活动脚本包统一在这里检测、显示进度并更新。
        update_frame = ttk.LabelFrame(
            tab_service, text="更新", padding=PAD, style="Card.TLabelframe"
        )
        update_frame.pack(fill=tk.X, pady=(0, PAD))
        self._update_check_button = ttk.Button(
            update_frame, text="检查更新", command=self._check_updates_async
        )
        self._update_check_button.grid(row=0, column=0, sticky=tk.W)
        self._update_apply_button = ttk.Button(
            update_frame, text="立即更新", command=self._apply_updates_async
        )
        self._update_apply_button.grid(row=0, column=1, sticky=tk.W, padx=(6, 0))
        self._update_apply_button.state(["disabled"])
        ttk.Label(
            update_frame, textvariable=self._update_status, style="Hint.TLabel"
        ).grid(row=0, column=2, sticky=tk.EW, padx=(10, 0))
        self._update_progress = ttk.Progressbar(
            update_frame, mode="determinate", maximum=100, value=0
        )
        self._update_progress.grid(
            row=1, column=0, columnspan=3, sticky=tk.EW, pady=(8, 0)
        )
        update_frame.columnconfigure(2, weight=1)

        # 二级标签：环境信息（含版本号、客户端/活动最后更新时间）+ 浏览器内核动作。
        env_frame = ttk.LabelFrame(
            tab_env, text="环境信息", padding=PAD, style="Card.TLabelframe"
        )
        env_frame.pack(fill=tk.BOTH, expand=True)
        self._info_label = ttk.Label(
            env_frame, textvariable=self._info, justify=tk.LEFT, anchor=tk.NW
        )
        self._info_label.pack(fill=tk.BOTH, expand=True)

        actions = ttk.Frame(tab_env, style="Quiet.TFrame")
        actions.pack(fill=tk.X, pady=(PAD, 0))
        ttk.Button(actions, text="检测环境", command=self._refresh_environment_async).grid(
            row=0, column=0, sticky=tk.EW, padx=(0, 6), pady=4
        )
        # 浏览器动作区由检测结果驱动：已安装显示就绪文案，未安装才出现下载按钮。
        browser_action = ttk.Frame(actions, style="Quiet.TFrame")
        browser_action.grid(row=0, column=1, columnspan=2, sticky=tk.EW, padx=(6, 0), pady=4)
        ttk.Label(browser_action, textvariable=self._browser_action_text).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._browser_action_button = ttk.Button(
            browser_action, text="下载浏览器", command=self._download_browser_async
        )
        # 说明常驻显示（不随安装状态隐藏）：回答「到底要不要下载」。
        self._browser_help_button = ttk.Button(
            browser_action, text="浏览器内核说明", command=self._show_browser_help
        )
        self._browser_help_button.pack(side=tk.LEFT, padx=(12, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=2)

        # 二级标签：定时领取、开机自启与后台运行（低频设置）。
        schedule = ttk.LabelFrame(
            tab_settings, text="定时领取", padding=PAD, style="Card.TLabelframe"
        )
        schedule.pack(fill=tk.X, pady=(0, PAD))
        ttk.Label(schedule, text="每天").grid(row=0, column=0, padx=(0, 4))
        ttk.Spinbox(
            schedule, from_=0, to=23, width=4, textvariable=self._hour
        ).grid(row=0, column=1)
        ttk.Label(schedule, text=":").grid(row=0, column=2, padx=2)
        ttk.Spinbox(
            schedule, from_=0, to=59, width=4, textvariable=self._minute
        ).grid(row=0, column=3)
        ttk.Button(schedule, text="设置定时任务", command=self._set_schedule).grid(
            row=0, column=4, padx=(12, 6)
        )
        ttk.Button(schedule, text="取消", command=self._remove_schedule).grid(
            row=0, column=5
        )
        ttk.Button(schedule, text="说明", command=self._show_schedule_help).grid(
            row=0, column=6, padx=(6, 0)
        )

        options = ttk.LabelFrame(
            tab_settings, text="启动选项", padding=PAD, style="Card.TLabelframe"
        )
        options.pack(fill=tk.X)
        _checkbutton(
            options, "开机自动启动", self._autostart, self._toggle_autostart
        ).pack(side=tk.LEFT, pady=4)
        _checkbutton(
            options, "后台运行", self._background_var, self._toggle_background
        ).pack(side=tk.LEFT, padx=(24, 0), pady=4)

        footer = ttk.Frame(main, style="Quiet.TFrame")
        footer.pack(fill=tk.X)
        ttk.Button(footer, text="退出", command=self._on_close).pack(side=tk.RIGHT)

    # ---- 队列与线程 ----

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "env":
                    self._info.set("\n".join(payload.lines()))
                    self._status.set("环境检测完成")
                    self._render_browser_action(payload.browser_installed)
                elif kind == "download":
                    self._status.set(payload.message)
                    self._render_browser_action(payload.ok)
                    if payload.ok:
                        self._refresh_environment_async()
                        messagebox.showinfo("下载浏览器", payload.message)
                    else:
                        messagebox.showerror("下载浏览器", payload.message)
                elif kind == "task":
                    self._status.set(payload.message)
                    messagebox.showinfo("定时任务", payload.message)
                elif kind == "service":
                    self._status.set(payload.message)
                    self._refresh_service_state()
                    if not payload.ok:
                        self._notice_on_start = False
                        self._quit_on_stop = False
                        messagebox.showerror("主服务", payload.message)
                    elif self._quit_on_stop:
                        self._quit_on_stop = False
                        self.root.quit()
                    elif self._notice_on_start:
                        # 刚点过「启动服务」且成功：弹一次引导，直接告诉用户去点
                        # 已变成「打开应用主页」的按钮，解决「看不到状态变化」。
                        self._notice_on_start = False
                        messagebox.showinfo(
                            "服务已启动",
                            "主服务已在后台运行。\n\n"
                            "请点击面板上绿色的「打开应用主页」按钮进入界面；"
                            "退出时会询问是否同时关闭后台服务。",
                        )
                elif kind == "update_stage":
                    self._update_status.set(str(payload))
                elif kind in ("update_check", "update_apply"):
                    self._finish_update(dict(payload), checking=kind == "update_check")
        except queue.Empty:
            pass
        self._refresh_service_state()
        self.root.after(200, self._poll_queue)

    def _run_in_thread(self, action: Callable[[], Any], kind: str) -> None:
        def worker() -> None:
            try:
                self._queue.put((kind, action()))
            except Exception as exc:  # noqa: BLE001  线程异常必须回传，否则界面无响应
                self._queue.put((kind, service.ServiceStatus(False, str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    # ---- 按钮回调 ----

    def _refresh_environment_async(self) -> None:
        self._status.set("正在检测环境…")
        self._run_in_thread(environment.detect_environment, "env")

    def _render_browser_action(self, installed: bool) -> None:
        """按检测结果切换浏览器动作区：就绪文案或下载按钮。"""
        if self._browser_action_button is None:
            return
        if installed:
            self._browser_action_text.set("浏览器内核：已就绪")
            self._browser_action_button.pack_forget()
        else:
            self._browser_action_text.set("浏览器内核：未安装（可选下载）")
            # 下载按钮放在说明按钮左侧（before），保证两者相邻且顺序稳定。
            self._browser_action_button.pack(side=tk.LEFT, before=self._browser_help_button)

    def _download_browser_async(self) -> None:
        if browser_manager.chromium_installed():
            messagebox.showinfo("下载浏览器", "浏览器内核已安装，无需重复下载")
            return
        self._browser_action_text.set("浏览器内核：下载中…")
        if self._browser_action_button is not None:
            self._browser_action_button.pack_forget()
        self._status.set("正在下载浏览器内核（约 130MB），请稍候…")
        self._run_in_thread(browser_manager.install_chromium, "download")

    def _set_schedule(self) -> None:
        try:
            hour, minute = int(self._hour.get()), int(self._minute.get())
        except ValueError:
            messagebox.showerror("定时任务", "时间必须是数字")
            return
        self._run_in_thread(lambda: system_tasks.schedule_daily(hour, minute), "task")

    def _remove_schedule(self) -> None:
        self._run_in_thread(system_tasks.remove_schedule, "task")

    def _show_schedule_help(self) -> None:
        """弹窗解释定时任务的调度方式、限制与验证方法。"""
        window = tk.Toplevel(self.root)
        window.title("定时领取说明")
        window.geometry("580x420")
        window.transient(self.root)
        text = tk.Text(window, wrap=tk.WORD, height=20)
        text.insert("1.0", system_tasks.SCHEDULE_HELP)
        text.configure(state="disabled")
        scroll = ttk.Scrollbar(window, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0), pady=12)
        ttk.Button(window, text="关闭", command=window.destroy).pack(pady=(0, 12))

    def _show_browser_help(self) -> None:
        """弹窗解释浏览器内核是否必需、何时才需要下载。"""
        window = tk.Toplevel(self.root)
        window.title("浏览器内核说明")
        window.geometry("560x420")
        window.transient(self.root)
        text = tk.Text(window, wrap=tk.WORD, height=20)
        text.insert("1.0", browser_manager.BROWSER_HELP)
        text.configure(state="disabled")
        scroll = ttk.Scrollbar(window, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0), pady=12)
        ttk.Button(window, text="关闭", command=window.destroy).pack(pady=(0, 12))

    def _toggle_autostart(self) -> None:
        enabled = self._autostart.get()
        result = (
            system_tasks.enable_autostart() if enabled else system_tasks.disable_autostart()
        )
        self._status.set(result.message)
        if not result.ok:
            self._autostart.set(not enabled)
            messagebox.showerror("开机自启", result.message)

    def _toggle_background(self) -> None:
        enabled = self._background_var.get()
        service.save_background_pref(enabled)
        self._status.set(
            "勾选后台运行：退出时可保留服务并最小化到任务栏"
            if enabled
            else "未勾选后台运行：退出时将直接关闭后台服务并彻底退出"
        )

    # ---- 主服务 ----

    def _refresh_service_state(self) -> None:
        """轮询子进程状态并同步按钮；只在 tkinter 主线程调用。

        状态切换时同步三处反馈：状态条文案+配色、主按钮文案+配色、启动成功的一次性引导。
        """
        running = self._service.is_running()
        if running != self._service_was_running:
            self._service_was_running = running
            if running:
                self._service_status.set("● 主服务：后台运行中 — 点下方按钮打开主页")
                if self._service_label is not None:
                    self._service_label.configure(style="Running.TLabel")
            else:
                self._service_status.set("○ 主服务：未启动")
                if self._service_label is not None:
                    self._service_label.configure(style="Idle.TLabel")
        if self._start_button is not None:
            # 未运行=启动服务；后台运行中=打开应用主页（同一个按钮就地切换）。
            # 运行中改用绿色高亮，让「按钮已变为打开主页」一眼可见。
            self._start_button.configure(
                text="打开应用主页" if running else "启动服务",
                command=self._open_homepage if running else self._start_main_app,
                style="Success.TButton" if running else "Primary.TButton",
                state=tk.NORMAL,
            )
        if self._stop_button is not None:
            self._stop_button.configure(state=tk.NORMAL if running else tk.DISABLED)

    def _start_main_app(self) -> None:
        self._status.set("正在后台启动服务…")
        self._notice_on_start = True
        self._run_in_thread(self._service.start, "service")

    def _stop_main_app(self) -> None:
        self._status.set("正在关闭主服务…")
        self._run_in_thread(self._service.stop, "service")

    def _open_homepage(self) -> None:
        """服务后台运行时，按需打开浏览器访问（不随启动自动弹出）。"""
        import webbrowser

        url = service.service_url()
        webbrowser.open(url)
        self._status.set(f"已打开应用主页：{url}")

    # ---- 更新检测与下载（客户端热更新 + 活动脚本包） ----

    def _start_update_progress(self, text: str) -> None:
        self._update_busy = True
        self._update_status.set(text)
        if self._update_check_button is not None:
            self._update_check_button.state(["disabled"])
        if self._update_apply_button is not None:
            self._update_apply_button.state(["disabled"])
        if self._update_progress is not None:
            self._update_progress.configure(mode="indeterminate", value=0)
            self._update_progress.start(8)

    @staticmethod
    def _update_settings() -> Any:
        """初始化更新检查所需的最小运行环境（不导入 NiceGUI）。"""
        from app.config import get_settings, validate_for_runtime
        from app.db import ensure_schema, init_db

        settings = get_settings()
        validate_for_runtime(settings)
        init_db(settings.database_url, debug=settings.debug)
        ensure_schema()
        return settings

    def _check_updates_async(self) -> None:
        """后台只读检查客户端热更新与活动脚本包，不下载、不写盘。"""
        if self._update_busy:
            return
        self._start_update_progress("正在检查更新…")

        def job() -> dict[str, Any]:
            try:
                from app import app_update
                from app.activities import remote

                settings = self._update_settings()
                pending: dict[str, int] = {}
                if settings.license_sync_on_start:
                    if app_update.boot_supported():
                        self._queue.put(("update_stage", "正在检查客户端热更新…"))
                        check = app_update.check_update(settings, timeout=3.0)
                        if check.available:
                            pending["client"] = check.version
                    self._queue.put(("update_stage", "正在检查活动脚本包…"))
                    activity_check = remote.check_update(settings, timeout=3.0)
                    if activity_check.available:
                        pending["activity"] = activity_check.version
                return {"ok": True, "pending": pending}
            except Exception as exc:  # noqa: BLE001 - 检查失败不阻塞面板
                return {"ok": False, "message": f"检查更新失败：{exc}", "pending": {}}

        self._run_in_thread(job, "update_check")

    def _apply_updates_async(self) -> None:
        """后台下载并校验客户端热更新与活动脚本包，逐阶段回传进度。"""
        if self._update_busy or not self._pending_updates:
            return
        self._start_update_progress("正在下载更新…")
        pending = dict(self._pending_updates)

        def job() -> dict[str, Any]:
            try:
                from app import app_update
                from app.activities import remote

                settings = self._update_settings()
                done: list[str] = []
                if "client" in pending:
                    client_result = app_update.sync_on_start(
                        settings,
                        timeout=15.0,
                        on_progress=lambda text: self._queue.put(
                            ("update_stage", f"客户端更新：{text}")
                        ),
                    )
                    if not client_result.ok:
                        return {
                            "ok": False,
                            "message": f"客户端更新失败：{client_result.reason}",
                            "pending": pending,
                        }
                    if client_result.updated:
                        done.append(f"客户端热更新 v{client_result.version}（重启启动器后生效）")
                    else:
                        done.append("客户端已是最新版本")
                if "activity" in pending:
                    activity_result = remote.sync_on_start(
                        settings,
                        timeout=15.0,
                        on_progress=lambda text: self._queue.put(
                            ("update_stage", f"活动脚本更新：{text}")
                        ),
                    )
                    if not activity_result.ok:
                        return {
                            "ok": False,
                            "message": f"活动脚本更新失败：{activity_result.reason}",
                            "pending": pending,
                        }
                    if activity_result.updated:
                        done.append(
                            f"活动脚本 v{activity_result.version}（{activity_result.files} 个活动）"
                        )
                    else:
                        done.append("活动脚本已是最新版本")
                return {"ok": True, "message": "；".join(done), "pending": {}}
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "message": f"更新失败：{exc}",
                    "pending": pending,
                }

        self._run_in_thread(job, "update_apply")

    def _finish_update(self, payload: dict[str, Any], *, checking: bool) -> None:
        """更新线程收尾：停进度条、置 100%/0%、刷新状态并提示结果。"""
        ok = bool(payload.get("ok"))
        if self._update_progress is not None:
            self._update_progress.stop()
            self._update_progress.configure(mode="determinate", value=100 if ok else 0)
        self._update_busy = False
        if self._update_check_button is not None:
            self._update_check_button.state(["!disabled"])
        self._pending_updates = dict(payload.get("pending") or {})
        if checking:
            if self._pending_updates:
                parts: list[str] = []
                if "client" in self._pending_updates:
                    parts.append(f"客户端 v{self._pending_updates['client']}")
                if "activity" in self._pending_updates:
                    parts.append(f"活动脚本 v{self._pending_updates['activity']}")
                self._update_status.set("发现更新：" + "、".join(parts) + "，点「立即更新」")
            else:
                self._update_status.set(payload.get("message") or "已是最新版本")
        else:
            message = payload.get("message") or ("更新完成" if ok else "更新失败")
            self._update_status.set(message)
            if ok:
                messagebox.showinfo("更新完成", message)
            else:
                messagebox.showerror("更新失败", message)
        if self._update_apply_button is not None:
            self._update_apply_button.state(
                ["!disabled"] if self._pending_updates else ["disabled"]
            )

    def _stop_and_quit(self) -> None:
        """异步关闭后台服务，完成后由 _poll_queue 结束主循环。"""
        self._quit_on_stop = True
        self._run_in_thread(self._service.stop, "service")

    def _on_close(self) -> None:
        """处理「退出」与窗口关闭按钮。

        - 服务未运行：直接退出；
        - 未勾选「后台运行」：直接停止服务并彻底退出，不弹窗；
        - 勾选「后台运行」：询问是否同时关闭后台服务；选「是」彻底退出，
          选「否」最小化到任务栏（服务继续后台运行，点任务栏图标可恢复面板），
          选「取消」返回面板。
        """
        if not self._service.is_running():
            self.root.quit()
            return
        if not self._background_var.get():
            self._status.set("正在关闭主服务并退出…")
            self._stop_and_quit()
            return
        answer = messagebox.askyesnocancel(
            "退出",
            "后台服务仍在运行，是否同时关闭后台服务？\n\n"
            "「是」：关闭后台服务并彻底退出\n"
            "「否」：最小化到任务栏，服务继续后台运行\n"
            "「取消」：返回面板",
            icon=messagebox.QUESTION,
            default=messagebox.NO,
        )
        if answer is None:
            return
        if answer:
            self._status.set("正在关闭主服务并退出…")
            self._stop_and_quit()
        else:
            self.root.iconify()
            self._status.set("已最小化到任务栏，后台服务继续运行")

    def run(self) -> None:
        """显示面板；主服务由面板自己管理，退出面板后返回。"""
        self.root.mainloop()
        self.root.destroy()


def show_launcher() -> None:
    """启动桌面设置面板。"""
    Launcher().run()
