"""桌面启动器服务层测试：环境检测、浏览器管理、定时与自启。

默认不启动真实 tkinter 窗口、不修改真实系统计划任务；通过 mock 隔离外部副作用。
仅侧栏可见性回归在图形环境下创建一次真实窗口并检查导航项布局。
"""

from __future__ import annotations

import io
import json
import os
import queue
import socket
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.desktop import browser_manager, environment, launcher, service, system_tasks

# ---- 环境检测 ----


def test_environment_lines_include_key_states(monkeypatch: pytest.MonkeyPatch) -> None:
    info = environment.EnvironmentInfo(
        python_version="3.12.0",
        frozen=True,
        app_version="1.25.0",
        data_dir="/tmp/dnf",
        database_exists=True,
        secret_key_exists=False,
        browser_installed=True,
        browser_path="/tmp/chrome",
        platform="win32",
    )
    lines = info.lines()
    assert any("打包版" in line for line in lines)
    assert any("已初始化" in line for line in lines)
    assert any("首次启动自动生成" in line for line in lines)
    assert any("已安装" in line for line in lines)


def test_detect_environment_without_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(environment, "_chromium_executable", lambda: None)
    info = environment.detect_environment()
    assert info.browser_installed is False
    assert info.browser_path == ""
    assert info.data_dir


# ---- 端口检测 ----


def test_port_free_detects_occupied_port() -> None:
    """真实 bind 一个端口后应判为占用，释放后判为空闲。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        occupied = sock.getsockname()[1]
        assert environment.port_free(occupied, "127.0.0.1") is False

    # 释放后（TIME_WAIT 不影响监听 bind，端口可重新绑定）
    assert environment.port_free(occupied, "127.0.0.1") is True


def test_find_available_port_skips_occupied(monkeypatch: pytest.MonkeyPatch) -> None:
    occupied = {8080, 8081}

    def fake_port_free(port: int, host: str = "0.0.0.0") -> bool:
        return port not in occupied

    monkeypatch.setattr(environment, "port_free", fake_port_free)
    assert environment.find_available_port(8080) == 8082


def test_find_available_port_returns_zero_when_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(environment, "port_free", lambda port, host="0.0.0.0": False)
    assert environment.find_available_port(8080, span=3) == 0


def test_environment_lines_show_port_occupied() -> None:
    info = environment.EnvironmentInfo(
        python_version="3.12.0",
        frozen=True,
        app_version="1.27.0",
        data_dir="/tmp/dnf",
        database_exists=True,
        secret_key_exists=True,
        browser_installed=True,
        browser_path="/tmp/chrome",
        platform="win32",
        service_port=8080,
        service_port_free=False,
        service_port_suggested=8082,
    )
    assert any("8080 被占用" in line and "8082" in line for line in info.lines())


def test_environment_lines_show_port_free() -> None:
    info = environment.EnvironmentInfo(
        python_version="3.12.0",
        frozen=False,
        app_version="1.27.0",
        data_dir="/tmp/dnf",
        database_exists=True,
        secret_key_exists=True,
        browser_installed=True,
        browser_path="/tmp/chrome",
        platform="darwin",
    )
    assert any("8080（可用）" in line for line in info.lines())


# ---- 浏览器管理 ----


def test_driver_paths_missing_triggers_runtime_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import playwright_runtime

    calls: list[str] = []

    def fake_download(**_kwargs: object) -> tuple[bool, str]:
        calls.append("download")
        return False, "下载 Playwright 驱动失败：网络不可用"

    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: None)
    monkeypatch.setattr(playwright_runtime, "download_runtime", fake_download)
    result = browser_manager.install_chromium()
    assert calls == ["download"]
    assert result.ok is False
    assert "驱动" in result.message


def test_install_chromium_mirror_first_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []

    def fake_install(
        node: Path, cli: Path, *, mirror: bool, timeout: int, **_kw: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append({"mirror": mirror})
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: (Path("/node"), Path("/cli.js")))
    monkeypatch.setattr(browser_manager, "_system_browser_target", lambda: None)
    monkeypatch.setattr(browser_manager, "_install_once", fake_install)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: True)
    monkeypatch.setattr(browser_manager, "_cleanup_partial_browsers", lambda: None)

    result = browser_manager.install_chromium()
    assert result.ok is True
    assert len(calls) == 1
    assert calls[0]["mirror"] is True
    assert "已安装" in result.message


def test_install_chromium_verifies_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_install(*_a: object, **_kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: (Path("/node"), Path("/cli.js")))
    monkeypatch.setattr(browser_manager, "_system_browser_target", lambda: None)
    monkeypatch.setattr(browser_manager, "_install_once", fake_install)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: False)

    result = browser_manager.install_chromium()
    assert result.ok is False
    assert "未检测到 Chromium" in result.message


def test_install_chromium_falls_back_to_official(monkeypatch: pytest.MonkeyPatch) -> None:
    mirrors: list[bool] = []

    def fake_install(
        node: Path, cli: Path, *, mirror: bool, timeout: int, **_kw: object
    ) -> subprocess.CompletedProcess[str]:
        mirrors.append(mirror)
        return subprocess.CompletedProcess([], 0 if not mirror else 1, "", "boom")

    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: (Path("/node"), Path("/cli.js")))
    monkeypatch.setattr(browser_manager, "_system_browser_target", lambda: None)
    monkeypatch.setattr(browser_manager, "_install_once", fake_install)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: True)
    monkeypatch.setattr(browser_manager, "_cleanup_partial_browsers", lambda: None)

    result = browser_manager.install_chromium()
    assert result.ok is True
    assert "官方源" in result.message
    assert mirrors == [True, False]


def test_install_chromium_reuses_system_browser_without_downloading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """检测到系统 Chrome/Edge 时直接复用，跳过 136MB+ 的 Chromium 下载。"""
    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: (Path("/node"), Path("/cli.js")))
    monkeypatch.setattr(
        browser_manager,
        "_system_browser_target",
        lambda: SimpleNamespace(label="Google Chrome"),
    )
    called: list[str] = []
    monkeypatch.setattr(
        browser_manager,
        "_install_once",
        lambda *_a, **_k: called.append("install")
        or subprocess.CompletedProcess([], 0, "", ""),
    )

    result = browser_manager.install_chromium()
    assert result.ok is True
    assert "Google Chrome" in result.message
    assert "无需下载" in result.message
    assert called == []


def test_chromium_installed_accepts_system_browser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """驱动已就绪但未下载 Chromium 时，只要有系统浏览器也算可用。"""
    monkeypatch.setattr(
        browser_manager, "_driver_paths", lambda: (tmp_path / "node", tmp_path / "cli.js")
    )
    monkeypatch.setattr(browser_manager, "_installed_chromium_executable", lambda: None)
    monkeypatch.setattr(browser_manager, "_system_browser_target", lambda: None)
    assert browser_manager.chromium_installed() is False

    monkeypatch.setattr(
        browser_manager,
        "_system_browser_target",
        lambda: SimpleNamespace(label="Microsoft Edge", channel="msedge"),
    )
    assert browser_manager.chromium_installed() is True

    # 驱动尚未下载（_driver_paths 返回 None）时系统浏览器也无法驱动
    monkeypatch.setattr(browser_manager, "_driver_paths", lambda: None)
    assert browser_manager.chromium_installed() is False


def test_chromium_installed_safe_inside_asyncio_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Web 事件循环里调用内核检测不能再触发 sync_playwright（否则报错静默无反应）。"""
    import asyncio

    monkeypatch.setattr(
        browser_manager, "_driver_paths", lambda: (tmp_path / "node", tmp_path / "cli.js")
    )
    monkeypatch.setattr(browser_manager, "_installed_chromium_executable", lambda: None)
    monkeypatch.setattr(
        browser_manager,
        "_system_browser_target",
        lambda: SimpleNamespace(label="Microsoft Edge", channel="msedge"),
    )

    async def check() -> bool:
        return browser_manager.chromium_installed()

    assert asyncio.run(check()) is True


