"""本地 CLI 入口：账号、登录态、活动、执行与记录。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select

from app.accounts import (
    clear_credential,
    clear_qc_cookies,
    clear_records,
    delete_account,
    get_account,
    get_activity_extra,
    list_accounts,
    list_credentials,
    set_activity_enabled,
    set_activity_extra,
    set_credential,
)
from app.activities.config_loader import ensure_definitions_dir
from app.activities.registry import all_activities, get_activity
from app.config import Settings, get_settings, validate_for_runtime
from app.core.logging import setup_logging
from app.db import create_session, ensure_schema, init_db
from app.models import RunRecord
from app.notify import notify_summary
from app.runner import RunnerError, check_account_session
from app.sessions.helper_cdp import (
    CDPTargetNotFound,
    CDPUnavailable,
    capture_helper_tickets,
    check_uin_matches,
)
from app.sessions.helper_link import parse_helper_share_url


def _bootstrap(settings: Settings) -> None:
    setup_logging(settings.log_level)
    validate_for_runtime(settings)
    init_db(settings.database_url, debug=settings.debug)
    ensure_schema()
    ensure_definitions_dir()
    # 恢复已缓存的服务端下发活动（含同 code 修复包）：使用权与拉取权分离，
    # 不依赖 license。CLI 的 activities/run/activity-enable 因此能看到这些活动，
    # 与 Web UI 启动时 remote.register_cached_activities() 行为一致。
    from app.activities import remote

    remote.register_cached_activities()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dnf-helper", description="阿拉德小管家（DNF 活动领取本地 CLI 版）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化本地数据库")

    qr = sub.add_parser("qr-login", help="扫码登录并保存登录态（浏览器模式需内核，--http 免内核）")
    qr.add_argument("--name", help="账号名（新建或按名字更新；与 --account 二选一）")
    qr.add_argument(
        "--account", type=int, help="扫码重登到指定账号 ID（失效时一键重登用，推荐）"
    )
    qr.add_argument("--timeout", type=float, default=300, help="等待扫码的秒数")
    qr.add_argument(
        "--http", action="store_true", help="纯 HTTP 扫码（无需浏览器；二维码存到当前目录）"
    )

    qc = sub.add_parser(
        "qc-login", help="补充道聚城 openid/access_token（浏览器模式需内核，--http 免内核）"
    )
    qc.add_argument("--account", type=int, required=True, help="要更新的账号 id")
    qc.add_argument("--timeout", type=float, default=300, help="等待登录的秒数")
    qc.add_argument(
        "--http", action="store_true", help="纯 HTTP 扫码（无需浏览器；二维码存到当前目录）"
    )

    qc_import = sub.add_parser("qc-import", help="手动合并 QC cookie 到指定账号")
    qc_import.add_argument("--account", type=int, required=True)
    qc_import.add_argument(
        "--cookie", required=True, help="包含 openid/access_token 的 cookie 字符串"
    )
    qc_clear = sub.add_parser("qc-clear", help="清除账号的 QC 登录态")
    qc_clear.add_argument("--account", type=int, required=True)

    import_cookie = sub.add_parser("import-cookie", help="从浏览器复制的 cookie 导入登录态")
    import_cookie.add_argument("--name", required=True, help="账号名")
    import_cookie.add_argument("--cookie", required=True, help="完整 cookie 字符串")
    import_cookie.add_argument("--uin", help="可选；不填则从 cookie 中读取 uin")

    sub.add_parser("accounts", help="列出本地账号")
    remove = sub.add_parser("account-remove", help="删除本地账号")
    remove.add_argument("account_id", type=int)

    cred_set = sub.add_parser("credential-set", help="写入扩展凭证（助手/心悦/论坛等）")
    cred_set.add_argument("--account", type=int, required=True)
    cred_set.add_argument("--key", required=True, help="凭证名，如 helper_token / bbs_cookie")
    cred_set.add_argument("--value", required=True, help="凭证值")
    cred_list = sub.add_parser("credentials", help="列出账号的扩展凭证（值脱敏）")
    cred_list.add_argument("--account", type=int, required=True)
    cred_clear = sub.add_parser("credential-clear", help="删除一条扩展凭证")
    cred_clear.add_argument("--account", type=int, required=True)
    cred_clear.add_argument("--key", required=True)

    mode = sub.add_parser(
        "login-mode", help="设置登录方式与自动重登密码（login_mode）"
    )
    mode.add_argument("--account", type=int, required=True)
    mode.add_argument(
        "--mode", choices=("hybrid", "qr_login", "auto_login", "by_hand"), help="登录方式"
    )
    mode.add_argument("--password", help="QQ 密码（仅 auto_login 用，加密存储）")
    mode.add_argument(
        "--clear-password", action="store_true", help="删除已保存的密码"
    )

    helper_link = sub.add_parser(
        "helper-link-import", help="从助手分享链接导入 userId/token/roleId"
    )
    helper_link.add_argument("--account", type=int, required=True)
    helper_link.add_argument("--url", required=True, help="DNF 助手活动分享链接")

    helper_login = sub.add_parser(
        "helper-login", help="QQ 扫码登录 DNF 助手并写入 userId/token/roleId（纯 HTTP）"
    )
    helper_login.add_argument("--account", type=int, required=True)
    helper_login.add_argument("--timeout", type=float, default=180, help="等待扫码的秒数")

    helper_renew = sub.add_parser(
        "helper-renew", help="用已保存的 QQ Connect 票据静默续期助手 userId/token"
    )
    helper_renew.add_argument("--account", type=int, required=True)

    scan_roles = sub.add_parser(
        "scan-roles", help="自选大区：扫描 DNF 全区角色并设置账号默认角色"
    )
    scan_roles.add_argument("--account", type=int, required=True)
    scan_roles.add_argument("--region", default="", help="只扫指定大区组 id/名称")
    scan_roles.add_argument(
        "--role-id", default="", help="扫描后设为默认角色的 roleId（省略则只列出）"
    )
    scan_roles.add_argument("--workers", type=int, default=6)

    role_set = sub.add_parser("role-set", help="手动设置账号默认大区/角色")
    role_set.add_argument("--account", type=int, required=True)
    for key in (
        "role-id",
        "role-name",
        "service-id",
        "service-name",
        "area-id",
        "area-name",
    ):
        role_set.add_argument(f"--{key}", default="")
    role_set.add_argument("--clear", action="store_true", help="清除默认角色")

    role_show = sub.add_parser("role-show", help="查看账号默认角色")
    role_show.add_argument("--account", type=int, required=True)

    helper_cdp = sub.add_parser(
        "helper-cdp-import", help="实验性：从助手 WebView 抓取票据（多数 release 版不可用）"
    )
    helper_cdp.add_argument("--account", type=int, required=True)
    helper_cdp.add_argument(
        "--timeout", type=float, default=120.0, help="等待打开编年史页的秒数"
    )
    helper_cdp.add_argument("--adb", help="adb 可执行文件路径（PATH 找不到时指定）")

    bbs = sub.add_parser("bbs-login", help="登录 DNF 论坛并写入 bbs_cookie（需浏览器内核）")
    bbs.add_argument("--account", type=int, required=True)
    bbs.add_argument("--timeout", type=float, default=300)

    colg = sub.add_parser("colg-login", help="QQ 扫码登录 COLG 并写入 colg_cookie（需浏览器内核）")
    colg.add_argument("--account", type=int, required=True)
    colg.add_argument("--timeout", type=float, default=300)
    colg.add_argument(
        "--http", action="store_true", help="无头二维码投屏（二维码存当前目录，无需弹外部浏览器）"
    )

    xinyue = sub.add_parser(
        "xinyue-login", help="浏览器扫码心悦特权专区并写入心悦票据"
    )
    xinyue.add_argument("--account", type=int, required=True)
    xinyue.add_argument("--timeout", type=float, default=300)

    start_login = sub.add_parser(
        "start-login", help="QQ 扫码登录 START 云游戏并写入 start_token（纯 HTTP）"
    )
    start_login.add_argument("--account", type=int, required=True)
    start_login.add_argument("--timeout", type=float, default=180, help="等待扫码的秒数")

    sub.add_parser("activities", help="列出已注册活动")

    enable = sub.add_parser("activity-enable", help="启用账号的某个活动")
    enable.add_argument("--account", type=int, required=True)
    enable.add_argument("--activity", required=True)

    disable = sub.add_parser("activity-disable", help="关闭账号的某个活动")
    disable.add_argument("--account", type=int, required=True)
    disable.add_argument("--activity", required=True)

    extra = sub.add_parser("activity-extra", help="设置/查看账号某活动的额外参数（JSON）")
    extra.add_argument("--account", type=int, required=True)
    extra.add_argument("--activity", required=True)
    extra.add_argument("--json", help="要写入的 JSON 对象；不填则查看当前值")

    verify = sub.add_parser("verify", help="验证账号登录态")
    verify.add_argument("--account", type=int, required=True)

    run = sub.add_parser("run", help="执行活动")
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument("--account", type=int, help="指定账号 id")
    target.add_argument("--all", action="store_true", help="执行所有账号")
    run.add_argument("--activity", help="指定活动 code；不填则执行该账号已启用活动")
    run.add_argument(
        "--catch-up",
        action="store_true",
        help="当天补跑：今天尚未成功执行过才执行一次，今天已执行则跳过（常由定时任务使用）",
    )

    daily = sub.add_parser("daily-status", help="查看每日领取/补跑去重状态")
    daily.add_argument("--account", type=int, help="指定账号 id；不填则查看所有账号")

    partners = sub.add_parser("chronicle-partners", help="查看/互绑本地编年史搭档")
    partners.add_argument(
        "--apply", action="store_true", help="实际写入互绑配置；不填只预览"
    )

    records = sub.add_parser("records", help="查看最近运行记录")
    records.add_argument("--limit", type=int, default=20)
    clear = sub.add_parser("records-clear", help="清理运行记录")
    clear.add_argument("--account", type=int, help="只清理指定账号；不填则清理全部")

    web = sub.add_parser("ui", help="启动 Web UI（浏览器访问，支持 Docker 部署）")
    web.add_argument(
        "--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1；0.0.0.0 时启用访问口令"
    )
    web.add_argument("--port", type=int, default=8080, help="监听端口，默认 8080")
    web.add_argument("--show", action="store_true", help="启动后自动打开浏览器")

    lic = sub.add_parser("license-activate", help="用激活码激活本机授权（直接绑定机器码，无需 QQ）")
    lic.add_argument("--code", required=True, help="激活码 DH-XXXX-XXXX-XXXX")
    # 兼容旧命令行：--account 已不需要，保留参数但忽略
    lic.add_argument("--account", type=int, help=argparse.SUPPRESS)

    lic_status = sub.add_parser("license-status", help="查看本机授权状态")
    lic_status.add_argument("--account", type=int, help=argparse.SUPPRESS)

    sync_parser = sub.add_parser("activities-sync", help="从授权服务器同步收费活动")
    sync_parser.add_argument("--account", type=int, help=argparse.SUPPRESS)

    sub.add_parser(
        "client-update", help="从授权服务器下载客户端热更新（免费，无需重装客户端）"
    )

    sub.add_parser(
        "desktop", help="启动桌面设置面板（tkinter，与打包版双击一致）"
    )

    kernel = sub.add_parser(
        "browser-kernel", help="检测浏览器内核；--install 才显式下载安装（登录命令不会自动下载）"
    )
    kernel.add_argument("--install", action="store_true", help="显式下载并安装 Chromium 内核")

    sub.add_parser("data-status", help="查看数据目录占用与可清理的冗余项（只读）")
    data_clean = sub.add_parser("data-clean", help="清理数据目录中的冗余项")
    data_clean.add_argument(
        "--key", action="append", help="要清理的项 key（可重复；默认清理全部默认勾选项）"
    )
    data_clean.add_argument("--apply", action="store_true", help="真正删除；不加只预览")
    data_migrate = sub.add_parser(
        "data-migrate", help="迁移数据目录到新位置（在其下新建 .dnf-helper 子目录，复制校验后切换）"
    )
    data_migrate.add_argument(
        "--target",
        required=True,
        help="存放位置的文件夹路径（实际数据目录为 <target>/.dnf-helper）",
    )
    data_set_dir = sub.add_parser(
        "data-set-dir", help="只重新指定数据目录（不复制旧数据，适用于迁移选错位置后修正）"
    )
    data_set_dir.add_argument(
        "--target",
        required=True,
        help="存放位置的文件夹路径（实际数据目录为 <target>/.dnf-helper）",
    )

    sched = sub.add_parser(
        "schedule", help="定时领取：设置/取消/查看每日自动执行（与启动器同一套系统计划任务）"
    )
    sched_sub = sched.add_subparsers(dest="schedule_action", required=True)
    sched_set = sched_sub.add_parser("set", help="设置每天定时领取时间")
    sched_set.add_argument(
        "--time", default="08:00", help="每天执行时间 HH:MM，默认 08:00"
    )
    sched_sub.add_parser("remove", help="取消定时领取")
    sched_sub.add_parser("status", help="查看当前定时领取设置")

    sub.add_parser(
        "doctor",
        help="运行诊断（只读）：版本、数据目录、数据库、内核、授权、热更新、定时任务与端口",
    )
    return parser


def _cmd_accounts() -> int:
    rows = list_accounts()
    if not rows:
        print("暂无账号。请使用 qr-login 或 import-cookie 添加。")
        return 0
    for account in rows:
        print(f"#{account.id}\t{account.name}\t{account.uin}\t{account.platform}")
    return 0


def _cmd_license_activate(args: argparse.Namespace, settings: Settings) -> int:
    from app import license as license_mod
    from app.machine_id import get_machine_id

    result = license_mod.activate(
        args.code,
        license_mod.MACHINE_LICENSE_KEY,
        settings,
        machine_id=get_machine_id(),
    )
    if not result.valid:
        print(f"激活失败：{result.reason}")
        return 1
    print(f"激活成功：本机授权（已绑定当前机器码）  到期={result.expires_at}  等级={result.tier}")
    return 0


def _cmd_license_status(args: argparse.Namespace, settings: Settings) -> int:
    from app import license as license_mod
    from app.machine_id import get_machine_id

    mid = get_machine_id()
    active = license_mod.resolve_active_license(settings, machine_id=mid)
    if active is not None:
        qq, _token, status = active
        who = f"QQ={qq}" if qq else "本机授权"
        print(
            f"{who}  有效  到期={status.expires_at}"
            f"  剩余={status.remaining_text}"
        )
        return 0
    from app.desktop.license_view import _failure_status

    print(f"本机授权  无效：{_failure_status(settings, mid)}")
    return 0


def _cmd_activities_sync(args: argparse.Namespace, settings: Settings) -> int:
    """从授权服务器同步收费活动到本地缓存（使用本机有效授权，不依赖账号 QQ）。"""
    from app import license as license_mod
    from app.activities import remote
    from app.machine_id import get_machine_id

    mid = get_machine_id()
    active = license_mod.resolve_active_license(settings, machine_id=mid)
    if active is None:
        print("未找到可同步的有效授权：未激活本机授权（请先执行 license-activate）")
        return 1
    qq, _token, _status = active
    result = remote.sync(settings, qq, machine_id=mid, on_progress=print)
    if result.ok:
        if result.updated:
            cleaned = f"，清理 {result.removed} 个过期活动" if result.removed else ""
            print(
                f"同步成功：版本 {result.version}，{result.files} 个收费活动已写入本地缓存"
                f"{cleaned}"
            )
        else:
            print(f"无需同步：{result.reason}")
        return 0
    print(f"同步失败：{result.reason}")
    return 1


def _cmd_client_update(args: argparse.Namespace, settings: Settings) -> int:
    """下载并安装客户端热更新包（免费，无需授权）；重启后由启动引导器加载。"""
    from app import app_update

    result = app_update.sync(settings, on_progress=print)
    if not result.ok:
        print(f"客户端热更新失败：{result.reason}")
        return 1
    if result.updated:
        cv = f"，代码版本 {result.client_version}" if result.client_version else ""
        print(
            f"客户端热更新已下载：v{result.version}（{result.files} 个文件{cv}），"
            "重启客户端后生效"
        )
    else:
        print(f"无需更新：{result.reason}")
    return 0


def _cmd_browser_kernel(args: argparse.Namespace) -> int:
    """检测内核；只有显式 --install 才触发下载，与启动器共享同一套安装逻辑。"""
    from app.desktop import browser_manager

    if not args.install:
        print(browser_manager.browser_ready_text())
        return 0 if browser_manager.chromium_installed() else 2
    if browser_manager.chromium_installed():
        print("浏览器内核已安装，无需重复下载")
        return 0
    result = browser_manager.install_chromium(on_progress=print)
    print(result.message)
    return 0 if result.ok else 1


def _cmd_data_status() -> int:
    from app.desktop import data_manager

    scan = data_manager.scan_data_dir()
    print(f"数据目录：{scan.root}")
    print(f"总占用：{data_manager.format_bytes(scan.total)}")
    if scan.entries:
        print("顶层条目：")
        for name, size in scan.entries:
            print(f"  {data_manager.format_bytes(size):>10}  {name}")
    if scan.issues:
        print(f"可清理冗余（共 {data_manager.format_bytes(scan.wasted)}）：")
        for item in scan.issues:
            print(f"  {item.key}\t{data_manager.format_bytes(item.size):>10}\t{item.label}")
            if item.detail:
                print(f"      {item.detail}")
    else:
        print("未发现冗余数据。")
    return 0


def _cmd_data_clean(args: argparse.Namespace) -> int:
    from app.desktop import data_manager

    scan = data_manager.scan_data_dir()
    keys = set(args.key) if args.key else {i.key for i in scan.issues if i.default_selected}
    valid = {i.key for i in scan.issues}
    unknown = keys - valid
    if unknown:
        print(f"未知的清理项：{', '.join(sorted(unknown))}", file=sys.stderr)
        return 1
    if not keys:
        print("无需清理。")
        return 0
    selected = [i for i in scan.issues if i.key in keys]
    if not args.apply:
        print("预览（未删除；加 --apply 才真正执行）：")
        for item in selected:
            print(f"  {item.key}\t{data_manager.format_bytes(item.size):>10}\t{item.label}")
        return 0
    removed, freed = data_manager.cleanup(keys)
    print(f"已清理 {removed} 个条目，释放 {data_manager.format_bytes(freed)}")
    return 0


def _cmd_data_migrate(args: argparse.Namespace) -> int:
    from app.desktop import data_manager

    ok, message = data_manager.migrate_data_dir(Path(args.target), on_progress=print)
    print(message)
    return 0 if ok else 1


def _cmd_data_set_dir(args: argparse.Namespace) -> int:
    from app.desktop import data_manager

    ok, message = data_manager.set_data_dir(Path(args.target))
    print(message)
    return 0 if ok else 1


def _cmd_schedule(args: argparse.Namespace) -> int:
    """定时领取命令：与桌面启动器复用 system_tasks（计划任务 / launchd / crontab）。"""
    from app.desktop import system_tasks

    action = getattr(args, "schedule_action", "status")
    if action == "set":
        hour, minute = system_tasks.parse_time_text(args.time)
        result = system_tasks.schedule_daily(hour, minute)
        print(result.message)
        return 0 if result.ok else 1
    if action == "remove":
        result = system_tasks.remove_schedule()
        print(result.message)
        return 0 if result.ok else 1
    info = system_tasks.schedule_info()
    if info.enabled:
        when = (
            f"每天 {info.time_text} 执行 run --all --catch-up"
            if info.time_text
            else info.detail
        )
        line = f"定时领取：已开启（{when}）"
        if info.next_run:
            line += f"，下次执行：{info.next_run}"
        print(line)
    else:
        detail = f"（{info.detail}）" if info.detail else ""
        print(
            f"定时领取：未设置{detail}；可用 `schedule set --time 08:00` 设置，"
            "或参考 docs/scheduling.md 使用 cron / systemd / Docker ofelia"
        )
    return 0


def _cmd_doctor(settings: Settings) -> int:
    """只读运行诊断：无启动器环境排障入口。"""
    from app.desktop import diagnostics

    report = diagnostics.collect_diagnostics(settings)
    print("阿拉德小管家 · 运行诊断")
    print("=" * 40)
    for line in report.lines():
        print(line)
    return 0


def _collect_colg_qr_cookie(timeout: float) -> str:
    """CLI 的 COLG 无头二维码投屏：写 colg_qr.png 到当前目录并轮询 *_auth。"""
    import time

    from app.sessions.colg_login import ColgQrSession

    session = ColgQrSession(timeout=timeout)
    qr_path = Path.cwd() / "colg_qr.png"
    last_image: bytes | None = None
    session.start()
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            image, _ = session.get_qr()
            if image and image != last_image:
                qr_path.write_bytes(image)
                last_image = image
                print(f"二维码已保存：{qr_path}")
                print("请用手机 QQ 扫码并在手机上确认…")
            done, cookie, error = session.get_result()
            if error:
                raise RuntimeError(error)
            if done and cookie:
                return cookie
            time.sleep(0.5)
        raise TimeoutError("等待 COLG 扫码超时，请重试")
    finally:
        session.stop()


def _cmd_activities() -> int:
    for cls in all_activities():
        if cls.is_available():
            print(f"{cls.code}\t{cls.name}\t可用")
        else:
            print(f"{cls.code}\t{cls.name}\t不可用：{cls.unavailable_reason}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from datetime import datetime

    from app.paths import secret_key_path
    from app.services import daily_scheduler

    account_ids = [account.id for account in list_accounts()] if args.all else [args.account]
    settings = get_settings()
    log_path = secret_key_path(settings.database_url).parent / "cli-run.log"
    try:
        # 打包版是 GUI 子系统，没有控制台输出；写入数据目录日志便于核对定时任务结果
        if log_path.is_file() and log_path.stat().st_size > 512 * 1024:
            log_path.replace(log_path.with_name(log_path.name + ".old"))
    except OSError:
        pass

    def log(line: str) -> None:
        print(line)
        try:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
        except OSError:
            pass

    if not account_ids:
        log("暂无账号，请先导入登录态。")
        return 0

    executed = 0
    notifications = []
    catch_up = bool(getattr(args, "catch_up", False))
    target = "全部账号" if args.all else f"账号 #{args.account}"
    log(f"开始执行：{target}{'（当天补跑）' if catch_up else ''}")
    for account_id in account_ids:
        if catch_up:
            report = daily_scheduler.run_daily_catchup(account_id, settings)
            for line in report.lines:
                log(line)
            executed += report.executed
            notifications.extend(report.notifications)
        else:
            count, lines, notes = daily_scheduler.run_account_activities(
                account_id, settings, getattr(args, "activity", None)
            )
            for line in lines:
                log(line)
            executed += count
            notifications.extend(notes)
    if executed == 0:
        log("没有执行任何活动。")
    log(f"执行结束：共执行 {executed} 个活动")
    if notify_summary(settings, notifications):
        log("已推送执行汇总到 Webhook。")
    return 0


def _cmd_chronicle_partners(args: argparse.Namespace, settings: Settings) -> int:
    from app.services import chronicle_partner

    for item in chronicle_partner.chronicle_partner_status(settings):
        partner = (
            f"账号 #{item.partner_account_id}（{item.helper_user_id}）"
            if item.partner_account_id
            else (item.partner_user_id or "未设置")
        )
        print(
            f"账号 #{item.account_id} {item.name}｜助手 userId："
            f"{item.helper_user_id or '未导入'}｜搭档：{partner}"
        )
    pairs, written = chronicle_partner.bind_local_partners(
        settings, apply=bool(args.apply)
    )
    if pairs:
        print(
            f"建议互绑：{', '.join(f'#{a}↔#{b}' for a, b in pairs)}"
            + (f"（已写入 {written} 条）" if args.apply else "（加 --apply 写入）")
        )
    else:
        print("本机没有两个及以上具备 helper_userId 的账号，无法自动互绑。")
    return 0


def _cmd_daily_status(args: argparse.Namespace) -> int:
    from app.services import daily_scheduler

    ids = [args.account] if args.account else [a.id for a in list_accounts()]
    if not ids:
        print("暂无账号。")
        return 0
    for account_id in ids:
        status = daily_scheduler.daily_status(account_id)
        done = ", ".join(status["done"]) or "无"
        pending = ", ".join(status["pending"]) or "无"
        print(f"账号 #{account_id}｜已执行：{done}｜待补跑：{pending}")
    return 0


def _cmd_scan_roles(args: argparse.Namespace, settings: Settings) -> int:
    from app.accounts import get_account, load_session_cookies, save_default_role
    from app.services.role_scanner import scan_all_roles

    account = get_account(args.account)
    if account is None:
        print(f"账号 #{args.account} 不存在")
        return 1
    cookies = load_session_cookies(args.account, settings)
    uin = account.uin or cookies.get("uin", "")
    skey = cookies.get("skey", "")
    openid = cookies.get("openid", "")
    access_token = cookies.get("access_token", "")
    if not ((uin and skey) or (openid and access_token)):
        print("未导入 QQ 主态 skey 或 QC 互联登录态，无法扫描角色")
        return 1
    print("正在读取官方区服列表并并发扫描角色…")
    roles, notes = scan_all_roles(
        uin=uin,
        skey=skey,
        openid=openid,
        access_token=access_token,
        region_id=args.region,
        max_workers=args.workers,
        timeout=settings.http_timeout,
    )
    if not roles:
        print("未扫描到角色。")
        for note in notes[:10]:
            print(f"  · {note}")
        return 1
    for role in roles:
        print(
            f"  {role.role_id}\t{role.service_name}-{role.role_name}"
            f"\t(大区 {role.area_id} / 服务器 {role.service_id})"
        )
    if args.role_id:
        picked = next((r for r in roles if r.role_id == args.role_id), None)
        if picked is None:
            print(f"未找到 roleId={args.role_id} 的角色")
            return 1
        save_default_role(args.account, vars(picked))
        print(f"已设为账号 #{args.account} 默认角色：{picked.service_name}-{picked.role_name}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    result = check_account_session(account_id=args.account, settings=get_settings())
    print(result.summary())
    if not result.overall_ok:
        # 失效时直接给出针对性重登命令，用户复制即可执行
        from app.session_verify import relogin_hint

        print(f"→ 重登引导：{relogin_hint(result)}")
    return 0 if result.overall_ok else 1


def _cmd_records(args: argparse.Namespace) -> int:
    with create_session() as db:
        rows = list(
            db.execute(
                select(RunRecord).order_by(RunRecord.id.desc()).limit(max(1, args.limit))
            ).scalars()
        )
    if not rows:
        print("暂无运行记录。")
        return 0
    for record in reversed(rows):
        category = f" [{record.category}]" if record.category else ""
        print(
            f"#{record.id}\t账号#{record.game_account_id}\t{record.activity_code}\t"
            f"{record.status}{category}\t{record.message or ''}"
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    # 读取启动器数据目录偏好（launcher-prefs.json）：无启动器直接跑 CLI/Web UI 时
    # 也使用与桌面启动器一致的数据目录，避免账号/设置落到默认目录而"看起来丢了"。
    from app.desktop import data_manager

    data_manager.apply_data_dir_pref()
    settings = get_settings()
    try:
        _bootstrap(settings)

        if args.command == "init":
            print(f"本地数据库已就绪：{settings.database_url}")
        elif args.command == "qr-login":
            if not args.name and args.account is None:
                raise ValueError("qr-login 需指定 --name 或 --account（重登已有账号用 --account）")
            if args.http:
                from app.ui.services import do_main_qr_login

                account_id = do_main_qr_login(
                    args.name or "", args.timeout, settings, args.account
                )
                label = args.name or f"#{args.account}"
                print(f"账号「{label}」的 QQ 登录态已保存（#{account_id}）")
                return 0
            else:
                from app.ui import services as ui_services

                account_id = ui_services.do_qr_login(
                    args.name or "", args.timeout, settings, args.account
                )
                label = args.name or f"#{account_id}"
                print(f"账号「{label}」（#{account_id}）的 QQ 登录态已保存")
        elif args.command == "qc-login":
            if args.http:
                from app.ui.services import do_djc_qr_login

                do_djc_qr_login(args.account, args.timeout, settings)
                print(f"账号 #{args.account} 的 QC 登录态已更新（已有道域 skey 保留）")
            else:
                from app.ui import services as ui_services

                if get_account(args.account) is None:
                    raise ValueError(f"账号 #{args.account} 不存在")
                ui_services.do_qc_login(args.account, args.timeout, settings)
                print(f"账号 #{args.account} 的 QC 登录态与道域 skey 已更新")
        elif args.command == "qc-import":
            from app.ui import services as ui_services

            ui_services.do_qc_import(args.account, args.cookie, settings)
            print(f"账号 #{args.account} 的 QC 登录态与道域 skey 已更新")
        elif args.command == "qc-clear":
            clear_qc_cookies(args.account, settings)
            print(f"账号 #{args.account} 的 QC 登录态已清除")
        elif args.command == "import-cookie":
            from app.ui import services as ui_services

            account_id = ui_services.do_import_cookie(
                args.name, args.cookie, args.uin or "", settings
            )
            print(f"账号「{args.name}」已保存（#{account_id}）")
        elif args.command == "accounts":
            return _cmd_accounts()
        elif args.command == "credential-set":
            set_credential(args.account, args.key, args.value, settings)
            print(f"账号 #{args.account} 的凭证 {args.key} 已保存")
        elif args.command == "credentials":
            creds = list_credentials(args.account, settings)
            if not creds:
                print("该账号暂无扩展凭证")
            for key, value in sorted(creds.items()):
                shown = value[:4] + "***" + value[-2:] if len(value) > 8 else "***"
                print(f"{key}\t{shown}")
        elif args.command == "credential-clear":
            cred_removed = clear_credential(args.account, args.key)
            print(f"已删除凭证 {args.key}（{'成功' if cred_removed else '不存在'}）")
        elif args.command == "login-mode":
            from app.sessions.relogin import (
                clear_login_password,
                get_login_mode,
                has_login_password,
                set_login_mode,
                set_login_password,
            )

            if get_account(args.account) is None:
                raise ValueError(f"账号 #{args.account} 不存在")
            if args.mode:
                set_login_mode(args.account, args.mode, settings)
            if args.password:
                set_login_password(args.account, args.password, settings)
            if args.clear_password:
                clear_login_password(args.account, settings)
            mode_now = get_login_mode(args.account, settings)
            pwd_now = has_login_password(args.account, settings)
            print(
                f"账号 #{args.account} 登录方式：{mode_now}；"
                f"密码：{'已保存（加密）' if pwd_now else '未保存'}"
            )
        elif args.command == "account-remove":
            if not delete_account(args.account_id):
                raise ValueError(f"账号 #{args.account_id} 不存在")
            print(f"账号 #{args.account_id} 已删除")
        elif args.command == "helper-link-import":
            imported = parse_helper_share_url(args.url)
            for key, value in imported.items():
                set_credential(args.account, key, value, settings)
            print(
                f"已从分享链接导入账号 #{args.account} 的凭证："
                + ", ".join(sorted(imported))
            )
        elif args.command == "helper-login":
            from app.ui import services as ui_services

            imported_keys = ui_services.do_helper_qr_login(
                args.account, args.timeout, settings
            )
            print(
                f"已扫码写入账号 #{args.account} 的助手凭证："
                + ", ".join(imported_keys)
            )
        elif args.command == "helper-cdp-import":
            account = get_account(args.account)
            if account is None:
                raise ValueError(f"账号 #{args.account} 不存在")
            print("请在手机 DNF 助手 App 里打开「编年有礼 / 编年史」页面，正在等待…")
            try:
                cdp_tickets = capture_helper_tickets(
                    timeout=args.timeout, adb=args.adb or None
                )
                check_uin_matches(cdp_tickets, account.uin)
            except (CDPUnavailable, CDPTargetNotFound) as exc:
                print(f"自动抓取失败：{exc}")
                return 2
            for key, value in cdp_tickets.credentials.items():
                set_credential(args.account, key, value, settings)
            print(
                f"已从助手 WebView 自动导入账号 #{args.account} 的凭证："
                + ", ".join(sorted(cdp_tickets.credentials))
                + (f"（QQ {cdp_tickets.uin}）" if cdp_tickets.uin else "")
            )
        elif args.command == "bbs-login":
            if get_account(args.account) is None:
                raise ValueError(f"账号 #{args.account} 不存在")
            from app.ui import services as ui_services

            ui_services.do_bbs_login(args.account, args.timeout, settings)
            print(f"账号 #{args.account} 的 bbs_cookie 已就绪")
        elif args.command == "colg-login":
            if get_account(args.account) is None:
                raise ValueError(f"账号 #{args.account} 不存在")
            if args.http:
                cookie = _collect_colg_qr_cookie(args.timeout)
                set_credential(args.account, "colg_cookie", cookie, settings)
            else:
                from app.ui import services as ui_services

                ui_services.do_colg_login(args.account, args.timeout, settings)
            print(f"账号 #{args.account} 的 colg_cookie 已保存")
        elif args.command == "xinyue-login":
            from app.ui import services as ui_services

            ui_services.do_xinyue_login(args.account, args.timeout, settings)
            print(f"账号 #{args.account} 的心悦票据已就绪")
        elif args.command == "start-login":
            from app.ui import services as ui_services

            ui_services.do_start_qr_login(args.account, args.timeout, settings)
            print(f"账号 #{args.account} 的 START 云游戏 start_token 已就绪")
        elif args.command == "license-activate":
            return _cmd_license_activate(args, settings)
        elif args.command == "license-status":
            return _cmd_license_status(args, settings)
        elif args.command == "activities-sync":
            return _cmd_activities_sync(args, settings)
        elif args.command == "client-update":
            return _cmd_client_update(args, settings)
        elif args.command == "activities":
            return _cmd_activities()
        elif args.command == "activity-enable":
            get_activity(args.activity)
            set_activity_enabled(args.account, args.activity, True)
            print(f"已启用账号 #{args.account} 的活动 {args.activity}")
        elif args.command == "activity-disable":
            set_activity_enabled(args.account, args.activity, False)
            print(f"已关闭账号 #{args.account} 的活动 {args.activity}")
        elif args.command == "activity-extra":
            if args.json:
                try:
                    extra = json.loads(args.json)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"--json 不是合法 JSON：{exc}") from exc
                if not isinstance(extra, dict):
                    raise ValueError("--json 必须是 JSON 对象")
                set_activity_extra(args.account, args.activity, extra)
                print(f"已保存账号 #{args.account} 活动 {args.activity} 的额外参数")
            else:
                extra = get_activity_extra(args.account, args.activity)
                print(json.dumps(extra, ensure_ascii=False, indent=2) if extra else "{}")
        elif args.command == "helper-renew":
            from app.sessions.helper_renew import renew_helper_tickets

            ok, detail, _ = renew_helper_tickets(args.account, settings)
            print(("成功：" if ok else "失败：") + detail)
            return 0 if ok else 1
        elif args.command == "scan-roles":
            return _cmd_scan_roles(args, settings)
        elif args.command == "role-set":
            from app.accounts import clear_default_role, save_default_role

            if args.clear:
                clear_default_role(args.account)
                print(f"已清除账号 #{args.account} 默认角色")
            else:
                save_default_role(
                    args.account,
                    {
                        "role_id": args.role_id,
                        "role_name": args.role_name,
                        "service_id": args.service_id,
                        "service_name": args.service_name,
                        "area_id": args.area_id,
                        "area_name": args.area_name,
                    },
                )
                print(f"已保存账号 #{args.account} 默认角色")
            return 0
        elif args.command == "role-show":
            from app.accounts import get_default_role

            role = get_default_role(args.account)
            print(json.dumps(role, ensure_ascii=False, indent=2) if role else "未设置默认角色")
            return 0
        elif args.command == "verify":
            return _cmd_verify(args)
        elif args.command == "run":
            return _cmd_run(args)
        elif args.command == "daily-status":
            return _cmd_daily_status(args)
        elif args.command == "chronicle-partners":
            return _cmd_chronicle_partners(args, settings)
        elif args.command == "records":
            return _cmd_records(args)
        elif args.command == "records-clear":
            removed = clear_records(args.account)
            target = f"账号 #{args.account} " if args.account else ""
            print(f"已清理 {target}运行记录：{removed} 条")
        elif args.command == "ui":
            from app.ui.app import run as run_ui

            run_ui(host=args.host, port=args.port, show=args.show)
        elif args.command == "desktop":
            from app.desktop.launcher import show_launcher

            # 与打包版双击行为一致：面板以后台子进程管理 Web UI，主线程不阻塞。
            show_launcher()
        elif args.command == "browser-kernel":
            return _cmd_browser_kernel(args)
        elif args.command == "data-status":
            return _cmd_data_status()
        elif args.command == "data-clean":
            return _cmd_data_clean(args)
        elif args.command == "data-migrate":
            return _cmd_data_migrate(args)
        elif args.command == "data-set-dir":
            return _cmd_data_set_dir(args)
        elif args.command == "schedule":
            return _cmd_schedule(args)
        elif args.command == "doctor":
            return _cmd_doctor(settings)
        return 0
    except KeyboardInterrupt:
        # uvicorn/uvloop 下 Ctrl+C 会以 KeyboardInterrupt 逃出 asyncio.run，
        # 不接住就会把 CancelledError 调用栈整段打到终端。
        print("\n已停止。", file=sys.stderr)
        return 130
    except (ValueError, RuntimeError, TimeoutError, RunnerError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
