"""Web UI「维护 / 关于」弹窗与无图形界面浏览器入口收起的测试。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.activities import remote
from app.config import Settings
from app.desktop import diagnostics
from app.ui import maintenance_dialog
from app.ui.pages import accounts_page

ROOT = Path(__file__).parents[1] / "src" / "app" / "ui"


def _settings(tmp_path: Path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'ui.db'}")


def test_apply_activity_sync_requires_license(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.license as license_mod

    monkeypatch.setattr(license_mod, "resolve_active_license", lambda *_a, **_k: None)
    ok, message = maintenance_dialog.apply_activity_sync(object())  # type: ignore[arg-type]
    assert ok is False
    assert "激活" in message


def test_apply_activity_sync_success_invalidates_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.license as license_mod
    from app.ui import services

    monkeypatch.setattr(
        license_mod, "resolve_active_license", lambda *_a, **_k: ("machine", "token", object())
    )
    monkeypatch.setattr(
        remote,
        "sync",
        lambda *_a, **_k: remote.SyncResult(ok=True, updated=True, version=5, files=3, removed=1),
    )
    invalidated: list[str] = []
    monkeypatch.setattr(
        services, "invalidate_activity_cache", lambda: invalidated.append("cache")
    )
    ok, message = maintenance_dialog.apply_activity_sync(object())  # type: ignore[arg-type]
    assert ok is True
    assert "版本 5" in message and "已写入并生效" in message and "清理 1 个" in message
    assert invalidated == ["cache"]


def test_apply_activity_sync_up_to_date_and_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.license as license_mod

    monkeypatch.setattr(
        license_mod, "resolve_active_license", lambda *_a, **_k: ("machine", "token", object())
    )
    monkeypatch.setattr(
        remote,
        "sync",
        lambda *_a, **_k: remote.SyncResult(ok=True, updated=False, version=5),
    )
    ok, message = maintenance_dialog.apply_activity_sync(object())  # type: ignore[arg-type]
    assert ok is True and "已是最新版本" in message

    monkeypatch.setattr(
        remote, "sync", lambda *_a, **_k: remote.SyncResult(ok=False, reason="网络错误")
    )
    ok, message = maintenance_dialog.apply_activity_sync(object())  # type: ignore[arg-type]
    assert ok is False and "网络错误" in message


def test_download_client_update_branches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app import app_update

    monkeypatch.setattr(diagnostics, "runtime_label", lambda: "容器（Docker）")
    monkeypatch.setattr(app_update, "boot_supported", lambda: False)
    ok, message = maintenance_dialog.download_client_update(_settings(tmp_path))
    assert ok is False and "git pull" in message

    synced: list[object] = []

    def fake_sync(*_a: object, **_k: object) -> SimpleNamespace:
        synced.append("sync")
        return SimpleNamespace(ok=True, updated=True, version=48, files=10)

    monkeypatch.setattr(app_update, "boot_supported", lambda: True)
    monkeypatch.setattr(app_update, "sync", fake_sync)
    ok, message = maintenance_dialog.download_client_update(_settings(tmp_path))
    assert ok is True and "v48" in message
    assert "docker compose restart" in message
    assert synced == ["sync"]

    monkeypatch.setattr(
        app_update,
        "sync",
        lambda *_a, **_k: SimpleNamespace(ok=True, updated=False, reason="已是最新"),
    )
    ok, message = maintenance_dialog.download_client_update(_settings(tmp_path))
    assert ok is True and "已是最新" in message


def test_maintenance_dialog_source_uses_root_dialog_and_io_bound() -> None:
    src = (ROOT / "maintenance_dialog.py").read_text(encoding="utf-8")
    assert "from app.ui.dialogs import root_dialog" in src
    assert "with root_dialog() as dlg" in src or "root_dialog() as dlg" in src
    assert "ui.dialog() as dlg" not in src
    assert "run.io_bound(" in src
    assert "license_view.submit_activation" in src
    assert "apply_activity_sync" in src
    assert "download_client_update" in src
    assert "state.notify_account_changed()" in src


def test_header_has_explicit_maintenance_button() -> None:
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "maintenance_dialog.open_maintenance_dialog(settings)" in src
    assert '"维护"' in src
    assert "ah-header-health" in src


def test_headless_environment_hides_headed_browser_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DNF_IN_DOCKER", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(accounts_page, "_in_container", lambda: True)
    assert accounts_page._headed_browser_available() is False

    monkeypatch.setattr(accounts_page, "_in_container", lambda: False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert accounts_page._headed_browser_available() is False
    monkeypatch.setenv("DISPLAY", ":0")
    assert accounts_page._headed_browser_available() is True

    monkeypatch.setattr(sys, "platform", "win32")
    assert accounts_page._headed_browser_available() is True


def test_browser_entries_are_conditionally_rendered() -> None:
    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "def _headed_browser_available() -> bool:" in src
    assert "if not _headed_browser_available() and buttons[-1][2] in (" in src
    assert "if _headed_browser_available():" in src
    assert "kernel_install_command()" in src
    assert "复制安装命令" in src
