"""桌面启动器的系统集成：定时领取与开机自启。

Windows 用「任务计划程序」(schtasks) + 注册表 Run 键；
macOS 用 launchd (launchctl)；Linux 用 systemd --user 或 crontab。
所有操作都通过子进程调用系统命令，不引入第三方依赖；
非 Windows 平台上对应功能不可用会明确返回失败原因，不静默假装成功。
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.desktop.subprocess_flags import no_window_kwargs

TASK_NAME = "DnfHelperDailyClaim"
RUN_KEY_NAME = "DnfHelper"
DEFAULT_HOUR = 8
DEFAULT_MINUTE = 0

SCHEDULE_HELP = """定时领取怎么工作

1. 点「设置定时任务」后，程序会向系统注册一个每天固定时间执行的任务：
   Windows 用任务计划程序，macOS 用 launchd，Linux 用 crontab。

2. 到点系统直接运行命令 run --all：遍历所有账号，执行各账号已启用的活动，
   结果写入运行记录数据库。

3. 这个任务不经过本面板，也不依赖「打开主服务」。软件可以完全关掉；
   只要电脑开机且处于唤醒状态，到点就会执行。

4. 关机、睡眠或没开机导致错过的时间点不会补跑。

5. 登录态过期时执行前预检按活动所需渠道分别跳过：skey 失效只拦依赖 QQ 主态
   的活动，道聚城签到、论坛签到、心悦/助手等活动照常执行。自动账密重登目前
   停用，需要每隔几天重新扫码刷新 QQ 主态。

6. 定时任务记录的是设置当天的程序路径。如果移动了程序文件或重新打包到
   别的目录，请重新点一次「设置定时任务」。

7. 想确认有没有执行，查看运行记录：
   源码环境 uv run python -m app.cli records --limit 10；
   打包版从命令行带参数运行 dnf-helper.exe records --limit 10。

