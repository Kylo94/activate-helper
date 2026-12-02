"""本地 CLI 入口：账号、登录态、活动、执行与记录。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select

from app.accounts import (
    clear_credential,
    clear_qc_cookies,
    clear_records,
    delete_account,
    enabled_activity_codes,
    get_account,
    get_activity_extra,
    list_accounts,
    list_credentials,
    merge_qc_cookies,
    parse_cookie_string,
    set_activity_enabled,
    set_activity_extra,
    set_credential,
    upsert_account_with_cookies,
)
from app.activities.config_loader import ensure_definitions_dir
from app.activities.registry import all_activities, get_activity
from app.config import Settings, get_settings, validate_for_runtime
from app.core.logging import setup_logging
from app.db import create_session, ensure_schema, init_db
from app.models import RunRecord
from app.notify import NotifyItem, notify_summary
from app.runner import (
    RunnerError,
    check_account_session,
    preflight_session,
    run_activity_for_account,
)
from app.sessions import (
    collect_bbs_cookies,
    collect_cookies,
    collect_qc_cookies,
    collect_xinyue_tickets,
)
from app.sessions.app_cipher import normalize_app_cipher
from app.sessions.helper_link import parse_helper_share_url


def _bootstrap(settings: Settings) -> None:
    setup_logging(settings.log_level)
    validate_for_runtime(settings)
    init_db(settings.database_url, debug=settings.debug)
    ensure_schema()
    ensure_definitions_dir()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dnf-helper", description="DNF 蚊子腿助手（本地 CLI 版）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化本地数据库")

    qr = sub.add_parser("qr-login", help="打开本地浏览器扫码登录并保存登录态")
    qr.add_argument("--name", required=True, help="账号名")
    qr.add_argument("--timeout", type=float, default=300, help="等待扫码的秒数")

    qc = sub.add_parser("qc-login", help="打开道聚城页面补充 openid/access_token")
    qc.add_argument("--account", type=int, required=True, help="要更新的账号 id")
    qc.add_argument("--timeout", type=float, default=300, help="等待登录的秒数")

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

    helper_link = sub.add_parser(
        "helper-link-import", help="从助手分享链接导入 userId/token/roleId"
    )
    helper_link.add_argument("--account", type=int, required=True)
    helper_link.add_argument("--url", required=True, help="DNF 助手活动分享链接")

    bbs = sub.add_parser("bbs-login", help="浏览器登录 DNF 论坛并写入 bbs_cookie")
    bbs.add_argument("--account", type=int, required=True)
    bbs.add_argument("--timeout", type=float, default=300)

    xinyue = sub.add_parser(
        "xinyue-login", help="浏览器扫码心悦特权专区并写入心悦票据"
    )
    xinyue.add_argument("--account", type=int, required=True)
    xinyue.add_argument("--timeout", type=float, default=300)

    xyapp = sub.add_parser(
        "xyapp-import", help="导入心悦 app 抓包密文（自动整理十六进制）"
    )
    xyapp.add_argument("--account", type=int, required=True)
    xyapp.add_argument("--key", required=True, help="凭证名，如 xyapp_body_复活币")
    xyapp.add_argument("--body", required=True, help="抓包 body，0x## 或十六进制串")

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

    records = sub.add_parser("records", help="查看最近运行记录")
    records.add_argument("--limit", type=int, default=20)
    clear = sub.add_parser("records-clear", help="清理运行记录")
    clear.add_argument("--account", type=int, help="只清理指定账号；不填则清理全部")

    web = sub.add_parser("ui", help="启动 Web UI（浏览器访问，支持 Docker 部署）")
    web.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    web.add_argument("--port", type=int, default=8080, help="监听端口，默认 8080")
    web.add_argument("--show", action="store_true", help="启动后自动打开浏览器")

    # ---- 实验特性：活动热更新与链接转草稿 ----
    scaffold = sub.add_parser(
        "activity-scaffold", help="[实验] 从活动链接生成 JSON 草稿，供编辑器补全"
    )
    scaffold.add_argument("--url", required=True, help="活动页面链接")
    scaffold.add_argument(
        "--save", action="store_true", help="直接保存为本地定义（默认只打印草稿）"
    )
    scaffold.add_argument("--filename", help="保存文件名，如 auto_ide_123.json")

    hub_check = sub.add_parser("hub-check", help="[实验] 检查远端活动更新，列出差异")
    hub_check.add_argument("--manifest-url", help="覆盖 DNF_HUB_MANIFEST_URL")

    hub_apply = sub.add_parser("hub-apply", help="[实验] 应用远端活动更新（校验+备份+热重载）")
    hub_apply.add_argument("--manifest-url", help="覆盖 DNF_HUB_MANIFEST_URL")
    hub_apply.add_argument(
        "--yes", action="store_true", help="跳过交互确认（用于脚本/CI）"
    )
    hub_apply.add_argument("--dry-run", action="store_true", help="只列出将发生的变更")

    hub_publish = sub.add_parser("hub-publish", help="[实验] 把本地定义发布到 GitHub 仓库")
    hub_publish.add_argument("--repo", help="覆盖 DNF_HUB_REPO，形如 owner/repo")
    hub_publish.add_argument("--branch", help="覆盖 DNF_HUB_BRANCH")
    hub_publish.add_argument("--path", dest="hub_path", help="覆盖 DNF_HUB_PATH")
    return parser


def _cmd_accounts() -> int:
    rows = list_accounts()
    if not rows:
        print("暂无账号。请使用 qr-login 或 import-cookie 添加。")
        return 0
    for account in rows:
        print(f"#{account.id}\t{account.name}\t{account.uin}\t{account.platform}")
    return 0


def _cmd_activities() -> int:
    for cls in all_activities():
        if cls.is_available():
            print(f"{cls.code}\t{cls.name}\t可用")
        else:
            print(f"{cls.code}\t{cls.name}\t不可用：{cls.unavailable_reason}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    account_ids = [account.id for account in list_accounts()] if args.all else [args.account]
    if not account_ids:
        print("暂无账号，请先导入登录态。")
        return 0

    settings = get_settings()
    executed = 0
    notifications: list[NotifyItem] = []
    names = {a.id: a.name for a in list_accounts()}
    for account_id in account_ids:
        codes = [args.activity] if args.activity else enabled_activity_codes(account_id)
        if not codes:
            print(f"账号 #{account_id} 没有启用活动，请使用 activity-enable 添加。")
            continue
        # 每个账号只探测一次登录态，失效则跳过全部活动并给出明确提示
        reason = preflight_session(account_id=account_id, settings=settings)
        if reason:
            print(f"账号 #{account_id} 跳过全部活动：{reason}")
            notifications.append(
                NotifyItem(names.get(account_id, f"#{account_id}"), "全部活动", "blocked", reason)
            )
            continue
        for code in codes:
            record = run_activity_for_account(
                account_id=account_id, activity_code=code, settings=get_settings()
            )
            executed += 1
            detail = f"｜{record.message}" if record.message else ""
            print(f"#{record.id}\t{code}\t{record.status}{detail}")
            notifications.append(
                NotifyItem(
                    names.get(account_id, f"#{account_id}"),
                    code,
                    record.status,
                    record.message or "",
                )
            )
    if executed == 0:
        print("没有执行任何活动。")
    if notify_summary(settings, notifications):
        print("已推送执行汇总到 Webhook。")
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


def _scaffold_settings(settings: Settings) -> tuple[Any, Any]:
    """给脚手架模块提供真实网络 fetch（延迟导入，避免无网络时影响其它命令）。"""
    from app.hub_github import fetch_json, fetch_text

    return (
        lambda url: fetch_json(url, token=settings.hub_token),
        lambda url: fetch_text(url, token=settings.hub_token),
    )


def _cmd_activity_scaffold(args: argparse.Namespace, settings: Settings) -> int:
    from app.activities import definition_store as store
    from app.activities.scaffold import scaffold_from_url

    fetch_json, fetch_text = _scaffold_settings(settings)
    result = scaffold_from_url(args.url, fetch_json=fetch_json, fetch_text=fetch_text)
    text = json.dumps(result.config, ensure_ascii=False, indent=2) + "\n"
    if not args.save:
        print(text)
        print()
        print(result.report())
        print("\n提示：加 --save 保存为本地定义后，在 UI 的活动配置页用表单模式补全。")
        return 0
    filename = args.filename or f"{result.config['code']}.json"
    error = store.validate_text(text, filename)
    if error:
        raise ValueError(f"生成的草稿未通过校验，无法保存：{error}")
    store.save_definition(filename, text, create=True)
    print(f"草稿已保存：{filename}")
    print(result.report())
    print("可在 UI 活动配置页选择该文件并用表单模式补全，保存后立即生效。")
    return 0


def _resolve_manifest_url(args: argparse.Namespace, settings: Settings) -> str:
    url = getattr(args, "manifest_url", "") or settings.hub_manifest_url
    if not url:
        raise ValueError(
            "未配置远端 manifest：请设置 DNF_HUB_MANIFEST_URL，"
            "或用 --manifest-url 指定 raw.githubusercontent.com 上的 manifest.json 地址"
        )
    return url


def _cmd_hub_check(args: argparse.Namespace, settings: Settings) -> int:
    from app.activities import definition_store as store
    from app.hub import LocalState, parse_manifest, plan_update
    from app.hub_github import fetch_text

    url = _resolve_manifest_url(args, settings)
    manifest = parse_manifest(fetch_text(url, token=settings.hub_token))
    directory = store.definitions_dir()
    plan = plan_update(manifest, directory, LocalState.load(directory))
    print(f"远端发布时间：{manifest.published_at or '未知'}")
    print(f"远端最低客户端版本：{manifest.min_client_version}")
    print(f"共 {len(plan)} 个活动定义，差异如下：\n")
    for item in plan:
        print(f"  {item.action:10} {item.filename:40} {item.detail}")
    return 0


def _cmd_hub_apply(args: argparse.Namespace, settings: Settings) -> int:
    from app.activities import definition_store as store
    from app.hub import LocalState, apply_update, parse_manifest, plan_update
    from app.hub_github import fetch_text

    url = _resolve_manifest_url(args, settings)
    manifest = parse_manifest(fetch_text(url, token=settings.hub_token))
    directory = store.definitions_dir()
    plan = [item for item in plan_update(manifest, directory, LocalState.load(directory))
            if item.action in ("add", "update")]
    if not plan:
        print("没有需要更新的活动定义。")
        return 0
    print("将应用以下变更：")
    for item in plan:
        print(f"  {item.action:8} {item.filename:40} {item.detail}")
    if not args.yes and not args.dry_run:
        try:
            answer = input("确认应用？[y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("已取消。")
            return 0
    def fetcher(target: str) -> str:
        return fetch_text(target, token=settings.hub_token)

    result = apply_update(
        url, manifest, plan, directory, fetcher, dry_run=args.dry_run
    )
    for line in result.applied:
        print(f"  ✅ {line}")
    for line in result.skipped:
        print(f"  ⏭ {line}")
    if result.reloaded:
        print(f"热重载完成，当前活动：{', '.join(result.reloaded)}")
    if result.backup_dir:
        print(f"被覆盖的旧文件已备份至：{result.backup_dir}")
    return 0


def _cmd_hub_publish(args: argparse.Namespace, settings: Settings) -> int:
    from app.activities import definition_store
    from app.core.constants import APP_VERSION
    from app.hub import publish_definitions
    from app.hub_github import fetch_json, put_json

    repo = args.repo or settings.hub_repo
    if not repo or "/" not in repo:
        raise ValueError("请设置 DNF_HUB_REPO（形如 owner/repo）或用 --repo 指定")
    owner, name = repo.split("/", 1)
    directory = definition_store.definitions_dir()
    changed = publish_definitions(
        directory,
        owner=owner,
        repo=name,
        branch=args.branch or settings.hub_branch,
        path=args.hub_path or settings.hub_path,
        token=settings.hub_token,
        fetch_json=lambda url: fetch_json(url, token=settings.hub_token),
        put_json=lambda url, body: put_json(url, body, token=settings.hub_token),
        min_client_version=settings.hub_min_client_version or APP_VERSION,
    )
    print(f"已发布 {len(changed)} 个文件到 {repo}：")
    for filename in changed:
        print(f"  {filename}")
    print("客户端执行 hub-apply 即可拉取（若客户端版本低于闸门版本会被拒绝并提示升级）。")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    try:
        _bootstrap(settings)

        if args.command == "init":
            print(f"本地数据库已就绪：{settings.database_url}")
        elif args.command == "qr-login":
            cookies = collect_cookies(timeout=args.timeout)
            uin = cookies.get("uin") or cookies.get("p_uin", "")
            if not uin:
                raise RuntimeError("扫码完成但未获取到 uin，请改用 import-cookie")
            account_id = upsert_account_with_cookies(
                name=args.name, uin=uin, cookies=cookies, settings=settings
            )
            print(f"账号「{args.name}」已保存（#{account_id}）")
        elif args.command == "qc-login":
            cookies = collect_qc_cookies(timeout=args.timeout)
            merge_qc_cookies(args.account, cookies, settings)
            print(f"账号 #{args.account} 的 QC 登录态已更新")
        elif args.command == "qc-import":
            cookies = parse_cookie_string(args.cookie)
            merge_qc_cookies(args.account, cookies, settings)
            print(f"账号 #{args.account} 的 QC 登录态已更新")
        elif args.command == "qc-clear":
            clear_qc_cookies(args.account, settings)
            print(f"账号 #{args.account} 的 QC 登录态已清除")
        elif args.command == "import-cookie":
            cookies = parse_cookie_string(args.cookie)
            uin = args.uin or cookies.get("uin") or cookies.get("p_uin", "")
            if not uin:
                raise ValueError("cookie 中未找到 uin，请用 --uin 指定")
            account_id = upsert_account_with_cookies(
                name=args.name, uin=uin, cookies=cookies, settings=settings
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
        elif args.command == "bbs-login":
            cookie = collect_bbs_cookies(timeout=args.timeout)
            set_credential(args.account, "bbs_cookie", cookie, settings)
            print(f"账号 #{args.account} 的 bbs_cookie 已保存")
        elif args.command == "xinyue-login":
            account = get_account(args.account)
            if account is None:
                raise ValueError(f"账号 #{args.account} 不存在")
            tickets = collect_xinyue_tickets(
                timeout=args.timeout, expected_uin=account.uin
            )
            for key, value in tickets.items():
                set_credential(args.account, key, value, settings)
            print(f"账号 #{args.account} 的心悦票据已保存")
        elif args.command == "xyapp-import":
            if not args.key.startswith("xyapp_body_"):
                raise ValueError("凭证名必须以 xyapp_body_ 开头")
            value = normalize_app_cipher(args.body)
            set_credential(args.account, args.key, value, settings)
            print(
                f"账号 #{args.account} 的 {args.key} 已保存"
                f"（{len(value) // 2} 字节）"
            )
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
        elif args.command == "verify":
            return _cmd_verify(args)
        elif args.command == "run":
            return _cmd_run(args)
        elif args.command == "records":
            return _cmd_records(args)
        elif args.command == "records-clear":
            removed = clear_records(args.account)
            target = f"账号 #{args.account} " if args.account else ""
            print(f"已清理 {target}运行记录：{removed} 条")
        elif args.command == "ui":
            from app.ui.app import run as run_ui

            print(f"Web UI 已启动：http://{args.host}:{args.port}")
            run_ui(host=args.host, port=args.port, show=args.show)
        elif args.command == "activity-scaffold":
            return _cmd_activity_scaffold(args, settings)
        elif args.command == "hub-check":
            return _cmd_hub_check(args, settings)
        elif args.command == "hub-apply":
            return _cmd_hub_apply(args, settings)
        elif args.command == "hub-publish":
            return _cmd_hub_publish(args, settings)
        return 0
    except (ValueError, RuntimeError, TimeoutError, RunnerError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
