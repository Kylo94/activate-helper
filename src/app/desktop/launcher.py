"""tkinter + ttk 桌面设置面板。

设计原则：
- 只在本模块内部 import tkinter，避免无 GUI 环境导入主程序时报错；
- 所有耗时动作（环境检测、下载浏览器、启动/关闭主服务）放后台线程，结果通过队列回主线程刷新；
- Web UI 是阻塞服务，必须在独立子进程里运行；tkinter 主页面保持可响应，
  并提供启动、状态显示与关闭服务。

视觉（设计系统 v2，现代圆角控件）：
- 三层表面：画布 #f5f7fb → 卡片 #ffffff → 描边 #e2e8f0；语义色均满足 WCAG AA 对比度；
- 圆角卡片 / 圆角按钮 / 胶囊徽章 / 悬停反馈，统一字体与 8pt 间距；
- 三层信息架构：常驻状态带（版本/服务状态）→ 一级操作（服务与更新）→ 分级目录（计划任务 / 诊断）；
- 启动服务后不弹窗，主按钮就地变绿并提示「打开应用主页」。
"""

from __future__ import annotations

import os
import queue
import re
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from app.desktop import browser_manager, data_manager, environment, service, system_tasks

WINDOW_TITLE = "DNF 蚊子腿助手"
WINDOW_SUBTITLE = "轻量后台 · 定时领取 · 活动更新"
# 窗口禁止缩放；侧栏分级导航（含底部最近更新摘要）+ 右侧内容区后，680×520 可完整容纳。
WINDOW_SIZE = "700x580"
PAD = 12
SIDEBAR_WIDTH = 168

# ---- Design Tokens：色彩（浅色卡片式，语义色满足 WCAG AA 4.5:1）----
_COLOR_BG = "#f5f7fb"          # 画布
_COLOR_CARD = "#ffffff"        # 卡片 / 顶栏
_COLOR_SIDEBAR = "#f8fafc"     # 侧栏表面
_COLOR_BORDER = "#e2e8f0"      # 轻描边
_COLOR_PRIMARY = "#2563eb"     # 主操作（5.17:1 on white）
_COLOR_PRIMARY_HOVER = "#1d4ed8"
_COLOR_PRIMARY_SOFT = "#e8f0fe"
_COLOR_SUCCESS = "#15803d"     # 成功 / 运行中（5.02:1 on white）
_COLOR_SUCCESS_HOVER = "#166534"
_COLOR_SUCCESS_SOFT = "#e7f6ec"
_COLOR_MUTED = "#64748b"       # 次要文字（4.76:1 on white）
_COLOR_TEXT = "#1e293b"        # 正文
_COLOR_IDLE_BG = "#eef2f7"     # 未启动胶囊
_COLOR_HOVER = "#f1f5f9"

# ---- Design Tokens：字体、圆角、尺寸 ----
_FONT_FAMILY = (
    "PingFang SC" if sys.platform == "darwin"
    else "Microsoft YaHei UI" if sys.platform == "win32"
    else "Noto Sans CJK SC"
)
_RADIUS_CARD = 12
_RADIUS_BTN = 8
_BTN_HEIGHT = 32


def _font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    return (_FONT_FAMILY, size, weight)


def _estimate_text_width(text: str, size: int = 9) -> int:
    """估算胶囊文本像素宽度，不依赖 ``tkinter.font``。

    PyInstaller 打包版只收了 ``tkinter`` / ``ttk`` / ``messagebox``，没有
    ``tkinter.font`` 子模块；热更新后的启动器不能直接导入它，否则打包版
    启动即报 ``cannot import name 'font' from 'tkinter'``。这里按 pt→px
    与全角/半角字符宽度保守估算，宁可略宽也不裁字。
    """
    px = size * 4 / 3
    width = sum(px * (1.0 if ord(ch) > 0x2E80 else 0.65) for ch in text)
    return int(width) + 24


def _round_rect(
    canvas: tk.Canvas,
    x1: float, y1: float, x2: float, y2: float, radius: float,
    fill: str = "", outline: str = "", width: int = 1,
) -> list[int]:
    """用「矩形 + 四角实心圆」绘制圆角矩形；描边用双层填充实现（跨平台无锯齿）。"""
    r = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))

    def solid(ax1: float, ay1: float, ax2: float, ay2: float, rr: float,
              color: str) -> list[int]:
        if not color:
            return []
        if rr <= 0.5:
            return [canvas.create_rectangle(ax1, ay1, ax2, ay2, fill=color, outline="")]
        items = [
            canvas.create_rectangle(ax1 + rr, ay1, ax2 - rr, ay2, fill=color, outline=""),
            canvas.create_rectangle(ax1, ay1 + rr, ax2, ay2 - rr, fill=color, outline=""),
        ]
        for bx1, by1 in (
            (ax1, ay1), (ax2 - 2 * rr, ay1),
            (ax1, ay2 - 2 * rr), (ax2 - 2 * rr, ay2 - 2 * rr),
        ):
            items.append(canvas.create_oval(
                bx1, by1, bx1 + 2 * rr, by1 + 2 * rr, fill=color, outline="",
            ))
        return items

    if outline:
        inner = fill or str(canvas.cget("background"))
        return (
            solid(x1, y1, x2, y2, r, outline)
            + solid(x1 + width, y1 + width, x2 - width, y2 - width,
                    max(0.0, r - width), inner)
        )
    return solid(x1, y1, x2, y2, r, fill)