def test_download_specs_only_include_chromium(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只下载 Chromium，不再附带约 90MB 的 Headless Shell。"""
    package = tmp_path / "package"
    package.mkdir()
    (package / "browsers.json").write_text(
        json.dumps(
            {
                "browsers": [
                    {
                        "name": "chromium",
                        "revision": "1255",
                        "browserVersion": "159.0.8154.6",
                    },
                    {
                        "name": "chromium-headless-shell",
                        "revision": "1255",
                        "browserVersion": "159.0.8154.6",
                    },
                    {"name": "ffmpeg", "revision": "1011"},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        browser_manager, "_playwright_platform", lambda: ("mac-arm64", "mac-arm64")
    )
    specs = browser_manager._download_specs(package / "cli.js")
    assert specs == [
        (
            "Chromium 内核",
            "builds/cft/159.0.8154.6/mac-arm64/chrome-mac-arm64.zip",
            "chromium-1255",
        )
    ]


def test_cleanup_partial_browsers_removes_only_broken_dirs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """安装中断的半成品目录要清掉，已装好的内核与其它版本不能碰。"""
    pkg = tmp_path / "driver" / "package"
    pkg.mkdir(parents=True)
    (pkg / "browsers.json").write_text(
        json.dumps({"browsers": [{"name": "chromium", "revision": "1255"}]}),
        encoding="utf-8",
    )
    root = tmp_path / "ms-playwright"
    broken = root / "chromium-1255"
    shell = root / "chromium_headless_shell-1255"
    good = root / "chromium-1200"
    for d in (broken, shell, good):
        d.mkdir(parents=True)
    (good / "KEEP").write_text("ok", encoding="utf-8")

    monkeypatch.setattr(
        browser_manager, "_driver_paths", lambda: (tmp_path / "node", pkg / "cli.js")
    )
    monkeypatch.setattr(
        browser_manager, "_chromium_executable", lambda: broken / "chrome.exe"
    )
    monkeypatch.setattr(browser_manager, "_browsers_roots", lambda: [root])

    browser_manager._cleanup_partial_browsers()
    assert not broken.exists()
    assert not shell.exists()
    assert (good / "KEEP").is_file()


def test_install_once_uses_same_browsers_path_as_frozen_python(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Node CLI 安装目录与冻结版 Python 驱动期望目录必须一致。"""
    from app import playwright_runtime

    captured: dict[str, Any] = {}

    class FakeProc:
        stdout = io.StringIO("")
        returncode = 0

        def wait(self, timeout: int | None = None) -> int:
            return 0

    monkeypatch.setattr(playwright_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        playwright_runtime, "runtime_dir", lambda _v="": tmp_path / "runtime"
    )
    monkeypatch.setattr(
        playwright_runtime, "browsers_cache_dir", lambda: tmp_path / "runtime" / "browsers"
    )
    monkeypatch.setattr(
        playwright_runtime, "browsers_dir", lambda _v="": tmp_path / "runtime" / "legacy"
    )
    monkeypatch.setattr(playwright_runtime, "_legacy_exe_browsers_dir", lambda: None)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **kw: (captured.update({"cmd": cmd, "env": kw["env"]}), FakeProc())[1],
    )
    browser_manager._install_once(
        Path("/node"), Path("/cli.js"), mirror=True, timeout=10,
        on_progress=lambda _text: None,
    )
    expected = tmp_path / "runtime" / "browsers"
    assert captured["cmd"][-1] == "--no-shell"
    assert captured["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(expected)
    assert captured["env"]["PLAYWRIGHT_DOWNLOAD_HOST"] == browser_manager.MIRROR_HOST


def test_install_once_reports_cr_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """Playwright 用 \\r 刷百分比，安装器要拆段上报，避免界面一直停在「正在安装」。"""

    import io

    class FakeProc:
        stdout = io.StringIO(
            "Downloading Chrome for Testing\r"
            "|          |  10% of 100.8 MiB\r"
            "|■■■■■■■■■■| 100% of 100.8 MiB\n"
        )
        returncode = 0

        def wait(self, timeout: int | None = None) -> int:
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: FakeProc())
    events: list[str] = []
    result = browser_manager._install_once(
        Path("/node"),
        Path("/cli.js"),
        mirror=True,
        timeout=10,
        on_progress=events.append,
    )
    assert result.returncode == 0
    assert any("10%" in text for text in events)
    assert any("100%" in text for text in events)


def test_browser_ready_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "chrome"
    executable.write_text("bin")
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: True)
    monkeypatch.setattr(browser_manager, "_installed_chromium_executable", lambda: executable)
    assert "已安装" in browser_manager.browser_ready_text()

    # 仅复用系统浏览器（未下载 Chromium）时文案说明来源，避免误以为内核已下载
    monkeypatch.setattr(browser_manager, "_installed_chromium_executable", lambda: None)
    monkeypatch.setattr(
        browser_manager,
        "_system_browser_target",
        lambda: SimpleNamespace(label="Google Chrome"),
    )
    assert "复用系统 Google Chrome" in browser_manager.browser_ready_text()


def test_window_size_tall_enough_and_resize_disabled() -> None:
    """分级导航布局下默认窗口要容纳最长的「运行环境」页，且禁止用户缩放。"""
    width, height = (int(part) for part in launcher.WINDOW_SIZE.split("x"))
    assert width >= 640
    assert height >= 460  # 环境明细 12 行 + 状态带/页脚约 436px

    calls: list[tuple[str, object]] = []

    class FakeRoot:
        def winfo_screenwidth(self) -> int:
            return 1920

        def winfo_screenheight(self) -> int:
            return 1080

        def geometry(self, value: str) -> None:
            calls.append(("geometry", value))

        def resizable(self, w: bool, h: bool) -> None:
            calls.append(("resizable", (w, h)))

    launcher.configure_window(FakeRoot())
    assert ("geometry", f"{width}x{height}+{(1920 - width) // 2}+{(1080 - height) // 2}") in calls
    assert ("resizable", (False, False)) in calls


@pytest.mark.skipif(
    sys.platform not in ("darwin", "win32") and not os.environ.get("DISPLAY"),
    reason="需要图形环境才能布局真实 Tk 窗口",
)
def test_all_sidebar_nav_items_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    """侧栏底部「最近更新」卡片不能把「浏览器内核」等导航入口挤出可视区。"""
    monkeypatch.setattr(launcher.Launcher, "_refresh_environment_async", lambda self: None)
    monkeypatch.setattr(launcher.Launcher, "_refresh_schedule_async", lambda self: None)
    monkeypatch.setattr(launcher.Launcher, "_check_updates_async", lambda self: None)
    win = launcher.Launcher()
    try:
        win.root.update_idletasks()
        win.root.update()
        for key in ("overview", "schedule", "options", "environment", "browser"):
            assert win._nav_items[key][0].winfo_ismapped(), f"侧栏导航项 {key} 不可见"
    finally:
        win.root.destroy()


def test_browser_help_explains_when_needed() -> None:
    """「浏览器内核说明」要说清非必需、何时才需要、手动下载与精简方案。"""
    help_text = browser_manager.BROWSER_HELP
    assert "不是必须" in help_text
    assert "不下载" in help_text
    assert "扫码登录" in help_text
    assert "验证码" in help_text
    assert "手动点击" in help_text
    assert "完整版" not in help_text


