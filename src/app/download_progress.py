"""下载进度数据模型与实时速度计算（驱动与浏览器内核下载共用）。"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class DownloadInfo:
    """一次下载任务的即时进度快照。"""

    source: str
    stage: str
    downloaded: int = 0
    total: int = 0
    speed_bps: float = 0.0
    state: str = "downloading"  # downloading | extracting | done

    @property
    def percent(self) -> int | None:
        if self.total > 0:
            return max(0, min(100, int(self.downloaded * 100 / self.total)))
        return None

    @property
    def size_text(self) -> str:
        if self.total > 0:
            return f"{self.downloaded / 1048576:.1f} / {self.total / 1048576:.1f} MB"
        return f"{self.downloaded / 1048576:.1f} MB"

    @property
    def speed_text(self) -> str:
        if self.state != "downloading":
            return "—"
        if self.speed_bps > 0:
            if self.speed_bps >= 1048576:
                return f"{self.speed_bps / 1048576:.1f} MB/s"
            return f"{self.speed_bps / 1024:.0f} KB/s"
        return "计算中…"

    def format(self) -> str:
        """单行状态文案，供日志/状态栏复用。"""
        if self.state == "extracting":
            return f"{self.source} · {self.stage} · 下载完成，正在解压安装…"
        if self.state == "done":
            return f"{self.source} · {self.stage} · 100% · 安装完成"
        pct = f"{self.percent}%" if self.percent is not None else "—"
        return (
            f"{self.source} · {self.stage} · {pct} · "
            f"{self.size_text} · {self.speed_text}"
        )


class SpeedMeter:
    """基于最近若干秒字节增量的滑动窗口速度（字节/秒）。"""

    def __init__(self, window: float = 1.5) -> None:
        self._window = window
        self._samples: deque[tuple[float, int]] = deque()
        self._last = 0.0

    def update(self, downloaded: int) -> float:
        now = time.monotonic()
        self._samples.append((now, downloaded))
        cutoff = now - self._window
        while len(self._samples) > 2 and self._samples[0][0] < cutoff:
            self._samples.popleft()
        first_t, first_bytes = self._samples[0]
        elapsed = now - first_t
        if elapsed >= 0.2:
            self._last = max(0.0, (downloaded - first_bytes) / elapsed)
        return self._last