def _parent_bg(parent: Any, default: str = _COLOR_CARD) -> str:
    try:
        return str(parent.cget("background"))
    except Exception:  # noqa: BLE001 - 测试替身可能没有 cget
        return default


class _RoundButton(tk.Canvas):
    """现代圆角按钮：支持主色/成功/次级/幽灵四种变体与悬停、禁用态。"""

    _PALETTE: dict[str, tuple[str, str, str, str]] = {
        # variant: (常态底, 悬停底, 文字色, 描边色)
        "primary": (_COLOR_PRIMARY, _COLOR_PRIMARY_HOVER, "#ffffff", _COLOR_PRIMARY),
        "success": (_COLOR_SUCCESS, _COLOR_SUCCESS_HOVER, "#ffffff", _COLOR_SUCCESS),
        "secondary": (_COLOR_CARD, _COLOR_PRIMARY_SOFT, _COLOR_TEXT, _COLOR_BORDER),
        "ghost": (_COLOR_CARD, _COLOR_HOVER, _COLOR_MUTED, _COLOR_CARD),
    }

    def __init__(
        self,
        parent: Any,
        text: str = "",
        command: Callable[[], None] | None = None,
        variant: str = "secondary",
        width: int = 96,
        height: int = _BTN_HEIGHT,
    ) -> None:
        self._canvas_bg = _parent_bg(parent)
        super().__init__(
            parent, width=width, height=height, bd=0, highlightthickness=0,
            background=self._canvas_bg, cursor="hand2",
        )
        self._text = text
        self._command = command
        self._variant = variant
        self._disabled = False
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _draw(self) -> None:
        self.delete("all")
        w, h = max(self.winfo_width(), 1), max(self.winfo_height(), 1)
        bg, hover_bg, fg, outline = self._PALETTE.get(
            self._variant, self._PALETTE["secondary"]
        )
        if self._disabled:
            bg, fg, outline = _COLOR_IDLE_BG, _COLOR_MUTED, _COLOR_IDLE_BG
        elif self._hover:
            bg = hover_bg
        _round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, _RADIUS_BTN,
                    fill=bg, outline=outline)
        self.create_text(w / 2, h / 2, text=self._text, fill=fg,
                         font=_font(10, "bold"))

    def set(
        self,
        *,
        text: str | None = None,
        command: Callable[[], None] | None = None,
        variant: str | None = None,
        disabled: bool | None = None,
    ) -> None:
        if text is not None:
            self._text = text
        if command is not None:
            self._command = command
        if variant is not None:
            self._variant = variant
        if disabled is not None:
            self._disabled = disabled
            self.configure(cursor="arrow" if disabled else "hand2")
        self._draw()

    def state(self, spec: list[str]) -> None:
        """兼容旧 ttk.Button.state(['disabled'] / ['!disabled']) 调用。"""
        self.set(disabled="disabled" in spec)

    def _on_enter(self, _event: Any) -> None:
        self._hover = not self._disabled
        self._draw()

    def _on_leave(self, _event: Any) -> None:
        self._hover = False
        self._draw()

    def _on_click(self, _event: Any) -> None:
        if not self._disabled and self._command is not None:
            self._command()


class _Pill(tk.Canvas):
    """圆角状态胶囊：用于版本号与服务状态，支持动态改文案与配色。"""

    def __init__(self, parent: Any, text: str = "", fg: str = _COLOR_MUTED,
                 bg: str = _COLOR_IDLE_BG) -> None:
        self._canvas_bg = _parent_bg(parent)
        super().__init__(
            parent, width=80, height=24, bd=0, highlightthickness=0,
            background=self._canvas_bg,
        )
        self._text, self._fg, self._bg = text, fg, bg
        self.bind("<Configure>", lambda _e: self._draw())
        self.set(text=text, fg=fg, bg=bg)

    def set(self, *, text: str, fg: str = _COLOR_MUTED, bg: str = _COLOR_IDLE_BG) -> None:
        self._text, self._fg, self._bg = text, fg, bg
        # 额外留出边距，避免 Windows DPI / 字体差异下胶囊文字溢出压到相邻控件
        width = _estimate_text_width(text, 9) + 18
        self.configure(width=max(60, width))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = max(self.winfo_width(), 1), max(self.winfo_height(), 1)
        _round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, h / 2,
                    fill=self._bg, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=self._fg,
                         font=_font(9, "bold"))