def test_driver_paths_windows_uses_node_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows 的 Playwright node 是 node.exe（跨平台驱动路径处理）。"""
    driver = tmp_path / "driver"
    (driver / "package").mkdir(parents=True)
    (driver / "package" / "cli.js").write_text("// fake")
    (driver / "node.exe").write_bytes(b"")

    fake_pw = ModuleType("playwright")
    fake_pw.__file__ = str(tmp_path / "__init__.py")
    monkeypatch.setitem(sys.modules, "playwright", fake_pw)
    # 只替换模块内的 os 引用，不改全局 os.name（否则 pathlib 误判 WindowsPath）
    monkeypatch.setattr(browser_manager, "os", SimpleNamespace(name="nt"))

    paths = browser_manager._driver_paths()
    assert paths is not None
    assert paths[0].name == "node.exe"


# ---- 定时任务 ----


def test_schedule_daily_rejects_invalid_time() -> None:
    result = system_tasks.schedule_daily(25, 0)
    assert result.ok is False


def test_schedule_daily_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(sys, "platform", "win32")

    def fake_run(*args: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(list(args))
        return subprocess.CompletedProcess(list(args), 0, "", "")

    monkeypatch.setattr(system_tasks, "_run", fake_run)
    result = system_tasks.schedule_daily(8, 30)
    assert result.ok is True
    assert any("schtasks" in " ".join(c) for c in commands)
    assert any("08:30" in " ".join(c) for c in commands)
    # 直接传参给 schtasks，不经过 cmd /C：/TR 是一整条带引号的命令，不能被拆散
    assert commands and commands[0][0] == "schtasks"
    tr_index = commands[0].index("/TR")
    assert commands[0][tr_index + 1] == system_tasks._exec_command()
    assert "run" in commands[0][tr_index + 1]


def test_schedule_daily_launchd_writes_plist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(system_tasks, "_launchd_plist_path", lambda: tmp_path / "job.plist")
    monkeypatch.setattr(
        system_tasks,
        "_run",
        lambda *args, **kwargs: subprocess.CompletedProcess(list(args), 0, "", ""),
    )
    result = system_tasks.schedule_daily(9, 15)
    assert result.ok is True
    content = (tmp_path / "job.plist").read_text(encoding="utf-8")
    assert "<integer>9</integer>" in content
    assert "<integer>15</integer>" in content


def test_remove_schedule_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        system_tasks,
        "_run",
        lambda *args, **kwargs: subprocess.CompletedProcess(list(args), 0, "", ""),
    )
    assert system_tasks.remove_schedule().ok is True


def test_schedule_help_explains_scheduling() -> None:
    """面板「说明」按钮展示的内容要覆盖调度方式、限制与验证方法。"""
    help_text = system_tasks.SCHEDULE_HELP
    assert "run --all" in help_text
    assert "不经过本面板" in help_text
    assert "不依赖" in help_text
    assert "自动补跑" in help_text
    assert "不会重复领取" in help_text
    assert "重新扫码" in help_text
    assert "records --limit" in help_text


def test_schedule_command_contains_run_all(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system_tasks, "_executable", lambda: Path("/exe/dnf-helper.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert "run --all" in system_tasks.schedule_command()


def test_launcher_schedule_page_lists_current_task_with_cancel() -> None:
    """定时领取页要显示当前是否已设置以及任务列表，并允许在列表内取消。"""
    import inspect

    build = inspect.getsource(launcher.Launcher._build_widgets)
    assert "_schedule_state" in build
    assert "_schedule_list_area" in build
    assert "已设置的定时任务" in build

    render = inspect.getsource(launcher.Launcher._render_schedule)
    assert "system_tasks.TASK_NAME" in render
    assert "下次执行" in render
    assert "执行命令" in render
    assert "取消任务" in render
    assert "self._remove_schedule" in render
    assert "尚未设置定时任务" in render

    # 进入定时领取页重新查询系统任务；设置/取消完成后同样刷新列表
    select = inspect.getsource(launcher.Launcher._select_page)
    assert 'if key == "schedule":' in select
    assert "_refresh_schedule_async()" in select
    poll = inspect.getsource(launcher.Launcher._poll_queue)
    assert 'kind == "schedule"' in poll
    assert poll.count("self._refresh_schedule_async()") >= 1
    assert "self._refresh_schedule_async()" in inspect.getsource(launcher.Launcher.__init__)


def test_launcher_remove_schedule_noop_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """未设置时点取消只提示，不再调用系统删除命令弹失败框。"""
    obj = object.__new__(launcher.Launcher)
    obj._schedule_info = system_tasks.ScheduleInfo(False, detail="未设置")
    infos: list[str] = []
    started: list[tuple[object, str]] = []
    monkeypatch.setattr(
        launcher.messagebox, "showinfo", lambda _title, msg: infos.append(msg)
    )
    obj._run_in_thread = lambda action, kind: started.append((action, kind))
    launcher.Launcher._remove_schedule(obj)
    assert started == []
    assert infos and "没有设置定时任务" in infos[0]


# ---- 开机自启 ----


def test_autostart_windows_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    stored: dict[str, str] = {}
    fake_registry = SimpleNamespace(
        OpenKey=lambda *args, **kwargs: object(),
        SetValueEx=lambda key, name, reserved, kind, value: stored.__setitem__(name, value),
        CloseKey=lambda key: None,
        QueryValueEx=lambda key, name: (stored[name], 1),
        REG_SZ=1,
        HKEY_CURRENT_USER=0,
        KEY_WRITE=2,
        KEY_READ=1,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_registry)
    monkeypatch.setattr(system_tasks, "_executable", lambda: Path("/exe/dnf-helper.exe"))

    result = system_tasks.enable_autostart()
    assert result.ok is True
    assert system_tasks.autostart_enabled() is True
    assert "dnf-helper.exe" in stored["DnfHelper"]


# ---- 主服务进程管理 ----


def test_service_command_source_and_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "is_frozen", lambda: False)
    source_cmd = service.service_command()
    # 后台运行模式不弹浏览器：不带 --show
    assert source_cmd[1:] == ["-m", "app.cli", "ui"]
    assert "--show" not in source_cmd

    env = service.service_environment()
    assert str(service.SOURCE_SRC_DIR) in env["PYTHONPATH"]

    monkeypatch.setattr(service, "is_frozen", lambda: True)
    frozen_cmd = service.service_command()
    assert frozen_cmd[-1] == "ui"
    assert "--show" not in frozen_cmd
    assert str(service.SOURCE_SRC_DIR) not in service.service_environment()["PYTHONPATH"]


def test_main_service_start_and_stop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")

    class FakeProcess:
        def __init__(self) -> None:
            self.terminated = False
            self.waited = False

        def poll(self) -> int | None:
            return None if not self.terminated else 0

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float | None = None) -> int:
            self.waited = True
            return 0

        @property
        def pid(self) -> int:
            return 12345

    process = FakeProcess()
    calls: list[list[str]] = []

    def fake_popen(command: list[str], **_kwargs: object) -> FakeProcess:
        calls.append(command)
        return process

    controller = service.MainService(fake_popen)
    assert controller.is_running() is False

    started = controller.start()
    assert started.ok is True
    assert "已启动" in started.message
    assert controller.is_running() is True
    assert controller.start().ok is False  # 不重复拉起
    assert len(calls) == 1

    stopped = controller.stop()
    assert stopped.ok is True
    assert "已关闭" in stopped.message
    assert process.terminated is True
    assert process.waited is True
    assert controller.is_running() is False


def test_main_service_detects_unexpected_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)

    class ExitedProcess:
        def poll(self) -> int:
            return 1

    controller = service.MainService(lambda *_args, **_kwargs: ExitedProcess())
    assert controller.start().ok is True
    assert controller.is_running() is False


# ---- 后台运行（关面板服务继续、按需开主页） ----


def test_state_file_records_pid_for_cross_panel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """启动后写 pid 文件；新面板靠它识别后台服务，不依赖内存 Popen 对象。"""
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "_pid_alive", lambda pid: pid == 4242)

    assert service.running_pid() is None
    service._write_state(4242)
    assert service.running_pid() == 4242
    service._clear_state()
    assert service.running_pid() is None


def test_is_running_detects_external_background_service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """本面板没有 Popen 对象时，仍能通过状态文件识别后台服务在运行。"""
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "_pid_alive", lambda pid: pid > 0)
    killed: list[int] = []
    monkeypatch.setattr(service.os, "kill", lambda pid, sig: killed.append(pid))
    service._write_state(9999)

    controller = service.MainService(lambda *_a, **_k: None)  # 无本面板进程
    assert controller.is_running() is True
    assert controller.stop().ok is True  # 外部 pid 也能停
    assert killed == [9999]
    assert service.running_pid() is None  # 停后清理状态文件


def test_service_url_parses_drifting_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """端口漂移后，从日志解析真实端口拼出访问地址。"""
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)
    (tmp_path / "desktop-service.log").write_text(
        "Web UI 已启动：http://0.0.0.0:8080\n"
        "Web UI 已启动：http://0.0.0.0:8093\n",
        encoding="utf-8",
    )
    assert service.service_url() == "http://127.0.0.1:8093"


class _FakeVar:
    def __init__(self, value: object) -> None:
        self.value = value

    def get(self) -> object:
        return self.value

    def set(self, value: object) -> None:
        self.value = value


class _FakeApplyButton:
    """记录「立即更新 / 重启客户端」按钮的禁用状态与文案。"""

    def __init__(self) -> None:
        self.disabled = True
        self.text = "立即更新"
        self.states: list[bool] = []

    def set(self, **kw: object) -> None:
        if "text" in kw:
            self.text = str(kw["text"])
        if "disabled" in kw:
            self.disabled = bool(kw["disabled"])
            self.states.append(self.disabled)

    def state(self, spec: list[str]) -> None:
        self.set(disabled="disabled" in spec)


def _fake_launcher(*, running: bool, background: bool) -> tuple[object, list[str], list[object]]:
    """构造不启动真实 tkinter 窗口的 Launcher 替身，验证退出分支。"""
    obj = object.__new__(launcher.Launcher)
    events: list[str] = []
    actions: list[object] = []
    obj.root = SimpleNamespace(  # type: ignore[attr-defined]
        quit=lambda: events.append("quit"),
        iconify=lambda: events.append("iconify"),
        after=lambda *_args: None,
        mainloop=lambda: events.append("mainloop"),
        destroy=lambda: events.append("destroy"),
    )
    obj._service = SimpleNamespace(  # type: ignore[attr-defined]
        is_running=lambda: running,
        stop=lambda: service.ServiceStatus(True, "主服务已关闭"),
        start=lambda: service.ServiceStatus(True, "主服务已启动"),
        wait_until_ready=lambda: service.ServiceStatus(True, "主服务已就绪"),
    )
    obj._background_var = _FakeVar(background)  # type: ignore[attr-defined]
    obj._status = _FakeVar("")  # type: ignore[attr-defined]
    obj._service_status = _FakeVar("")  # type: ignore[attr-defined]
    obj._queue = queue.Queue()  # type: ignore[attr-defined]
    obj._service_was_running = running  # type: ignore[attr-defined]
    obj._service_starting = False  # type: ignore[attr-defined]
    obj._service_label = None  # type: ignore[attr-defined]
    obj._start_button = None  # type: ignore[attr-defined]
    obj._stop_button = None  # type: ignore[attr-defined]
    obj._quit_on_stop = False  # type: ignore[attr-defined]
    obj._notice_on_start = False  # type: ignore[attr-defined]
    obj._update_status = _FakeVar("")  # type: ignore[attr-defined]
    obj._update_progress = SimpleNamespace(  # type: ignore[attr-defined]
        configure=lambda **_k: None, start=lambda *_a: None, stop=lambda: None
    )
    obj._update_check_button = SimpleNamespace(state=lambda *_a: None)  # type: ignore[attr-defined]
    obj._update_apply_button = _FakeApplyButton()  # type: ignore[attr-defined]
    obj._restart_client_button = _FakeApplyButton()  # type: ignore[attr-defined]
    obj._restart_service_button = _FakeApplyButton()  # type: ignore[attr-defined]
    obj._client_status = _FakeVar("")  # type: ignore[attr-defined]
    obj._activity_status = _FakeVar("")  # type: ignore[attr-defined]
    obj._activity_updated = False  # type: ignore[attr-defined]
    obj._update_busy = False  # type: ignore[attr-defined]
    obj._pending_updates = {}  # type: ignore[attr-defined]
    obj._run_in_thread = lambda action, kind: actions.append(action)  # type: ignore[attr-defined]
    return obj, events, actions


def test_launcher_close_no_service_quits_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    """服务未运行时点退出直接关闭面板，不弹窗询问。"""
    dialogs: list[object] = []
    monkeypatch.setattr(
        launcher.messagebox,
        "askyesnocancel",
        lambda *_a, **_k: dialogs.append(True),
    )
    obj, events, actions = _fake_launcher(running=False, background=True)
    obj._on_close()  # type: ignore[attr-defined]
    assert dialogs == []
    assert actions == []
    assert events == ["quit"]


def test_launcher_close_unchecked_background_stops_directly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未勾选「后台运行」：点退出直接停止服务并彻底退出，不弹窗。"""
    dialogs: list[object] = []
    monkeypatch.setattr(
        launcher.messagebox,
        "askyesnocancel",
        lambda *_a, **_k: dialogs.append(True),
    )
    obj, events, actions = _fake_launcher(running=True, background=False)
    obj._on_close()  # type: ignore[attr-defined]
    assert dialogs == []
    assert len(actions) == 1
    assert obj._quit_on_stop is True  # type: ignore[attr-defined]
    assert events == []
    # 服务停完后由 _poll_queue 结束主循环
    obj._queue.put(("service", service.ServiceStatus(True, "主服务已关闭")))  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert events == ["quit"]
    assert obj._quit_on_stop is False  # type: ignore[attr-defined]


