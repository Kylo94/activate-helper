"""tkinter + ttk 桌面设置面板。

设计原则：
- 只在本模块内部 import tkinter，避免无 GUI 环境导入主程序时报错；
- 所有耗时动作（环境检测、下载浏览器、启动/关闭主服务）放后台线程，结果通过队列回主线程刷新；
- Web UI 是阻塞服务，必须在独立子进程里运行；tkinter 主页面保持可响应，
  并提供启动、状态显示与关闭服务。

视觉（设计系统 v2，现代圆角控件）：
- 三层表面：画布 #f5f7fb → 卡片 #ffffff → 描边 #e2e8f0；语义色均满足 WCAG AA 对比度；
- 圆角卡片 / 圆角按钮 / 胶囊徽章 / 悬停反馈，统一字体与 8pt 间距；
- 三层信息架构：常驻状态带（版本/服务/授权）→ 一级操作（主服务 / 更新 / 授权）→ 分级目录；
- 客户端更新与重启、活动包更新与主服务重启、激活码与授权状态统一收敛在启动器，Web 只保留业务工作台；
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
from functools import partial
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from app import browser_kernel
from app.core.constants import APP_VERSION, SUPPORT_QQ_GROUP, USAGE_NOTICE_PARAGRAPHS
from app.desktop import (
    browser_manager,
    data_manager,
    environment,
    license_view,
    service,
    system_tasks,
    tray,
)
from app.download_progress import DownloadInfo

WINDOW_TITLE = "阿拉德小管家"
WINDOW_SUBTITLE = "轻量后台 · 定时领取 · 活动更新"
# 窗口禁止缩放；侧栏 8 项分级导航 + 底部状态摘要 + 右侧更新/授权卡片，720×660 可完整容纳。
WINDOW_SIZE = "720x660"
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
_COLOR_WARNING = "#b45309"     # 未授权 / 待处理（5.02:1 on white）
_COLOR_WARNING_SOFT = "#fef3c7"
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
        self._loading = False
        self._spin_angle = 0
        self._spin_job: str | None = None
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
        if self._disabled and not self._loading:
            bg, fg, outline = _COLOR_IDLE_BG, _COLOR_MUTED, _COLOR_IDLE_BG
        elif self._hover and not self._disabled:
            bg = hover_bg
        _round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, _RADIUS_BTN,
                    fill=bg, outline=outline)
        if self._loading:
            # 加载态：文字左侧画旋转圆弧，表示服务正在启动
            text_w = max(0, _estimate_text_width(self._text, 10) - 24)
            sp_x = w / 2 - text_w / 2 - 10
            cy = h / 2
            self.create_arc(
                sp_x - 6, cy - 6, sp_x + 6, cy + 6,
                start=self._spin_angle, extent=270, style="arc",
                outline=fg, width=2,
            )
            self.create_text(w / 2 + 8, cy, text=self._text, fill=fg,
                             font=_font(10, "bold"))
        else:
            self.create_text(w / 2, h / 2, text=self._text, fill=fg,
                             font=_font(10, "bold"))

    def set(
        self,
        *,
        text: str | None = None,
        command: Callable[[], None] | None = None,
        variant: str | None = None,
        disabled: bool | None = None,
        loading: bool | None = None,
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
        if loading is not None:
            if loading and not self._loading:
                self._loading = True
                self._spin_angle = 0
                self._start_spin()
            elif not loading and self._loading:
                self._loading = False
                self._stop_spin()
        self._draw()

    def _start_spin(self) -> None:
        if self._spin_job is None:
            self._tick_spin()

    def _tick_spin(self) -> None:
        if not self._loading:
            self._spin_job = None
            return
        self._draw()
        self._spin_angle = (self._spin_angle + 30) % 360
        try:
            self._spin_job = self.after(70, self._tick_spin)
        except tk.TclError:
            self._spin_job = None

    def _stop_spin(self) -> None:
        job, self._spin_job = self._spin_job, None
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass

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
    """圆角状态胶囊：用于版本号与服务状态；传入 command 时可点击（如版本徽章）。"""

    def __init__(
        self,
        parent: Any,
        text: str = "",
        fg: str = _COLOR_MUTED,
        bg: str = _COLOR_IDLE_BG,
        command: Callable[[], None] | None = None,
    ) -> None:
        self._canvas_bg = _parent_bg(parent)
        super().__init__(
            parent, width=80, height=24, bd=0, highlightthickness=0,
            background=self._canvas_bg,
        )
        self._text, self._fg, self._bg = text, fg, bg
        self._command = command
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        if command is not None:
            self.configure(cursor="hand2")
            self.bind("<Button-1>", self._on_click)
            self.bind("<Enter>", self._on_enter)
            self.bind("<Leave>", self._on_leave)
        self.set(text=text, fg=fg, bg=bg)

    def set(self, *, text: str, fg: str = _COLOR_MUTED, bg: str = _COLOR_IDLE_BG) -> None:
        self._text, self._fg, self._bg = text, fg, bg
        # 额外留出边距，避免 Windows DPI / 字体差异下胶囊文字溢出压到相邻控件
        width = _estimate_text_width(text, 9) + 18
        self.configure(width=max(60, width))
        self._draw()

    def _on_click(self, _event: Any) -> None:
        if self._command is not None:
            self._command()

    def _on_enter(self, _event: Any) -> None:
        if self._command is not None:
            self._hover = True
            self._draw()

    def _on_leave(self, _event: Any) -> None:
        if self._command is not None:
            self._hover = False
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = max(self.winfo_width(), 1), max(self.winfo_height(), 1)
        outline = self._fg if (self._hover and self._command is not None) else ""
        _round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, h / 2,
                    fill=self._bg, outline=outline)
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


def center_window(window: Any, width: int, height: int) -> None:
    """把弹窗摆到屏幕正中心；未指定位置时 Tk 默认会从左上角弹出。"""
    try:
        screen_w, screen_h = window.winfo_screenwidth(), window.winfo_screenheight()
    except Exception:  # noqa: BLE001 - 测试替身可能没有屏幕信息
        window.geometry(f"{width}x{height}")
        return
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")


def _bind_mousewheel(window: Any, target: Any) -> None:
    """把滚轮事件绑定到整个弹窗，鼠标停在卡片/文字上也能滚动。"""

    def on_wheel(event: Any) -> None:
        delta = getattr(event, "delta", 0)
        if delta:
            steps = int(-delta / 120) or (-1 if delta > 0 else 1)
            target.yview_scroll(steps, "units")
        elif getattr(event, "num", None) == 4:
            target.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            target.yview_scroll(3, "units")

    window.bind("<MouseWheel>", on_wheel)
    window.bind("<Button-4>", on_wheel)
    window.bind("<Button-5>", on_wheel)


def _format_history_time(text: str) -> str:
    """把 ISO 发布时间格式化为「YYYY-MM-DD HH:MM」，解析不了时原样截断。"""
    raw = str(text or "").strip().replace("T", " ")
    if not raw:
        return ""
    match = re.match(r"(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?", raw)
    if not match:
        return raw[:16]
    date, clock = match.group(1), match.group(2)
    return f"{date} {clock}" if clock else date


def _format_history_notes(entry: dict[str, Any]) -> str:
    """把一条历史记录的更新说明（优先完整说明）整理成可阅读文本。"""
    from app.update_notes import clean_notes

    raw = str(entry.get("notes_full") or entry.get("notes") or "").strip()
    if not raw:
        return ""
    cleaned = clean_notes(raw, limit=1200)
    if "\n" not in cleaned and cleaned.startswith("• "):
        return cleaned[2:]
    return cleaned


def merge_history_entries(
    entries: list[dict[str, Any]], local: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], int]:
    """合并服务端历史与本地已安装版本（版本号倒序；本地版本缺失时补进列表）。"""
    merged: dict[int, dict[str, Any]] = {}
    for item in entries:
        try:
            version = int(item.get("version") or 0)
        except (TypeError, ValueError):
            continue
        if version > 0:
            merged[version] = dict(item)
    local_version = 0
    if local:
        try:
            local_version = int(local.get("version") or 0)
        except (TypeError, ValueError):
            local_version = 0
        if local_version > 0 and local_version not in merged:
            merged[local_version] = dict(local)
    ordered = [merged[version] for version in sorted(merged, reverse=True)]
    return ordered, local_version


def local_history_entry() -> dict[str, Any]:
    """本机已安装热更新的条目（服务端历史未包含时用于补齐）。"""
    from app import app_update

    info = app_update.local_info()
    return {
        "version": int(info.get("version") or 0),
        "client_version": str(info.get("client_version") or ""),
        "notes": str(info.get("notes") or ""),
        "notes_full": str(info.get("notes_full") or ""),
        "files": int(info.get("files") or 0),
        "published_at": str(info.get("synced_at") or ""),
    }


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
# Web 只承载业务工作台，客户端更新/活动包更新/激活授权统一收敛到启动器。
_NAV_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("常用", (("主服务", "overview"), ("更新", "updates"), ("授权", "license"))),
    ("计划任务", (("定时领取", "schedule"), ("启动选项", "options"))),
    (
        "诊断",
        (("运行环境", "environment"), ("管理内核", "browser"), ("数据目录", "data")),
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
        # 定时领取页：状态行 + 当前系统任务列表（支持取消）
        self._schedule_state = tk.StringVar(value="当前状态：正在查询定时任务…")
        self._schedule_list_area: tk.Frame | None = None
        self._schedule_info: system_tasks.ScheduleInfo | None = None
        self._autostart = tk.BooleanVar(value=system_tasks.autostart_enabled())
        self._info = tk.StringVar(value="")
        self._browser_action_text = tk.StringVar(value="")
        self._service_status = tk.StringVar(value="主服务：未启动")
        self._service = service.MainService()
        self._service_was_running = False
        # 点「启动服务」后到 /health 就绪前的过渡态：按钮显示旋转加载动画
        self._service_starting = False
        # 勾选「后台运行」时，退出面板会询问是否同时关闭后台服务；
        # 不勾选则退出时直接关闭后台服务并彻底退出，不再弹窗。
        self._background_var = tk.BooleanVar(value=service.load_background_pref())
        # 退出停服务是异步的：等 service 队列回传后才结束主循环，避免卡住 UI。
        self._quit_on_stop = False
        # 系统托盘驻留（Windows 纯 stdlib 实现；不可用时回退任务栏最小化）
        self._tray: tray.TrayIcon | None = None
        self._browser_action_button: _RoundButton | None = None
        self._browser_progress: ttk.Progressbar | None = None
        self._browser_detail_frame: tk.Frame | None = None
        self._browser_source_text = tk.StringVar(value="")
        self._browser_percent_text = tk.StringVar(value="")
        self._browser_speed_text = tk.StringVar(value="")
        # 管理内核：已安装内核列表 + 独立内核下载/切换区
        self._kernel_installed_area: tk.Frame | None = None
        self._kernel_bundled_status = tk.StringVar(value="未下载")
        self._kernel_bundled_button: _RoundButton | None = None
        self._kernel_render_sig: tuple[Any, ...] = ()
        self._kernel_poll_job: str | None = None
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
        self._pending_updates: dict[str, Any] = {}
        # 已经弹过更新提示的版本组合，避免手动检查时重复打扰
        self._update_prompted_key = ""
        # 更新按钮当前形态：apply / restart_client / restart_service
        self._update_apply_mode = "apply"
        # 重启按钮：客户端热更新需重启整个客户端，活动包更新只需重启后台主服务。
        self._restart_client_button: _RoundButton | None = None
        self._restart_service_button: _RoundButton | None = None
        self._client_status = tk.StringVar(value="客户端：检查中…")
        self._activity_status = tk.StringVar(value="活动包：检查中…")
        self._activity_updated = False
        self._client_hot_updated = False
        # 授权页状态（纯逻辑复用 app.desktop.license_view，不导入 NiceGUI）。
        self._license_settings: Any = None
        self._license_code_var = tk.StringVar(value="")
        self._license_state = license_view.LicenseViewState(
            account_id=None, qq="", valid=False, status_text="正在读取授权状态…", hint_text=""
        )
        self._license_badge: _Pill | None = None
        self._license_hint = tk.StringVar(value="")
        self._license_activate_button: _RoundButton | None = None
        self._license_code_entry: ttk.Entry | None = None
        # 常驻状态带：当前版本徽章与服务状态胶囊，无需切换页面即可查看。
        self._version_badge_label: _Pill | None = None
        self._app_version = ""
        self._hot_version = 0
        # 更新历史弹窗状态（后台拉取结果回来后在 _render_update_history 填充）
        self._history_view: dict[str, Any] | None = None
        self._history_seq = 0
        self._sidebar_summary = tk.StringVar(value="客户端：—\n活动包：—\n授权：—")
        self._service_hint = tk.StringVar(value="启动后可打开 Web 界面领取活动")
        self._pages: dict[str, tk.Frame] = {}
        self._nav_items: dict[str, tuple[tk.Frame, tk.Label, tk.Frame]] = {}
        self._active_page = "overview"

        self._build_widgets()
        self._poll_queue()
        self._refresh_environment_async()
        self._refresh_schedule_async()
        self._check_updates_async()
        self._refresh_license_async()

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
        style.configure(
            "Ah.Vertical.TScrollbar",
            troughcolor=_COLOR_CARD,
            background=_COLOR_BORDER,
            bordercolor=_COLOR_CARD,
            arrowcolor=_COLOR_MUTED,
            lightcolor=_COLOR_BORDER,
            darkcolor=_COLOR_BORDER,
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
            head_top, text="", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT,
            command=self._show_update_history,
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

        for key in (
            "overview", "updates", "license", "schedule", "options",
            "environment", "browser", "data",
        ):
            page = tk.Frame(content, background=_COLOR_BG)
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[key] = page
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)

        # ---- 页面 1：主服务（启停与打开 Web 工作台）----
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
        tk.Label(
            service_frame,
            text="活动领取、账号登录与运行记录请打开 Web 工作台；"
                 "客户端更新、活动包更新与激活授权在左侧「更新」「授权」页。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8),
            anchor=tk.W, justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X, pady=(12, 0))

        # ---- 页面 2：更新（客户端更新与重启 / 活动包更新与主服务重启）----
        updates = self._pages["updates"]
        check_frame = _card(updates, "检查与下载", fill=tk.X, pady=(0, PAD))
        update_row = tk.Frame(check_frame, background=_COLOR_CARD)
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
            foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W, wraplength=420,
            justify=tk.LEFT,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 0))
        self._update_progress = ttk.Progressbar(
            check_frame, style="Horizontal.TProgressbar",
            mode="determinate", maximum=100, value=0,
        )
        self._update_progress.pack(fill=tk.X, pady=(10, 0))

        client_frame = _card(updates, "客户端热更新 · 免费", fill=tk.X, pady=(0, PAD))
        tk.Label(
            client_frame, text="对所有用户免费，无需授权；下载校验后重启客户端生效。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W,
        ).pack(fill=tk.X)
        tk.Label(
            client_frame, textvariable=self._client_status, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(9), anchor=tk.W, justify=tk.LEFT,
            wraplength=440,
        ).pack(fill=tk.X, pady=(6, 0))
        self._restart_client_button = _RoundButton(
            client_frame, text="重启客户端", command=self._restart_client,
            variant="primary", width=110,
        )
        self._restart_client_button.pack(anchor=tk.E, pady=(8, 0))
        self._restart_client_button.set(disabled=True)

        activity_frame = _card(updates, "活动包更新 · 需授权", fill=tk.X)
        tk.Label(
            activity_frame,
            text="写入新活动后，正在运行的主服务需重启才会重新注册活动；"
                 "账号登录态与授权不受影响，无需重启启动器。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W,
            justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X)
        tk.Label(
            activity_frame, textvariable=self._activity_status, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(9), anchor=tk.W, justify=tk.LEFT,
            wraplength=440,
        ).pack(fill=tk.X, pady=(6, 0))
        self._restart_service_button = _RoundButton(
            activity_frame, text="重启主服务", command=self._restart_service_async,
            variant="primary", width=110,
        )
        self._restart_service_button.pack(anchor=tk.E, pady=(8, 0))
        self._restart_service_button.set(disabled=True)

        # ---- 页面 3：授权（激活码与激活状态）----
        license_frame = _card(self._pages["license"], "激活授权", fill=tk.X)
        tk.Label(
            license_frame,
            text="授权仅用于拉取新活动；已下载的活动可用到活动结束，不受授权到期影响。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W,
            justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X)
        status_row = tk.Frame(license_frame, background=_COLOR_CARD)
        status_row.pack(fill=tk.X, pady=(10, 0))
        self._license_badge = _Pill(status_row, text="正在读取授权…")
        self._license_badge.pack(side=tk.LEFT)
        _RoundButton(
            status_row, text="刷新", command=self._refresh_license_async,
            variant="ghost", width=60,
        ).pack(side=tk.RIGHT)
        tk.Label(
            license_frame, textvariable=self._license_hint, background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W, justify=tk.LEFT,
            wraplength=440,
        ).pack(fill=tk.X, pady=(6, 0))

        code_row = tk.Frame(license_frame, background=_COLOR_CARD)
        code_row.pack(fill=tk.X, pady=(10, 0))
        tk.Label(
            code_row, text="激活码", background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(9),
        ).pack(side=tk.LEFT, padx=(0, 8))
        self._license_code_entry = ttk.Entry(
            code_row, textvariable=self._license_code_var, width=26,
        )
        self._license_code_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._license_activate_button = _RoundButton(
            code_row, text="激活", command=self._activate_async,
            variant="primary", width=76,
        )
        self._license_activate_button.pack(side=tk.LEFT, padx=(8, 0))
        self._license_activate_button.set(disabled=True)
        tk.Label(
            license_frame,
            text="一码最多可用于 2 台机器、不绑定 QQ、无兑换截止期；"
                 "激活时只记录当前机器码，同一码重复激活叠加剩余时长，换码覆盖当前授权。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8),
            anchor=tk.W, justify=tk.LEFT, wraplength=440,
        ).pack(fill=tk.X, pady=(8, 0))

        license_footer = tk.Frame(license_frame, background=_COLOR_CARD)
        license_footer.pack(fill=tk.X, pady=(8, 0))
        tk.Label(
            license_footer, text=f"用户群：{SUPPORT_QQ_GROUP}", background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8),
        ).pack(side=tk.LEFT)
        _RoundButton(
            license_footer, text="一键加群", command=self._copy_support_group,
            variant="secondary", width=78,
        ).pack(side=tk.RIGHT)
        _RoundButton(
            license_footer, text="使用须知", command=self._show_usage_notice,
            variant="ghost", width=78,
        ).pack(side=tk.RIGHT, padx=(6, 0))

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
        tk.Label(
            schedule, textvariable=self._schedule_state, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(10, "bold"), anchor=tk.W,
        ).pack(fill=tk.X, pady=(12, 0))
        list_head = tk.Frame(schedule, background=_COLOR_CARD)
        list_head.pack(fill=tk.X, pady=(8, 2))
        tk.Label(
            list_head, text="已设置的定时任务（只保留一个每日任务）",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W,
        ).pack(side=tk.LEFT)
        _RoundButton(
            list_head, text="刷新", command=self._refresh_schedule_async,
            variant="ghost", width=56,
        ).pack(side=tk.RIGHT)
        self._schedule_list_area = tk.Frame(schedule, background=_COLOR_CARD)
        self._schedule_list_area.pack(fill=tk.X)
        hint_row = tk.Frame(schedule, background=_COLOR_CARD)
        hint_row.pack(fill=tk.X, pady=(10, 0))
        tk.Label(
            hint_row, text="由系统计划任务执行，不依赖本面板；重复设置会覆盖原时间。",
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

        # ---- 页面 5：管理内核（系统浏览器切换 + 独立内核下载）----
        browser_page = self._pages["browser"]
        browser_frame = _card(browser_page, "管理内核", fill=tk.X)
        tk.Label(
            browser_frame,
            text="日常领取不需要下载；仅扫码登录、验证码等特殊场景才需要。",
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(anchor=tk.W, pady=(0, 8))
        tk.Label(
            browser_frame, text="已安装内核（系统浏览器）",
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(10, "bold"), anchor=tk.W,
        ).pack(anchor=tk.W, pady=(0, 4))
        self._kernel_installed_area = tk.Frame(browser_frame, background=_COLOR_CARD)
        self._kernel_installed_area.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            browser_frame, text="独立内核（Playwright Chromium）",
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(10, "bold"), anchor=tk.W,
        ).pack(anchor=tk.W, pady=(0, 4))
        tk.Label(
            browser_frame, textvariable=self._kernel_bundled_status,
            background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
        ).pack(fill=tk.X, pady=(0, 6))
        self._kernel_bundled_button = _RoundButton(
            browser_frame, text="下载独立内核", command=self._download_browser_async,
            variant="primary", width=118,
        )
        browser_action = tk.Frame(browser_frame, background=_COLOR_CARD)
        browser_action.pack(fill=tk.X)
        tk.Label(
            browser_action, textvariable=self._browser_action_text,
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(9),
            anchor=tk.W,
        ).pack(fill=tk.X)
        self._browser_detail_frame = tk.Frame(browser_action, background=_COLOR_CARD)
        for var in (
            self._browser_source_text,
            self._browser_percent_text,
            self._browser_speed_text,
        ):
            tk.Label(
                self._browser_detail_frame, textvariable=var,
                background=_COLOR_CARD, foreground=_COLOR_MUTED,
                font=_font(8), anchor=tk.W, justify=tk.LEFT,
            ).pack(fill=tk.X)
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
            variant="primary", width=112,
        ).pack(side=tk.LEFT)
        _RoundButton(
            data_buttons, text="修改目录", command=self._set_data_dir_async,
            variant="secondary", width=80,
        ).pack(side=tk.LEFT, padx=(6, 0))
        _RoundButton(
            data_buttons, text="清理选中项", command=self._cleanup_data_async,
            variant="secondary", width=92,
        ).pack(side=tk.LEFT, padx=(6, 0))
        _RoundButton(
            data_buttons, text="重新扫描", command=self._refresh_data_async,
            variant="ghost", width=80,
        ).pack(side=tk.LEFT, padx=(6, 0))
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
        # 授权状态可能已被 Web 端或其它进程更新，进入授权页时重新读取。
        if key == "license":
            self._refresh_license_async()
        # 定时任务可能在任务计划程序里被外部改动，进入定时领取页时重新查询。
        if key == "schedule":
            self._refresh_schedule_async()

    # ---- 队列与线程 ----

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "env":
                    self._info.set("\n".join(payload.lines()))
                    self._status.set("环境检测完成")
                    self._app_version = payload.app_version or ""
                    self._hot_version = int(payload.client_hot_update_version or 0)
                    badge = self._app_version
                    if self._hot_version > 0:
                        badge += f" · 热更新 v{self._hot_version}"
                    badge_label = self._version_badge_label
                    if badge and badge_label is not None:
                        badge_label.set(
                            text=f"v{badge} ›", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT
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
                    licensed = self._license_state.valid
                    license_line = "授权：已授权" if licensed else "授权：未授权"
                    self._sidebar_summary.set(
                        f"客户端：{client_at}\n活动包：{activity_at}\n{license_line}"
                    )
                    self._render_browser_action(
                        payload.browser_installed, payload.system_browser
                    )
                elif kind == "download_progress":
                    text = str(payload)
                    self._status.set(text)
                    if self._browser_progress is not None:
                        match = re.search(r"(\d{1,3})\s*%", text)
                        if match:
                            self._browser_progress.configure(mode="determinate")
                            self._browser_progress["value"] = min(100, int(match.group(1)))
                        else:
                            self._browser_progress.configure(mode="indeterminate")
                            self._browser_progress.start(12)
                elif kind == "download_status":
                    self._render_download_status(payload)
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
                    # 设置/取消后立刻重查系统任务，刷新状态行与下方任务列表
                    self._refresh_schedule_async()
                    if payload.ok:
                        messagebox.showinfo("定时任务", payload.message)
                    else:
                        messagebox.showerror("定时任务", payload.message)
                elif kind == "schedule":
                    if isinstance(payload, system_tasks.ScheduleInfo):
                        self._schedule_info = payload
                    else:
                        self._schedule_info = system_tasks.ScheduleInfo(
                            False, detail=getattr(payload, "message", "查询定时任务失败")
                        )
                    self._render_schedule(self._schedule_info)
                elif kind == "service":
                    self._service_starting = False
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
                elif kind == "license_state":
                    self._render_license_state(payload)
                elif kind == "update_history":
                    self._render_update_history(dict(payload))
                elif kind == "license_result":
                    ok, message = payload
                    self._status.set(message)
                    messagebox.showinfo(
                        "激活授权" if ok else "激活失败", message,
                        icon=messagebox.INFO if ok else messagebox.ERROR,
                    )
                    self._refresh_license_async()
                    self._refresh_environment_async()
                elif kind == "service_restart":
                    ok, message = payload
                    self._service_starting = False
                    self._status.set(message)
                    if self._restart_service_button is not None:
                        self._restart_service_button.set(
                            text="重启主服务", disabled=True, loading=False
                        )
                    if self._update_apply_button is not None:
                        self._update_apply_button.set(loading=False)
                    self._refresh_service_state()
                    if ok:
                        self._activity_updated = False
                        self._activity_status.set("活动包：已重启生效")
                        self._update_status.set("主服务已重启，新活动已生效")
                        # 更新按钮回到灰色不可点状态，避免「重启主服务」一直亮着
                        if self._update_apply_button is not None:
                            self._update_apply_button.set(
                                text="立即更新",
                                command=self._apply_updates_async,
                                disabled=True,
                            )
                        self._update_apply_mode = "apply"
                    else:
                        if (
                            getattr(self, "_update_apply_mode", "") == "restart_service"
                            and self._update_apply_button is not None
                        ):
                            self._update_apply_button.set(
                                text="重启主服务",
                                command=self._restart_service_async,
                                disabled=False,
                            )
                        messagebox.showerror("重启主服务", message)
                elif kind == "tray_catchup":
                    count = int(payload)
                    text = (
                        f"当天补跑完成：执行 {count} 次活动"
                        if count
                        else "当天已执行过或无需补跑"
                    )
                    self._status.set(text)
                    if self._tray is not None:
                        self._tray.notify(text)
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

    # ---- 系统托盘驻留 ----

    def _restore_from_tray(self) -> None:
        """托盘回调运行在托盘线程：切回 Tk 主线程恢复窗口。"""
        self.root.after(0, self._show_window)

    def _show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass
        self._status.set("面板已恢复，后台服务继续运行")

    def _tray_catchup(self) -> None:
        """右键菜单「立即补跑」：今天尚未执行过时后台补跑当天活动。"""
        def job() -> int:
            from app.accounts import list_accounts
            from app.config import get_settings
            from app.services import daily_scheduler

            settings = get_settings()
            total = 0
            for account in list_accounts():
                total += daily_scheduler.run_daily_catchup(account.id, settings).executed
            return total

        self._run_in_thread(job, "tray_catchup")

    def _enable_tray(self) -> bool:
        callbacks = tray.TrayCallbacks(
            on_open=self._restore_from_tray,
            on_catchup=self._tray_catchup,
            on_quit=lambda: self.root.after(0, self._stop_and_quit),
        )
        icon = tray.TrayIcon(callbacks, tooltip=f"{WINDOW_TITLE} · 后台运行中")
        if icon.start():
            self._tray = icon
            return True
        return False

    # ---- 按钮回调 ----

    def _refresh_environment_async(self) -> None:
        self._status.set("正在检测环境…")
        self._run_in_thread(environment.detect_environment, "env")

    def _render_browser_action(self, installed: bool, system_browser: str = "") -> None:
        """按检测结果重绘「管理内核」页面：已安装内核列表 + 独立内核区。"""
        if installed:
            self._browser_action_text.set("浏览器内核：已安装")
        elif system_browser:
            self._browser_action_text.set(
                f"浏览器内核：未安装（已检测到系统 {system_browser}，"
                "在「管理内核」页补齐约 50MB 驱动即可，无需下载 Chromium 内核）"
            )
        else:
            self._browser_action_text.set("浏览器内核：未安装（可选下载独立内核）")
        self._render_kernel_management()

    def _render_kernel_management(self) -> None:
        """重绘已安装内核切换区与独立内核下载/切换区（状态不变则不重绘）。"""
        area = getattr(self, "_kernel_installed_area", None)
        if area is None:
            return
        kernels = browser_kernel.list_kernels()
        selected = browser_kernel.get_selected_key()
        state = browser_kernel.download_state()
        driver_ready = any(opt.driver_ready for opt in kernels)
        bundled = next((opt for opt in kernels if opt.kind == "bundled"), None)
        sig = (
            tuple((o.key, o.installed, o.driver_ready) for o in kernels),
            selected,
            state.stage,
            state.target,
            state.error,
        )
        if sig == self._kernel_render_sig:
            return
        self._kernel_render_sig = sig

        if self._kernel_bundled_button is not None:
            try:
                if self._kernel_bundled_button.winfo_exists():
                    self._kernel_bundled_button.destroy()
            except tk.TclError:
                pass
            self._kernel_bundled_button = None

        for child in area.winfo_children():
            child.destroy()
        systems = [opt for opt in kernels if opt.kind == "system"]
        if not systems:
            tk.Label(
                area, text="未检测到系统已安装浏览器，可下载下方独立内核使用",
                background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
            ).pack(anchor=tk.W)
        for opt in systems:
            row = tk.Frame(area, background=_COLOR_CARD)
            row.pack(fill=tk.X, pady=2)
            tk.Label(
                row, text=f"{opt.label} · {opt.detail}",
                background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(9), anchor=tk.W,
            ).pack(side=tk.LEFT, fill=tk.X, expand=True)
            if selected == opt.key:
                tk.Label(
                    row, text="使用中",
                    background=_COLOR_CARD, foreground=_COLOR_SUCCESS,
                    font=_font(9, "bold"),
                ).pack(side=tk.RIGHT, padx=(6, 0))
            elif not driver_ready:
                _RoundButton(
                    row, text="安装驱动", command=self._download_driver_async,
                    variant="secondary", width=76,
                ).pack(side=tk.RIGHT)
            else:
                _RoundButton(
                    row, text="切换",
                    command=partial(self._select_kernel, opt.key, opt.label),
                    variant="secondary", width=56,
                ).pack(side=tk.RIGHT)

        if state.active:
            self._kernel_bundled_status.set(
                "正在安装 Playwright 驱动…"
                if state.target == browser_kernel.DRIVER_TARGET
                else "正在下载独立内核…"
            )
            self._kernel_bundled_button = None
        elif state.stage == "error" and state.error:
            self._kernel_bundled_status.set(f"下载失败：{state.error}")
            self._kernel_bundled_button = _RoundButton(
                area.master,
                text="重试下载", command=self._download_browser_async,
                variant="primary", width=118,
            )
            self._kernel_bundled_button.pack(anchor=tk.W, pady=(0, 6))
        elif bundled is not None and bundled.installed:
            self._kernel_bundled_status.set(
                "已安装 · 使用中" if selected == bundled.key else "已安装 · 可切换"
            )
            self._kernel_bundled_button = (
                None
                if selected == bundled.key
                else _RoundButton(
                    area.master,
                    text="切换到此内核",
                    command=lambda: self._select_kernel(bundled.key, bundled.label),
                    variant="primary", width=118,
                )
            )
            if self._kernel_bundled_button is not None:
                self._kernel_bundled_button.pack(anchor=tk.W, pady=(0, 6))
        else:
            self._kernel_bundled_status.set("未下载 · 下载成功后方可切换")
            self._kernel_bundled_button = _RoundButton(
                area.master,
                text="下载独立内核", command=self._download_browser_async,
                variant="primary", width=118,
            )
            self._kernel_bundled_button.pack(anchor=tk.W, pady=(0, 6))

        if state.active:
            self._render_state_progress(state)
        else:
            self._hide_kernel_progress()

    def _hide_kernel_progress(self) -> None:
        if self._browser_progress is not None:
            self._browser_progress.stop()
            self._browser_progress.pack_forget()
        if self._browser_detail_frame is not None:
            self._browser_detail_frame.pack_forget()

    def _render_state_progress(self, state: browser_kernel.DownloadState) -> None:
        """下载源、进度、速度分行展示，并切换进度条eterminately/indeterminately。"""
        if (
            self._browser_detail_frame is not None
            and not self._browser_detail_frame.winfo_manager()
        ):
            self._browser_detail_frame.pack(fill=tk.X, pady=(0, 8))
        self._browser_source_text.set(f"下载源：{state.source or '检测中…'}")
        self._browser_percent_text.set(f"下载进度：{state.text or '准备中…'}")
        self._browser_speed_text.set(
            f"下载速度：{state.speed_text or '—'}"
        )
        self._browser_action_text.set(
            "正在安装 Playwright 驱动…"
            if state.target == browser_kernel.DRIVER_TARGET
            else "正在下载独立内核…"
        )
        if self._browser_progress is not None:
            if state.percent is not None:
                self._browser_progress.configure(mode="determinate", value=state.percent)
            else:
                self._browser_progress.configure(mode="indeterminate", value=0)
                self._browser_progress.start(12)
            if (
                hasattr(self._browser_progress, "winfo_manager")
                and not self._browser_progress.winfo_manager()
            ):
                self._browser_progress.pack(fill=tk.X, pady=(0, 8))

    def _render_download_status(self, info: DownloadInfo) -> None:
        """兼容旧队列的 DownloadInfo 进度渲染。"""
        if info.state == "extracting":
            progress_text = "下载完成，正在解压安装…"
        elif info.state == "done":
            progress_text = "100% · 安装完成"
        elif info.percent is not None:
            progress_text = f"{info.percent}%（{info.size_text}）"
        else:
            progress_text = info.size_text
        self._render_state_progress(
            browser_kernel.DownloadState(
                stage=info.state,
                source=info.source,
                percent=info.percent,
                size_text=info.size_text,
                speed_text=info.speed_text,
                text=progress_text,
            )
        )

    def _select_kernel(self, key: str, label: str) -> None:
        try:
            browser_kernel.set_selected_key(key)
        except ValueError as exc:
            messagebox.showwarning("管理内核", str(exc))
            return
        self._kernel_render_sig = ()
        self._render_kernel_management()
        self._status.set(f"已切换到内核：{label}（立即生效）")
        messagebox.showinfo("管理内核", f"已切换到 {label}，后续浏览器登录将使用该内核")
        self._refresh_environment_async()

    def _download_browser_async(self) -> None:
        """后台下载独立 Chromium 内核；切页/关闭本页不影响下载线程。"""
        if not browser_kernel.start_download(browser_kernel.BUNDLED_KEY):
            self._status.set("已有下载任务进行中")
            return
        self._status.set("正在后台下载独立内核，切换页面不会中断…")
        self._kernel_render_sig = ()
        self._render_kernel_management()
        self._poll_kernel_download()

    def _download_driver_async(self) -> None:
        """后台补齐 Playwright 驱动，使已安装的系统浏览器可被切换使用。"""
        if not browser_kernel.start_download(browser_kernel.DRIVER_TARGET):
            self._status.set("已有下载任务进行中")
            return
        self._status.set("正在后台安装 Playwright 驱动，切换页面不会中断…")
        self._kernel_render_sig = ()
        self._render_kernel_management()
        self._poll_kernel_download()

    def _poll_kernel_download(self) -> None:
        """主线程定时轮询共享下载状态；关闭页面不中断下载，重进仍可见进度。"""
        state = browser_kernel.download_state()
        prev_sig = getattr(self, "_kernel_render_sig", ())
        self._render_kernel_management()
        if state.active:
            self._render_state_progress(state)
        if state.stage in ("done", "error"):
            self._status.set(state.text)
            self._hide_kernel_progress()
            if prev_sig and prev_sig[2] in ("downloading", "extracting"):
                if state.stage == "done":
                    messagebox.showinfo("管理内核", state.text)
                    self._refresh_environment_async()
                else:
                    messagebox.showerror("管理内核", state.error or state.text)
            self._kernel_poll_job = None
            return
        after = getattr(self.root, "after", None)
        self._kernel_poll_job = after(400, self._poll_kernel_download) if after else None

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

        target = filedialog.askdirectory(
            title="选择存放位置（将在其中新建 .dnf-helper 数据目录并复制现有数据）"
        )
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

    def _set_data_dir_async(self) -> None:
        """只重新指定数据目录（不复制旧数据），用于迁移选错位置后重新指定。"""
        from tkinter import filedialog

        target = filedialog.askdirectory(
            title="选择存放位置（将在其中新建 .dnf-helper 数据目录，不复制现有数据）"
        )
        if not target:
            return
        answer = messagebox.askyesno(
            "修改数据目录",
            "只重新指定数据目录，不复制现有数据：\n"
            "· 新目录为空时会以全新数据启动，账号与登录态需重新配置；\n"
            "· 若该目录下已有 .dnf-helper 数据则会直接沿用；\n"
            "· 当前目录里的数据不会被删除。\n"
            "需要重启服务后生效。是否继续？",
            icon=messagebox.QUESTION,
        )
        if not answer:
            return
        if self._service.is_running():
            answer = messagebox.askyesno(
                "修改数据目录",
                "主服务正在运行，修改前需要先停止它。是否继续？",
                icon=messagebox.QUESTION,
            )
            if not answer:
                return
            self._service.stop()
        self._status.set("正在修改数据目录…")

        def job() -> tuple[bool, str]:
            return data_manager.set_data_dir(Path(target))

        self._run_in_thread(job, "data_result")

    def _set_schedule(self) -> None:
        try:
            hour, minute = int(self._hour.get()), int(self._minute.get())
        except ValueError:
            messagebox.showerror("定时任务", "时间必须是数字")
            return
        self._run_in_thread(lambda: system_tasks.schedule_daily(hour, minute), "task")

    def _remove_schedule(self) -> None:
        info = self._schedule_info
        if info is not None and not info.enabled:
            messagebox.showinfo("定时任务", "当前没有设置定时任务")
            return
        self._run_in_thread(system_tasks.remove_schedule, "task")

    def _refresh_schedule_async(self) -> None:
        """后台查询系统定时任务，结果回到主线程绘制定时领取页状态与列表。"""
        self._run_in_thread(system_tasks.schedule_info, "schedule")

    def _render_schedule(self, info: system_tasks.ScheduleInfo) -> None:
        """将系统查询结果绘制为状态行 + 已设置任务列表（行内可取消）。"""
        if info.enabled:
            when = f"每天 {info.time_text}" if info.time_text else (info.detail or "已设置")
            suffix = f"，下次执行 {info.next_run}" if info.next_run else ""
            self._schedule_state.set(f"● 当前状态：已开启（{when}{suffix}）")
        else:
            self._schedule_state.set("○ 当前状态：未设置（到点不会自动领取）")
        area = self._schedule_list_area
        if area is None:
            return
        try:
            children = area.winfo_children()
        except tk.TclError:
            return
        for child in children:
            child.destroy()
        if not info.enabled:
            tk.Label(
                area, text="尚未设置定时任务，设置后会在这里显示。",
                background=_COLOR_CARD, foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
            ).pack(fill=tk.X, pady=(2, 0))
            return
        row = tk.Frame(
            area, background=_COLOR_CARD,
            highlightbackground=_COLOR_BORDER, highlightthickness=1, bd=0,
        )
        row.pack(fill=tk.X, pady=(2, 0))
        texts = tk.Frame(row, background=_COLOR_CARD)
        texts.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 6), pady=7)
        when = f"每天 {info.time_text}" if info.time_text else (info.detail or "已设置")
        title = f"{system_tasks.TASK_NAME} · {when}"
        if info.state:
            title += f" · {info.state}"
        tk.Label(
            texts, text=title, background=_COLOR_CARD, foreground=_COLOR_TEXT,
            font=_font(9, "bold"), anchor=tk.W,
        ).pack(fill=tk.X)
        if info.next_run:
            tk.Label(
                texts, text=f"下次执行：{info.next_run}", background=_COLOR_CARD,
                foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W,
            ).pack(fill=tk.X, pady=(2, 0))
        command = info.command or system_tasks.schedule_command()
        tk.Label(
            texts, text=f"执行命令：{command}", background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8), anchor=tk.W, justify=tk.LEFT,
            wraplength=360,
        ).pack(fill=tk.X, pady=(2, 0))
        _RoundButton(
            row, text="取消任务", command=self._remove_schedule,
            variant="secondary", width=78,
        ).pack(side=tk.RIGHT, padx=(0, 8))

    # ---- 统一弹窗与更新历史 ----

    def _modal_size(self, width: int, height: int) -> tuple[int, int]:
        """按屏幕大小限制弹窗尺寸，避免小屏溢出。"""
        try:
            screen_w = int(self.root.winfo_screenwidth())
            screen_h = int(self.root.winfo_screenheight())
        except Exception:  # noqa: BLE001 - 测试替身可能没有屏幕信息
            return width, height
        return min(width, max(420, screen_w - 80)), min(height, max(360, screen_h - 120))

    def _create_modal(
        self, title: str, subtitle: str = "", *, width: int = 600, height: int = 520
    ) -> tuple[tk.Toplevel, tk.Frame, tk.Frame]:
        """创建与启动器同风格的居中弹窗：标题区 + 内容区 + 底部按钮区。"""
        width, height = self._modal_size(width, height)
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.title(title)
        window.configure(background=_COLOR_BG)
        window.resizable(False, False)
        center_window(window, width, height)
        try:
            window.transient(self.root)
        except tk.TclError:
            pass

        shell = tk.Frame(
            window, background=_COLOR_CARD,
            highlightbackground=_COLOR_BORDER, highlightthickness=1, bd=0,
        )
        shell.pack(fill=tk.BOTH, expand=True)
        head = tk.Frame(shell, background=_COLOR_CARD)
        head.pack(fill=tk.X, padx=18, pady=(16, 0))
        titles = tk.Frame(head, background=_COLOR_CARD)
        titles.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            titles, text=title, background=_COLOR_CARD,
            foreground=_COLOR_TEXT, font=_font(14, "bold"), anchor=tk.W,
        ).pack(fill=tk.X)
        if subtitle:
            tk.Label(
                titles, text=subtitle, background=_COLOR_CARD,
                foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
                justify=tk.LEFT, wraplength=width - 110,
            ).pack(fill=tk.X, pady=(3, 0))
        _RoundButton(
            head, text="✕", command=lambda: self._close_modal(window),
            variant="ghost", width=32, height=30,
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Frame(shell, background=_COLOR_BORDER, height=1).pack(
            fill=tk.X, padx=18, pady=(12, 0)
        )
        body = tk.Frame(shell, background=_COLOR_BG)
        body.pack(fill=tk.BOTH, expand=True, padx=18, pady=12)
        footer = tk.Frame(shell, background=_COLOR_CARD)
        footer.pack(fill=tk.X, padx=18, pady=(0, 14))
        window.protocol("WM_DELETE_WINDOW", lambda: self._close_modal(window))
        window.bind("<Escape>", lambda _event: self._close_modal(window))
        window.deiconify()
        window.lift()
        try:
            window.grab_set()
            window.focus_force()
        except tk.TclError:
            pass
        return window, body, footer

    @staticmethod
    def _close_modal(window: Any) -> None:
        try:
            window.grab_release()
        except tk.TclError:
            pass
        try:
            window.destroy()
        except tk.TclError:
            pass

    def _show_text_modal(
        self, title: str, text: str, *, subtitle: str = "", width: int = 600, height: int = 520
    ) -> tk.Toplevel:
        """只读文本弹窗：与启动器同风格的卡片 + 滚动条 + 关闭按钮，屏幕居中。"""
        window, body, footer = self._create_modal(title, subtitle, width=width, height=height)
        frame = tk.Frame(
            body, background=_COLOR_CARD,
            highlightbackground=_COLOR_BORDER, highlightthickness=1, bd=0,
        )
        frame.pack(fill=tk.BOTH, expand=True)
        widget = tk.Text(
            frame, wrap=tk.WORD, relief=tk.FLAT, bd=0, highlightthickness=0,
            background=_COLOR_CARD, foreground=_COLOR_TEXT, font=_font(10),
            padx=14, pady=12, spacing1=2, spacing3=5, cursor="arrow",
            selectbackground=_COLOR_PRIMARY_SOFT, selectforeground=_COLOR_TEXT,
        )
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        scroll = ttk.Scrollbar(
            frame, orient=tk.VERTICAL, command=widget.yview,
            style="Ah.Vertical.TScrollbar",
        )
        widget.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 2), pady=2)
        widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        _bind_mousewheel(window, widget)
        tk.Label(
            footer, text="按 Esc 可关闭", background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8),
        ).pack(side=tk.LEFT)
        _RoundButton(
            footer, text="关闭", command=lambda: self._close_modal(window),
            variant="secondary", width=88,
        ).pack(side=tk.RIGHT)
        return window

    def _show_schedule_help(self) -> None:
        """弹窗解释定时任务的调度方式、限制与验证方法。"""
        self._show_text_modal(
            "定时领取说明", system_tasks.SCHEDULE_HELP,
            subtitle="由系统计划任务执行，不依赖启动器常驻",
        )

    def _show_browser_help(self) -> None:
        """弹窗解释浏览器内核是否必需、何时才需要下载。"""
        self._show_text_modal(
            "浏览器内核说明", browser_manager.BROWSER_HELP,
            subtitle="是否必须安装、何时才需要下载内核或驱动",
        )

    def _close_history(self, window: Any) -> None:
        view = getattr(self, "_history_view", None)
        if view is not None and view.get("window") is window:
            self._history_view = None
        self._close_modal(window)

    def _show_update_history(self) -> None:
        """点击顶部版本徽章：弹出居中的更新历史（服务端全部热更新版本 + 本机当前）。"""
        local = local_history_entry()
        local_version = int(local.get("version") or 0)
        app_version = self._app_version or APP_VERSION
        hot_text = f"热更新 v{local_version}" if local_version > 0 else "尚未安装热更新"
        subtitle = f"当前客户端 v{app_version} · {hot_text} · 历史记录来自授权服务器"
        window, body, footer = self._create_modal(
            "更新历史", subtitle, width=640, height=620
        )
        self._history_seq = int(getattr(self, "_history_seq", 0)) + 1
        seq = self._history_seq
        host = tk.Frame(body, background=_COLOR_BG)
        host.pack(fill=tk.BOTH, expand=True)
        loading = tk.Frame(host, background=_COLOR_BG)
        loading.pack(fill=tk.BOTH, expand=True)
        tk.Label(
            loading, text="正在读取更新历史…", background=_COLOR_BG,
            foreground=_COLOR_MUTED, font=_font(9),
        ).pack(pady=(70, 12))
        progress = ttk.Progressbar(
            loading, style="Horizontal.TProgressbar", mode="indeterminate", maximum=100
        )
        progress.pack(fill=tk.X, padx=48)
        progress.start(12)
        self._history_view = {
            "window": window,
            "host": host,
            "progress": progress,
            "local": local,
            "seq": seq,
        }
        window.protocol("WM_DELETE_WINDOW", lambda: self._close_history(window))
        window.bind("<Escape>", lambda _event: self._close_history(window))
        tk.Label(
            footer, text="按 Esc 可关闭", background=_COLOR_CARD,
            foreground=_COLOR_MUTED, font=_font(8),
        ).pack(side=tk.LEFT)
        _RoundButton(
            footer, text="关闭", command=lambda: self._close_history(window),
            variant="secondary", width=88,
        ).pack(side=tk.RIGHT)

        def job() -> dict[str, Any]:
            try:
                from app import app_update

                settings = self._update_settings()
                result = app_update.fetch_history(settings, timeout=5.0)
                return {
                    "seq": seq,
                    "ok": result.ok,
                    "entries": result.entries,
                    "reason": result.reason,
                }
            except Exception as exc:  # noqa: BLE001 - 失败在弹窗内友好提示
                return {
                    "seq": seq,
                    "ok": False,
                    "entries": [],
                    "reason": f"读取更新历史失败：{exc}",
                }

        self._run_in_thread(job, "update_history")

    def _render_update_history(self, payload: dict[str, Any]) -> None:
        """后台拉取历史完成后填充弹窗内容。"""
        view = getattr(self, "_history_view", None)
        if view is None or payload.get("seq") != view.get("seq"):
            return
        window = view.get("window")
        try:
            if not window.winfo_exists():
                return
        except Exception:  # noqa: BLE001 - 弹窗可能已被关闭
            return
        progress = view.get("progress")
        if progress is not None:
            progress.stop()
        host = view.get("host")
        if host is None:
            return
        for child in list(host.winfo_children()):
            child.destroy()
        entries, local_version = merge_history_entries(
            list(payload.get("entries") or []), view.get("local")
        )
        ok = bool(payload.get("ok"))
        reason = str(payload.get("reason") or "")
        if not entries:
            self._render_history_empty(host, "" if ok else reason)
            return
        canvas_host = tk.Frame(host, background=_COLOR_BG)
        canvas_host.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(
            canvas_host, background=_COLOR_BG, highlightthickness=0, bd=0,
            yscrollincrement=24,
        )
        scroll = ttk.Scrollbar(
            canvas_host, orient=tk.VERTICAL, command=canvas.yview,
            style="Ah.Vertical.TScrollbar",
        )
        inner = tk.Frame(canvas, background=_COLOR_BG)
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner.bind(
            "<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.bind(
            "<Configure>", lambda event: canvas.itemconfigure(window_id, width=event.width)
        )
        _bind_mousewheel(window, canvas)
        if not ok and reason:
            tk.Label(
                inner, text=f"未能读取服务端历史：{reason}（仅显示本机已知版本）",
                background=_COLOR_BG, foreground=_COLOR_MUTED, font=_font(8),
                anchor=tk.W, justify=tk.LEFT, wraplength=520,
            ).pack(fill=tk.X, padx=12, pady=(8, 0))
        latest = max((int(item.get("version") or 0) for item in entries), default=0)
        for entry in entries:
            self._render_history_card(inner, entry, local_version, latest)
        tk.Frame(inner, background=_COLOR_BG, height=8).pack(fill=tk.X)
        canvas.update_idletasks()
        canvas.configure(scrollregion=canvas.bbox("all"))
        canvas.yview_moveto(0)

    def _render_history_card(
        self, parent: tk.Frame, entry: dict[str, Any], local_version: int, latest: int
    ) -> None:
        """渲染单条历史版本卡片：版本胶囊 + 客户端版本/日期 + 当前/最新标记 + 说明。"""
        version = int(entry.get("version") or 0)
        card = _card(parent, "", fill=tk.X, padx=12, pady=(10, 0))
        row = tk.Frame(card, background=_COLOR_CARD)
        row.pack(fill=tk.X)
        _Pill(
            row, text=f"v{version}", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT
        ).pack(side=tk.LEFT)
        meta_parts: list[str] = []
        client_version = str(entry.get("client_version") or "").strip()
        if client_version:
            meta_parts.append(f"客户端 v{client_version}")
        files = int(entry.get("files") or 0)
        if files:
            meta_parts.append(f"{files} 个文件")
        if meta_parts:
            tk.Label(
                row, text=" · ".join(meta_parts), background=_COLOR_CARD,
                foreground=_COLOR_TEXT, font=_font(9, "bold"), anchor=tk.W,
            ).pack(side=tk.LEFT, padx=(10, 0))
        is_current = version > 0 and version == local_version
        is_latest = version > 0 and version == latest
        badge = ""
        fg, bg = _COLOR_PRIMARY, _COLOR_PRIMARY_SOFT
        if is_current and is_latest:
            badge, fg, bg = "当前 · 最新", _COLOR_SUCCESS, _COLOR_SUCCESS_SOFT
        elif is_current:
            badge, fg, bg = "当前版本", _COLOR_SUCCESS, _COLOR_SUCCESS_SOFT
        elif is_latest:
            badge = "最新"
        if badge:
            _Pill(row, text=badge, fg=fg, bg=bg).pack(side=tk.LEFT, padx=(8, 0))
        when = _format_history_time(str(entry.get("published_at") or ""))
        if when:
            tk.Label(
                row, text=when, background=_COLOR_CARD, foreground=_COLOR_MUTED,
                font=_font(8), anchor=tk.E,
            ).pack(side=tk.RIGHT)
        notes = _format_history_notes(entry)
        if notes:
            tk.Label(
                card, text=notes, background=_COLOR_CARD, foreground=_COLOR_TEXT,
                font=_font(9), anchor=tk.W, justify=tk.LEFT, wraplength=500,
            ).pack(fill=tk.X, pady=(8, 0))
        else:
            tk.Label(
                card, text="（该版本没有更新说明）", background=_COLOR_CARD,
                foreground=_COLOR_MUTED, font=_font(9), anchor=tk.W,
            ).pack(fill=tk.X, pady=(8, 0))

    def _render_history_empty(self, host: tk.Frame, message: str) -> None:
        box = tk.Frame(host, background=_COLOR_BG)
        box.pack(fill=tk.BOTH, expand=True)
        _Pill(
            box, text="更新历史", fg=_COLOR_PRIMARY, bg=_COLOR_PRIMARY_SOFT
        ).pack(pady=(70, 10))
        tk.Label(
            box, text="暂时无法读取更新历史" if message else "暂无更新历史",
            background=_COLOR_BG, foreground=_COLOR_TEXT, font=_font(11, "bold"),
        ).pack()
        detail = message or "客户端发布热更新后，历史版本与更新说明会显示在这里。"
        tk.Label(
            box, text=detail, background=_COLOR_BG, foreground=_COLOR_MUTED,
            font=_font(9), justify=tk.CENTER, wraplength=420,
        ).pack(padx=30, pady=(8, 0))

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
        启动过渡期（进程已拉起但 /health 尚未就绪）按钮保持旋转加载态，不提前变绿。
        """
        running = self._service.is_running()
        starting = bool(getattr(self, "_service_starting", False))
        if starting:
            if self._service_label is not None:
                self._service_label.set(
                    text="◌ 主服务启动中", fg=_COLOR_WARNING, bg=_COLOR_WARNING_SOFT
                )
            hint = getattr(self, "_service_hint", None)
            if hint is not None:
                hint.set("正在启动主服务，就绪后自动切换为「打开应用主页」")
            if self._start_button is not None:
                self._start_button.set(
                    text="正在启动…",
                    variant="primary",
                    disabled=True,
                    loading=True,
                )
            if self._stop_button is not None:
                self._stop_button.set(disabled=True)
            return
        self._service_was_running = running
        if running:
            self._service_status.set("● 主服务运行中")
            hint = getattr(self, "_service_hint", None)
            if hint is not None:
                hint.set("主服务已在后台运行，点「打开应用主页」进入 Web 界面")
            if self._service_label is not None:
                self._service_label.set(
                    text="● 主服务运行中", fg=_COLOR_SUCCESS, bg=_COLOR_SUCCESS_SOFT
                )
        else:
            self._service_status.set("○ 主服务未启动")
            hint = getattr(self, "_service_hint", None)
            if hint is not None:
                hint.set("启动后可打开 Web 界面领取活动")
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
                loading=False,
            )
        if self._stop_button is not None:
            self._stop_button.set(disabled=not running)

    def _start_main_app(self) -> None:
        if getattr(self, "_service_starting", False):
            return
        self._service_starting = True
        self._status.set("正在启动主服务，等待服务就绪…")
        # 立即切到加载动画，避免进程刚拉起就误显示成可点击的绿色「打开应用主页」
        self._refresh_service_state()

        def job() -> service.ServiceStatus:
            started = self._service.start()
            if not started.ok:
                return started
            return self._service.wait_until_ready()

        self._run_in_thread(job, "service")

    def _restart_client(self) -> None:
        """重启启动器（只重启客户端面板，不自动拉起主服务）。"""
        from app.desktop.restart import restart_launcher

        self._status.set("正在重启客户端…")
        # 主服务由用户手动「启动服务」控制：重启客户端时先停掉旧代码进程，
        # 不在新进程里自动拉起，避免「重启客户端」顺带默认启动服务器。
        self._service.stop()
        if not restart_launcher():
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

    # ---- 授权与激活 ----

    def _refresh_license_async(self) -> None:
        """后台读取本机授权状态，tk 线程只做展示更新。"""
        def job() -> dict[str, Any]:
            try:
                settings = self._update_settings()
                return {
                    "ok": True,
                    "settings": settings,
                    "state": license_view.license_state(settings),
                }
            except Exception as exc:  # noqa: BLE001 - 授权读取失败不阻塞面板
                return {
                    "ok": False,
                    "message": f"读取授权状态失败：{exc}",
                    "state": license_view.LicenseViewState(
                        account_id=None, qq="", valid=False,
                        status_text="读取授权状态失败", hint_text=str(exc),
                    ),
                }

        self._run_in_thread(job, "license_state")

    def _render_license_state(self, payload: dict[str, Any]) -> None:
        """按查询结果刷新授权胶囊、提示与激活按钮。"""
        self._license_settings = payload.get("settings")
        self._license_state = payload["state"]
        state: license_view.LicenseViewState = self._license_state
        self._license_hint.set(state.hint_text)
        if self._license_badge is not None:
            fg, bg = (
                (_COLOR_SUCCESS, _COLOR_SUCCESS_SOFT)
                if state.valid
                else (_COLOR_WARNING, _COLOR_WARNING_SOFT)
            )
            self._license_badge.set(text=state.status_text, fg=fg, bg=bg)
        settings = payload.get("settings")
        configured = bool(settings and settings.license_server_url.strip())
        if self._license_activate_button is not None:
            # 激活不再依赖本地 QQ / 账号，只要配置了授权服务器即可提交激活码
            self._license_activate_button.set(disabled=not configured)
        if self._license_code_entry is not None:
            self._license_code_entry.configure(state="normal" if configured else "disabled")
        summary = self._sidebar_summary.get().splitlines()
        license_line = "授权：已授权" if state.valid else "授权：未授权"
        if len(summary) >= 3:
            summary[2] = license_line
        elif len(summary) == 2:
            summary.append(license_line)
        else:
            summary = ["客户端：—", "活动包：—", license_line]
        self._sidebar_summary.set("\n".join(summary))

    def _activate_async(self) -> None:
        """提交激活；已授权时先二次确认（同码叠加、换码覆盖）。"""
        settings = self._license_settings or self._update_settings()
        if not settings.license_server_url.strip():
            messagebox.showwarning("激活授权", "未配置授权服务器，无法激活")
            return
        state = self._license_state
        code = (self._license_code_var.get() or "").strip()
        if not code:
            self._status.set("请输入激活码")
            return
        if state.valid:
            expires = license_view.format_expiry(state.expires_at, settings.timezone)
            remaining = license_view.format_remaining(state.expires_at, state.remaining_text)
            confirmed = messagebox.askyesno(
                "确认再次激活",
                f"本机已授权，到期 {expires}（剩余 {remaining}）。\n\n"
                "若填的是同一张激活码，会在剩余时长上叠加新码天数（剩余小时不浪费）；"
                "若换用另一张码，则覆盖当前授权、从现在重新计时。"
                "绑定机器码以本次激活为准。是否继续？",
                icon=messagebox.QUESTION,
            )
            if not confirmed:
                return
        self._license_code_var.set("")
        self._status.set("正在提交激活…")
        self._run_in_thread(
            lambda: license_view.submit_activation(code, settings),
            "license_result",
        )

    def _copy_support_group(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(SUPPORT_QQ_GROUP)
        self._status.set(f"群号 {SUPPORT_QQ_GROUP} 已复制，请到 QQ 搜索加群并私聊群主")

    def _show_usage_notice(self) -> None:
        """只读查看使用须知，复用 Web 门槛的同一份正文。"""
        self._show_text_modal(
            "使用须知", "\n\n".join(USAGE_NOTICE_PARAGRAPHS),
            subtitle="使用本工具前请阅读；与 Web 端共用同一份正文",
        )

    def _restart_service_async(self) -> None:
        """只重启后台 Web 主服务，让新活动注册表生效（不重启启动器）。"""
        if getattr(self, "_service_starting", False):
            return
        # 主服务未运行时保持「手动启动」：不因点重启而顺带拉起服务
        if not self._service.is_running():
            self._status.set("主服务未运行，请先手动点「启动服务」")
            if self._restart_service_button is not None:
                self._restart_service_button.set(
                    text="重启主服务", disabled=True, loading=False
                )
            return
        self._service_starting = True
        self._status.set("正在重启主服务，等待服务就绪…")
        if self._restart_service_button is not None:
            self._restart_service_button.set(text="正在重启…", disabled=True, loading=True)
        if (
            getattr(self, "_update_apply_mode", "") == "restart_service"
            and self._update_apply_button is not None
        ):
            # 更新页的蓝色按钮同步进入按下/处理中状态，完成后变灰
            self._update_apply_button.set(text="正在重启…", disabled=True, loading=True)
        # 立即进入「启动中」加载态，避免重启过程中按钮/右上角胶囊提前变绿
        self._refresh_service_state()

        def job() -> tuple[bool, str]:
            stopped = self._service.stop()
            if not stopped.ok:
                return False, stopped.message
            started = self._service.start()
            if not started.ok:
                return False, started.message
            ready = self._service.wait_until_ready()
            if not ready.ok:
                return False, ready.message
            return True, "主服务已重启，新活动已生效"

        self._run_in_thread(job, "service_restart")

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
        self._update_apply_mode = "apply"
        if self._restart_client_button is not None:
            self._restart_client_button.set(disabled=True)
        if self._restart_service_button is not None:
            self._restart_service_button.set(disabled=True)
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
                messages: list[str] = []
                client_status = "客户端：已是最新版本"
                activity_status = "活动包：已是最新版本"
                if settings.license_sync_on_start:
                    if app_update.boot_supported():
                        self._queue.put(("update_stage", "正在检查客户端热更新…"))
                        check = app_update.check_update(settings, timeout=3.0)
                        if check.available:
                            pending["client"] = check.version
                            pending["client_notes"] = check.notes_full or check.notes
                            if check.full_upgrade:
                                pending["client_full_upgrade"] = True
                        elif check.reason and check.reason != "已是最新版本":
                            client_status = f"客户端：{check.reason}"
                            messages.append(check.reason)
                    self._queue.put(("update_stage", "正在检查活动脚本包…"))
                    activity_check = remote.check_update(settings, timeout=3.0)
                    if activity_check.available:
                        pending["activity"] = activity_check.version
                        pending["activity_notes"] = (
                            activity_check.notes_full or activity_check.notes
                        )
                    elif activity_check.reason and activity_check.reason != "已是最新版本":
                        activity_status = f"活动包：{activity_check.reason}"
                message = "；".join(messages) if messages else "已是最新版本"
                return {
                    "ok": True,
                    "pending": pending,
                    "message": message,
                    "client_status": client_status,
                    "activity_status": activity_status,
                }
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
                activity_updated = False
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

                        activity_updated = True
                        note = short_notes(activity_result.notes)
                        done.append(
                            f"活动脚本 v{activity_result.version}（{activity_result.files} 个活动）"
                            + (f"：{note}" if note else "")
                            + ("（需重启主服务生效）" if self._service.is_running() else "")
                        )
                    else:
                        done.append("活动脚本已是最新版本")
                return {
                    "ok": True,
                    "message": "；".join(done),
                    "pending": {},
                    "client_updated": client_updated,
                    "activity_updated": activity_updated,
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "message": f"更新失败：{exc}",
                    "pending": pending,
                }

        self._run_in_thread(job, "update_apply")

    @staticmethod
    def _format_update_prompt(pending: dict[str, Any]) -> str:
        """构造「发现新版本」弹窗正文：列出各类更新版本号与完整更新内容。"""
        from app.update_notes import clean_notes

        blocks: list[str] = []
        if "client" in pending:
            title = f"客户端热更新 v{pending['client']}"
            if pending.get("client_full_upgrade"):
                title += "（需整包升级）"
            note = clean_notes(pending.get("client_notes"))
            blocks.append(f"{title}\n{note}" if note else title)
        if "activity" in pending:
            title = f"活动脚本包 v{pending['activity']}"
            note = clean_notes(pending.get("activity_notes"))
            blocks.append(f"{title}\n{note}" if note else title)
        body = "\n\n".join(blocks) if blocks else "发现可用更新"
        return (
            "检测到新版本，是否立即下载并更新？\n\n"
            f"{body}\n\n"
            "选择「否」可稍后在左侧「更新」页手动更新。"
        )

    def _prompt_update_if_available(self) -> None:
        """发现更新时主动弹窗，确认后直接进入更新流程（同一版本只提示一次）。"""
        pending = dict(self._pending_updates)
        if not pending:
            return
        key = f"c{pending.get('client', '')}-a{pending.get('activity', '')}"
        if key == getattr(self, "_update_prompted_key", ""):
            return
        self._update_prompted_key = key
        text = self._format_update_prompt(pending)
        if not messagebox.askyesno(
            "发现新版本", text, icon=messagebox.QUESTION, parent=self.root
        ):
            self._status.set("发现新版本，已暂缓更新；可在「更新」页手动更新")
            return
        if getattr(self, "_pages", None):
            self._select_page("updates")
        self._apply_updates_async()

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
        from app.update_notes import short_notes

        client_updated = bool(payload.get("client_updated"))
        activity_updated = bool(payload.get("activity_updated"))
        if checking:
            if self._pending_updates:
                parts: list[str] = []
                if "client" in self._pending_updates:
                    part = f"客户端 v{self._pending_updates['client']}"
                    note = short_notes(self._pending_updates.get("client_notes"))
                    if note:
                        part += f"：{note}"
                    parts.append(part)
                    suffix = f" · {note}" if note else ""
                    if self._pending_updates.get("client_full_upgrade"):
                        suffix += " · 需整包升级 v4.0.0+"
                    self._client_status.set(
                        f"客户端：发现 v{self._pending_updates['client']}{suffix}"
                    )
                if "activity" in self._pending_updates:
                    part = f"活动脚本 v{self._pending_updates['activity']}"
                    note = short_notes(self._pending_updates.get("activity_notes"))
                    if note:
                        part += f"：{note}"
                    parts.append(part)
                    suffix = f" · {note}" if note else ""
                    self._activity_status.set(
                        f"活动包：发现 v{self._pending_updates['activity']}{suffix}"
                    )
                self._update_status.set(
                    "发现更新：" + "；".join(parts) + "\n点「立即更新」"
                )
                self._status.set("发现新版本：" + "；".join(parts))
                self._prompt_update_if_available()
            else:
                self._update_status.set(payload.get("message") or "已是最新版本")
                self._client_status.set(payload.get("client_status") or "客户端：已是最新版本")
                self._activity_status.set(
                    payload.get("activity_status") or "活动包：已是最新版本"
                )
        else:
            message = payload.get("message") or ("更新完成" if ok else "更新失败")
            self._update_status.set(message)
            if ok:
                tips: list[str] = []
                if client_updated:
                    self._client_hot_updated = True
                    if self._restart_client_button is not None:
                        self._restart_client_button.set(disabled=False)
                    tips.append("点「重启客户端」让新代码生效")
                if activity_updated:
                    self._activity_updated = True
                    if self._service.is_running():
                        if self._restart_service_button is not None:
                            self._restart_service_button.set(disabled=False)
                        tips.append("点「重启主服务」让新活动生效")
                    else:
                        tips.append("主服务未运行，新活动将在下次启动时生效")
                messagebox.showinfo(
                    "更新完成",
                    message + ("\n\n" + "；".join(tips) + "。" if tips else ""),
                )
            else:
                # 失败后清掉已提示标记，下次检查/重试仍会弹窗提醒
                self._update_prompted_key = ""
                messagebox.showerror("更新失败", message)
        if not checking and ok and client_updated:
            self._update_apply_mode = "restart_client"
        elif not checking and ok and activity_updated and self._service.is_running():
            self._update_apply_mode = "restart_service"
        else:
            self._update_apply_mode = "apply"
        if self._update_apply_button is not None:
            if self._update_apply_mode == "restart_client":
                self._update_apply_button.set(
                    text="重启客户端", command=self._restart_client, disabled=False
                )
            elif self._update_apply_mode == "restart_service":
                self._update_apply_button.set(
                    text="重启主服务", command=self._restart_service_async, disabled=False
                )
            else:
                self._update_apply_button.set(
                    text="立即更新",
                    command=self._apply_updates_async,
                    disabled=not bool(self._pending_updates),
                )

    def _stop_and_quit(self) -> None:
        """异步关闭后台服务，完成后由 _poll_queue 结束主循环。"""
        current_tray = getattr(self, "_tray", None)
        if current_tray is not None:
            current_tray.stop()
            self._tray = None
        self._quit_on_stop = True
        self._run_in_thread(self._service.stop, "service")

    def _on_close(self) -> None:
        """处理「退出」与窗口关闭按钮。

        - 服务未运行：直接退出；
        - 未勾选「后台运行」：直接停止服务并彻底退出，不弹窗；
        - 勾选「后台运行」：询问是否同时关闭后台服务；选「是」彻底退出，
          选「否」驻留系统托盘（Windows 不支持时回退任务栏最小化，服务继续后台运行，
          双击托盘图标恢复面板，右键可立即补跑），
          选「取消」返回面板。
        """
        poll_job = getattr(self, "_kernel_poll_job", None)
        if poll_job is not None:
            try:
                self.root.after_cancel(poll_job)
            except tk.TclError:
                pass
            self._kernel_poll_job = None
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
            "「否」：最小化到系统托盘（不支持时回退任务栏），服务继续后台运行\n"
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
            if tray.tray_supported() and hasattr(self.root, "withdraw") and self._enable_tray():
                self.root.withdraw()
                self._status.set("已驻留系统托盘，后台服务继续运行（双击托盘图标恢复面板）")
            else:
                self.root.iconify()
                self._status.set("已最小化到任务栏，后台服务继续运行")

    def run(self) -> None:
        """显示面板；主服务由面板自己管理，退出面板后返回。"""
        self._refresh_data_async()
        self._render_kernel_management()
        if hasattr(self.root, "after"):
            self._poll_kernel_download()
        # 不自动拉起主服务：启动服务必须由用户手动点击（重启客户端也不默认启动）
        os.environ.pop("DNF_LAUNCHER_AUTOSTART", None)
        self.root.mainloop()
        self.root.destroy()


def show_launcher() -> None:
    """启动桌面设置面板。"""
    data_manager.apply_data_dir_pref()
    Launcher().run()
