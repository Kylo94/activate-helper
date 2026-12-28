"""「管理内核」两处 UI 入口契约测试：Web UI 管理与桌面启动器管理页。"""

from __future__ import annotations

from pathlib import Path

from app import browser_kernel
from app.desktop import launcher
from app.ui import app as ui_app
from app.ui import maintenance_dialog
from app.ui.pages import kernel_page


def test_web_kernel_page_has_system_switch_and_bundled_download_progress() -> None:
    src = Path(kernel_page.__file__).read_text(encoding="utf-8")
    assert "管理内核" in src
    assert "已安装内核" in src and "独立内核" in src
    assert "未下载" in src and "下载独立内核" in src
    assert "切换到此内核" in src
    assert "下载源：" in src and "下载进度：" in src and "下载速度：" in src
    assert "ui.linear_progress" in src
    # 关闭页面不中断下载：后台线程 + 定时轮询共享状态
    assert "关闭本页不会中断下载" in src
    assert "ui.timer(0.8, render)" in src
    assert "browser_kernel.start_download(" in src
    assert "browser_kernel.set_selected_key(" in src


def test_web_kernel_dialog_entrypoints() -> None:
    app_src = Path(ui_app.__file__).read_text(encoding="utf-8")
    assert "kernel_page.open_kernel_dialog(settings)" in app_src
    assert "管理内核" in app_src
    maint_src = Path(maintenance_dialog.__file__).read_text(encoding="utf-8")
    assert '"管理内核"' in maint_src
    assert "kernel_page.open_kernel_dialog" in maint_src


def test_launcher_manage_kernel_page_contract() -> None:
    src = Path(launcher.__file__).read_text(encoding="utf-8")
    assert '("管理内核", "browser")' in src
    assert "已安装内核（系统浏览器）" in src
    assert "独立内核（Playwright Chromium）" in src
    assert "下载独立内核" in src and "切换到此内核" in src
    assert "browser_kernel.start_download(browser_kernel.BUNDLED_KEY)" in src
    assert "browser_kernel.start_download(browser_kernel.DRIVER_TARGET)" in src
    assert "browser_kernel.set_selected_key(key)" in src
    assert "after(400, self._poll_kernel_download)" in src
    assert "切换页面不会中断" in src


def test_bundled_download_is_forced_even_when_system_browser_exists(
    monkeypatch,  # noqa: ANN001
) -> None:
    """独立内核下载不能被系统浏览器复用逻辑跳过。"""
    from app.desktop import browser_manager

    called: dict[str, bool] = {}

    def fake_install(*, force_bundled: bool = False, **_kw):  # noqa: ANN202, ANN003
        called["force_bundled"] = force_bundled
        return browser_manager.InstallResult(True, "ok")

    monkeypatch.setattr(browser_manager, "install_chromium", fake_install)
    browser_manager.install_bundled_chromium()
    assert called["force_bundled"] is True
    assert hasattr(browser_kernel, "BUNDLED_KEY")