def _card(parent: Any, title: str = "", **pack_kw: Any) -> tk.Frame:
    """圆角卡片容器：圆角背景由 Canvas 绘制，内容 Frame 内缩以避免覆盖圆角。"""
    outer = tk.Frame(parent, background=_parent_bg(parent))
    outer.pack(**pack_kw)
    canvas = tk.Canvas(outer, highlightthickness=0, bd=0,
                       background=outer.cget("background"))
    canvas.place(x=0, y=0, relwidth=1, relheight=1)
    def _repaint(e: Any) -> None:
        canvas.delete("all")
        _round_rect(canvas, 1, 1, e.width - 1, e.height - 1,
                    _RADIUS_CARD, fill=_COLOR_CARD, outline=_COLOR_BORDER)

    canvas.bind("<Configure>", _repaint)
    body = tk.Frame(outer, background=_COLOR_CARD)
    body.grid(row=0, column=0, sticky="nsew", padx=14, pady=(12, 14))
    outer.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    if title:
        tk.Label(body, text=title, background=_COLOR_CARD,
                 foreground=_COLOR_PRIMARY, font=_font(10, "bold"),
                 anchor=tk.W).pack(fill=tk.X, pady=(0, 8))
    return body


def configure_window(root: Any, geometry: str = WINDOW_SIZE) -> None:
    """固定窗口尺寸、禁用缩放，并摆放在屏幕正中心；root 可为测试替身。"""
    try:
        width, height = (int(part) for part in geometry.lower().split("x"))
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    except Exception:  # noqa: BLE001 - 测试替身可能无屏幕信息
        root.geometry(geometry)
        root.resizable(False, False)
        return
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.resizable(False, False)


def _checkbutton(
    parent: Any, text: str, variable: Any, command: Callable[[], None]
) -> Any:
    """带「✓」对号的圆角勾选控件（ttk 默认主题画的是 × 叉号，这里自绘对号）。"""
    frame = tk.Frame(parent, background=_COLOR_CARD)
    box = tk.Canvas(frame, width=18, height=18, bd=0, highlightthickness=0,
                    background=_COLOR_CARD, cursor="hand2")

    def sync(*_args: Any) -> None:
        checked = bool(variable.get())
        box.delete("all")
        _round_rect(box, 0.5, 0.5, 17.5, 17.5, 5,
                    fill=_COLOR_SUCCESS_SOFT if checked else _COLOR_CARD,
                    outline=_COLOR_SUCCESS if checked else "#cbd5e1")
        if checked:
            box.create_text(9, 9, text="✓", fill=_COLOR_SUCCESS,
                            font=_font(10, "bold"))

    def toggle(_event: Any = None) -> None:
        variable.set(not bool(variable.get()))
        command()

    caption = tk.Label(frame, text=text, background=_COLOR_CARD,
                       foreground=_COLOR_TEXT, font=_font(10), cursor="hand2")
    box.pack(side=tk.LEFT)
    caption.pack(side=tk.LEFT, padx=(6, 0))
    variable.trace_add("write", sync)
    sync()
    for widget in (frame, box, caption):
        widget.bind("<Button-1>", toggle)
    return frame

