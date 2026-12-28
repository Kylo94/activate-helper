"""CLI 与现有功能的对齐检测：命令清单、内核检测、数据目录与新登录入口。"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.cli as cli
from app.desktop import browser_manager, data_manager


def _parser_commands() -> set[str]:
    sub = next(
        action
        for action in cli._build_parser()._actions
        if hasattr(action, "choices") and isinstance(action.choices, dict)
    )
    return set(sub.choices)


def test_all_cli_commands_are_documented() -> None:
    """任何新增/删除的 CLI 命令都必须同步到 docs/cli-reference.md 命令总览。"""
    docs = (
        Path(__file__).resolve().parents[1] / "docs" / "cli-reference.md"
    ).read_text(encoding="utf-8")
    table = docs.split("## 命令总览", 1)[1].split("\n## ", 1)[0]
    documented = set(re.findall(r"^\| `([a-z-]+)` \|", table, re.MULTILINE))
    assert documented == _parser_commands(), (
        f"缺失文档：{sorted(_parser_commands() - documented)}；"
        f"文档多余：{sorted(documented - _parser_commands())}"
    )


def test_browser_kernel_status_never_auto_installs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """只检测不下载；仅显式 --install 才安装。"""
    called: list[str] = []
    monkeypatch.setattr(cli, "_bootstrap", lambda _s: None)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: False)

    def fail_install(*_a: object, **_k: object) -> None:
        raise AssertionError("只检测时不应触发下载")

    monkeypatch.setattr(browser_manager, "install_chromium", fail_install)
    assert cli.main(["browser-kernel"]) == 2
    assert "未安装" in capsys.readouterr().out

    def fake_install(**_k: object) -> SimpleNamespace:
        called.append("install")
        return SimpleNamespace(ok=True, message="浏览器内核已安装（国内镜像）")

    monkeypatch.setattr(browser_manager, "install_chromium", fake_install)
    assert cli.main(["browser-kernel", "--install"]) == 0
    assert "浏览器内核已安装" in capsys.readouterr().out
    assert called == ["install"]


def test_data_commands_scan_preview_and_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """数据目录管理命令覆盖只读检查、预览与真正清理、迁移。"""
    item = data_manager.CleanupItem(
        key="old_versions",
        label="旧热更新版本",
        paths=(),
        size=1024,
        detail="v1/v2",
    )
    scan = data_manager.DataScan(
        root=Path("/tmp/dnf-data"), total=4096, entries=(("app_update", 2048),), issues=(item,)
    )
    cleaned: list[set[str]] = []
    migrated: list[str] = []
    monkeypatch.setattr(cli, "_bootstrap", lambda _s: None)
    monkeypatch.setattr(data_manager, "scan_data_dir", lambda *_a, **_k: scan)
    monkeypatch.setattr(
        data_manager,
        "cleanup",
        lambda keys, *_a, **_k: (cleaned.append(set(keys)) or (1, 1024)),
    )
    monkeypatch.setattr(
        data_manager,
        "migrate_data_dir",
        lambda target, **_k: (migrated.append(str(target)) or (True, "迁移完成")),
    )

    assert cli.main(["data-status"]) == 0
    out = capsys.readouterr().out
    assert "总占用" in out and "old_versions" in out and "v1/v2" in out

    assert cli.main(["data-clean"]) == 0
    assert "预览" in capsys.readouterr().out
    assert cleaned == []

    assert cli.main(["data-clean", "--key", "old_versions", "--apply"]) == 0
    assert "释放" in capsys.readouterr().out
    assert cleaned == [{"old_versions"}]

    assert cli.main(["data-migrate", "--target", "/tmp/new-data"]) == 0
    assert "迁移完成" in capsys.readouterr().out
    assert migrated == ["/tmp/new-data"]


def test_login_commands_match_service_layer() -> None:
    """浏览器登录命令统一走 services 公共层，避免漏掉派生凭证补齐与静默复用。"""
    source = Path(cli.__file__).read_text(encoding="utf-8")
    for fn in (
        "ui_services.do_qr_login",
        "ui_services.do_qc_login",
        "ui_services.do_qc_import",
        "ui_services.do_import_cookie",
        "ui_services.do_helper_qr_login",
        "ui_services.do_bbs_login",
        "ui_services.do_xinyue_login",
        "ui_services.do_colg_login",
        "ui_services.do_start_qr_login",
    ):
        assert fn in source, f"CLI 未复用公共登录逻辑：{fn}"
    assert "_collect_colg_qr_cookie" in source
    args = cli._build_parser().parse_args(["colg-login", "--account", "1", "--http"])
    assert args.http is True
    helper = cli._build_parser().parse_args(["helper-login", "--account", "1"])
    assert helper.timeout == 180
    start = cli._build_parser().parse_args(["start-login", "--account", "1"])
    assert start.timeout == 180
