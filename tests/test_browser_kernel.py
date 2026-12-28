"""管理内核：枚举、选择持久化、启动参数解析与后台下载状态机测试。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app import browser_kernel
from app.desktop import browser_manager
from app.download_progress import DownloadInfo
from app.sessions import browser as browser_sessions


@pytest.fixture
def isolated_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把选择与下载状态隔离到临时目录，避免污染真实用户配置。"""
    monkeypatch.setattr(browser_kernel, "_selection_path", lambda: tmp_path / "sel.json")
    monkeypatch.setattr(browser_kernel, "_state_path", lambda: tmp_path / "dl.json")
    return tmp_path


def _fake_kernels(
    monkeypatch: pytest.MonkeyPatch,
    *,
    driver: bool = True,
    bundled: bool = False,
    systems: tuple[str, ...] = ("chrome", "msedge"),
) -> None:
    monkeypatch.setattr(
        browser_manager,
        "_driver_paths",
        lambda: (Path("/node"), Path("/cli.js")) if driver else None,
    )
    monkeypatch.setattr(
        browser_manager,
        "_installed_chromium_executable",
        lambda: Path("/bundled/chrome") if bundled else None,
    )
    targets = [
        browser_sessions.BrowserTarget(
            label="Google Chrome" if ch == "chrome" else "Microsoft Edge", channel=ch
        )
        for ch in systems
    ]
    monkeypatch.setattr(browser_sessions, "detect_all_system_browsers", lambda: targets)
    monkeypatch.setattr(
        browser_sessions, "detect_system_browser", lambda: targets[0] if targets else None
    )


def test_list_kernels_reports_system_and_bundled(
    isolated_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_kernels(monkeypatch, driver=True, bundled=False)
    kernels = browser_kernel.list_kernels()
    assert [k.key for k in kernels] == ["chrome", "msedge", "bundled"]
    assert [k.selectable for k in kernels] == [True, True, False]
    bundled = kernels[-1]
    assert bundled.installed is False
    assert bundled.detail == "未下载"

    _fake_kernels(monkeypatch, driver=True, bundled=True)
    kernels = browser_kernel.list_kernels()
    assert kernels[-1].installed is True
    assert kernels[-1].selectable is True


def test_set_selected_key_rejects_undownloaded_bundled(
    isolated_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_kernels(monkeypatch, driver=True, bundled=False)
    with pytest.raises(ValueError, match="尚未下载成功"):
        browser_kernel.set_selected_key("bundled")
    assert browser_kernel.get_selected_key() == ""

    opt = browser_kernel.set_selected_key("msedge")
    assert opt.label == "Microsoft Edge"
    assert browser_kernel.get_selected_key() == "msedge"

    _fake_kernels(monkeypatch, driver=True, bundled=True)
    assert browser_kernel.set_selected_key("bundled").key == "bundled"
    assert browser_kernel.get_selected_key() == "bundled"

    # 驱动缺失时系统浏览器不可选，防止切换后启动失败
    _fake_kernels(monkeypatch, driver=False, bundled=True)
    with pytest.raises(ValueError, match="驱动"):
        browser_kernel.set_selected_key("chrome")

    browser_kernel.set_selected_key(browser_kernel.AUTO_KEY)
    assert browser_kernel.get_selected_key() == ""


def test_resolve_launch_kwargs_respects_selection(
    isolated_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_kernels(monkeypatch, driver=True, bundled=True)
    fake_pw = object()

    browser_kernel.set_selected_key("msedge")
    assert browser_kernel.resolve_launch_kwargs(fake_pw, headless=True, bundled_ready=True) == {
        "channel": "msedge"
    }

    browser_kernel.set_selected_key("bundled")
    assert browser_kernel.resolve_launch_kwargs(fake_pw, headless=True, bundled_ready=True) == {
        "channel": "chromium"
    }
    assert browser_kernel.resolve_launch_kwargs(fake_pw, headless=False, bundled_ready=True) == {}

    # 选中的独立内核失效时回退原优先级（bundled 优先，其次系统浏览器）
    assert browser_kernel.resolve_launch_kwargs(fake_pw, headless=True, bundled_ready=False) == {
        "channel": "chrome"
    }


def test_download_manager_background_progress_and_shared_state(
    isolated_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """下载在后台线程跑，页面反复读取共享状态不影响进度与最终结果。"""
    from app.desktop import browser_manager as bm

    started = threading.Event()
    release = threading.Event()

    def fake_install(
        *,
        on_progress: Any = None,
        on_status: Any = None,
        **_kw: Any,
    ) -> browser_manager.InstallResult:
        started.set()
        # 卡住后台线程，确保「重复点击」一定发生在下载进行中而非瞬间完成后
        release.wait(3)
        assert on_status is not None
        on_status(
            DownloadInfo(
                source="国内镜像", stage="Chromium", downloaded=50, total=100, speed_bps=1024
            )
        )
        assert on_progress is not None
        on_progress("正在提取…")
        return browser_manager.InstallResult(True, "浏览器内核已安装（国内镜像）")

    monkeypatch.setattr(bm, "install_bundled_chromium", fake_install)
    manager = browser_kernel.KernelDownloadManager()
    assert manager.start(browser_kernel.BUNDLED_KEY) is True
    assert started.wait(3)
    # 已有下载进行中时重复点击不会启动第二个任务
    assert manager.start(browser_kernel.BUNDLED_KEY) is False
    release.set()

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        st = manager.state()
        if st.stage in ("done", "error"):
            break
        time.sleep(0.02)
    st = manager.state()
    assert st.stage == "done"
    assert st.percent == 100
    assert "已安装" in st.text
    assert st.pid == os.getpid()
    # 共享状态文件可用于另一进程/另一页面读取进度
    raw = browser_kernel._read_json(isolated_paths / "dl.json")
    assert browser_kernel.DownloadState.from_dict(raw).stage == "done"


def test_download_manager_reports_failure(
    isolated_paths: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        browser_manager,
        "install_bundled_chromium",
        lambda **_kw: browser_manager.InstallResult(False, "镜像与官方源均失败"),
    )
    manager = browser_kernel.KernelDownloadManager()
    assert manager.start() is True
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        st = manager.state()
        if st.stage in ("done", "error"):
            break
        time.sleep(0.02)
    assert manager.state().stage == "error"
    assert "均失败" in manager.state().error


def test_stale_download_state_marked_interrupted(isolated_paths: Path) -> None:
    browser_kernel._write_json(
        isolated_paths / "dl.json",
        {
            "stage": "downloading",
            "text": "50%",
            "pid": 99999999,
            "updated_at": time.time() - 999,
        },
    )
    state = browser_kernel.KernelDownloadManager().state()
    assert state.stage == "error"
    assert "中断" in state.text