8. 点「取消」会删除系统里的这个任务，之后不再自动执行。
"""


@dataclass(frozen=True)
class TaskResult:
    """一次系统设置的执行结果。"""

    ok: bool
    message: str


def _executable() -> Path:
    """当前程序可执行文件；源码运行时回退到 python 解释器。"""
    return Path(sys.executable).resolve()


def _winreg() -> Any:
    """延迟导入 winreg：仅 Windows 可用，类型随平台变化，统一按 Any 处理。"""
    import winreg

    return winreg


def _run(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, check=check, capture_output=True, text=True, timeout=30, **no_window_kwargs()
    )


def _exec_command() -> str:
    """计划任务/自启项里要执行的完整命令。"""
    exe = _executable()
    if getattr(sys, "frozen", False):
        return f'"{exe}" run --all'
    return f'"{exe}" -m app.cli run --all'


# ---- 定时领取 ----


def schedule_daily(hour: int = DEFAULT_HOUR, minute: int = DEFAULT_MINUTE) -> TaskResult:
    """创建/覆盖每天定时领取任务。"""
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return TaskResult(False, "时间不合法")
    if sys.platform == "win32":
        return _schedule_windows(hour, minute)
    if sys.platform == "darwin":
        return _schedule_launchd(hour, minute)
    return _schedule_cron(hour, minute)


def _schedule_windows(hour: int, minute: int) -> TaskResult:
    command = (
        f'schtasks /Create /TN "{TASK_NAME}" /TR "{_exec_command()}" '
        f"/SC DAILY /ST {hour:02d}:{minute:02d} /F"
    )
    try:
        result = _run("cmd", "/C", command)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"创建计划任务失败：{exc}")
    if result.returncode != 0:
        return TaskResult(False, f"创建计划任务失败：{result.stderr.strip()}")
    return TaskResult(True, f"已设置每天 {hour:02d}:{minute:02d} 自动领取")


def _launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"com.dnfhelper.daily.{TASK_NAME}.plist"


def _schedule_launchd(hour: int, minute: int) -> TaskResult:
    plist = _launchd_plist_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    program_args = (
        f'"{_executable()}"' if getattr(sys, "frozen", False) else f'"{_executable()}" -m app.cli'
    )
    plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>'
        f"<key>Label</key><string>{TASK_NAME}</string>"
        f"<key>ProgramArguments</key><array>{program_args}<string>run</string>"
        "<string>--all</string></array>"
        f"<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hour}</integer>"
        f"<key>Minute</key><integer>{minute}</integer></dict>"
        "</dict></plist>\n",
        encoding="utf-8",
    )
    try:
        _run("launchctl", "unload", str(plist))
        result = _run("launchctl", "load", str(plist))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"注册 launchd 任务失败：{exc}")
    if result.returncode != 0:
        return TaskResult(False, f"注册 launchd 任务失败：{result.stderr.strip()}")
    return TaskResult(True, f"已设置每天 {hour:02d}:{minute:02d} 自动领取")


def _schedule_cron(hour: int, minute: int) -> TaskResult:
    try:
        current = _run("crontab", "-l")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"读取 crontab 失败：{exc}")
    lines = [line for line in current.stdout.splitlines() if TASK_NAME not in line]
    lines.append(f"{minute} {hour} * * * {_exec_command()}  # {TASK_NAME}")
    # crontab 从 stdin 读取新内容
    try:
        proc = subprocess.run(
            ["crontab", "-"],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            **no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"写入 crontab 失败：{exc}")
    if proc.returncode != 0:
        return TaskResult(False, f"写入 crontab 失败：{proc.stderr.strip()}")
    return TaskResult(True, f"已设置每天 {hour:02d}:{minute:02d} 自动领取")


def remove_schedule() -> TaskResult:
    """移除定时领取任务。"""
    if sys.platform == "win32":
        try:
            result = _run("schtasks", "/Delete", "/TN", TASK_NAME, "/F")
        except (OSError, subprocess.TimeoutExpired) as exc:
            return TaskResult(False, f"删除计划任务失败：{exc}")
        return TaskResult(True, "已取消定时领取") if result.returncode == 0 else TaskResult(
            False, f"删除计划任务失败：{result.stderr.strip()}"
        )
    if sys.platform == "darwin":
        plist = _launchd_plist_path()
        if plist.is_file():
            try:
                _run("launchctl", "unload", str(plist))
            except (OSError, subprocess.TimeoutExpired):
                pass
            plist.unlink(missing_ok=True)
        return TaskResult(True, "已取消定时领取")
    try:
        current = _run("crontab", "-l")
        lines = [line for line in current.stdout.splitlines() if TASK_NAME not in line]
        subprocess.run(
            ["crontab", "-"],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            timeout=30,
            **no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"取消定时领取失败：{exc}")
    return TaskResult(True, "已取消定时领取")


# ---- 开机自启 ----


def enable_autostart() -> TaskResult:
    """开启开机自动启动（打开主界面）。"""
    if sys.platform == "win32":
        return _autostart_windows()
    if sys.platform == "darwin":
        return _autostart_launchd()
    return _autostart_xdg()


def disable_autostart() -> TaskResult:
    """关闭开机自动启动。"""
    if sys.platform == "win32":
        try:
            winreg = _winreg()

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_WRITE,
            )
            winreg.DeleteValue(key, RUN_KEY_NAME)
            winreg.CloseKey(key)
        except FileNotFoundError:
            return TaskResult(True, "开机自启本来就没开")
        except OSError as exc:
            return TaskResult(False, f"关闭开机自启失败：{exc}")
        return TaskResult(True, "已关闭开机自启")
    if sys.platform == "darwin":
        plist = _autostart_plist_path()
        if plist.is_file():
            _run("launchctl", "unload", str(plist))
            plist.unlink(missing_ok=True)
        return TaskResult(True, "已关闭开机自启")
    desktop = Path.home() / ".config" / "autostart" / "dnf-helper.desktop"
    desktop.unlink(missing_ok=True)
    return TaskResult(True, "已关闭开机自启")


def _autostart_windows() -> TaskResult:
    try:
        winreg = _winreg()

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_WRITE,
        )
        winreg.SetValueEx(key, RUN_KEY_NAME, 0, winreg.REG_SZ, f'"{_executable()}"')
        winreg.CloseKey(key)
    except OSError as exc:
        return TaskResult(False, f"设置开机自启失败：{exc}")
    return TaskResult(True, "已开启开机自启")


def _autostart_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.dnfhelper.autostart.plist"


def _autostart_launchd() -> TaskResult:
    plist = _autostart_plist_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    program_args = (
        f'"{_executable()}"' if getattr(sys, "frozen", False) else f'"{_executable()}" -m app.cli'
    )
    plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>'
        "<key>Label</key><string>com.dnfhelper.autostart</string>"
        f"<key>ProgramArguments</key><array>{program_args}<string>ui</string></array>"
        "<key>RunAtLoad</key><true/>"
        "</dict></plist>\n",
        encoding="utf-8",
    )
    try:
        _run("launchctl", "unload", str(plist))
        result = _run("launchctl", "load", str(plist))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TaskResult(False, f"设置开机自启失败：{exc}")
    return TaskResult(True, "已开启开机自启") if result.returncode == 0 else TaskResult(
        False, f"设置开机自启失败：{result.stderr.strip()}"
    )


def _autostart_xdg() -> TaskResult:
    desktop = Path.home() / ".config" / "autostart" / "dnf-helper.desktop"
    desktop.parent.mkdir(parents=True, exist_ok=True)
    exec_line = (
        f'Exec="{_executable()}"'
        if getattr(sys, "frozen", False)
        else f'Exec="{_executable()}" -m app.cli ui'
    )
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=DNF Helper\n"
        f"{exec_line}\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )
    return TaskResult(True, "已开启开机自启")


def autostart_enabled() -> bool:
    """查询开机自启是否已开启。"""
    if sys.platform == "win32":
        try:
            winreg = _winreg()

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            )
            winreg.QueryValueEx(key, RUN_KEY_NAME)
            winreg.CloseKey(key)
            return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return _autostart_plist_path().is_file()
    return (Path.home() / ".config" / "autostart" / "dnf-helper.desktop").is_file()


def schedule_command() -> str:
    """给设置面板展示当前定时命令，便于用户核对。"""
    return _exec_command()