# 侧栏分级目录：按用户使用频次由高到低分组，低频/只读内容收进二级层级。
_NAV_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("常用", (("服务与更新", "overview"),)),
    ("计划任务", (("定时领取", "schedule"), ("启动选项", "options"))),
    (
        "诊断",
        (("运行环境", "environment"), ("浏览器内核", "browser"), ("数据目录", "data")),
    ),
)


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
        self._browser_action_button: _RoundButton | None = None
        self._browser_progress: ttk.Progressbar | None = None
        self._data_path_text = tk.StringVar(value="")
        self._data_usage_text = tk.StringVar(value="")
        self._data_issues_frame: tk.Frame | None = None
        self._data_card: tk.Frame | None = None
        self._data_vars: dict[str, tk.BooleanVar] = {}
        self._start_button: _RoundButton | None = None
        self._stop_button: _RoundButton | None = None
        self._service_label: _Pill | None = None
        # 更新检测与下载（客户端热更新 + 活动脚本包），全部在后台线程执行。
        self._update_status = tk.StringVar(value="尚未检查更新")
        self._update_check_button: _RoundButton | None = None
        self._update_apply_button: _RoundButton | None = None
        self._update_progress: ttk.Progressbar | None = None
        self._update_busy = False
        self._pending_updates: dict[str, int] = {}
        # 常驻状态带：当前版本徽章与服务状态胶囊，无需切换页面即可查看。
        self._version_badge_label: _Pill | None = None
        self._sidebar_summary = tk.StringVar(value="客户端：—\n活动包：—")
        self._service_hint = tk.StringVar(value="启动后可打开 Web 界面领取活动")
        self._pages: dict[str, tk.Frame] = {}
        self._nav_items: dict[str, tuple[tk.Frame, tk.Label, tk.Frame]] = {}
        self._active_page = "overview"

        self._build_widgets()
        self._poll_queue()
        self._refresh_environment_async()
        self._check_updates_async()

    # ---- 界面构建 ----

    def _build_widgets(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        # 仅进度条沿用 ttk，其余控件统一使用自绘圆角组件（无第三方依赖，可热更新）。
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=_COLOR_IDLE_BG,
            background=_COLOR_PRIMARY,
            bordercolor=_COLOR_IDLE_BG,
            lightcolor=_COLOR_PRIMARY,
            darkcolor=_COLOR_PRIMARY,
        )

        self.root.configure(background=_COLOR_BG)
        main = tk.Frame(self.root, background=_COLOR_BG)
        main.pack(fill=tk.BOTH, expand=True)

        # ---- L0 常驻状态带：版本、服务状态、一句话反馈始终可见 ----
        header = tk.Frame(
            main, background=_COLOR_CARD,
            highlightbackground=_COLOR_BORDER, highlightthickness=1, bd=0,
        )
        header.pack(fill=tk.X)
        head_top = tk.Frame(header, background=_COLOR_CARD)
        head_top.pack(fill=tk.X, padx=PAD, pady=(10, 0))
        tk.Label(
            head_top, text=WINDOW_TITLE, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(17, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            head_top, text=WINDOW_SUBTITLE, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(9),
        ).pack(side=tk.LEFT, padx=(10, 0), pady=(5, 0))
        self._service_label = _Pill(head_top, text="○ 主服务未启动")
        self._service_label.pack(side=tk.RIGHT)
        self._version_badge_label = _Pill(
            head_top, text="", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT
        )
        # 环境检测完成后才 pack，避免空胶囊占位；与右侧状态胶囊留出间距
        tk.Label(
            header, textvariable=self._status, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(fill=tk.X, padx=PAD, pady=(4, 8))

        # ---- L1/L2 主体：左侧分级导航 + 右侧内容页 ----
        body = tk.Frame(main, background=_COLOR_BG)
        body.pack(fill=tk.BOTH, expand=True)
        sidebar = tk.Frame(
            body, background=_COLOR_SIDEBAR, width=SIDEBAR_WIDTH,
            highlightbackground=_COLOR_BORDER, highlightthickness=1, bd=0,
        )
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)
        content = tk.Frame(body, background=_COLOR_BG)
        content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # 先 pack 导航项，再 pack 侧栏底部摘要：Tk pack 空间不足时会丢弃后 pack 的
        # 控件，若摘要先占位会把最后一项「浏览器内核」挤出可视区，导致入口点不到。
        for group, items in _NAV_GROUPS:
            tk.Label(
                sidebar, text=group, background=_COLOR_SIDEBAR,
                foreground=_COLOR_MUTED, font=_font(8, "bold"), anchor=tk.W,
            ).pack(fill=tk.X, padx=(14, 0), pady=(12, 4))
            for label, key in items:
                item = tk.Frame(sidebar, background=_COLOR_SIDEBAR, cursor="hand2")
                item.pack(fill=tk.X, padx=6, pady=1)
                bar = tk.Frame(item, background=_COLOR_SIDEBAR, width=3)
                bar.pack(side=tk.LEFT, fill=tk.Y)
                caption = tk.Label(
                    item, text=label, background=_COLOR_SIDEBAR,
                    foreground=_COLOR_TEXT, font=_font(10), anchor=tk.W, padx=8, pady=5,
                )
                caption.pack(side=tk.LEFT, fill=tk.X, expand=True)
                self._nav_items[key] = (item, caption, bar)

                def _nav_handler(_event: Any, page_key: str = key) -> None:
                    self._select_page(page_key)

                for widget in (item, caption, bar):
                    widget.bind("<Button-1>", _nav_handler)

        # 侧栏底部：最近更新时间常驻摘要，不必切进「运行环境」即可看到。
        summary_card = _card(
            sidebar, "最近更新", side=tk.BOTTOM, fill=tk.X, padx=8, pady=(0, 10)
        )
        tk.Label(
            summary_card, textvariable=self._sidebar_summary, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8), justify=tk.LEFT, anchor=tk.W,
        ).pack(fill=tk.X)

        for key in ("overview", "schedule", "options", "environment", "browser", "data"):
            page = tk.Frame(content, background=_COLOR_BG)
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[key] = page
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)

        # ---- 页面 1：服务与更新（一级常用操作）----
        overview = self._pages["overview"]
        service_frame = _card(overview, "主服务", fill=tk.X, pady=(0, PAD))
        tk.Label(
            service_frame, textvariable=self._service_hint, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(fill=tk.X)
        service_row = tk.Frame(service_frame, background=_COLOR_CARD)
        service_row.pack(fill=tk.X, pady=(12, 0))
        self._start_button = _RoundButton(
            service_row, text="启动服务", command=self._start_main_app,
            variant="primary", width=180,
        )
        self._start_button.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._stop_button = _RoundButton(
            service_row, text="关闭服务", command=self._stop_main_app,
            variant="secondary", width=96,
        )
        self._stop_button.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))
        self._stop_button.set(disabled=True)

        update_frame = _card(overview, "更新", fill=tk.X)
        update_row = tk.Frame(update_frame, background=_COLOR_CARD)
        update_row.pack(fill=tk.X)
        self._update_check_button = _RoundButton(
            update_row, text="检查更新", command=self._check_updates_async,
            variant="secondary", width=100,
        )
        self._update_check_button.pack(side=tk.LEFT)
        self._update_apply_button = _RoundButton(
            update_row, text="立即更新", command=self._apply_updates_async,
            variant="primary", width=100,
        )
        self._update_apply_button.pack(side=tk.LEFT, padx=(8, 0))
        self._update_apply_button.set(disabled=True)
        tk.Label(
            update_row, textvariable=self._update_status, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 0))
        self._update_progress = ttk.Progressbar(
            update_frame, style="Horizontal.TProgressbar",
            mode="determinate", maximum=100, value=0,
        )
        self._update_progress.pack(fill=tk.X, pady=(10, 0))

        # ---- 页面 2：定时领取（低频计划任务）----
        schedule = _card(self._pages["schedule"], "定时领取", fill=tk.X)
        time_row = tk.Frame(schedule, background=_COLOR_CARD)
        time_row.pack(fill=tk.X)
        tk.Label(time_row, text="每天", background=_COLOR_CARD,
                 foreground=_COLOR_TEXT, font=_font(10)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Spinbox(time_row, from_=0, to=23, width=4, textvariable=self._hour).pack(side=tk.LEFT)
        tk.Label(time_row, text=":", background=_COLOR_CARD,
                 foreground=_COLOR_TEXT, font=_font(10)).pack(side=tk.LEFT, padx=3)
        ttk.Spinbox(time_row, from_=0, to=59, width=4, textvariable=self._minute).pack(side=tk.LEFT)
        _RoundButton(
            time_row, text="设置定时任务", command=self._set_schedule,
            variant="primary", width=126,
        ).pack(side=tk.RIGHT, padx=(8, 0))
        _RoundButton(
            time_row, text="取消", command=self._remove_schedule,
            variant="secondary", width=72,
        ).pack(side=tk.RIGHT)
        hint_row = tk.Frame(schedule, background=_COLOR_CARD)
        hint_row.pack(fill=tk.X, pady=(12, 0))
        tk.Label(
            hint_row, text="由系统计划任务执行，不依赖本面板；详细说明见「说明」。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        _RoundButton(
            hint_row, text="说明", command=self._show_schedule_help,
            variant="ghost", width=64,
        ).pack(side=tk.RIGHT)

        # ---- 页面 3：启动选项（低频设置）----
        options = _card(self._pages["options"], "启动选项", fill=tk.X)
        opt_row = tk.Frame(options, background=_COLOR_CARD)
        opt_row.pack(fill=tk.X, pady=(2, 0))
        _checkbutton(
            opt_row, "开机自动启动", self._autostart, self._toggle_autostart
        ).pack(side=tk.LEFT, pady=4)
        _checkbutton(
            opt_row, "后台运行", self._background_var, self._toggle_background
        ).pack(side=tk.LEFT, padx=(28, 0), pady=4)

        # ---- 页面 4：运行环境（只读诊断）----
        env_page = self._pages["environment"]
        env_frame = _card(env_page, "环境信息", fill=tk.BOTH, expand=True)
        tk.Label(
            env_frame, textvariable=self._info, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(10), justify=tk.LEFT, anchor=tk.NW,
        ).pack(fill=tk.BOTH, expand=True)
        _RoundButton(
            env_page, text="重新检测环境", command=self._refresh_environment_async,
            variant="secondary", width=120,
        ).pack(anchor=tk.E, pady=(PAD, 0))

        # ---- 页面 5：浏览器内核（按需诊断/下载）----
        browser_page = self._pages["browser"]
        browser_frame = _card(browser_page, "浏览器内核", fill=tk.X)
        tk.Label(
            browser_frame,
            text="日常领取不需要下载；仅扫码登录、验证码等特殊场景才需要。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(anchor=tk.W, pady=(0, 10))
        browser_action = tk.Frame(browser_frame, background=_COLOR_CARD)
        browser_action.pack(fill=tk.X)
        # 状态文案与操作按钮分行，避免窄窗口/高 DPI 下文案挤压或遮住下载按钮
        tk.Label(
            browser_action, textvariable=self._browser_action_text,
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(10),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(0, 8))
        self._browser_progress = ttk.Progressbar(
            browser_action, mode="indeterminate", maximum=100
        )
        browser_buttons = tk.Frame(browser_action, background=_COLOR_CARD)
        browser_buttons.pack(fill=tk.X)
        self._browser_action_button = _RoundButton(
            browser_buttons, text="下载浏览器", command=self._download_browser_async,
            variant="primary", width=100,
        )
        self._browser_help_button = _RoundButton(
            browser_buttons, text="浏览器内核说明", command=self._show_browser_help,
            variant="ghost", width=118,
        )
        self._browser_help_button.pack(side=tk.LEFT)
        _RoundButton(
            browser_page, text="重新检测环境", command=self._refresh_environment_async,
            variant="secondary", width=120,
        ).pack(anchor=tk.E, pady=(PAD, 0))

        # ---- 页面 6：数据目录（迁移 / 占用 / 重复清理）----
        data_page = self._pages["data"]
        data_frame = _card(data_page, "数据目录", fill=tk.X)
        self._data_card = data_frame
        tk.Label(
            data_frame, textvariable=self._data_path_text,
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(9),
            anchor=tk.W, justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            data_frame, textvariable=self._data_usage_text,
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9),
            anchor=tk.W, justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X, pady=(0, 8))
        self._data_issues_frame = tk.Frame(data_frame, background=_COLOR_CARD)
        self._data_issues_frame.pack(fill=tk.X, pady=(0, 8))
        data_buttons = tk.Frame(data_frame, background=_COLOR_CARD)
        data_buttons.pack(fill=tk.X)
        _RoundButton(
            data_buttons, text="更改目录并迁移", command=self._migrate_data_async,
            variant="primary", width=120,
        ).pack(side=tk.LEFT)
        _RoundButton(
            data_buttons, text="清理选中项", command=self._cleanup_data_async,
            variant="secondary", width=100,
        ).pack(side=tk.LEFT, padx=(8, 0))
        _RoundButton(
            data_buttons, text="重新扫描", command=self._refresh_data_async,
            variant="ghost", width=90,
        ).pack(side=tk.LEFT, padx=(8, 0))
        _RoundButton(
            data_page, text="重新扫描", command=self._refresh_data_async,
            variant="secondary", width=120,
        ).pack(anchor=tk.E, pady=(PAD, 0))

        footer = tk.Frame(main, background=_COLOR_BG)
        footer.pack(fill=tk.X)
        _RoundButton(
            footer, text="退出", command=self._on_close,
            variant="ghost", width=84,
        ).pack(side=tk.RIGHT, padx=(0, PAD), pady=(0, 8))

        self._select_page("overview")

    def _select_page(self, key: str) -> None:
        """切换侧栏分级目录的当前页，并同步导航选中态。"""
        if key not in self._pages:
            return
        self._active_page = key
        for page_key, page in self._pages.items():
            if page_key == key:
                page.grid()
                page.tkraise()
            else:
                page.grid_remove()
        for nav_key, (item, caption, bar) in self._nav_items.items():
            active = nav_key == key
            bg = _COLOR_PRIMARY_SOFT if active else _COLOR_SIDEBAR
            fg = _COLOR_PRIMARY if active else _COLOR_TEXT
            item.configure(background=bg)
            caption.configure(background=bg, foreground=fg,
                              font=_font(10, "bold" if active else "normal"))
            bar.configure(background=_COLOR_PRIMARY if active else bg)

    # ---- 队列与线程 ----

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "env":
                    self._info.set("\n".join(payload.lines()))
                    self._status.set("环境检测完成")
                    badge = payload.app_version or ""
                    if payload.client_hot_update_version > 0:
                        badge += f" · 热更新 v{payload.client_hot_update_version}"
                    badge_label = self._version_badge_label
                    if badge and badge_label is not None:
                        badge_label.set(
                            text=f"v{badge}", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT
                        )
                        badge_label.pack(side=tk.RIGHT, padx=(0, 8))
                    client_at = (
                        environment._display_time(payload.client_updated_at)[5:]
                        if payload.client_updated_at
                        else "未热更新"
                    )
                    activity_at = (
                        environment._display_time(payload.activity_updated_at)[5:]
                        if payload.activity_updated_at
                        else "未同步"
                    )
                    self._sidebar_summary.set(f"客户端：{client_at}\n活动包：{activity_at}")
                    self._render_browser_action(payload.browser_installed)
                elif kind == "download_progress":
                    text = str(payload)
                    self._browser_action_text.set(text)
                    if self._browser_progress is not None:
                        match = re.search(r"(\d{1,3})\s*%", text)
                        if match:
                            self._browser_progress.configure(mode="determinate")
                            self._browser_progress["value"] = min(100, int(match.group(1)))
                        else:
                            self._browser_progress.configure(mode="indeterminate")
                            self._browser_progress.start(12)
                elif kind == "download":
                    self._status.set(payload.message)
                    self._render_browser_action(payload.ok)
                    if payload.ok:
                        self._refresh_environment_async()
                        messagebox.showinfo("下载浏览器", payload.message)
                    else:
                        messagebox.showerror("下载浏览器", payload.message)
                elif kind == "data_scan":
                    self._render_data_scan(payload)
                elif kind == "data_result":
                    ok, message = payload
                    self._status.set(message)
                    messagebox.showinfo(
                        "数据目录" if ok else "操作失败", message,
                        icon=messagebox.INFO if ok else messagebox.ERROR,
                    )
                    self._refresh_data_async()
                    self._refresh_environment_async()
                elif kind == "task":
                    self._status.set(payload.message)
                    messagebox.showinfo("定时任务", payload.message)
                elif kind == "service":
                    self._status.set(payload.message)
                    self._refresh_service_state()
                    if not payload.ok:
                        self._quit_on_stop = False
                        messagebox.showerror("主服务", payload.message)
                    elif self._quit_on_stop:
                        self._quit_on_stop = False
                        self.root.quit()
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
        if self._browser_progress is not None:
            self._browser_progress.stop()
            self._browser_progress.pack_forget()
        if self._browser_action_button is None:
            return
        if installed:
            self._browser_action_text.set("浏览器内核：已安装")
            self._browser_action_button.pack_forget()
        else:
            self._browser_action_text.set("浏览器内核：未安装（可选下载）")
            # 下载按钮放在说明按钮左侧（before），保证两者相邻且顺序稳定。
            self._browser_action_button.pack(side=tk.LEFT, before=self._browser_help_button)

    def _download_browser_async(self) -> None:
        if browser_manager.chromium_installed():
            messagebox.showinfo("下载浏览器", "浏览器内核已安装，无需重复下载")
            return
        self._browser_action_text.set("正在准备下载浏览器内核…")
        if self._browser_action_button is not None:
            self._browser_action_button.pack_forget()
        if self._browser_progress is not None:
            self._browser_progress.configure(mode="indeterminate", value=0)
            self._browser_progress.pack(fill=tk.X, pady=(0, 8))
            self._browser_progress.start(12)
        self._status.set("正在下载并安装浏览器驱动与内核（首次约 170MB），请稍候…")

        def report(text: str) -> None:
            self._queue.put(("download_progress", text))

        self._run_in_thread(
            lambda: browser_manager.install_chromium(on_progress=report), "download"
        )

    # ---- 数据目录管理 ----

    def _refresh_data_async(self) -> None:
        self._run_in_thread(data_manager.scan_data_dir, "data_scan")

    def _render_data_scan(self, scan: data_manager.DataScan) -> None:
        self._data_path_text.set(f"当前数据目录：{scan.root}")
        parts = [f"总占用：{data_manager.format_bytes(scan.total)}"]
        if scan.issues:
            parts.append(f"可清理冗余：{data_manager.format_bytes(scan.wasted)}")
        top = "、".join(
            f"{name} {data_manager.format_bytes(size)}" for name, size in scan.entries[:4]
        )
        if top:
            parts.append(top)
        self._data_usage_text.set("\n".join(parts))
        if self._data_card is None:
            return
        if self._data_issues_frame is not None:
            self._data_issues_frame.destroy()
        frame = tk.Frame(self._data_card, background=_COLOR_CARD)
        frame.pack(fill=tk.X, pady=(0, 8))
        self._data_issues_frame = frame
        self._data_vars.clear()
        if not scan.issues:
            tk.Label(
                frame, text="✅ 未发现旧版本、重复数据或缓存冗余",
                background=_COLOR_CARD, foreground=_COLOR_SUCCESS, font=_font(9), anchor=tk.W,
            ).pack(fill=tk.X)
            return
        tk.Label(
            frame, text="检查结果（勾选后点「清理选中项」）：",
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(9, "bold"), anchor=tk.W,
        ).pack(fill=tk.X, pady=(0, 4))
        for item in scan.issues:
            var = tk.BooleanVar(value=item.default_selected)
            self._data_vars[item.key] = var
            tk.Checkbutton(
                frame,
                text=f"{item.label} · {data_manager.format_bytes(item.size)} — {item.detail}",
                variable=var,
                background=_COLOR_CARD,
                foreground=_COLOR_TEXT,
                activebackground=_COLOR_CARD,
                font=_font(8),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=440,
            ).pack(fill=tk.X, pady=1)

    def _cleanup_data_async(self) -> None:
        keys = [key for key, var in self._data_vars.items() if var.get()]
        if not keys:
            messagebox.showinfo("数据目录", "请先勾选要清理的冗余项")
            return
        self._status.set("正在清理冗余数据…")

        def job() -> tuple[bool, str]:
            removed, freed = data_manager.cleanup(keys)
            return True, f"已清理 {removed} 项，释放 {data_manager.format_bytes(freed)}"

        self._run_in_thread(job, "data_result")

    def _migrate_data_async(self) -> None:
        from tkinter import filedialog

        target = filedialog.askdirectory(title="选择新的数据目录（将复制现有数据并切换）")
        if not target:
            return
        if self._service.is_running():
            answer = messagebox.askyesno(
                "迁移数据目录",
                "主服务正在运行，迁移前需要先停止它。是否继续？",
                icon=messagebox.QUESTION,
            )
            if not answer:
                return
            self._service.stop()
        self._status.set("正在迁移数据目录…")

        def job() -> tuple[bool, str]:
            stages: list[str] = []
            ok, msg = data_manager.migrate_data_dir(
                Path(target), on_progress=stages.append
            )
            return ok, msg

        self._run_in_thread(job, "data_result")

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

        状态切换时同步三处反馈：常驻状态胶囊、主按钮变绿、卡片引导文案；不再弹窗。
        """
        running = self._service.is_running()
        if running != self._service_was_running:
            self._service_was_running = running
            if running:
                self._service_status.set("● 主服务运行中")
                self._service_hint.set("主服务已在后台运行，点「打开应用主页」进入 Web 界面")
                if self._service_label is not None:
                    self._service_label.set(
                        text="● 主服务运行中", fg=_COLOR_SUCCESS, bg=_COLOR_SUCCESS_SOFT
                    )
            else:
                self._service_status.set("○ 主服务未启动")
                self._service_hint.set("启动后可打开 Web 界面领取活动")
                if self._service_label is not None:
                    self._service_label.set(
                        text="○ 主服务未启动", fg=_COLOR_MUTED, bg=_COLOR_IDLE_BG
                    )
        if self._start_button is not None:
            # 未运行=启动服务；后台运行中=打开应用主页（同一个按钮就地切换）。
            # 运行中改用绿色高亮，让「按钮已变为打开主页」一眼可见，无需弹窗引导。
            self._start_button.set(
                text="打开应用主页" if running else "启动服务",
                command=self._open_homepage if running else self._start_main_app,
                variant="success" if running else "primary",
                disabled=False,
            )
        if self._stop_button is not None:
            self._stop_button.set(disabled=not running)

    def _start_main_app(self) -> None:
        self._status.set("正在后台启动服务…")
        self._run_in_thread(self._service.start, "service")

    def _restart_client(self) -> None:
        """重启启动器与后台主服务，让客户端热更新覆盖层立即生效。"""
        from app.desktop.restart import launcher_restart_command

        self._status.set("正在重启客户端…")
        self._service.stop()
        os.environ["DNF_LAUNCHER_AUTOSTART"] = "1"
        cmd = launcher_restart_command()
        try:
            os.execv(cmd[0], cmd)
        except OSError:
            os.environ.pop("DNF_LAUNCHER_AUTOSTART", None)
            messagebox.showerror("重启失败", "无法重启启动器，请手动关闭并重新打开")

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
            self._update_apply_button.set(
                text="立即更新", command=self._apply_updates_async, disabled=True
            )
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
                pending: dict[str, Any] = {}
                if settings.license_sync_on_start:
                    if app_update.boot_supported():
                        self._queue.put(("update_stage", "正在检查客户端热更新…"))
                        check = app_update.check_update(settings, timeout=3.0)
                        if check.available:
                            pending["client"] = check.version
                            pending["client_notes"] = check.notes
                    self._queue.put(("update_stage", "正在检查活动脚本包…"))
                    activity_check = remote.check_update(settings, timeout=3.0)
                    if activity_check.available:
                        pending["activity"] = activity_check.version
                        pending["activity_notes"] = activity_check.notes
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
                client_updated = False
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
                        from app.update_notes import short_notes

                        client_updated = True
                        note = short_notes(client_result.notes)
                        done.append(
                            f"客户端热更新 v{client_result.version}"
                            + (f"：{note}" if note else "")
                            + "（点「重启客户端」生效）"
                        )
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
                        from app.update_notes import short_notes

                        note = short_notes(activity_result.notes)
                        done.append(
                            f"活动脚本 v{activity_result.version}（{activity_result.files} 个活动）"
                            + (f"：{note}" if note else "")
                        )
                    else:
                        done.append("活动脚本已是最新版本")
                return {
                    "ok": True,
                    "message": "；".join(done),
                    "pending": {},
                    "client_updated": client_updated,
                }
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
                from app.update_notes import short_notes

                if "client" in self._pending_updates:
                    part = f"客户端 v{self._pending_updates['client']}"
                    note = short_notes(self._pending_updates.get("client_notes"))
                    if note:
                        part += f"：{note}"
                    parts.append(part)
                if "activity" in self._pending_updates:
                    part = f"活动脚本 v{self._pending_updates['activity']}"
                    note = short_notes(self._pending_updates.get("activity_notes"))
                    if note:
                        part += f"：{note}"
                    parts.append(part)
                self._update_status.set(
                    "发现更新：" + "；".join(parts) + "\n点「立即更新」"
                )
            else:
                self._update_status.set(payload.get("message") or "已是最新版本")
        else:
            message = payload.get("message") or ("更新完成" if ok else "更新失败")
            self._update_status.set(message)
            if ok:
                tip = (
                    "\n\n点「重启客户端」让新代码生效。"
                    if payload.get("client_updated")
                    else ""
                )
                messagebox.showinfo("更新完成", message + tip)
            else:
                messagebox.showerror("更新失败", message)
        if self._update_apply_button is not None:
            if not checking and ok and payload.get("client_updated"):
                self._update_apply_button.set(
                    text="重启客户端", command=self._restart_client, disabled=False
                )
            else:
                self._update_apply_button.set(
                    text="立即更新",
                    command=self._apply_updates_async,
                    disabled=not bool(self._pending_updates),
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
        self._refresh_data_async()
        # 点「重启客户端」后由新进程接着拉起后台服务，用户无需再点启动。
        if os.environ.pop("DNF_LAUNCHER_AUTOSTART", "") == "1":
            self._service.start()
        self.root.mainloop()
        self.root.destroy()


def show_launcher() -> None:
    """启动桌面设置面板。"""
    data_manager.apply_data_dir_pref()
    Launcher().run()