def test_launcher_close_checked_background_yes_stops_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """勾选「后台运行」且选「是」：关闭后台服务并彻底退出。"""
    answers: list[bool | None] = [True]
    monkeypatch.setattr(
        launcher.messagebox, "askyesnocancel", lambda *_a, **_k: answers.pop(0)
    )
    obj, events, actions = _fake_launcher(running=True, background=True)
    obj._on_close()  # type: ignore[attr-defined]
    assert len(actions) == 1
    assert obj._quit_on_stop is True  # type: ignore[attr-defined]
    obj._queue.put(("service", service.ServiceStatus(True, "主服务已关闭")))  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert events == ["quit"]


def test_launcher_close_checked_background_no_minimizes_to_taskbar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """勾选「后台运行」且选「否」：最小化到任务栏，服务继续后台运行。"""
    answers: list[bool | None] = [False]
    monkeypatch.setattr(
        launcher.messagebox, "askyesnocancel", lambda *_a, **_k: answers.pop(0)
    )
    obj, events, actions = _fake_launcher(running=True, background=True)
    obj._on_close()  # type: ignore[attr-defined]
    assert events == ["iconify"]
    assert actions == []
    assert obj._quit_on_stop is False  # type: ignore[attr-defined]
    assert "任务栏" in obj._status.value  # type: ignore[attr-defined]


def test_launcher_close_checked_background_cancel_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """点「取消」返回面板，既不退出也不动服务。"""
    answers: list[bool | None] = [None]
    monkeypatch.setattr(
        launcher.messagebox, "askyesnocancel", lambda *_a, **_k: answers.pop(0)
    )
    obj, events, actions = _fake_launcher(running=True, background=True)
    obj._on_close()  # type: ignore[attr-defined]
    assert events == []
    assert actions == []


def test_launcher_background_pref_persists(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """「后台运行」勾选持久化到用户目录，损坏文件回退默认开启。"""
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)
    assert service.load_background_pref() is True
    service.save_background_pref(False)
    assert service.load_background_pref() is False
    service.save_background_pref(True)
    assert service.load_background_pref() is True
    (tmp_path / service.LAUNCHER_PREF_FILE).write_text("not json", encoding="utf-8")
    assert service.load_background_pref() is True


def test_launcher_button_switches_when_service_running() -> None:
    """服务运行时启动按钮切换为「打开应用主页」。"""
    import inspect

    src = inspect.getsource(launcher.Launcher)
    assert "打开应用主页" in src
    assert "command=self._open_homepage if running" in src
    assert "webbrowser.open" in inspect.getsource(launcher.Launcher._open_homepage)


def test_launcher_running_state_is_visually_prominent_without_dialog() -> None:
    """启动后按钮就地变绿 + 状态胶囊变绿 + 卡片提示，不再弹窗多一步操作。"""
    import inspect

    src = inspect.getsource(launcher.Launcher)
    assert 'variant="success" if running else "primary"' in src
    assert "● 主服务运行中" in src
    assert "点「打开应用主页」进入 Web 界面" in src
    # 启动成功不弹引导弹窗
    assert "_notice_on_start" not in src
    poll_src = inspect.getsource(launcher.Launcher._poll_queue)
    assert "服务已启动" not in poll_src
    assert 'messagebox.showinfo("服务已启动"' not in poll_src


# ---- 启动器更新检测与进度条 ----


def test_launcher_checkbutton_uses_checkmark_not_cross() -> None:
    """「后台运行」勾选显示对号 ✓，不用 ttk 默认的 × 叉号。"""
    import inspect

    src = inspect.getsource(launcher._checkbutton)
    assert 'text="✓"' in src
    assert "_round_rect" in src
    assert "ttk.Checkbutton" not in inspect.getsource(launcher.Launcher._build_widgets)
    assert '"后台运行"' in inspect.getsource(launcher.Launcher._build_widgets)


