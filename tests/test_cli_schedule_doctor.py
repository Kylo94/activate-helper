"""无启动器运维能力的测试：schedule CLI、doctor 与运行诊断采集。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.cli as cli
from app.config import Settings
from app.desktop import diagnostics, system_tasks

# ---- system_tasks：时间解析与状态查询 ----


def test_parse_time_text_accepts_common_forms() -> None:
    assert system_tasks.parse_time_text("08:30") == (8, 30)
    assert system_tasks.parse_time_text("8：05") == (8, 5)
    assert system_tasks.parse_time_text("07") == (7, 0)
    assert system_tasks.parse_time_text("2130") == (21, 30)
    for bad in ("", "25:00", "08:60", "abc", "12345"):
        with pytest.raises(ValueError):
            system_tasks.parse_time_text(bad)


def test_schedule_info_linux_cron(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")

    def fake_run(*args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            list(args),
            0,
            "0 8 * * * /usr/bin/python -m app.cli run --all  # DnfHelperDailyClaim\n",
            "",
        )

    monkeypatch.setattr(system_tasks, "_run", fake_run)
    info = system_tasks.schedule_info()
    assert info.enabled is True
    assert info.time_text == "08:00"

    monkeypatch.setattr(
        system_tasks,
        "_run",
        lambda *a, **k: subprocess.CompletedProcess(list(a), 1, "", "no crontab for user"),
    )
    info = system_tasks.schedule_info()
    assert info.enabled is False


def test_schedule_info_launchd_reads_plist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    plist = tmp_path / "job.plist"
    monkeypatch.setattr(system_tasks, "_launchd_plist_path", lambda: plist)

    assert system_tasks.schedule_info().enabled is False

    plist.write_text(
        "<plist><dict><key>StartCalendarInterval</key><dict>"
        "<key>Hour</key><integer>9</integer>"
        "<key>Minute</key><integer>15</integer>"
        "</dict></dict></plist>",
        encoding="utf-8",
    )
    info = system_tasks.schedule_info()
    assert info.enabled is True
    assert info.time_text == "09:15"


def test_schedule_info_windows_parses_schtasks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")

    def fake_run(*args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            list(args), 0, "Next Run Time: 2026/12/28 8:30:00\nStatus: Ready\n", ""
        )

    monkeypatch.setattr(system_tasks, "_run", fake_run)
    info = system_tasks.schedule_info()
    assert info.enabled is True
    assert info.time_text == "08:30"


def test_schedule_info_windows_parses_task_details(monkeypatch: pytest.MonkeyPatch) -> None:
    """详细查询要能拿到任务名里的下次执行、命令与启用状态，供启动器任务列表展示。"""
    monkeypatch.setattr(sys, "platform", "win32")
    output = (
        "文件夹: \\\n主机名: PC\n任务名: DnfHelperDailyClaim\n"
        "下次运行时间: 2026/12/29 23:00:00\n状态: 就绪\n"
        '要运行的任务: "D:////dnf-helper.exe" run --all --catch-up\n'
        "计划任务状态: 已启用\n\n计划: 每天\n开始时间: 23:00:00\n"
    )
    commands: list[list[str]] = []

    def fake_run(*args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append([str(arg) for arg in args])
        return subprocess.CompletedProcess(list(args), 0, output, "")

    monkeypatch.setattr(system_tasks, "_run", fake_run)
    info = system_tasks.schedule_info()
    assert info.enabled is True
    assert info.time_text == "23:00"
    assert info.next_run == "2026/12/29 23:00:00"
    assert "run --all --catch-up" in info.command
    assert info.state == "已启用"
    assert "/V" in commands[0]

    # 任务被禁用且没有下次运行时间时，仍应解析出设定时间与状态
    disabled = output.replace("下次运行时间: 2026/12/29 23:00:00", "下次运行时间: N/A").replace(
        "计划任务状态: 已启用", "计划任务状态: 已禁用"
    )
    monkeypatch.setattr(
        system_tasks,
        "_run",
        lambda *args, **kwargs: subprocess.CompletedProcess(list(args), 0, disabled, ""),
    )
    info = system_tasks.schedule_info()
    assert info.enabled is True
    assert info.time_text == "23:00"
    assert info.next_run == ""
    assert info.state == "已禁用"


# ---- CLI schedule / doctor ----


def _prep_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.desktop import data_manager

    monkeypatch.setattr(data_manager, "apply_data_dir_pref", lambda: None)
    monkeypatch.setattr(cli, "_bootstrap", lambda _s: None)


def test_cli_schedule_set_status_remove(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prep_cli(monkeypatch)
    recorded: list[object] = []
    monkeypatch.setattr(
        system_tasks,
        "schedule_daily",
        lambda hour, minute: (
            recorded.append((hour, minute))
            or system_tasks.TaskResult(True, f"已设置每天 {hour:02d}:{minute:02d} 自动领取")
        ),
    )
    monkeypatch.setattr(
        system_tasks,
        "remove_schedule",
        lambda: recorded.append("remove") or system_tasks.TaskResult(True, "已取消定时领取"),
    )
    monkeypatch.setattr(
        system_tasks, "schedule_info", lambda: system_tasks.ScheduleInfo(True, 8, 0)
    )

    assert cli.main(["schedule", "set", "--time", "08:30"]) == 0
    assert "08:30" in capsys.readouterr().out
    assert recorded == [(8, 30)]

    assert cli.main(["schedule", "status"]) == 0
    assert "每天 08:00" in capsys.readouterr().out

    assert cli.main(["schedule", "remove"]) == 0
    assert "已取消" in capsys.readouterr().out
    assert recorded == [(8, 30), "remove"]


def test_cli_schedule_status_unset_hints_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prep_cli(monkeypatch)
    monkeypatch.setattr(
        system_tasks, "schedule_info", lambda: system_tasks.ScheduleInfo(False, detail="未设置")
    )
    assert cli.main(["schedule", "status"]) == 0
    out = capsys.readouterr().out
    assert "未设置" in out and "schedule set --time" in out


def test_cli_schedule_rejects_invalid_time(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prep_cli(monkeypatch)
    assert cli.main(["schedule", "set", "--time", "25:99"]) == 1
    assert "错误" in capsys.readouterr().err


def test_cli_doctor_prints_diagnostics(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prep_cli(monkeypatch)
    report = diagnostics.DiagnosticReport(
        items=(
            diagnostics.DiagnosticItem("version", "应用版本", "6.1.2（源码版）"),
            diagnostics.DiagnosticItem("license", "本机授权", "未授权：未激活", "先激活"),
        )
    )
    monkeypatch.setattr(diagnostics, "collect_diagnostics", lambda _s: report)
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "阿拉德小管家 · 运行诊断" in out
    assert "应用版本：6.1.2（源码版）" in out
    assert "本机授权：未授权：未激活（先激活）" in out


# ---- diagnostics：只读采集 ----


def _fake_env(**overrides: object) -> SimpleNamespace:
    base = {
        "app_version": "6.1.2",
        "python_version": "3.12.0",
        "data_dir": "/tmp/dnf-data",
        "browser_installed": False,
        "browser_path": "",
        "system_browser": "",
        "service_port": 8080,
        "service_port_free": True,
        "service_port_suggested": 8080,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _fake_settings(tmp_path: Path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'dnf.db'}")


def test_collect_diagnostics_reports_core_items(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.activities import remote
    from app.desktop import license_view

    settings = _fake_settings(tmp_path)
    monkeypatch.setattr(diagnostics, "detect_environment", lambda: _fake_env())
    monkeypatch.setattr(diagnostics, "runtime_label", lambda: "容器（Docker）")
    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        license_view,
        "license_state",
        lambda _s: SimpleNamespace(
            valid=False, status_text="未授权：未激活", hint_text="输入激活码"
        ),
    )
    monkeypatch.setattr(
        system_tasks, "schedule_info", lambda: system_tasks.ScheduleInfo(True, 8, 0)
    )
    monkeypatch.setattr(system_tasks, "autostart_enabled", lambda: False)
    monkeypatch.setattr(
        diagnostics,
        "all_activities",
        lambda: [SimpleNamespace(is_available=lambda: True)] * 3,
    )
    monkeypatch.setattr(remote, "local_version", lambda _s=None: 0)
    monkeypatch.setattr(
        diagnostics,
        "app_update",
        SimpleNamespace(
            status_text=lambda: "未安装热更新（当前运行版本 6.1.2）",
            boot_supported=lambda: True,
        ),
    )

    report = diagnostics.collect_diagnostics(settings)
    assert report.value("version") == "6.1.2（容器（Docker））"
    assert report.value("data_dir") == "/tmp/dnf-data"
    assert "环境变量 DNF_USER_DATA_DIR" in report.hint("data_dir")
    assert report.value("database") == str(tmp_path / "dnf.db")
    assert report.hint("database").startswith("尚未初始化")
    assert report.value("browser") == "未安装"
    assert "browser-kernel --install" in report.hint("browser")
    assert report.value("license") == "未授权：未激活"
    assert report.value("schedule") == "已开启（每天 08:00）"
    assert report.value("autostart") == "未开启"
    assert report.value("activities") == "可用 3 / 共 3"
    assert report.hint("activities") == "尚未同步服务端活动包"
    assert report.value("port") == "8080 可用"
    lines = report.lines()
    assert any(line.startswith("本机授权：") for line in lines)


def test_collect_diagnostics_browser_driver_and_port_busy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.activities import remote
    from app.desktop import license_view

    settings = _fake_settings(tmp_path)
    monkeypatch.setattr(
        diagnostics,
        "detect_environment",
        lambda: _fake_env(
            browser_installed=False,
            system_browser="Microsoft Edge",
            service_port_free=False,
            service_port_suggested=8081,
        ),
    )
    monkeypatch.setattr(diagnostics, "runtime_label", lambda: "源码版")
    monkeypatch.delenv("DNF_USER_DATA_DIR", raising=False)
    monkeypatch.setattr(diagnostics, "data_dir_source", lambda: "默认目录")
    monkeypatch.setattr(
        license_view,
        "license_state",
        lambda _s: SimpleNamespace(
            valid=True,
            status_text="✅ 已授权 · 到期 2027-01-01 00:00（剩余 约 1.0 年）",
            hint_text="",
        ),
    )
    monkeypatch.setattr(system_tasks, "schedule_info", lambda: system_tasks.ScheduleInfo(False))
    monkeypatch.setattr(system_tasks, "autostart_enabled", lambda: True)
    monkeypatch.setattr(diagnostics, "all_activities", lambda: [])
    monkeypatch.setattr(remote, "local_version", lambda _s=None: 7)
    monkeypatch.setattr(
        diagnostics,
        "app_update",
        SimpleNamespace(
            status_text=lambda: "未安装热更新（当前运行版本 6.1.2）",
            boot_supported=lambda: False,
        ),
    )

    report = diagnostics.collect_diagnostics(settings)
    assert "Microsoft Edge" in report.value("browser")
    assert "browser-kernel --install" in report.hint("browser")
    assert report.value("license").startswith("已授权 · 到期")
    assert "✅" not in report.value("license")
    assert report.value("port") == "8080 被占用"
    assert "8081" in report.hint("port")
    assert report.hint("activities") == "服务端活动包 v7"
    assert report.hint("update") == "当前运行方式不加载热更新覆盖层"


def test_redact_database_url_hides_password() -> None:
    assert (
        diagnostics._redact_database_url("postgresql://user:secret@db.local:5432/x")
        == "postgresql://user:***@db.local:5432/x"
    )
    assert diagnostics._redact_database_url("sqlite:///tmp/a.db") == "sqlite:///tmp/a.db"
