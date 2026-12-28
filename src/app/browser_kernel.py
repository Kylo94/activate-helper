"""浏览器内核切换：枚举、用户选择持久化与跨页面后台下载状态机。

「管理内核」在桌面启动器与 Web UI 两处提供入口，共用本模块：
- 已安装内核：本机 Chrome / Edge / Chromium，可在已安装之间自由切换；
- 独立内核：Playwright 下载的 Chromium，默认未下载，只有下载成功后才可选；
- 下载在进程级后台线程执行，状态写入用户数据目录的共享文件，关闭页面
  （启动器切页或 Web 弹窗关闭）不中断下载，重新打开仍能继续看到进度。
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.download_progress import DownloadInfo
from app.paths import user_data_dir

BUNDLED_KEY = "bundled"
AUTO_KEY = "auto"
DRIVER_TARGET = "driver"
SELECTION_FILE = "browser_kernel.json"
DOWNLOAD_STATE_FILE = "browser_kernel_download.json"
_DOWNLOAD_STALE_SECONDS = 120


@dataclass(frozen=True)
class KernelOption:
    """一个可切换的内核选项。"""

    key: str
    label: str
    kind: str  # "system" | "bundled"
    installed: bool
    driver_ready: bool
    detail: str
    channel: str = ""
    executable_path: str = ""

    @property
    def selectable(self) -> bool:
        """可执行内核已就位且驱动可用时才允许切换。"""
        return self.installed and self.driver_ready

    def launch_kwargs(self, *, headless: bool = False) -> dict[str, Any]:
        if self.key == BUNDLED_KEY:
            return {"channel": "chromium"} if headless else {}
        if self.channel:
            return {"channel": self.channel}
        if self.executable_path:
            return {"executable_path": self.executable_path}
        return {}


@dataclass
class DownloadState:
    """一次内核/驱动下载的即时快照，可跨进程共享。"""

    stage: str = "idle"  # idle | downloading | extracting | done | error
    text: str = ""
    source: str = ""
    percent: int | None = None
    size_text: str = ""
    speed_text: str = ""
    target: str = BUNDLED_KEY
    error: str = ""
    pid: int = 0
    updated_at: float = 0.0

    @property
    def active(self) -> bool:
        return self.stage in ("downloading", "extracting")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DownloadState:
        return cls(
            stage=str(raw.get("stage") or "idle"),
            text=str(raw.get("text") or ""),
            source=str(raw.get("source") or ""),
            percent=raw.get("percent") if isinstance(raw.get("percent"), int) else None,
            size_text=str(raw.get("size_text") or ""),
            speed_text=str(raw.get("speed_text") or ""),
            target=str(raw.get("target") or BUNDLED_KEY),
            error=str(raw.get("error") or ""),
            pid=int(raw.get("pid") or 0),
            updated_at=float(raw.get("updated_at") or 0.0),
        )


def _state_path() -> Path:
    return user_data_dir() / DOWNLOAD_STATE_FILE


def _selection_path() -> Path:
    return user_data_dir() / SELECTION_FILE


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, OSError):
        # 无法判定时保守认为仍存活（Windows 上 signal=0 不受支持），
        # 由时间戳新鲜度兜底判定中断。
        return True
    return True


def list_kernels() -> list[KernelOption]:
    """枚举本机全部已安装系统浏览器与独立内核（不启动 Playwright）。"""
    from app.desktop import browser_manager
    from app.sessions import browser as browser_sessions

    driver_ready = browser_manager._driver_paths() is not None
    options: list[KernelOption] = []
    for target in browser_sessions.detect_all_system_browsers():
        key = target.channel or "chromium-system"
        options.append(
            KernelOption(
                key=key,
                label=target.label,
                kind="system",
                installed=True,
                driver_ready=driver_ready,
                detail=(
                    "系统已安装 · 可切换"
                    if driver_ready
                    else "系统已安装 · 需先补齐 Playwright 驱动"
                ),
                channel=target.channel,
                executable_path=target.executable_path,
            )
        )
    bundled_exe = browser_manager._installed_chromium_executable()
    options.append(
        KernelOption(
            key=BUNDLED_KEY,
            label="独立内核（Playwright Chromium）",
            kind="bundled",
            installed=bundled_exe is not None,
            driver_ready=driver_ready,
            detail=str(bundled_exe) if bundled_exe is not None else "未下载",
        )
    )
    return options


def get_selected_key() -> str:
    """当前选中的内核 key；空串表示自动（沿用内置优先级）。"""
    return str(_read_json(_selection_path()).get("selected") or "")


def set_selected_key(key: str) -> KernelOption:
    """切换内核并持久化；未安装的内核（尤其未下载的独立内核）一律拒绝。"""
    if key == AUTO_KEY:
        _write_json(_selection_path(), {"selected": ""})
        return KernelOption(
            key=AUTO_KEY,
            label="自动",
            kind="system",
            installed=True,
            driver_ready=True,
            detail="优先独立内核，其次系统浏览器",
        )
    match = next((opt for opt in list_kernels() if opt.key == key), None)
    if match is None:
        raise ValueError("未找到该内核")
    if not match.selectable:
        if match.kind == "bundled":
            raise ValueError("独立内核尚未下载成功，暂不能切换")
        raise ValueError("当前内核不可用（Playwright 驱动尚未就绪）")
    _write_json(_selection_path(), {"selected": key})
    return match


def resolve_launch_kwargs(
    playwright: Any, *, headless: bool, bundled_ready: bool
) -> dict[str, Any]:
    """按用户选择解析 Playwright 启动参数；选中项失效时回退内置优先级。"""
    from app.sessions.browser import BrowserKernelMissing, detect_system_browser

    selected = get_selected_key()
    if selected and selected != AUTO_KEY:
        for opt in list_kernels():
            if opt.key != selected or not opt.selectable:
                continue
            if opt.kind == "bundled" and not bundled_ready:
                break
            return opt.launch_kwargs(headless=headless)
    if bundled_ready:
        return {"channel": "chromium"} if headless else {}
    target = detect_system_browser()
    if target is None:
        raise BrowserKernelMissing()
    return target.launch_kwargs()


class KernelDownloadManager:
    """管理后台下载线程；状态落共享文件，两处 UI 与跨页面都能看到进度。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current = DownloadState()
        self._thread: threading.Thread | None = None
        self._last_write = 0.0

    def _load_shared(self) -> DownloadState | None:
        raw = _read_json(_state_path())
        if not raw:
            return None
        state = DownloadState.from_dict(raw)
        if not state.active:
            return state
        fresh = time.time() - state.updated_at <= _DOWNLOAD_STALE_SECONDS
        if not _pid_alive(state.pid) or not fresh:
            return DownloadState(
                stage="error",
                text="上次下载已中断，请重新点击下载",
                error="下载进程已退出",
                target=state.target,
            )
        return state

    def state(self) -> DownloadState:
        """返回最新状态：本地线程优先，否则读取共享文件（跨进程）。"""
        with self._lock:
            local = self._thread is not None and self._thread.is_alive()
            if local:
                return DownloadState(**asdict(self._current))
            shared = self._load_shared()
            if shared is not None:
                return shared
            return DownloadState(**asdict(self._current))

    def _save(self, state: DownloadState, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_write < 0.3:
            return
        self._last_write = now
        try:
            _write_json(_state_path(), state.to_dict())
        except OSError:
            pass

    def _update(self, **fields: Any) -> None:
        with self._lock:
            for key, value in fields.items():
                setattr(self._current, key, value)
            self._current.updated_at = time.time()
            self._save(self._current, force=self._current.stage in ("done", "error"))

    def _on_status(self, info: DownloadInfo) -> None:
        if info.state == "extracting":
            stage = "extracting"
            text = "下载完成，正在解压安装…"
        elif info.state == "done":
            stage = "done"
            text = "100% · 安装完成"
        else:
            stage = "downloading"
            pct = f"{info.percent}%" if info.percent is not None else "—"
            text = f"{pct}（{info.size_text}）"
        self._update(
            stage=stage,
            text=text,
            source=info.source,
            percent=info.percent,
            size_text=info.size_text,
            speed_text=info.speed_text,
        )

    def start(self, target: str = BUNDLED_KEY) -> bool:
        """启动后台下载；已有下载进行中（含其他进程）时返回 False。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            shared = self._load_shared()
            if shared is not None and shared.active:
                return False
            self._current = DownloadState(
                stage="downloading",
                text="正在准备下载…",
                target=target,
                pid=os.getpid(),
                updated_at=time.time(),
            )
            self._save(self._current, force=True)
            self._thread = threading.Thread(
                target=self._run, args=(target,), daemon=True, name="kernel-download"
            )
            self._thread.start()
            return True

    def _run(self, target: str) -> None:
        from app.desktop import browser_manager

        try:
            def on_progress(text: str) -> None:
                self._update(text=text)

            if target == DRIVER_TARGET:
                result = browser_manager.ensure_driver(
                    on_progress=on_progress, on_status=self._on_status
                )
            else:
                result = browser_manager.install_bundled_chromium(
                    on_progress=on_progress, on_status=self._on_status
                )
            if result.ok:
                self._update(
                    stage="done",
                    percent=100,
                    text=result.message,
                    error="",
                    speed_text="—",
                )
            else:
                self._update(
                    stage="error",
                    text=result.message,
                    error=result.message,
                )
        except Exception as exc:  # noqa: BLE001 - 后台线程异常不能静默丢失
            self._update(
                stage="error",
                text=f"下载失败：{exc}",
                error=str(exc),
            )


_CURRENT = DownloadState()
MANAGER = KernelDownloadManager()


def download_state() -> DownloadState:
    return MANAGER.state()


def start_download(target: str = BUNDLED_KEY) -> bool:
    return MANAGER.start(target)