def test_launcher_checks_both_client_and_activity_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """启动器一次检查同时覆盖客户端热更新与活动脚本包，结果显示在面板上。"""
    from app import app_update
    from app.activities import remote

    monkeypatch.setattr(
        launcher.Launcher,
        "_update_settings",
        staticmethod(lambda: SimpleNamespace(license_sync_on_start=True)),
    )
    monkeypatch.setattr(app_update, "boot_supported", lambda: True)
    monkeypatch.setattr(
        app_update,
        "check_update",
        lambda *_a, **_k: app_update.UpdateCheck(
            available=True, version=6, notes="修复内核下载进度与安装"
        ),
    )
    monkeypatch.setattr(
        remote,
        "check_update",
        lambda *_a, **_k: remote.UpdateCheck(available=True, version=19, notes="新增井盖杯"),
    )
    prompts: list[str] = []
    monkeypatch.setattr(
        launcher.messagebox,
        "askyesno",
        lambda _title, text, **_k: prompts.append(text) or False,
    )
    obj, _events, _actions = _fake_launcher(running=False, background=True)
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    obj._check_updates_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert obj._pending_updates == {  # type: ignore[attr-defined]
        "client": 6, "client_notes": "修复内核下载进度与安装",
        "activity": 19, "activity_notes": "新增井盖杯",
    }
    assert "客户端 v6：修复内核下载进度与安装" in obj._update_status.value  # type: ignore[attr-defined]
    assert "活动脚本 v19：新增井盖杯" in obj._update_status.value  # type: ignore[attr-defined]
    assert obj._update_busy is False  # type: ignore[attr-defined]
    # 发现更新后「立即更新」必须可点（禁用条件不可写反）
    assert obj._update_apply_button.disabled is False  # type: ignore[attr-defined]
    assert obj._update_apply_button.text == "立即更新"  # type: ignore[attr-defined]
    # 冷启动检查发现更新必须主动弹窗，列出两类更新的版本与内容
    assert len(prompts) == 1
    assert "客户端热更新 v6" in prompts[0]
    assert "修复内核下载进度与安装" in prompts[0]
    assert "活动脚本包 v19" in prompts[0]
    assert "新增井盖杯" in prompts[0]
    # 拒绝后保留待更新项与「立即更新」按钮，顶部提示已暂缓
    assert obj._pending_updates != {}  # type: ignore[attr-defined]
    assert "暂缓更新" in obj._status.value  # type: ignore[attr-defined]

    # 同一版本重复检查不重复弹窗打扰
    obj._check_updates_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert len(prompts) == 1
    assert "发现新版本" in obj._status.value  # type: ignore[attr-defined]


def test_launcher_update_prompt_yes_starts_update_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """弹窗点「是」后直接进入更新流程（切到更新页并调用立即更新）。"""
    from app import app_update
    from app.activities import remote

    monkeypatch.setattr(
        launcher.Launcher,
        "_update_settings",
        staticmethod(lambda: SimpleNamespace(license_sync_on_start=True)),
    )
    monkeypatch.setattr(app_update, "boot_supported", lambda: True)
    monkeypatch.setattr(
        app_update,
        "check_update",
        lambda *_a, **_k: app_update.UpdateCheck(
            available=True,
            version=45,
            notes="新增更新弹窗",
            notes_full="• 新增冷启动更新弹窗\n• 修复 100070 提示",
        ),
    )
    monkeypatch.setattr(
        remote,
        "check_update",
        lambda *_a, **_k: remote.UpdateCheck(available=False, reason="已是最新版本"),
    )
    prompts: list[str] = []
    monkeypatch.setattr(
        launcher.messagebox,
        "askyesno",
        lambda _title, text, **_k: prompts.append(text) or True,
    )
    obj, _events, _actions = _fake_launcher(running=False, background=True)
    applied: list[bool] = []
    obj._apply_updates_async = lambda: applied.append(True)  # type: ignore[attr-defined]
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    obj._check_updates_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert len(prompts) == 1
    assert "客户端热更新 v45" in prompts[0]
    assert "新增冷启动更新弹窗" in prompts[0]
    assert "修复 100070 提示" in prompts[0]
    assert applied == [True]


