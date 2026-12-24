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
# 高度必须容纳全部控件（含 10 行环境信息与底部「开机自启 / 退出」）：
# 早期 620x560 会把底部两个按钮裁到窗口外。窗口禁止缩放，尺寸取一次静态值。
WINDOW_SIZE = "680x780"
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

        self._build_widgets()
        self._poll_queue()
        self._refresh_environment_async()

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
        title_box.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(title_box, text=WINDOW_TITLE, style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(title_box, text=WINDOW_SUBTITLE, style="Sub.TLabel").pack(
            anchor=tk.W, pady=(2, 0)
        )

        # 全局状态条：所有异步动作的一句话反馈。
        status = ttk.Label(main, textvariable=self._status, style="Hint.TLabel")
        status.pack(anchor=tk.W, pady=(0, PAD))

        # 主服务卡片：状态条 + 两个主按钮，运行中主按钮变绿并改文案。
        service_frame = ttk.LabelFrame(main, text="主服务", padding=PAD, style="Card.TLabelframe")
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

        env_frame = ttk.LabelFrame(
            main, text="环境信息", padding=PAD, style="Card.TLabelframe"
        )
        env_frame.pack(fill=tk.BOTH, expand=True)
        self._info_label = ttk.Label(
            env_frame, textvariable=self._info, justify=tk.LEFT, anchor=tk.NW
        )
        self._info_label.pack(fill=tk.BOTH, expand=True)

        actions = ttk.Frame(main, style="Quiet.TFrame")
        actions.pack(fill=tk.X, pady=(PAD, 0))

        ttk.Button(actions, text="检测环境", command=self._refresh_environment_async).grid(
            row=0, column=0, sticky=tk.EW, padx=(0, 6), pady=4
        )
        # 浏览器动作区由检测结果驱动：已安装显示就绪文案，未安装才出现下载按钮。
        # 不在检测前常驻「下载浏览器」，避免用户误点重复下载。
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

        schedule = ttk.LabelFrame(
            main, text="定时领取", padding=PAD, style="Card.TLabelframe"
        )
        schedule.pack(fill=tk.X, pady=(PAD, 0))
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

        footer = ttk.Frame(main, style="Quiet.TFrame")
        footer.pack(fill=tk.X, pady=(PAD, 0))
        ttk.Checkbutton(
            footer,
            text="开机自动启动",
            variable=self._autostart,
            command=self._toggle_autostart,
        ).pack(side=tk.LEFT)
        ttk.Checkbutton(
            footer,
            text="后台运行",
            variable=self._background_var,
            command=self._toggle_background,
        ).pack(side=tk.LEFT, padx=(16, 0))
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
            self._browser_action_text.set("浏览器内核：未安装")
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
