"""tkinter + ttk 桌面设置面板。

设计原则：
- 只在本模块内部 import tkinter，避免无 GUI 环境导入主程序时报错；
- 所有耗时动作（环境检测、下载浏览器）放后台线程，结果通过队列回主线程刷新，
  不阻塞 UI 事件循环；
- 「启动主程序」退出启动器后由入口启动 Web UI（浏览器），不在 GUI 内嵌服务。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from app.desktop import browser_manager, environment, system_tasks

WINDOW_TITLE = "DNF 蚊子腿助手"
WINDOW_SIZE = "620x560"
MIN_SIZE = (520, 460)
PAD = 12


class Launcher:
    """桌面设置面板主窗口。"""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.geometry(WINDOW_SIZE)
        self.root.minsize(*MIN_SIZE)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._status = tk.StringVar(value="就绪")
        self._hour = tk.StringVar(value=str(system_tasks.DEFAULT_HOUR))
        self._minute = tk.StringVar(value=str(system_tasks.DEFAULT_MINUTE))
        self._autostart = tk.BooleanVar(value=system_tasks.autostart_enabled())
        self._info = tk.StringVar(value="")
        self._browser_action_text = tk.StringVar(value="")
        self._start_requested = False
        self._browser_action_button: ttk.Button | None = None

        self._build_widgets()
        self._poll_queue()
        self._refresh_environment_async()

    # ---- 界面构建 ----

    def _build_widgets(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")

        main = ttk.Frame(self.root, padding=PAD)
        main.pack(fill=tk.BOTH, expand=True)

        header = ttk.Label(
            main, text=WINDOW_TITLE, font=("TkDefaultFont", 16, "bold")
        )
        header.pack(anchor=tk.W, pady=(0, PAD))

        status = ttk.Label(main, textvariable=self._status, foreground="#2a7")
        status.pack(anchor=tk.W, pady=(0, PAD))

        env_frame = ttk.LabelFrame(main, text="环境信息", padding=PAD)
        env_frame.pack(fill=tk.BOTH, expand=True)
        self._info_label = ttk.Label(
            env_frame, textvariable=self._info, justify=tk.LEFT, anchor=tk.NW
        )
        self._info_label.pack(fill=tk.BOTH, expand=True)

        actions = ttk.Frame(main)
        actions.pack(fill=tk.X, pady=(PAD, 0))

        ttk.Button(actions, text="检测环境", command=self._refresh_environment_async).grid(
            row=0, column=0, sticky=tk.EW, padx=(0, 6), pady=4
        )
        # 浏览器动作区由检测结果驱动：已安装显示就绪文案，未安装才出现下载按钮。
        # 不在检测前常驻「下载浏览器」，避免用户误点重复下载。
        browser_action = ttk.Frame(actions)
        browser_action.grid(row=0, column=1, columnspan=2, sticky=tk.EW, padx=(6, 0), pady=4)
        ttk.Label(browser_action, textvariable=self._browser_action_text).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._browser_action_button = ttk.Button(
            browser_action, text="下载浏览器", command=self._download_browser_async
        )
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=2)

        schedule = ttk.LabelFrame(main, text="定时领取", padding=PAD)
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

        autostart = ttk.Checkbutton(
            main,
            text="开机自动启动",
            variable=self._autostart,
            command=self._toggle_autostart,
        )
        autostart.pack(anchor=tk.W, pady=(PAD, 0))

        footer = ttk.Frame(main)
        footer.pack(fill=tk.X, pady=(PAD, 0))
        ttk.Button(footer, text="退出", command=self._on_close).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(footer, text="启动主程序", command=self._start_main_app).pack(
            side=tk.RIGHT
        )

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
        except queue.Empty:
            pass
        self.root.after(200, self._poll_queue)

    def _run_in_thread(self, action: Callable[[], Any], kind: str) -> None:
        def worker() -> None:
            try:
                self._queue.put((kind, action()))
            except Exception as exc:  # noqa: BLE001  线程异常必须回传，否则界面无响应
                self._queue.put((kind, type("Result", (), {"ok": False, "message": str(exc)})()))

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
            self._browser_action_button.pack(side=tk.LEFT)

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

    def _toggle_autostart(self) -> None:
        enabled = self._autostart.get()
        result = (
            system_tasks.enable_autostart() if enabled else system_tasks.disable_autostart()
        )
        self._status.set(result.message)
        if not result.ok:
            self._autostart.set(not enabled)
            messagebox.showerror("开机自启", result.message)

    def _start_main_app(self) -> None:
        self._start_requested = True
        self.root.quit()

    def _on_close(self) -> None:
        self._start_requested = False
        self.root.quit()

    def run(self) -> bool:
        """显示面板，返回是否需要启动主程序（浏览器 Web UI）。"""
        self.root.mainloop()
        self.root.destroy()
        return self._start_requested


def show_launcher() -> bool:
    """启动桌面设置面板；返回 True 表示用户点了「启动主程序」。"""
    return Launcher().run()