def test_launcher_apply_updates_shows_progress_and_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两类更新都显示进度条，完成后进度 100% 并弹窗告知成功。"""
    from app import app_update
    from app.activities import remote

    progress_values: list[int] = []
    obj, _events, _actions = _fake_launcher(running=False, background=True)
    obj._pending_updates = {"client": 6, "activity": 19}  # type: ignore[attr-defined]
    obj._update_progress = SimpleNamespace(  # type: ignore[attr-defined]
        configure=lambda **k: progress_values.append(k.get("value", -1))
        if "value" in k
        else None,
        start=lambda *_a: None,
        stop=lambda: None,
    )
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    monkeypatch.setattr(
        launcher.Launcher,
        "_update_settings",
        staticmethod(lambda: SimpleNamespace(license_sync_on_start=True)),
    )
    monkeypatch.setattr(
        app_update,
        "sync_on_start",
        lambda *_a, **k: (
            k["on_progress"]("校验签名…"),
            app_update.SyncResult(ok=True, updated=True, version=6, files=117),
        )[1],
    )
    monkeypatch.setattr(
        remote,
        "sync_on_start",
        lambda *_a, **k: (
            k["on_progress"]("写入活动文件…"),
            remote.SyncResult(ok=True, updated=True, version=19, files=8),
        )[1],
    )
    infos: list[str] = []
    errors: list[str] = []
    monkeypatch.setattr(launcher.messagebox, "showinfo", lambda *_a: infos.append("ok"))
    monkeypatch.setattr(launcher.messagebox, "showerror", lambda *_a: errors.append("err"))

    obj._apply_updates_async()  # type: ignore[attr-defined]
    # 先消费阶段消息，再消费最终结果
    obj._poll_queue()  # type: ignore[attr-defined]
    assert 100 in progress_values
    assert infos == ["ok"]
    assert errors == []
    assert "客户端热更新 v6" in obj._update_status.value  # type: ignore[attr-defined]
    assert "活动脚本 v19" in obj._update_status.value  # type: ignore[attr-defined]
    assert obj._pending_updates == {}  # type: ignore[attr-defined]
    # 客户端热更新完成后切为可点的「重启客户端」
    assert obj._update_apply_button.text == "重启客户端"  # type: ignore[attr-defined]
    assert obj._update_apply_button.disabled is False  # type: ignore[attr-defined]


def test_launcher_apply_update_failure_resets_progress_and_keeps_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """更新失败时进度条归零、弹错误，且保留待更新项便于重试。"""
    from app import app_update
    from app.activities import remote

    progress_values: list[int] = []
    obj, _events, _actions = _fake_launcher(running=False, background=True)
    obj._pending_updates = {"client": 6}  # type: ignore[attr-defined]
    obj._update_progress = SimpleNamespace(  # type: ignore[attr-defined]
        configure=lambda **k: progress_values.append(k["value"]) if "value" in k else None,
        start=lambda *_a: None,
        stop=lambda: None,
    )
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    monkeypatch.setattr(
        launcher.Launcher,
        "_update_settings",
        staticmethod(lambda: SimpleNamespace(license_sync_on_start=True)),
    )
    monkeypatch.setattr(
        app_update,
        "sync_on_start",
        lambda *_a, **_k: app_update.SyncResult(ok=False, reason="验签失败"),
    )
    monkeypatch.setattr(remote, "sync_on_start", lambda *_a, **_k: None)
    errors: list[str] = []
    monkeypatch.setattr(launcher.messagebox, "showinfo", lambda *_a: None)
    monkeypatch.setattr(launcher.messagebox, "showerror", lambda *_a: errors.append("err"))

    obj._apply_updates_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert progress_values == [0, 0]  # 启动时置 0 + 失败归零
    assert errors == ["err"]
    assert obj._pending_updates == {"client": 6}  # type: ignore[attr-defined]
    # 失败保留待更新项，按钮可点以便重试
    assert obj._update_apply_button.disabled is False  # type: ignore[attr-defined]


def test_service_environment_has_no_update_marker() -> None:
    """Web 不再承担更新与授权，启动器无需再向子进程传递抑制标记。"""
    env = service.service_environment()
    assert "DNF_LAUNCHER_UPDATE_CHECKED" not in env
    import inspect

    from app.ui import app as web_app

    assert "check_update" not in inspect.getsource(web_app)
    assert "ui.linear_progress" not in inspect.getsource(web_app)


def test_environment_lines_show_version_and_update_times() -> None:
    """环境信息展示当前版本号、客户端最后更新时间、活动最后更新时间。"""
    info = environment.EnvironmentInfo(
        python_version="3.12.0",
        frozen=True,
        app_version="2.19.0",
        data_dir="/tmp/dnf",
        database_exists=True,
        secret_key_exists=True,
        browser_installed=False,
        browser_path="",
        platform="win32",
        client_hot_update_version=6,
        client_code_version="2.19.0",
        client_updated_at="2026-12-24T10:30:00+00:00",
        activity_updated_at="2026-12-24T09:15:00+00:00",
    )
    lines = info.lines()
    assert "应用版本：2.19.0（热更新 v6 · 代码 2.19.0）" in lines
    assert any("客户端最后更新：2026-12-24" in line for line in lines)
    assert any("活动最后更新：2026-12-24" in line for line in lines)
    assert "—" not in next(line for line in lines if "客户端最后更新" in line)
    assert "浏览器内核：未安装（可选下载）" in lines
    assert "需下载" not in "\n".join(lines)
    assert environment._display_time("") == "—"
    assert environment._display_time("bad-time") == "—"


def test_launcher_uses_hierarchical_sidebar_navigation() -> None:
    """按使用频次分级：常驻状态带 + 侧栏分级目录，低频内容收进二级页。"""
    import inspect

    src = inspect.getsource(launcher.Launcher._build_widgets)
    assert "ttk.Notebook" not in src
    assert "_NAV_GROUPS" in src
    assert [group for group, _items in launcher._NAV_GROUPS] == ["常用", "计划任务", "诊断"]
    labels = [label for _group, items in launcher._NAV_GROUPS for label, _key in items]
    assert labels == [
        "主服务", "更新", "授权", "定时领取", "启动选项",
        "运行环境", "管理内核", "数据目录",
    ]
    assert launcher.WINDOW_SIZE == "720x660"
    # 常驻版本徽章与最近更新时间摘要，无需切换页面即可看到
    assert "self._version_badge_label = _Pill" in src
    assert "textvariable=self._sidebar_summary" in src
    assert 'text="退出"' in src
    assert "def _select_page" in inspect.getsource(launcher.Launcher)


def test_launcher_modern_controls() -> None:
    """按钮/卡片/胶囊统一为自绘圆角组件与系统无衬线字体，去除古旧 ttk 按钮观感。"""
    import inspect

    src = inspect.getsource(launcher)
    assert "class _RoundButton" in src
    assert "class _Pill" in src
    assert "def _card" in src
    assert "def _round_rect" in src
    assert "def _font" in src
    assert "_FONT_FAMILY" in src


def test_launcher_does_not_import_tkinter_font() -> None:
    """打包版 PyInstaller 未收集 tkinter.font，启动器不得依赖该子模块。"""
    import ast

    source = Path(launcher.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = [
        ast.dump(node) for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    assert not any("tkfont" in item or "'font'" in item for item in imports)
    assert "tkfont" not in source
    assert "tk.font" not in source
    # 胶囊宽度用纯 Python 估算，中文/ASCII 都有合理宽度且预留内边距
    assert launcher._estimate_text_width("● 主服务运行中", 9) > 80
    assert launcher._estimate_text_width("v2.21.1", 9) > 40


def test_launcher_activity_update_enables_main_service_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """活动包更新且主服务在跑时，提示并启用「重启主服务」，不动客户端重启。"""
    from app import app_update
    from app.activities import remote

    obj, _events, _actions = _fake_launcher(running=True, background=True)
    obj._pending_updates = {"activity": 23}  # type: ignore[attr-defined]
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    monkeypatch.setattr(
        launcher.Launcher,
        "_update_settings",
        staticmethod(lambda: SimpleNamespace(license_sync_on_start=True)),
    )
    monkeypatch.setattr(
        app_update, "sync_on_start", lambda *_a, **_k: app_update.SyncResult(ok=True, updated=False)
    )
    monkeypatch.setattr(
        remote,
        "sync_on_start",
        lambda *_a, **_k: remote.SyncResult(
            ok=True, updated=True, version=23, files=7, notes="新增活动与登录态声明"
        ),
    )
    infos: list[str] = []
    monkeypatch.setattr(launcher.messagebox, "showinfo", lambda _t, msg: infos.append(msg))

    obj._apply_updates_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]

    assert obj._restart_service_button.disabled is False  # type: ignore[attr-defined]
    assert obj._restart_client_button.disabled is True  # type: ignore[attr-defined]
    assert obj._update_apply_button.text == "重启主服务"  # type: ignore[attr-defined]
    assert "重启主服务" in infos[0]
    assert "新增活动与登录态声明" in obj._update_status.value  # type: ignore[attr-defined]


def test_launcher_restart_service_reloads_activities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启主服务只 stop+start 后台进程，完成后禁用按钮并清除待生效标记。"""
    from app.desktop import service as svc

    calls: list[str] = []
    obj, _events, _actions = _fake_launcher(running=True, background=True)
    obj._service.start = lambda: (calls.append("start"), svc.ServiceStatus(True, "started"))[1]  # type: ignore[attr-defined]
    obj._service.stop = lambda: (calls.append("stop"), svc.ServiceStatus(True, "stopped"))[1]  # type: ignore[attr-defined]
    obj._service.wait_until_ready = lambda: (  # type: ignore[attr-defined]
        calls.append("wait"), svc.ServiceStatus(True, "ready")
    )[1]
    obj._activity_updated = True  # type: ignore[attr-defined]
    obj._restart_service_button.set(disabled=False)  # type: ignore[attr-defined]
    obj._activity_status = _FakeVar("")  # type: ignore[attr-defined]
    monkeypatch.setattr(
        obj, "_run_in_thread", lambda action, kind: obj._queue.put((kind, action()))
    )
    monkeypatch.setattr(
        obj, "_refresh_service_state", lambda: None
    )

    obj._restart_service_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]

    assert calls == ["stop", "start", "wait"]
    assert obj._activity_updated is False  # type: ignore[attr-defined]
    assert obj._restart_service_button.disabled is True  # type: ignore[attr-defined]
    assert "已重启生效" in obj._activity_status.value  # type: ignore[attr-defined]


def test_download_info_reports_source_speed_and_percent() -> None:
    """下载进度快照要同时给出源、百分比/大小和速度文案。"""
    from app.download_progress import DownloadInfo, SpeedMeter

    info = DownloadInfo(
        source=browser_manager.MIRROR_LABEL,
        stage="Chromium 内核（1/2）",
        downloaded=52428800,
        total=104857600,
        speed_bps=8.4 * 1048576,
    )
    assert info.percent == 50
    assert "50.0 / 100.0 MB" in info.size_text
    assert info.speed_text == "8.4 MB/s"
    text = info.format()
    assert browser_manager.MIRROR_LABEL in text
    assert "50%" in text
    assert "8.4 MB/s" in text

    meter = SpeedMeter()
    meter.update(0)
    assert meter.update(1048576) >= 0


def test_stream_install_reports_source_speed_and_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """流式安装要实时上报源、速度与百分比，并生成 Playwright 期望的目录与标记。"""
    import io
    import zipfile

    from app.download_progress import DownloadInfo

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("chrome-win64/chrome.exe", b"x" * 4096)
    payload = buf.getvalue()
    chunk = max(1, len(payload) // 4)

    class FakeResponse:
        status_code = 200
        headers = {"Content-Length": str(len(payload))}

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 0) -> list[bytes]:
            return [payload[i : i + chunk] for i in range(0, len(payload), chunk)]

    urls: list[str] = []

    def fake_get(url: str, **_kw: object) -> FakeResponse:
        urls.append(url)
        return FakeResponse()

    monkeypatch.setattr(browser_manager.requests, "get", fake_get)
    monkeypatch.setattr(
        browser_manager, "_download_specs",
        lambda _cli: [
            ("Chromium 内核", "builds/cft/159.0.8154.6/win64/chrome-win64.zip", "chromium-1255")
        ],
    )
    monkeypatch.setattr(browser_manager, "_browsers_roots", lambda: [tmp_path])
    monkeypatch.setattr(
        browser_manager.SpeedMeter, "update", lambda _self, _done: 8.4 * 1048576
    )
    events: list[DownloadInfo] = []
    texts: list[str] = []
    result = browser_manager._stream_install(
        Path("/node"),
        Path("/cli.js"),
        mirror=True,
        timeout=30,
        label=browser_manager.MIRROR_LABEL,
        on_progress=texts.append,
        on_status=events.append,
    )
    assert result.returncode == 0
    assert urls == [
        "https://npmmirror.com/mirrors/playwright/builds/cft/159.0.8154.6/win64/chrome-win64.zip"
    ]
    assert (tmp_path / "chromium-1255" / "chrome-win64" / "chrome.exe").is_file()
    assert (tmp_path / "chromium-1255" / "INSTALLATION_COMPLETE").is_file()
    assert all(ev.source == browser_manager.MIRROR_LABEL for ev in events)
    assert any(ev.percent == 100 for ev in events)
    assert any("8.4 MB/s" in ev.speed_text for ev in events)
    assert any(ev.state == "extracting" for ev in events)
    assert any(browser_manager.MIRROR_LABEL in t and "8.4 MB/s" in t for t in texts)


def test_launcher_render_download_status_shows_all_three_fields() -> None:
    """启动器浏览器内核页要同时显示下载源、下载进度与下载速度。"""
    from app.download_progress import DownloadInfo

    obj = object.__new__(launcher.Launcher)
    obj._browser_detail_frame = SimpleNamespace(
        winfo_manager=lambda: "pack", pack=lambda **_kw: None
    )
    obj._browser_action_text = _FakeVar("")
    obj._browser_source_text = _FakeVar("")
    obj._browser_percent_text = _FakeVar("")
    obj._browser_speed_text = _FakeVar("")
    obj._browser_progress = SimpleNamespace(configure=lambda **_kw: None)

    obj._render_download_status(
        DownloadInfo(
            source=browser_manager.MIRROR_LABEL,
            stage="Chromium 内核（1/2）",
            downloaded=52428800,
            total=104857600,
            speed_bps=8.4 * 1048576,
        )
    )
    assert obj._browser_source_text.value == f"下载源：{browser_manager.MIRROR_LABEL}"
    assert "下载进度：50%" in obj._browser_percent_text.value
    assert "50.0 / 100.0 MB" in obj._browser_percent_text.value
    assert obj._browser_speed_text.value == "下载速度：8.4 MB/s"



def test_environment_browser_installed_requires_usable_driver(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """只有系统 Chrome/Edge、缺 Playwright 驱动时，启动器不能再显示「已安装」。

    否则会出现「启动器显示已安装、Web 扫码却弹未安装内核」的矛盾。
    """
    from app.sessions import browser as browser_mod

    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: False)
    monkeypatch.setattr(
        browser_mod,
        "detect_system_browser",
        lambda: browser_mod.BrowserTarget(label="Microsoft Edge", channel="msedge"),
    )
    assert environment._chromium_executable() is None

    monkeypatch.setattr(environment, "_system_browser_name", lambda: "Microsoft Edge")
    info = environment.detect_environment()
    assert info.browser_installed is False
    assert info.system_browser == "Microsoft Edge"
    assert any(
        "未安装" in line and "Microsoft Edge" in line and "驱动" in line
        for line in info.lines()
    )


def test_environment_browser_installed_true_when_driver_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """驱动已就绪 + 系统浏览器存在时才算已安装。"""
    exe = tmp_path / "chrome"
    exe.write_text("")
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: True)
    monkeypatch.setattr(browser_manager, "_installed_chromium_executable", lambda: exe)
    assert environment._chromium_executable() == exe


def test_driver_paths_retries_runtime_injection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """长驻 Web 进程在启动器后来才下载驱动时，检测应能重新注入运行时。"""
    from app import playwright_runtime

    called: list[int] = []
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setattr(
        playwright_runtime,
        "ensure_importable",
        lambda *_a, **_k: called.append(1) or False,
    )
    assert browser_manager._driver_paths() is None
    assert called == [1]


def test_launcher_browser_status_mentions_driver_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """缺驱动时启动器提示应说明只补约 50MB 驱动，而不是让人误以为要下整个内核。"""
    obj = object.__new__(launcher.Launcher)
    obj._browser_progress = None
    obj._browser_detail_frame = None
    packed: list[tuple[str, dict[str, object]]] = []
    obj._browser_action_button = SimpleNamespace(
        pack=lambda **kw: packed.append(("pack", kw)),
        pack_forget=lambda: packed.append(("hide", {})),
    )
    obj._browser_help_button = object()
    obj._browser_action_text = _FakeVar("")

    obj._render_browser_action(False, "Microsoft Edge")
    text = str(obj._browser_action_text.value)
    assert "Microsoft Edge" in text
    assert "驱动" in text
    assert "无需下载 Chromium" in text
    assert packed == []

    obj._render_browser_action(True)
    assert "已安装" in str(obj._browser_action_text.value)
    assert packed == []


def test_launcher_restart_service_clears_update_apply_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """点「重启主服务」后蓝色按钮要进入处理中并最终变灰，不能一直亮着。"""
    from app.desktop import service as svc

    obj, _events, _actions = _fake_launcher(running=True, background=True)
    obj._activity_status = _FakeVar("")  # type: ignore[attr-defined]
    obj._update_apply_mode = "restart_service"  # type: ignore[attr-defined]
    obj._update_apply_button.set(
        text="重启主服务", command=obj._restart_service_async, disabled=False
    )  # type: ignore[attr-defined]
    obj._service.start = lambda: svc.ServiceStatus(True, "started")  # type: ignore[attr-defined]
    obj._service.stop = lambda: svc.ServiceStatus(True, "stopped")  # type: ignore[attr-defined]
    obj._service.wait_until_ready = lambda: svc.ServiceStatus(True, "ready")  # type: ignore[attr-defined]

    seen: list[tuple[str, bool]] = []

    def fake_run(action, kind):  # type: ignore[no-untyped-def]
        # 线程启动瞬间按钮应处于「正在重启…」禁用态
        seen.append((obj._update_apply_button.text, obj._update_apply_button.disabled))  # type: ignore[attr-defined]
        obj._queue.put((kind, action()))  # type: ignore[attr-defined]

    monkeypatch.setattr(obj, "_run_in_thread", fake_run)
    monkeypatch.setattr(obj, "_refresh_service_state", lambda: None)

    obj._restart_service_async()  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]

    assert seen == [("正在重启…", True)]
    assert obj._update_apply_button.text == "立即更新"  # type: ignore[attr-defined]
    assert obj._update_apply_button.disabled is True  # type: ignore[attr-defined]
    assert "已重启" in obj._update_status.value  # type: ignore[attr-defined]


def test_launcher_restart_service_shows_loading_until_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启主服务期间按钮与右上角胶囊要显示「启动中」动画，/health 就绪后才变绿。"""
    from app.desktop import service as svc

    obj, _events, _actions = _fake_launcher(running=True, background=True)

    class RecordingButton:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def set(self, **kw: object) -> None:
            self.calls.append(dict(kw))

    start_btn = RecordingButton()
    stop_btn = RecordingButton()
    restart_btn = RecordingButton()
    obj._start_button = start_btn  # type: ignore[attr-defined]
    obj._stop_button = stop_btn  # type: ignore[attr-defined]
    obj._restart_service_button = restart_btn  # type: ignore[attr-defined]
    label_calls: list[dict[str, object]] = []
    obj._service_label = SimpleNamespace(set=lambda **kw: label_calls.append(kw))  # type: ignore[attr-defined]
    obj._service_hint = _FakeVar("")  # type: ignore[attr-defined]
    obj._service.start = lambda: svc.ServiceStatus(True, "started")  # type: ignore[attr-defined]
    obj._service.stop = lambda: svc.ServiceStatus(True, "stopped")  # type: ignore[attr-defined]
    obj._service.wait_until_ready = lambda: svc.ServiceStatus(True, "ready")  # type: ignore[attr-defined]

    jobs: list[Any] = []
    obj._run_in_thread = lambda action, kind: jobs.append((action, kind))  # type: ignore[attr-defined]
    monkeypatch.setattr(launcher.messagebox, "showerror", lambda *_a, **_k: None)

    obj._restart_service_async()  # type: ignore[attr-defined]
    assert obj._service_starting is True  # type: ignore[attr-defined]
    assert label_calls[-1]["text"] == "◌ 主服务启动中"  # type: ignore[attr-defined]
    assert start_btn.calls[-1]["text"] == "正在启动…"
    assert start_btn.calls[-1]["loading"] is True
    assert start_btn.calls[-1]["disabled"] is True
    assert restart_btn.calls[-1]["text"] == "正在重启…"
    assert restart_btn.calls[-1]["loading"] is True
    assert jobs and jobs[-1][1] == "service_restart"

    # 后台任务等 /health 真正就绪后才回传结果
    ok, message = jobs[-1][0]()
    assert ok is True and "已重启" in message
    obj._queue.put(("service_restart", (ok, message)))  # type: ignore[attr-defined]
    obj._poll_queue()  # type: ignore[attr-defined]
    assert obj._service_starting is False  # type: ignore[attr-defined]
    assert label_calls[-1]["text"] == "● 主服务运行中"  # type: ignore[attr-defined]
    assert start_btn.calls[-1]["text"] == "打开应用主页"
    assert start_btn.calls[-1]["variant"] == "success"
    assert start_btn.calls[-1]["loading"] is False
    assert restart_btn.calls[-1]["text"] == "重启主服务"
    assert restart_btn.calls[-1]["loading"] is False


def test_launcher_restart_service_does_not_start_stopped_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """主服务未运行时不因点「重启主服务」而自动拉起服务。"""
    obj, _events, _actions = _fake_launcher(running=False, background=True)
    calls: list[str] = []
    obj._service.start = lambda: (calls.append("start"), service.ServiceStatus(True, "ok"))[1]  # type: ignore[attr-defined]
    obj._service.stop = lambda: (calls.append("stop"), service.ServiceStatus(True, "ok"))[1]  # type: ignore[attr-defined]
    obj._run_in_thread = lambda action, kind: calls.append("thread")  # type: ignore[attr-defined]

    obj._restart_service_async()  # type: ignore[attr-defined]
    assert calls == []
    assert "未运行" in str(obj._status.value)  # type: ignore[attr-defined]


def test_launcher_restart_client_does_not_autostart_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启客户端只重启面板并保持服务停止，不自动拉起服务器。"""
    from app.desktop import restart

    obj, _events, _actions = _fake_launcher(running=True, background=True)
    calls: list[str] = []
    obj._service.start = lambda: (calls.append("start"), service.ServiceStatus(True, "ok"))[1]  # type: ignore[attr-defined]
    obj._service.stop = lambda: (calls.append("stop"), service.ServiceStatus(True, "ok"))[1]  # type: ignore[attr-defined]
    monkeypatch.setattr(restart, "restart_launcher", lambda: True)
    monkeypatch.delenv("DNF_LAUNCHER_AUTOSTART", raising=False)

    obj._restart_client()  # type: ignore[attr-defined]
    assert calls == ["stop"]
    assert "DNF_LAUNCHER_AUTOSTART" not in os.environ

    # 即便环境里残留旧标记，新启动器也不会自动拉起主服务
    monkeypatch.setenv("DNF_LAUNCHER_AUTOSTART", "1")
    obj._refresh_data_async = lambda: None  # type: ignore[attr-defined]
    obj.run()  # type: ignore[attr-defined]
    assert calls == ["stop"]
    assert "DNF_LAUNCHER_AUTOSTART" not in os.environ


def test_main_service_wait_until_ready_requires_health_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """进程拉起后必须等 /health 返回 200 才算启动完成，不能刚 spawn 就报成功。"""
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)

    class AliveProcess:
        pid = 4321

        def poll(self) -> None:
            return None

    controller = service.MainService(lambda *_a, **_k: AliveProcess())
    assert controller.start().ok is True

    probes: list[str] = []
    answers = iter([False, False, True])

    def fake_probe(url: str) -> bool:
        probes.append(url)
        return next(answers)

    monkeypatch.setattr(service, "_probe_health", fake_probe)
    monkeypatch.setattr(service.time, "sleep", lambda _s: None)
    ready = controller.wait_until_ready(timeout=5)
    assert ready.ok is True
    assert "就绪" in ready.message
    assert probes == [service.DEFAULT_URL] * 3
    controller._release()


def test_probe_health_hits_health_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """健康探测必须请求 /health，并且只有 200 才算就绪。"""
    seen: list[str] = []

    class Response:
        status = 200

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    def fake_urlopen(url: str, timeout: float = 0) -> Response:
        seen.append(url)
        assert timeout > 0
        return Response()

    monkeypatch.setattr(service.urllib.request, "urlopen", fake_urlopen)
    assert service._probe_health("http://127.0.0.1:8080/") is True
    assert seen == ["http://127.0.0.1:8080/health"]

    def boom(*_a: object, **_k: object) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr(service.urllib.request, "urlopen", boom)
    assert service._probe_health("http://127.0.0.1:8080") is False


def test_main_service_wait_until_ready_reports_exit_and_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(service, "user_data_dir", lambda: tmp_path)

    class DeadProcess:
        pid = 4322

        def poll(self) -> int:
            return 1

    controller = service.MainService(lambda *_a, **_k: DeadProcess())
    assert controller.start().ok is True
    failed = controller.wait_until_ready(timeout=5)
    assert failed.ok is False
    assert "启动失败" in failed.message
    controller._release()

    monkeypatch.setattr(service, "_probe_health", lambda _url: False)

    class AliveProcess:
        pid = 4323

        def poll(self) -> None:
            return None

    alive = service.MainService(lambda *_a, **_k: AliveProcess())
    assert alive.start().ok is True
    timed_out = alive.wait_until_ready(timeout=0)
    assert timed_out.ok is False
    assert "超时" in timed_out.message
    alive._release()


def test_launcher_start_shows_loading_until_service_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """点「启动服务」立即进入加载动画，就绪后才切绿色「打开应用主页」。"""
    obj, _events, _actions = _fake_launcher(running=False, background=True)

    class RecordingButton:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def set(self, **kw: object) -> None:
            self.calls.append(dict(kw))

    start_btn = RecordingButton()
    stop_btn = RecordingButton()
    obj._start_button = start_btn  # type: ignore[attr-defined]
    obj._stop_button = stop_btn  # type: ignore[attr-defined]
    obj._service_label = SimpleNamespace(set=lambda **_k: None)  # type: ignore[attr-defined]
    obj._service_hint = _FakeVar("")  # type: ignore[attr-defined]
    obj._service_starting = False  # type: ignore[attr-defined]
    jobs: list[Any] = []
    obj._run_in_thread = lambda action, kind: jobs.append((action, kind))  # type: ignore[attr-defined]

    monkeypatch.setattr(
        launcher.messagebox, "showerror", lambda *_a, **_k: None
    )

    obj._start_main_app()  # type: ignore[attr-defined]
    assert obj._service_starting is True  # type: ignore[attr-defined]
    loading_call = start_btn.calls[-1]
    assert loading_call["text"] == "正在启动…"
    assert loading_call["loading"] is True
    assert loading_call["disabled"] is True
    assert loading_call["variant"] == "primary"
    assert "就绪后" in str(obj._service_hint.value)  # type: ignore[attr-defined]
    assert jobs and jobs[-1][1] == "service"

    # 启动任务在后台等 /health 就绪后才返回成功
    ready = service.ServiceStatus(True, "主服务已就绪（后台运行，不弹浏览器）")
    obj._queue.put(("service", ready))  # type: ignore[attr-defined]
    obj._service = SimpleNamespace(  # type: ignore[attr-defined]
        is_running=lambda: True,
        stop=lambda: service.ServiceStatus(True, "主服务已关闭"),
    )
    obj._poll_queue()  # type: ignore[attr-defined]
    done_call = start_btn.calls[-1]
    assert done_call["text"] == "打开应用主页"
    assert done_call["variant"] == "success"
    assert done_call["loading"] is False
    assert done_call["disabled"] is False
    assert obj._service_starting is False  # type: ignore[attr-defined]


def test_launcher_start_failure_restores_start_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """启动失败/超时后按钮要退出加载态并恢复为可重试的「启动服务」。"""
    obj, _events, _actions = _fake_launcher(running=False, background=True)

    class RecordingButton:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def set(self, **kw: object) -> None:
            self.calls.append(dict(kw))

    start_btn = RecordingButton()
    obj._start_button = start_btn  # type: ignore[attr-defined]
    obj._stop_button = RecordingButton()  # type: ignore[attr-defined]
    obj._service_label = SimpleNamespace(set=lambda **_k: None)  # type: ignore[attr-defined]
    obj._service_hint = _FakeVar("")  # type: ignore[attr-defined]
    obj._service_starting = True  # type: ignore[attr-defined]
    errors: list[str] = []
    monkeypatch.setattr(
        launcher.messagebox, "showerror", lambda _title, msg: errors.append(msg)
    )

    obj._queue.put(  # type: ignore[attr-defined]
        ("service", service.ServiceStatus(False, "主服务启动超时，请查看日志 desktop-service.log"))
    )
    obj._poll_queue()  # type: ignore[attr-defined]
    final = start_btn.calls[-1]
    assert final["text"] == "启动服务"
    assert final["variant"] == "primary"
    assert final["loading"] is False
    assert final["disabled"] is False
    assert errors and "超时" in errors[0]
