"""UI 服务层：封装现有业务逻辑，供页面调用。

设计原则：
- 不重复实现任何业务规则，全部复用 accounts/runner/sessions/registry。
- 所有耗时操作（执行活动、扫码等待）返回可直接跑在后台线程的函数，
  页面层用 NiceGUI 的 ``run.io_bound`` 调度，避免阻塞事件循环。
- 二维码登录用独立会话对象，跨线程安全地取图与轮询 cookie。
"""

from __future__ import annotations

import datetime
import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.accounts import (
    clear_credential,
    clear_qc_cookies,
    clear_records,
    create_account,
    enabled_activity_codes,
    get_account,
    list_accounts,
    list_credentials,
    load_session_cookies,
    merge_qc_cookies,
    parse_cookie_string,
    save_cookies_for_account,
    set_activity_enabled,
    set_credential,
    upsert_account_with_cookies,
)
from app.activities.config_loader import ensure_definitions_dir, load_activity_configs
from app.activities.ide import IdeClient
from app.activities.registry import all_activities
from app.config import Settings, get_settings, validate_for_runtime
from app.core.timeutil import format_local, now_in_tz, resolve_tz
from app.db import create_session, ensure_schema, init_db
from app.models import RunRecord
from app.notify import NotifyItem, notify_summary
from app.runner import (
    activity_session_requirements,
    build_activity_context,
    check_account_session,
    preflight_session,
    run_activity_for_account,
)
from app.services.role_binding import RoleBindingService
from app.session_verify import SessionCheckResult
from app.sessions import (
    collect_bbs_cookies,
    collect_by_password,
    collect_cookies,
    collect_qc_cookies,
    collect_xinyue_tickets,
    cookie_is_valid,
)
from app.sessions.bbs_silent_login import collect_bbs_cookie_via_skey
from app.sessions.credential_reuse import xinyue_from_djc
from app.sessions.helper_link import parse_helper_share_url
from app.sessions.login_cancel import LoginCancel
from app.ui import escort_team_service
from app.ui.escort_team_service import (
    EscortPartnerCandidate,
    EscortTeamCreateResult,
    EscortTeamStatus,
)

_LOGGER = logging.getLogger(__name__)

_STATUS_ICON = {
    "success": "✅",
    "failed": "❌",
    "running": "⏳",
    "blocked": "⚠️",  # 警告：登录态失效（预检未通过或执行中失效）
    "error": "⚠️",
    "stopped": "⏹",
}

_NAME_CACHE: dict[str, str] | None = None


def activity_name_map() -> dict[str, str]:
    """活动 code → 中文名映射（取注册表 ``Activity.name``，带进程内缓存）。"""
    global _NAME_CACHE
    if _NAME_CACHE is None:
        _NAME_CACHE = {cls.code: cls.name for cls in all_activities()}
    return _NAME_CACHE


def activity_name(code: str) -> str:
    """把活动 code 翻译成中文名；未知 code 原样返回。"""
    return activity_name_map().get(code, code)


def invalidate_activity_cache() -> None:
    """活动定义热重载后清掉中文名缓存，避免界面继续显示旧名称。"""
    global _NAME_CACHE
    _NAME_CACHE = None


def bootstrap(settings: Settings | None = None) -> Settings:
    """初始化 UI 运行环境（与 CLI _bootstrap 对齐）。"""
    settings = settings or get_settings()
    validate_for_runtime(settings)
    init_db(settings.database_url, debug=settings.debug)
    ensure_schema()
    ensure_definitions_dir()
    return settings


def mask(value: str) -> str:
    """凭证脱敏展示。"""
    if len(value) > 8:
        return f"{value[:4]}***{value[-2:]}"
    return "***" if value else ""


# ---- 登录渠道就绪度（顶部提示 / 账号页共用） ----

# 账号页「其他登录 / 导入方式」折叠区承载的渠道：仍计入渠道就绪度，但不占主卡片。
# 论坛/心悦多为派生渠道（主态/道聚城登录后自动补齐），无需常驻主登录区，收进「其他」。
OTHER_CHANNEL_KEYS = frozenset({"start", "bbs", "xinyue"})
# COLG 活动汇总帖需要独立论坛 Cookie，与 DNF 论坛 bbs_cookie 不要混用。
COLG_COOKIE_KEY = "colg_cookie"


def is_primary_channel(key: str) -> bool:
    """是否显示在账号页「登录渠道」主卡片（START/论坛/心悦归「其他」区）。"""
    return key not in OTHER_CHANNEL_KEYS


# 渠道 → 需要的凭证键（全部非空才算就绪）。
# 顺序即新手上手优先级：道聚城、助手（必扫）在前，QQ 主态只剩少数活动需要；
# 论坛与心悦为派生渠道（随主态/道聚城登录自动补齐），后置。
LOGIN_CHANNELS: dict[str, tuple[str, ...]] = {
    "djc": ("openid", "access_token"),
    "helper": ("helper_userId", "helper_token", "helper_roleId"),
    "qq": ("uin", "skey"),
    "bbs": ("bbs_cookie",),
    "xinyue": ("xy_openid", "xy_token"),
    "start": ("start_token",),
}
CHANNEL_LABELS = {
    "qq": "QQ 主态",
    "djc": "道聚城",
    "bbs": "DNF 论坛",
    "xinyue": "心悦",
    "helper": "助手凭证",
    "start": "START 云游戏",
}
# 每个渠道的用途说明：新手据此判断该扫哪个码，而不是面对一列抽象凭证名。
CHANNEL_PURPOSES = {
    "djc": "必扫：聚豆签到、角色查询/绑定都依赖它；心悦凭证随此登录自动补齐",
    "helper": "必扫（跑编年史时）：编年史、栏目订阅等助手活动必需，同时保存续期票据",
    "qq": "可选：只有小酱油周礼包必须 QQ 主态，其他活动都能改用道聚城态/助手态，失效不影响领取",
    "bbs": "派生：QQ 主态登录后自动补齐，一般无需手动扫",
    "xinyue": "派生：道聚城登录后自动补齐，一般无需手动扫",
    "start": "按需：仅 START 云游戏活动用，点「QQ 官方登录」扫码获取",
}
# 需要手动扫码的主渠道（界面主卡片按此顺序展示），论坛/心悦为派生渠道不计入。
PRIMARY_QR_CHANNELS = ("djc", "helper", "qq")
# 渠道行右侧直接显示可执行动作，避免只放「…」图标让人以为没有登录入口。
CHANNEL_ACTION_LABELS = {
    "qq": "QQ 官方登录",
    "djc": "QQ 官方登录",
    "bbs": "浏览器登录",
    "xinyue": "浏览器登录",
    "helper": "QQ 官方登录",
    "start": "QQ 官方登录",
}
CHANNEL_ACTION_ICONS = {
    "qq": "qr_code_2",
    "djc": "qr_code_2",
    "bbs": "language",
    "xinyue": "language",
    "helper": "qr_code_2",
    "start": "qr_code_2",
}
# 三个主渠道各有两个登录入口：官方纯 HTTP 扫码，以及备用网页/回填登录。
PRIMARY_CHANNEL_ACTIONS: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    # 同类入口全站同一图标：QQ 官方登录=qr_code_2；浏览器登录=language；
    # 扫码回填=qr_code_scanner。避免同名动作出现两种图标。
    "qq": (("QQ 官方登录", "qr_code_2"), ("浏览器登录", "language")),
    "djc": (("QQ 官方登录", "qr_code_2"), ("浏览器登录", "language")),
    "helper": (("QQ 官方登录", "qr_code_2"), ("扫码回填登录", "qr_code_scanner")),
}
# 助手凭证两种登录方式对手机端的影响说明。
HELPER_LOGIN_NOTE = "QQ 官方登录会挤掉手机的应用，扫码回填的不会挤掉手机"


def channel_action(key: str) -> tuple[str, str]:
    """渠道对应的显式操作按钮文案与图标。"""
    return CHANNEL_ACTION_LABELS.get(key, "配置"), CHANNEL_ACTION_ICONS.get(key, "settings")


def channel_purpose(key: str) -> str:
    """渠道用途说明（新手据此判断该扫哪个码）。"""
    return CHANNEL_PURPOSES.get(key, "")


@dataclass
class ChannelStatus:
    key: str
    label: str
    ready: bool
    missing: list[str]


def channel_statuses(account_id: int, settings: Settings) -> list[ChannelStatus]:
    """按渠道汇总账号登录态是否就绪（只读，不访问网络）。

    QQ 主态的 uin/skey 存在 LoginSession/账号表，其余在扩展凭证里；
    这里统一从合并后的凭证视图读取，缺失键名写入 ``missing`` 供界面提示。
    """
    from app.accounts import get_account, load_credentials_for_run, load_session_cookies

    creds = load_session_cookies(account_id, settings)  # uin/skey/openid/access_token
    creds.update(load_credentials_for_run(account_id, settings))  # bbs/xy/helper
    account = get_account(account_id)
    if account is not None and account.uin:
        creds.setdefault("uin", account.uin)
    result: list[ChannelStatus] = []
    for key, required in LOGIN_CHANNELS.items():
        missing = [name for name in required if not creds.get(name)]
        result.append(ChannelStatus(key, CHANNEL_LABELS[key], not missing, missing))
    return result


# ---- 活动看板数据 ----


@dataclass
class BoundRoleView:
    """账号在道聚城绑定的 DNF 角色展示信息。"""

    found: bool
    text: str
    details: list[str] = field(default_factory=list)


def query_bound_dnf_role(account_id: int, settings: Settings) -> BoundRoleView:
    """查询账号在道聚城绑定的 DNF 角色（只读，复用 RoleBindingService）。

    供 UI 用 ``run.io_bound`` 在后台线程调用；函数内自行管理 db/HttpClient 生命周期。
    """
    details: list[str] = []
    db = create_session()
    try:
        ctx = build_activity_context(db, account_id, settings)
    except Exception as exc:  # noqa: BLE001  账号无登录态/解密失败等均转为可读文案
        return BoundRoleView(False, f"无法查询：{exc}", [str(exc)])
    finally:
        db.close()

    try:
        probe = IdeClient(
            http=ctx.http,
            activity_id="",
            act_url="",
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "role-query",
            details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role(details)
        if role is None:
            return BoundRoleView(False, "道聚城未绑定 DNF 角色", details)
        text = f"{role.service_name}-{role.role_name}（{role.role_id}）"
        return BoundRoleView(True, text, details)
    except Exception as exc:  # noqa: BLE001  网络/解析异常转为可读文案
        return BoundRoleView(False, f"查询失败：{exc}", details + [str(exc)])
    finally:
        ctx.http.close()


# ---- 活动看板数据 ----


# 活动设置页的三组划分：组内互斥，按此顺序展示。
# 每组带默认展开状态：脚本活动默认展开，固定活动与禁用活动默认折叠；
# 工作台齿轮跳转会强制展开目标活动所在组。
# - script：definitions/*.json 定义，可编辑、校验与单步调试；
# - builtin：Python 适配器实现，无 JSON 定义可编辑；
# - disabled：已手动禁用 / 官方下线 / 窗口结束，统一收纳。
SETTING_GROUPS = (
    ("script", "📝 脚本活动", "definitions/*.json 定义，可编辑、校验与单步调试", True),
    ("builtin", "🔒 不可修改（固定活动）", "Python 适配器实现，无 JSON 定义可编辑", False),
    ("disabled", "📦 已禁用 / 不可用", "已禁用或当前不可用，脚本活动可在此重新启用", False),
)


@dataclass(frozen=True)
class OwnSettingSpec:
    """活动专属设置的元信息：决定工作台是否显示「设置」按钮。

    这是「该活动有专属设置弹窗」这一特征的**单一数据源**：新活动只要有自己的
    设置弹窗，就往 ACTIVITY_OWN_SETTINGS 里加一项，工作台按钮与活动设置页详情
    会自动同步，无需在多个页面各写一遍 ``if code == ...``。
    """

    label: str  # 按钮文案，如「编年史设置」
    description: str  # 设置页详情区的说明文案
    hint: str = ""  # 工作台「设置」按钮的悬浮提示


# 活动专属设置静态注册表（仅保留交互复杂的活动）：key 是 activity code，value 是展示文案。
# 普通活动不要往这里加——直接在活动声明（JSON 的 settings_schema / Python 插件的类属性）里
# 写 settings_schema / settings_meta，客户端会按 schema 自动渲染通用设置弹窗
# （见 ui/activity_settings_dialog.py），改设置项只发活动包、无需发客户端版本。
# 静态表里的活动仍走各自的自定义弹窗，判定「有没有设置」统一走
# activity_settings_spec（静态优先 + schema 兜底）。
ACTIVITY_OWN_SETTINGS: dict[str, OwnSettingSpec] = {
    "xinyue_escort": OwnSettingSpec(
        label="心悦战场设置",
        description="运镖/抽奖无需抓包密文；支持本地固定队与手动队伍 ID。",
        hint="查看队伍状态、绑定本地队友或填写队伍 ID",
    ),
}


def activity_settings_spec(code: str) -> OwnSettingSpec | None:
    """活动的设置入口文案：静态专属设置优先，其次由活动插件声明的 schema 动态生成。

    新活动（尤其服务端下发插件）只要在活动类上声明 ``settings_schema``，
    就自动拥有「设置」入口与通用设置弹窗，无需发客户端版本。
    """
    spec = ACTIVITY_OWN_SETTINGS.get(code)
    if spec is not None:
        return spec
    from app.ui.activity_settings_dialog import meta_for_code, schema_for_code

    if not schema_for_code(code):
        return None
    meta = meta_for_code(code)
    return OwnSettingSpec(
        label=meta["label"], description=meta["description"], hint=meta["hint"]
    )


def own_setting_label(code: str, default: str = "设置") -> str:
    """设置入口的按钮/提示文案；无设置时返回默认值。"""
    spec = activity_settings_spec(code)
    return spec.label if spec is not None else default


def has_own_settings(code: str) -> bool:
    """该活动是否有专属设置弹窗（工作台「设置」按钮的唯一判定依据）。"""
    return activity_settings_spec(code) is not None


@dataclass
class ActivitySettingItem:
    """活动设置页列表项：JSON 脚本活动与 Python 固定活动统一展示。"""

    code: str
    name: str
    description: str
    engine: str
    # script = definitions/*.json；remote = 服务端下发的 JSON；builtin = Python 适配器
    source: str
    filename: str  # 脚本活动对应定义文件名；服务端下发与固定活动为空
    available: bool
    unavailable_reason: str
    archived: bool
    error: str = ""
    # 服务端下发 JSON 的只读配置，供单步调试使用（不可在本地编辑保存）
    debug_config: dict[str, Any] = field(default_factory=dict)

    @property
    def group(self) -> str:
        """互斥分组：归档优先，其次不可修改（固定 + 服务端下发），最后脚本活动。"""
        if self.archived:
            return "disabled"
        if self.source in ("builtin", "remote"):
            return "builtin"
        return "script"


def activity_setting_items() -> list[ActivitySettingItem]:
    """全部活动（含服务端下发与 Python 固定活动），供设置页列表与齿轮跳转定位。"""
    from app.activities import definition_store as store

    configs = {c["code"]: c for c in load_activity_configs()}
    defs = {d.code: d for d in store.list_definitions()}
    items: list[ActivitySettingItem] = []
    for cls in all_activities():
        code = cls.code
        config = configs.get(code, {})
        definition = defs.get(code)
        available = cls.is_available()
        if definition is not None:
            reason = definition.unavailable_reason or cls.unavailable_reason
            items.append(
                ActivitySettingItem(
                    code=code,
                    name=definition.name or cls.name,
                    description=definition.description or cls.description,
                    engine=definition.engine or config.get("engine", "python"),
                    source="script",
                    filename=definition.filename,
                    available=available,
                    unavailable_reason=reason,
                    archived=definition.disabled or bool(reason) or not available,
                    error=definition.error,
                )
            )
            continue

        # 服务端下发的配置驱动活动：能走到这里说明不在 definitions/ 目录，
        # 而 cls.config 带 steps 即配置驱动（内置 Python 适配器没有 config）。
        # 这类活动只读（本地保存会破坏缓存 hash），但可单步调试，故单列 remote。
        cls_config = getattr(cls, "config", None)
        remote_config = (
            dict(cls_config)
            if isinstance(cls_config, dict) and cls_config.get("steps")
            else {}
        )
        cfg = remote_config or config
        reason = str(cfg.get("unavailable_reason") or "") or cls.unavailable_reason
        items.append(
            ActivitySettingItem(
                code=code,
                name=str(cfg.get("name") or cls.name),
                description=str(cfg.get("description") or cls.description),
                engine=str(cfg.get("engine") or "python"),
                source="remote" if remote_config else "builtin",
                filename="",
                available=available,
                unavailable_reason=reason,
                archived=cfg.get("disabled") is True or bool(reason) or not available,
                debug_config=dict(remote_config) if remote_config else {},
            )
        )
    return items


def group_setting_items(
    items: list[ActivitySettingItem],
) -> list[tuple[str, str, str, bool, list[ActivitySettingItem]]]:
    """按 SETTING_GROUPS 顺序分组，返回每组的默认展开状态。空组也会被返回。"""
    return [
        (key, label, hint, default_open, [i for i in items if i.group == key])
        for key, label, hint, default_open in SETTING_GROUPS
    ]


# 服务端下发的旧活动包尚未声明 manual_required 时按 code 兜底：
# 只有「核心领取必须用户先动手」的活动才打「需手动」标签（短信绑定/预约、网吧行为）。
# manual_notes 里的设置说明、凭证要求等只是补充说明，不再据此打标签。
_MANUAL_REQUIRED_CODES = frozenset(
    {
        "dnf_bind_phone",  # 手机绑定需游戏内短信验证
        "kazan_milestone",  # 预约需手机号 + 短信验证码
        "dnf_netbar_privilege",  # 网吧/游戏内行为需真人先完成
    }
)


def activity_requires_manual(code: str, cls: type | None = None) -> bool:
    """活动是否需要在卡片上标注「需手动」（显式声明优先，旧活动包按兜底表）。"""
    if cls is not None and bool(getattr(cls, "manual_required", False)):
        return True
    return code in _MANUAL_REQUIRED_CODES


# 卡片登录态标签：用用户熟悉的简称（QQ主态 / 助手态 / 道聚城态等），不直接暴露 skey/QC 等内部代号。
SESSION_STATE_LABELS = {
    "skey": "QQ主态",
    "qc": "道聚城态",
    "helper": "助手态",
    "xinyue": "心悦态",
    "bbs": "论坛登录态",
    "start": "START登录态",
    "colg": "COLG登录态",
}


def activity_session_badge(
    code: str, cls: type | None = None
) -> tuple[str, str, bool]:
    """活动卡片上的登录态标签：(文案, 悬浮说明, 是否必须 QQ 主态)。

    标签按 ``activity_session_requirements`` 与实际声明的凭证/角色依赖推导，
    统一使用中文登录态简称（QQ主态 / 助手态 / 道聚城态 / 心悦态 / 论坛登录态等）：
    - 必须 QQ 主态（如小酱油周礼包）→ 标「必须QQ主态」，橙色醒目提示；
    - QQ 主态可降级道聚城态 → 标「QQ主态/道聚城态」；
    - 单道聚城态 / 助手态+道聚城态 / 心悦态+道聚城态 / 论坛登录态 / START登录态 / COLG登录态。
    """
    if cls is None:
        try:
            from app.activities.registry import get_activity

            cls = type(get_activity(code))
        except ValueError:
            cls = None
    try:
        requirements = (
            activity_session_requirements(code, cls)
            if cls is not None
            else ("skey",)
        )
    except Exception:  # noqa: BLE001  与 runner 同口径兜底
        requirements = ("skey",)
    config = getattr(cls, "config", None) if cls is not None else None
    config = config if isinstance(config, dict) else {}
    credentials = [str(key) for key in (config.get("required_credentials") or [])]
    hard_role = bool(config.get("role_binding") or config.get("require_role"))

    must_skey = False
    skey_or_qc = False
    has_qc = False
    has_helper = False
    has_colg = False
    has_bbs = "bbs_cookie" in credentials
    has_start = "start_token" in credentials
    has_xinyue = any(k in credentials for k in ("xy_openid", "xy_token", "xy_ticket"))
    for item in requirements:
        options = {str(part).strip() for part in str(item).split("|") if str(part).strip()}
        if options == {"skey"}:
            must_skey = True
        elif "skey" in options and "qc" in options:
            skey_or_qc = True
        elif "qc" in options:
            has_qc = True
        elif "helper" in options:
            has_helper = True
        elif "colg" in options:
            has_colg = True
        elif "bbs" in options:
            has_bbs = True
        elif "start" in options:
            has_start = True
        elif "xinyue" in options:
            has_xinyue = True
    if any(key.startswith("helper_") for key in credentials):
        has_helper = True
    if hard_role:
        has_qc = True
    role_note = "；角色查询还需道聚城态" if hard_role else ""

    if must_skey:
        return (
            "必须QQ主态",
            "只支持 QQ 主态（完整 QQ Cookie，含 p_skey 等），失效时无法领取" + role_note,
            True,
        )

    parts: list[str] = []
    tips: list[str] = []
    if skey_or_qc:
        parts.append("QQ主态/道聚城态")
        tips.append("优先用 QQ 主态，未登录或失效时自动改用道聚城态")
    if has_xinyue:
        parts.append("心悦态")
        tips.append("心悦态（道聚城登录后自动补齐）")
    if has_helper:
        parts.append("助手态")
        tips.append("助手态（DNF 助手扫码登录）")
    if has_colg:
        parts.append("COLG登录态")
        tips.append("COLG 论坛登录态（独立 Cookie）")
    if has_bbs:
        parts.append("论坛登录态")
        tips.append("DNF 论坛登录态（独立 Cookie）")
    if has_start:
        parts.append("START登录态")
        tips.append("START 云游戏登录态（start_token）")
    if has_qc and not skey_or_qc:
        parts.append("道聚城态")
        tips.append("道聚城态（道聚城扫码登录）")
    if not parts:
        return ("独立凭证", "使用账号页配置的独立凭证或活动专用 Token", False)
    label = "+".join(parts)
    tooltip = "需要" + "、".join(tips) + role_note
    return (label, tooltip, False)


@dataclass
class ActivityCard:
    code: str
    name: str
    engine: str
    available: bool
    unavailable_reason: str
    description: str
    homepage: str  # 原活动官网页面 URL，空表示无独立活动页
    window_status: str
    enabled: bool
    last_status: str
    last_message: str
    last_time: str
    archived: bool = False  # 到期/不可用/手动禁用 → 归入看板下方折叠区
    one_time: bool = False  # 历史元数据：不再在卡片上打「一次完成」标签
    manual_notes: str = ""  # 补充说明与手动前提（详情弹窗展示）
    requires_manual: bool = False  # 是否在卡片上标注「需手动」
    tier: str = "free"  # paid=服务端下发的收费活动，卡片标注「PRO」
    has_settings: bool = False  # 有设置入口（静态专属设置或活动插件声明的 settings_schema）
    session_label: str = ""  # 登录态标签（中文简称，如 QQ主态/道聚城态、必须QQ主态）
    session_tooltip: str = ""  # 登录态标签的悬浮说明
    session_critical: bool = False  # 必须 QQ 主态（橙色醒目提醒）
    run_summary: str = ""  # 多账号聚合时的结果统计（如「成功 3 · 失败 1」），单账号为空


def _window_status(code: str, settings: Settings) -> str:
    """判断活动当前是否在时间窗内。

    优先读 Python 适配器的 ``start_time/end_time``（从官方页面提取），
    再回退 JSON 配置的 ``time_windows``；两者都没有才是长期有效。
    """
    from app.activities.registry import get_activity

    try:
        cls = type(get_activity(code))
    except ValueError:
        cls = None
    if cls is not None and (cls.start_time or cls.end_time):
        status = cls.window_status(settings.timezone)
        if status == "开放中" and cls.end_time:
            end = datetime.datetime.fromisoformat(cls.end_time)
            return f"开放中（至 {end.strftime('%Y-%m-%d')}）"
        return status
    config = _config_by_code().get(code)
    if config is None:
        return "长期有效"
    windows = config.get("time_windows")
    if not windows:
        return "长期有效"
    tz = resolve_tz(settings.timezone)
    now = now_in_tz(tz)
    for w in windows:
        start = datetime.datetime.fromisoformat(w["start"]).replace(tzinfo=tz)
        end = datetime.datetime.fromisoformat(w["end"]).replace(tzinfo=tz)
        if start <= now <= end:
            return f"开放中（至 {end.strftime('%Y-%m-%d')}）"
    return "窗口外"


def _config_by_code() -> dict[str, dict[str, Any]]:
    return {c["code"]: c for c in load_activity_configs()}


def _is_archived(
    config: dict[str, Any], available: bool, settings: Settings, code: str = ""
) -> bool:
    """活动是否应归入看板折叠区：手动禁用 / 标记不可用 / 时间窗已全部结束。

    ``code`` 必须显式传入：收费活动不在 definitions/*.json 里，config 可能为空，
    之前从 config 取 code 导致已过期的收费活动永远不归档。
    """
    if not available or config.get("disabled") is True or config.get("unavailable_reason"):
        return True
    from app.activities.registry import get_activity

    try:
        cls = type(get_activity(code or str(config.get("code", ""))))
    except (ValueError, KeyError):
        cls = None
    if cls is not None and (cls.start_time or cls.end_time):
        return cls.window_status(settings.timezone) == "已结束"
    windows = config.get("time_windows")
    if not windows:
        return False
    tz = resolve_tz(settings.timezone)
    now = now_in_tz(tz)
    ends = [
        datetime.datetime.fromisoformat(w["end"]).replace(tzinfo=tz)
        for w in windows
        if w.get("end")
    ]
    return bool(ends) and all(end < now for end in ends)


def _last_record(account_id: int, code: str, settings: Settings) -> RunRecord | None:
    return _last_records([account_id], settings).get((account_id, code))


def _last_records(
    account_ids: list[int], settings: Settings
) -> dict[tuple[int, str], RunRecord]:
    """一次 SQL 批量取每个 (账号, 活动) 的最新运行记录，消除账号数 × 活动数的 N+1 查询。

    用子查询按 (game_account_id, activity_code) 取 max(id)，再回表一次取完整行；
    返回 detached 对象，调用方只读已加载字段（status/message/finished_at）。
    """
    if not account_ids:
        return {}
    from sqlalchemy import func

    with create_session() as db:
        latest_ids = db.execute(
            select(
                RunRecord.game_account_id,
                RunRecord.activity_code,
                func.max(RunRecord.id).label("max_id"),
            )
            .where(RunRecord.game_account_id.in_(account_ids))
            .group_by(RunRecord.game_account_id, RunRecord.activity_code)
        ).all()
        ids = [int(row.max_id) for row in latest_ids if row.max_id is not None]
        if not ids:
            return {}
        rows = db.execute(select(RunRecord).where(RunRecord.id.in_(ids))).scalars().all()
        return {(row.game_account_id, row.activity_code): row for row in rows}


def activity_cards(
    account_id: int | None,
    settings: Settings,
    *,
    last_records: dict[tuple[int, str], RunRecord] | None = None,
) -> list[ActivityCard]:
    """组装看板数据；account_id 为空时启用状态按未启用处理。"""
    configs = {c["code"]: c for c in load_activity_configs()}
    enabled = set(enabled_activity_codes(account_id)) if account_id else set()
    cards: list[ActivityCard] = []
    for cls in all_activities():
        code = cls.code
        config = configs.get(code, {})
        last = (
            (last_records.get((account_id, code)) if last_records else None)
            if account_id
            else None
        )
        session_label, session_tip, session_critical = activity_session_badge(code, cls)
        cards.append(
            ActivityCard(
                code=code,
                name=cls.name,
                engine=config.get("engine", "python"),
                available=cls.is_available(),
                unavailable_reason=cls.unavailable_reason,
                description=cls.description,
                # Python 活动读 homepage 类属性；JSON 活动回退配置顶层 url（活动主页）
                homepage=cls.homepage or str(config.get("url") or ""),
                window_status=_window_status(code, settings),
                enabled=code in enabled,
                last_status=last.status if last else "",
                last_message=(last.message or "") if last else "",
                last_time=format_local(last.finished_at, settings.timezone) if last else "",
                archived=_is_archived(config, cls.is_available(), settings, code=code),
                one_time=bool(getattr(cls, "one_time", False)),
                manual_notes=str(getattr(cls, "manual_notes", "") or ""),
                requires_manual=activity_requires_manual(code, cls),
                tier=str(getattr(cls, "tier", "free")),
                has_settings=has_own_settings(code),
                session_label=session_label,
                session_tooltip=session_tip,
                session_critical=session_critical,
            )
        )
    return cards


def activity_cards_merged(
    account_ids: list[int], settings: Settings
) -> list[ActivityCard]:
    """把多个账号的活动卡片按 code 聚合成一份共享清单（工作台用）。

    - 元数据（名称/说明/窗口/归档/tier）取第一个账号的口径——这些与账号无关；
    - ``enabled`` 取「任一账号启用」：一次勾选对所有运行账号生效；
    - 状态聚合为 ``last_status`` + ``run_summary``：全成功=success，有失败=failed，
      有登录态警告（blocked）优先于普通结果，其余有成功显示成功、全跳过显示跳过；
      明细金额不在卡片层展开。
    """
    if not account_ids:
        return []
    grouped: dict[str, list[ActivityCard]] = {}
    order: list[str] = []
    last_records = _last_records(account_ids, settings)
    for aid in account_ids:
        for card in activity_cards(aid, settings, last_records=last_records):
            if card.code not in grouped:
                grouped[card.code] = []
                order.append(card.code)
            grouped[card.code].append(card)

    merged: list[ActivityCard] = []
    for code in order:
        items = grouped[code]
        base = items[0]
        enabled = any(c.enabled for c in items)
        statuses = [c.last_status for c in items if c.last_status]
        if statuses and all(s == "success" for s in statuses):
            last_status = "success"
        elif any(s == "failed" for s in statuses):
            last_status = "failed"
        elif any(s == "blocked" for s in statuses):
            last_status = "blocked"
        elif any(s == "success" for s in statuses):
            last_status = "success"
        elif any(s == "skipped" for s in statuses):
            last_status = "skipped"
        elif statuses:
            last_status = statuses[0]
        else:
            last_status = ""
        ok = sum(1 for s in statuses if s == "success")
        skipped = sum(1 for s in statuses if s == "skipped")
        warned = sum(1 for s in statuses if s == "blocked")
        failed = sum(1 for s in statuses if s == "failed")
        parts = []
        if ok:
            parts.append(f"成功 {ok}")
        if skipped:
            parts.append(f"跳过 {skipped}")
        if warned:
            parts.append(f"警告 {warned}")
        if failed:
            parts.append(f"失败 {failed}")
        run_summary = " · ".join(parts) if len(items) > 1 else ""
        merged.append(
            ActivityCard(
                code=base.code,
                name=base.name,
                engine=base.engine,
                available=base.available,
                unavailable_reason=base.unavailable_reason,
                description=base.description,
                homepage=base.homepage,
                window_status=base.window_status,
                enabled=enabled,
                last_status=last_status,
                last_message=base.last_message,
                last_time=base.last_time,
                archived=base.archived,
                one_time=base.one_time,
                manual_notes=base.manual_notes,
                requires_manual=base.requires_manual,
                tier=base.tier,
                has_settings=base.has_settings,
                session_label=base.session_label,
                session_tooltip=base.session_tooltip,
                session_critical=base.session_critical,
                run_summary=run_summary,
            )
        )
    return merged


def set_enabled(account_id: int, code: str, enabled: bool) -> None:
    set_activity_enabled(account_id, code, enabled)


def sync_enabled_activities(codes: Collection[str]) -> None:
    """把工作台共享勾选同步到所有账号的启用活动表（CLI/定时任务同源）。"""
    from app.accounts import sync_enabled_activities as _sync_enabled

    _sync_enabled(codes)


# ---- 运行记录 ----


@dataclass
class RecordRow:
    id: int
    account: str
    account_id: int
    code: str
    name: str
    status: str
    icon: str
    category: str
    message: str
    started: str
    finished: str
    duration: str
    details: list[dict[str, str]] = field(default_factory=list)


def _parse_record_details(raw: str | None) -> list[dict[str, str]]:
    """解析运行记录里的步骤明细 JSON；旧记录/坏数据按空列表处理。"""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    steps: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        detail = str(item.get("detail") or "").strip()
        if not label and not detail:
            continue
        steps.append(
            {
                "label": label,
                "status": str(item.get("status") or ""),
                "detail": detail,
            }
        )
    return steps


def recent_records(
    settings: Settings, *, account_id: int | None = None, limit: int = 100
) -> list[RecordRow]:
    accounts = {a.id: a.name for a in list_accounts()}
    with create_session() as db:
        query = select(RunRecord).order_by(RunRecord.id.desc())
        if account_id:
            query = query.where(RunRecord.game_account_id == account_id)
        rows = list(db.execute(query.limit(limit)).scalars())
    result: list[RecordRow] = []
    for r in rows:
        duration = ""
        if r.started_at and r.finished_at:
            seconds = (r.finished_at - r.started_at).total_seconds()
            duration = f"{seconds:.1f}s"
        result.append(
            RecordRow(
                id=r.id,
                account=accounts.get(r.game_account_id, f"#{r.game_account_id}"),
                account_id=r.game_account_id,
                code=r.activity_code,
                name=activity_name(r.activity_code),
                status=r.status,
                icon=_STATUS_ICON.get(r.status, "❔"),
                category=r.category or "",
                message=r.message or "",
                started=format_local(r.started_at, settings.timezone),
                finished=format_local(r.finished_at, settings.timezone),
                duration=duration,
                details=_parse_record_details(r.details_json),
            )
        )
    return result


def clear_all_records(account_id: int | None = None) -> int:
    return clear_records(account_id)


# ---- 执行调度 ----


@dataclass
class RunEvent:
    account: str
    code: str
    icon: str
    status: str
    message: str
    elapsed: str
    name: str = ""  # 中文活动名；末尾加默认值，兼容按位置构造的调用方
    kind: str = "task"  # task / step / system
    task_id: str = ""  # 同一次「账号 × 活动」的唯一键，用于把步骤归到任务下
    step: str = ""  # 步骤名称
    step_status: str = ""  # running / success / skipped / failed


_STATUS_LOG_CLS = {
    "success": "ah-log-ok",
    "failed": "ah-log-fail",
    "error": "ah-log-fail",
    "blocked": "ah-log-warn",
    "stopped": "ah-log-warn",
    "running": "ah-log-info",
}


@dataclass(frozen=True)
class StepTally:
    """一次活动执行的步骤状态统计，供日志头部直观展示成功/失败/跳过。"""

    success: int = 0
    skipped: int = 0
    failed: int = 0

    @property
    def total(self) -> int:
        return self.success + self.skipped + self.failed

    def badge(self) -> str:
        """返回紧凑的三色统计文案，如「成功 3 · 跳过 2 · 失败 1」。"""
        return f"成功 {self.success} · 跳过 {self.skipped} · 失败 {self.failed}"


def tally_steps(steps: list[dict[str, Any]]) -> StepTally:
    """按步骤 status 统计终态数量；running/pending 不计入。

    只统计已落定的 success/skipped/failed，避免执行中把 running 算进成功。
    """
    success = skipped = failed = 0
    for step in steps:
        status = str(step.get("status", ""))
        if status == "success":
            success += 1
        elif status == "skipped":
            skipped += 1
        elif status == "failed":
            failed += 1
    return StepTally(success=success, skipped=skipped, failed=failed)


def head_display_status(status: str, tally: StepTally, *, settled: bool) -> tuple[str, str]:
    """决定日志头部的图标与文案色：整体成功/跳过但内部有失败时降级为警示态。

    返回 ``(icon, css_class)``。仅在任务已落定（非 running）、且整体 status
    本身是 success/skipped（原本显示绿色/跳过）但内部有失败步骤时才降级为
    ⚠️ + ah-log-warn，避免单项失败被整体成功掩盖。整体已是 failed 时保留
    原有红色 ❌，不弱化语义。
    """
    if settled and tally.failed and status in ("success", "skipped"):
        return "⚠️", "ah-log-warn"
    return _STATUS_ICON.get(status, "❔"), _STATUS_LOG_CLS.get(status, "")


# 账号级并发度：不同账号之间最多这么多线程并行；同一账号内始终串行。
# 取值 2 是稳健档——多号用户能明显提速，又不至于瞬时把请求打得太密。
ACCOUNT_CONCURRENCY = 2


def run_batch(
    tasks: list[tuple[int, str]],
    settings: Settings,
    on_event: Callable[[RunEvent], None],
    should_stop: Callable[[], bool] | None = None,
    max_workers: int = 1,
) -> None:
    """在后台线程里批量执行；任务开始、每个步骤与任务完成都通过 on_event 回报。

    并发模型：**不同账号之间并行，同一账号内活动串行**。原因是腾讯服务端按
    账号（uin/skey）维度限频，同账号并发领取只会自己打自己、触发风控；而不同
    账号是彼此独立的身份，并行不会互相牵连。

    - ``max_workers=1``（默认）退化为原来的纯串行，行为与历史版本完全一致；
    - ``max_workers>1`` 时按账号分组开线程池，每个账号一个 worker；
    - ``should_stop`` 跨线程读（调用方用 threading.Event），任一 worker 看到中止
      后只上报一次 stopped，其余 worker 会在各自活动结束后停下。

    on_event 回调由页面层负责跨线程投递到 UI（NiceGUI 需在事件循环线程更新控件）。
    """
    accounts = {a.id: a.name for a in list_accounts()}

    # 按账号分组，保持组内活动顺序（OrderedDict 保序，保证日志/汇总稳定）
    by_account: OrderedDict[int, list[str]] = OrderedDict()
    for account_id, code in tasks:
        by_account.setdefault(account_id, []).append(code)

    notifications: list[NotifyItem] = []
    notifications_lock = threading.Lock()
    # 每个账号只预检一次登录态；worker 按账号唯一，天然无需跨 worker 去重，
    # 但同一账号的 blocked 提示仍只上报一次（在账号 worker 内部保证）。
    stopped_reported = threading.Event()
    task_seq = 0
    seq_lock = threading.Lock()

    def next_task_key() -> str:
        nonlocal task_seq
        with seq_lock:
            task_seq += 1
            return str(task_seq)

    def run_account(account_id: int, codes: list[str]) -> None:
        account_name = accounts.get(account_id, f"#{account_id}")
        # 每个账号只探测一次登录态；随后按活动声明的 required_sessions 分别判定，
        # 避免 skey 失效连带拦截不依赖 skey 的活动（如道聚城签到、论坛签到）。
        session_result: SessionCheckResult | None = None
        try:
            session_result = check_account_session(
                account_id=account_id, settings=settings
            )
        except Exception as exc:  # noqa: BLE001  账号无登录态/解密失败按整体拦截
            reason = f"登录态检查失败：{exc}"
            on_event(
                RunEvent(
                    account_name,
                    "全部活动",
                    "⚠️",
                    "blocked",
                    reason,
                    "0.0s",
                    task_id=f"blocked:{account_id}",
                )
            )
            with notifications_lock:
                notifications.append(
                    NotifyItem(account_name, "全部活动", "blocked", reason)
                )
            return

        for code in codes:
            reason = preflight_session(
                account_id=account_id,
                settings=settings,
                activity_code=code,
                result=session_result,
            )
            if reason:
                on_event(
                    RunEvent(
                        account_name,
                        code,
                        "⚠️",
                        "blocked",
                        reason,
                        "0.0s",
                        task_id=f"blocked:{account_id}:{code}",
                    )
                )
                with notifications_lock:
                    notifications.append(NotifyItem(account_name, code, "blocked", reason))
                continue
            if should_stop and should_stop():
                if not stopped_reported.is_set():
                    stopped_reported.set()
                    on_event(
                        RunEvent(
                            "系统", "", "⏹", "stopped", "已用户中止", "", kind="system"
                        )
                    )
                return

            task_key = f"{account_id}:{code}:{next_task_key()}"
            started = time.monotonic()
            # 先报「正在执行」，UI 立刻能看到当前任务，不必等它跑完
            on_event(
                RunEvent(
                    account_name,
                    code,
                    "⏳",
                    "running",
                    "正在执行…",
                    "0.0s",
                    activity_name(code),
                    task_id=task_key,
                )
            )

            def emit_step(
                label: str,
                status: str,
                detail: str,
                _key: str = task_key,
                _acc: str = account_name,
                _name: str = activity_name(code),
                _code: str = code,
                _start: float = started,
            ) -> None:
                on_event(
                    RunEvent(
                        _acc,
                        _code,
                        "",
                        status,
                        detail,
                        f"{time.monotonic() - _start:.1f}s",
                        _name,
                        kind="step",
                        task_id=_key,
                        step=label,
                        step_status=status,
                    )
                )

            try:
                record = run_activity_for_account(
                    account_id=account_id,
                    activity_code=code,
                    settings=settings,
                    on_step=emit_step,
                    session_result=session_result,
                )
                on_event(
                    RunEvent(
                        account_name,
                        code,
                        _STATUS_ICON.get(record.status, "❔"),
                        record.status,
                        record.message or "",
                        f"{time.monotonic() - started:.1f}s",
                        activity_name(code),
                        task_id=task_key,
                    )
                )
                with notifications_lock:
                    notifications.append(
                        NotifyItem(
                            account_name, activity_name(code), record.status, record.message or ""
                        )
                    )
            except Exception as exc:  # noqa: BLE001  逐项兜底，避免一个失败中断整批
                on_event(
                    RunEvent(
                        account_name,
                        code,
                        "❌",
                        "error",
                        f"{type(exc).__name__}: {exc}",
                        f"{time.monotonic() - started:.1f}s",
                        activity_name(code),
                        task_id=task_key,
                    )
                )
                with notifications_lock:
                    notifications.append(
                        NotifyItem(
                            account_name,
                            activity_name(code),
                            "error",
                            f"{type(exc).__name__}: {exc}",
                        )
                    )

    workers = min(max(1, max_workers), len(by_account)) if by_account else 1
    if workers <= 1:
        # 单账号或显式串行：保持在调用线程内执行，行为与历史版本一致
        for account_id, codes in by_account.items():
            run_account(account_id, codes)
    else:
        # 不同账号并行；每个账号内的活动在其 worker 内串行
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(run_account, account_id, codes)
                for account_id, codes in by_account.items()
            ]
            for future in futures:
                future.result()  # worker 内部已兜底异常；此处仅确保全部完成后再汇总

    # 整批结束后推送一次汇总（通知失败不影响执行结果）
    notify_summary(settings, notifications)


# ---- 二维码登录会话（容器内投屏） ----


@dataclass
class QrSession:
    """管理一次 headless 扫码登录，线程安全地取图与轮询 cookie。

    ``channel`` 支持 ``qq`` / ``djc`` / ``bbs`` / ``xinyue``，默认 ``qq`` 保持
    既有调用兼容。用法：
        session = QrSession(channel="djc")
        session.start()                      # 后台线程启动 playwright
        img, age = session.get_qr()          # UI 定时轮询取图（PNG bytes）
        done, cookies, error = session.get_result()
        session.stop()                       # 关闭浏览器
    """

    timeout: float = 300
    channel: str = "qq"
    expected_uin: str = ""
    _qr_image: bytes | None = None
    _qr_updated: float = 0.0
    _cookies: dict[str, str] | None = None
    _error: str = ""
    _stop: threading.Event = field(default_factory=threading.Event)
    _done: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, dict[str, str] | None, str]:
        with self._lock:
            return self._done.is_set(), self._cookies, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def wait_result(self, timeout: float = 0.3) -> tuple[bool, dict[str, str] | None, str]:
        self._done.wait(timeout=timeout)
        return self.get_result()

    def _worker(self) -> None:
        try:
            from playwright.sync_api import sync_playwright

            from app.sessions.browser import ensure_browser, launch_headless
            from app.sessions.headless_qr import (
                CHANNELS,
                channel_cookie_entries,
                collect_headless_cookies,
            )

            if self.channel not in CHANNELS:
                raise ValueError(f"不支持的投屏渠道：{self.channel}")

            with sync_playwright() as playwright:
                ensure_browser(playwright)
                browser = launch_headless(playwright)
                try:
                    cookies = collect_headless_cookies(
                        self.channel,
                        timeout=self.timeout,
                        browser=browser,
                        on_qr=self._set_qr,
                        is_stopped=self._stop.is_set,
                        expected_uin=self.expected_uin,
                    )
                    with self._lock:
                        self._cookies = channel_cookie_entries(self.channel, cookies)
                finally:
                    browser.close()
        except ImportError:
            self._error = "缺少 playwright 依赖，请先执行 uv sync --group qr"
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码会话异常：{type(exc).__name__}: {exc}"
        finally:
            self._done.set()


# ---- 助手凭证扫码会话（纯 HTTP，无需浏览器内核） ----


@dataclass
class HelperQrSession:
    """管理一次纯 HTTP 助手扫码，线程安全地取图与轮询凭证。

    与 ``QrSession`` 接口一致，便于 UI 投屏弹窗复用；区别是无需 playwright。
    用法：
        session = HelperQrSession(expected_uin=..., trust_env=...)
        session.start()
        img, age = session.get_qr()
        done, tickets, error = session.get_result()
        session.stop()
    """

    timeout: float = 180
    expected_uin: str = ""
    trust_env: bool = False
    _qr_image: bytes | None = None
    _qr_updated: float = 0.0
    _tickets: Any = None
    _error: str = ""
    _stop: threading.Event = field(default_factory=threading.Event)
    _done: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, Any, str]:
        with self._lock:
            return self._done.is_set(), self._tickets, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _worker(self) -> None:
        try:
            from app.sessions.qq_http_qr import (
                build_session,
                collect_helper_tickets,
                start_qr,
            )

            session = build_session(trust_env=self.trust_env)
            try:
                state = start_qr(session)
                self._set_qr(state.png)
                tickets = collect_helper_tickets(
                    session,
                    state,
                    expected_uin=self.expected_uin,
                    timeout=self.timeout,
                    is_stopped=self._stop.is_set,
                )
                with self._lock:
                    self._tickets = tickets
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码失败：{exc}"
        finally:
            self._done.set()


@dataclass
class MainQrSession:
    """管理一次 QQ 主态纯 HTTP 扫码，线程安全地取图与轮询 cookie。

    与 ``QrSession`` / ``HelperQrSession`` 接口一致，便于 UI 投屏弹窗复用；
    区别是无需 playwright，成功后直接拿到 ``uin/skey`` 整包 cookie。
    """

    timeout: float = 180
    expected_uin: str = ""
    trust_env: bool = False
    _qr_image: bytes | None = None
    _qr_updated: float = 0.0
    _cookies: dict[str, str] | None = None
    _error: str = ""
    _stop: threading.Event = field(default_factory=threading.Event)
    _done: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, dict[str, str] | None, str]:
        with self._lock:
            return self._done.is_set(), self._cookies, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _worker(self) -> None:
        try:
            from app.sessions.qq_main_qr import (
                build_main_session,
                collect_main_cookies,
                start_main_qr,
            )

            session = build_main_session(trust_env=self.trust_env)
            try:
                state = start_main_qr(session)
                self._set_qr(state.png)
                cookies = collect_main_cookies(
                    session,
                    state,
                    expected_uin=self.expected_uin,
                    timeout=self.timeout,
                    is_stopped=self._stop.is_set,
                )
                with self._lock:
                    self._cookies = cookies
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码失败：{exc}"
        finally:
            self._done.set()


@dataclass
class DjcQrSession:
    """管理一次道聚城纯 HTTP 扫码，线程安全地取图与轮询票据。

    与 ``QrSession`` / ``HelperQrSession`` / ``MainQrSession`` 接口一致；
    区别是无需 playwright，成功后直接拿到 ``openid/access_token``。
    """

    timeout: float = 180
    expected_uin: str = ""
    trust_env: bool = False
    _qr_image: bytes | None = None
    _qr_updated: float = 0.0
    _tickets: Any = None
    _error: str = ""
    _stop: threading.Event = field(default_factory=threading.Event)
    _done: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, Any, str]:
        with self._lock:
            return self._done.is_set(), self._tickets, self._error

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _worker(self) -> None:
        try:
            from app.sessions.djc_mobile_qr import (
                collect_djc_tickets,
                start_mobile_qr,
            )
            from app.sessions.qq_http_qr import build_session

            session = build_session(trust_env=self.trust_env)
            try:
                state = start_mobile_qr(session)
                self._set_qr(state.png)
                tickets = collect_djc_tickets(
                    session,
                    state,
                    expected_uin=self.expected_uin,
                    timeout=self.timeout,
                    is_stopped=self._stop.is_set,
                )
                with self._lock:
                    self._tickets = tickets
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码失败：{exc}"
        finally:
            self._done.set()


@dataclass
class StartQrSession:
    """管理一次 START 云游戏纯 HTTP QQ 扫码，线程安全地取图与轮询 ``start_token``。

    与 ``MainQrSession`` / ``HelperQrSession`` 接口一致；区别是无需 playwright，
    成功后拿到 ``StartToken``（含 QQ 号用于账号一致性校验）。
    """

    timeout: float = 180
    expected_uin: str = ""
    trust_env: bool = False
    _qr_image: bytes | None = None
    _qr_updated: float = 0.0
    _token: Any = None
    _error: str = ""
    _message: str = "正在获取二维码…"
    _stop: threading.Event = field(default_factory=threading.Event)
    _done: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _set_qr(self, image: bytes) -> None:
        with self._lock:
            self._qr_image = image
            self._qr_updated = time.monotonic()

    def get_qr(self) -> tuple[bytes | None, float]:
        with self._lock:
            return self._qr_image, time.monotonic() - self._qr_updated

    def get_result(self) -> tuple[bool, Any, str]:
        with self._lock:
            return self._done.is_set(), self._token, self._error

    def get_message(self) -> str:
        with self._lock:
            return self._message

    def _set_message(self, message: str) -> None:
        with self._lock:
            self._message = message

    def stop(self) -> None:
        self._stop.set()
        self._done.set()

    def _worker(self) -> None:
        try:
            from app.sessions.start_login import (
                build_start_session,
                collect_start_token_http,
                start_qr,
            )

            session = build_start_session(trust_env=self.trust_env)
            try:
                state = start_qr(session)
                self._set_qr(state.png)
                self._set_message("请用手机 QQ 扫码并在手机上确认")
                token = collect_start_token_http(
                    session,
                    state,
                    expected_uin=self.expected_uin,
                    timeout=self.timeout,
                    on_progress=self._set_message,
                    is_stopped=self._stop.is_set,
                )
                with self._lock:
                    self._token = token
                    self._message = "登录成功，正在写入凭证…"
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = f"扫码失败：{exc}"
                self._message = f"失败：{exc}"
            _LOGGER.exception("START 纯 HTTP 扫码失败：%s", exc)
        finally:
            self._done.set()


# ---- 派生凭证静默补齐（登录成功后自动串联） ----


def try_bbs_silent(account_id: int, settings: Settings) -> bool:
    """用账号已存主态 skey 静默补论坛凭证；成功写入返回 True。

    失败（skey 失效、论坛改版、网络异常）一律静默返回 False，不抛异常、
    不打断登录主流程——扫码兜底由调用方决定。
    """
    try:
        saved = load_session_cookies(account_id, settings)
        cookie = collect_bbs_cookie_via_skey(saved, trust_env=settings.helper_qr_trust_env)
        if not cookie:
            return False
        set_credential(account_id, "bbs_cookie", cookie, settings)
        return True
    except Exception:  # noqa: BLE001  派生凭证失败不影响主登录
        return False


def try_xinyue_reuse(account_id: int, settings: Settings) -> bool:
    """把账号已存的道聚城票据复用为心悦票据；成功写入返回 True。

    心悦 WPE 网关接受道聚城 appid 的票据，无需再次扫码。失败静默返回 False。
    """
    try:
        saved = load_session_cookies(account_id, settings)
        reused = xinyue_from_djc(saved)  # appid 不符/字段缺失会抛 ReuseError
        for key, value in reused.items():
            set_credential(account_id, key, value, settings)
        return True
    except Exception:  # noqa: BLE001  派生凭证失败不影响主登录
        return False


def do_start_token_import(account_id: int, token: Any, settings: Settings) -> str:
    """写入 START 扫码得到的 ``start_token``，并校验扫码 QQ 与目标账号一致。"""
    from app.activities.start_common import parse_start_token
    from app.sessions.start_login import StartToken, check_uin_matches

    if isinstance(token, StartToken):
        value = parse_start_token(token.start_token)
        account = get_account(account_id)
        if account is not None and account.uin:
            check_uin_matches(token.uin, account.uin)
    else:
        value = parse_start_token(str(token))
    if not value:
        raise ValueError("未获取到有效的 START start_token")
    set_credential(account_id, "start_token", value, settings)
    return value


def do_start_qr_login(account_id: int, timeout: float, settings: Settings) -> str:
    """CLI 入口：纯 HTTP QQ 扫码换取 START ``start_token``，二维码存当前目录。"""
    from pathlib import Path

    from app.sessions.start_login import (
        build_start_session,
        collect_start_token_http,
        start_qr,
    )

    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    session = build_start_session(trust_env=settings.helper_qr_trust_env)
    try:
        state = start_qr(session)
        qr_path = Path.cwd() / "start_qr.png"
        qr_path.write_bytes(state.png)
        print(f"二维码已保存：{qr_path}")
        print("请用手机 QQ 扫码并在手机上确认…")
        token = collect_start_token_http(
            session,
            state,
            expected_uin=account.uin,
            timeout=timeout,
            on_progress=lambda msg: print(f"  {msg}"),
        )
    finally:
        session.close()
    return do_start_token_import(account_id, token, settings)


def auto_fill_derived(account_id: int, settings: Settings) -> dict[str, bool]:
    """登录成功后自动补齐可派生的渠道凭证。

    - 论坛：主态 skey 静默登录 → ``bbs_cookie``
    - 心悦：道聚城票据复用 → ``xy_openid`` / ``xy_token``

    两条链路彼此独立、失败互不影响；返回各自是否补齐成功，供 UI 提示。
    START 云游戏无派生渠道，需在账号页扫码获取。
    """
    return {
        "bbs": try_bbs_silent(account_id, settings),
        "xinyue": try_xinyue_reuse(account_id, settings),
    }


# ---- 登录入口封装（后台可调用函数） ----


def create_empty_account(name: str, settings: Settings) -> int:
    """仅输入名称建号；settings 保留统一调用签名。"""
    del settings
    return create_account(name=name)


def do_qr_login(
    name: str,
    timeout: float,
    settings: Settings,
    account_id: int | None = None,
    cancel: LoginCancel | None = None,
) -> int:
    """扫码登录（宿主机有头浏览器）；指定 account_id 时写入已有账号。"""
    cookies = collect_cookies(timeout=timeout, cancel=cancel)
    uin = cookies.get("uin") or cookies.get("p_uin", "")
    if not uin:
        raise RuntimeError("扫码完成但未获取到 uin，请改用手动导入")
    if account_id is not None:
        aid = save_cookies_for_account(account_id, uin, cookies, settings)
    else:
        aid = upsert_account_with_cookies(name=name, uin=uin, cookies=cookies, settings=settings)
    auto_fill_derived(aid, settings)
    return aid


def do_main_qr_login(
    name: str, timeout: float, settings: Settings, account_id: int | None = None
) -> int:
    """QQ 主态扫码（纯 HTTP，无需浏览器）；指定 account_id 时写入已有账号。"""
    from pathlib import Path

    from app.sessions.qq_main_qr import (
        build_main_session,
        collect_main_cookies,
        extract_uin,
        start_main_qr,
    )

    session = build_main_session(trust_env=settings.helper_qr_trust_env)
    try:
        state = start_main_qr(session)
        qr_path = Path.cwd() / "qq_main_qr.png"
        qr_path.write_bytes(state.png)
        print(f"二维码已保存：{qr_path}")
        print("请用手机 QQ 扫码并在手机上确认…")
        cookies = collect_main_cookies(
            session, state, timeout=timeout, on_progress=lambda msg: print(f"  {msg}")
        )
        uin = extract_uin(cookies)
    finally:
        session.close()
    if account_id is not None:
        aid = save_cookies_for_account(account_id, uin, cookies, settings)
    else:
        aid = upsert_account_with_cookies(name=name, uin=uin, cookies=cookies, settings=settings)
    auto_fill_derived(aid, settings)
    return aid


def do_import_cookie(name: str, cookie: str, uin: str, settings: Settings) -> int:
    from app.accounts import parse_cookie_string

    cookies = parse_cookie_string(cookie)
    resolved = uin or cookies.get("uin") or cookies.get("p_uin", "")
    if not resolved:
        raise ValueError("cookie 中未找到 uin，请手动填写")
    aid = upsert_account_with_cookies(name=name, uin=resolved, cookies=cookies, settings=settings)
    auto_fill_derived(aid, settings)
    return aid


def do_password_login(
    account_id: int,
    qq: str,
    password: str,
    mode: str,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> None:
    """用 QQ 账号密码补登；密码只用于本次登录，不写入数据库。"""
    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    cookies = collect_by_password(
        qq, password, mode=mode, timeout=300, expected_uin=account.uin, cancel=cancel
    )
    if mode == "normal":
        uin = cookies.get("uin") or cookies.get("p_uin", "")
        if not uin:
            raise RuntimeError("登录完成但未获取到 uin")
        save_cookies_for_account(account_id, uin, cookies, settings)
        auto_fill_derived(account_id, settings)
    elif mode == "djc":
        merge_qc_cookies(account_id, cookies, settings, include_skey=True)
        auto_fill_derived(account_id, settings)
    elif mode == "xinyue":
        for key, value in cookies.items():
            set_credential(account_id, key, value, settings)
    else:
        raise ValueError(f"不支持的登录方式：{mode}")


def do_bbs_login(
    account_id: int,
    timeout: float,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> None:
    # 1) 已存论坛 cookie 仍有效时直接复用，无需再次扫码
    cached_cookie = list_credentials(account_id, settings).get("bbs_cookie", "")
    if cookie_is_valid(cached_cookie):
        return
    # 2) 有主态 skey 时先尝试静默登录（无需扫码）
    if try_bbs_silent(account_id, settings):
        return
    # 3) 静默失败才降级到浏览器扫码兜底
    cookie = collect_bbs_cookies(timeout=timeout, cancel=cancel)
    set_credential(account_id, "bbs_cookie", cookie, settings)


def do_colg_login(
    account_id: int,
    timeout: float,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> None:
    """打开本机浏览器走 COLG QQ 扫码登录，写入独立 ``colg_cookie``。"""
    from app.sessions.colg_login import collect_colg_cookie

    cookie = collect_colg_cookie(timeout=timeout, cancel=cancel)
    set_credential(account_id, COLG_COOKIE_KEY, cookie, settings)


def do_qc_login(
    account_id: int,
    timeout: float,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> None:
    credentials = list_credentials(account_id, settings)
    cached = {key: credentials[key] for key in ("openid", "access_token") if credentials.get(key)}
    cookies = collect_qc_cookies(timeout=timeout, cached=cached, cancel=cancel)
    merge_qc_cookies(account_id, cookies, settings, include_skey=True)
    auto_fill_derived(account_id, settings)


def do_djc_http_qr_import(account_id: int, tickets: Any, settings: Settings) -> list[str]:
    """写入纯 HTTP 扫码拿到的道聚城票据，保留账号已有的 djc_skey。

    移动端 OAuth 不访问 daoju.qq.com，不会下发道域 skey；签到所需的 p_tk
    因此必须沿用浏览器扫码时存下的 djc_skey，不能用主态 skey 覆盖。
    """
    from app.sessions.djc_mobile_qr import DjcTickets

    if not isinstance(tickets, DjcTickets):
        raise ValueError("扫码结果格式错误")
    cookies = dict(tickets.credentials)
    if tickets.uin:
        cookies["uin"] = tickets.uin
    merge_qc_cookies(account_id, cookies, settings, include_skey=False)
    auto_fill_derived(account_id, settings)
    return sorted(tickets.credentials)


def do_djc_qr_login(account_id: int, timeout: float, settings: Settings) -> None:
    """CLI 入口：纯 HTTP 扫码写 QC 凭证；二维码存在当前目录。"""
    from pathlib import Path

    from app.sessions.djc_mobile_qr import (
        collect_djc_tickets,
        start_mobile_qr,
    )
    from app.sessions.qq_http_qr import build_session

    account = get_account(account_id)
    expected_uin = account.uin if account else ""
    session = build_session(trust_env=settings.helper_qr_trust_env)
    try:
        state = start_mobile_qr(session)
        qr_path = Path.cwd() / "djc_mobile_qr.png"
        qr_path.write_bytes(state.png)
        print(f"二维码已保存：{qr_path}")
        print("请用手机 QQ 扫码并在手机上确认…")
        tickets = collect_djc_tickets(
            session,
            state,
            expected_uin=expected_uin,
            timeout=timeout,
            on_progress=lambda msg: print(f"  {msg}"),
        )
    finally:
        session.close()
    do_djc_http_qr_import(account_id, tickets, settings)


def do_qc_import(account_id: int, cookie_string: str, settings: Settings) -> None:
    """从粘贴的 cookie 字符串导入道聚城登录态（扫码不可用时的兜底）。"""
    cookies = parse_cookie_string(cookie_string)
    if not cookies:
        raise ValueError("cookie 字符串为空或格式不正确")
    merge_qc_cookies(account_id, cookies, settings, include_skey=True)
    auto_fill_derived(account_id, settings)


def do_qc_clear(account_id: int, settings: Settings) -> None:
    """清除账号的道聚城登录态。"""
    clear_qc_cookies(account_id, settings)


def do_xinyue_login(
    account_id: int,
    timeout: float,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> None:
    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    # 有道聚城票据时先静默复用，减少一次扫码；collect_xinyue_tickets 仍会校验其有效性
    try_xinyue_reuse(account_id, settings)
    credentials = list_credentials(account_id, settings)
    cached = {
        "openid": credentials.get("xy_openid", ""),
        "access_token": credentials.get("xy_token", ""),
    }
    tickets = collect_xinyue_tickets(
        timeout=timeout, expected_uin=account.uin, cached=cached, cancel=cancel
    )
    for key, value in tickets.items():
        set_credential(account_id, key, value, settings)


def do_helper_link_import(account_id: int, url: str, settings: Settings) -> list[str]:
    imported = parse_helper_share_url(url)
    for key, value in imported.items():
        set_credential(account_id, key, value, settings)
    return sorted(imported)


def do_helper_qr_login(account_id: int, timeout: float, settings: Settings) -> list[str]:
    """CLI 入口：纯 HTTP QQ 扫码换取助手三件套，二维码存当前目录。"""
    from pathlib import Path

    from app.sessions.qq_http_qr import (
        build_session,
        collect_helper_tickets,
        start_qr,
    )

    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    session = build_session(trust_env=settings.helper_qr_trust_env)
    try:
        state = start_qr(session)
        qr_path = Path.cwd() / "helper_qr.png"
        qr_path.write_bytes(state.png)
        print(f"二维码已保存：{qr_path}")
        print("请用手机 QQ 扫码并在手机上确认…")
        tickets = collect_helper_tickets(
            session,
            state,
            expected_uin=account.uin,
            timeout=timeout,
            on_progress=lambda msg: print(f"  {msg}"),
        )
    finally:
        session.close()
    return do_helper_http_qr_import(account_id, tickets, settings)


def do_helper_http_qr_import(account_id: int, tickets: Any, settings: Settings) -> list[str]:
    """把 HTTP 扫码拿到的助手凭证三件套写入账号。"""
    from app.http.tencent import qq_plain
    from app.sessions.qq_http_qr import HelperTickets

    if not isinstance(tickets, HelperTickets):
        raise ValueError("扫码结果格式错误")
    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    # 双保险：采集阶段已校验，这里再按账号 QQ 号挡一次串号
    if account.uin and tickets.uin and qq_plain(tickets.uin) != qq_plain(account.uin):
        raise ValueError(f"扫码属于 QQ {tickets.uin}，与当前账号 {account.uin} 不一致")
    for key, value in tickets.credentials.items():
        set_credential(account_id, key, value, settings)
    # 持久化同一扫码得到的 QQ Connect 票据（仅写入助手专属键）：用于助手票据
    # 静默续期。不能写通用 openid/access_token/appid —— 那是道聚城/官网的 QC
    # 登录态，混入助手 AppID 的票据会把原有 QC 渠道覆盖成错误 AppID。
    if tickets.oauth.get("openid") and tickets.oauth.get("access_token"):
        from app.accounts import merge_cookies
        from app.http.tencent import DNF_HELPER_APPID

        merge_cookies(
            account_id,
            {
                "helper_openid": tickets.oauth["openid"],
                "helper_access_token": tickets.oauth["access_token"],
                "helper_appid": tickets.oauth.get("appid") or DNF_HELPER_APPID,
            },
            settings,
        )
    return sorted(tickets.credentials)


def do_helper_cdp_import(
    account_id: int, settings: Settings, *, timeout: float = 120.0
) -> list[str]:
    """从手机 WebView 自动抓取编年史票据；抛异常由调用方展示。"""
    from app.sessions.helper_cdp import (
        capture_helper_tickets,
        check_uin_matches,
    )

    account = get_account(account_id)
    if account is None:
        raise ValueError("账号不存在")
    tickets = capture_helper_tickets(timeout=timeout)
    check_uin_matches(tickets, account.uin)
    for key, value in tickets.credentials.items():
        set_credential(account_id, key, value, settings)
    return sorted(tickets.credentials)


def delete_account(account_id: int) -> bool:
    from app.accounts import delete_account as _delete

    return _delete(account_id)


def verify_session(
    account_id: int,
    settings: Settings,
    on_progress: Callable[[str], None] | None = None,
    *,
    channels: Collection[str] | None = None,
    baseline: SessionCheckResult | None = None,
) -> SessionCheckResult:
    """包装 runner 的关键字参数签名，便于 run.io_bound 按位置调用。

    ``on_progress`` 为可选的阶段回调（在后台线程执行），UI 层需自行投递到事件循环。
    ``channels`` 非空时只探测指定渠道，其余渠道沿用 ``baseline`` 的既有结论。
    """
    return check_account_session(
        account_id=account_id,
        settings=settings,
        on_progress=on_progress,
        channels=channels,
        baseline=baseline,
    )


@dataclass
class AccountHealth:
    """一个账号的登录态 + 绑定角色体检结果（工作台登录态总览用）。"""

    account_id: int
    name: str
    session: SessionCheckResult | None = None
    role: BoundRoleView | None = None
    error: str = ""  # 检测本身抛异常时的可读原因
    stale: bool = False  # 凭证已变更、旧检测结论已作废，待复检（不算失效）

    @property
    def overall_ok(self) -> bool:
        """已登录渠道无明确失效即视为正常；未检测/已作废的账号不算健康。"""
        return not self.stale and self.session is not None and self.session.overall_ok

    @property
    def needs_attention(self) -> bool:
        """是否需要在总览里前置显示（失效或检测失败）；待复检不算异常。"""
        return bool(self.error) or (
            self.session is not None and not self.session.overall_ok
        )


def _check_one_health(account_id: int, name: str, settings: Settings) -> AccountHealth:
    """单账号体检：全部已登录渠道的登录态 + 道聚城绑定角色，账号内串行。"""
    health = AccountHealth(account_id=account_id, name=name)
    try:
        health.session = check_account_session(account_id=account_id, settings=settings)
    except Exception as exc:  # noqa: BLE001 - 单账号失败不影响其他账号
        health.error = f"登录态检测失败：{type(exc).__name__} {exc}"
    try:
        health.role = query_bound_dnf_role(account_id, settings)
    except Exception as exc:  # noqa: BLE001 - 角色查询失败写进结果，不打断
        health.role = BoundRoleView(False, f"角色查询失败：{type(exc).__name__}")
    return health


def check_accounts_health(
    settings: Settings,
    *,
    account_ids: list[int] | None = None,
    max_workers: int = ACCOUNT_CONCURRENCY,
) -> list[AccountHealth]:
    """批量体检：不同账号并行、账号内串行；结果按账号 id 升序稳定返回。

    与活动执行同一并发策略：腾讯服务端按账号维度限频，跨账号并行安全，
    同一账号内的登录态探测与角色查询保持串行。
    """
    accounts = list_accounts()
    if account_ids is not None:
        wanted = set(account_ids)
        accounts = [a for a in accounts if a.id in wanted]
    if not accounts:
        return []
    if max_workers <= 1 or len(accounts) == 1:
        return [_check_one_health(a.id, a.name, settings) for a in accounts]
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [
            pool.submit(_check_one_health, a.id, a.name, settings) for a in accounts
        ]
        results = [f.result() for f in futures]
    return sorted(results, key=lambda h: h.account_id)


def verify_session_with_relogin(
    account_id: int,
    settings: Settings,
    on_progress: Callable[[str], None] | None = None,
    *,
    allow_relogin: bool = True,
    cancel: LoginCancel | None = None,
) -> tuple[SessionCheckResult, str]:
    """验证登录态；自动账密重登暂未启用，失效时只返回结果，由 UI 弹二维码。

    返回 ``(最终结果, 自动重登说明)``；当前说明始终为空。保留
    ``allow_relogin`` / ``cancel`` 参数是为了兼容既有调用方与后续恢复自动登录。
    """
    from app.sessions.relogin import AUTO_PASSWORD_RELOGIN_ENABLED

    if cancel is not None:
        cancel.raise_if_cancelled()
    result = verify_session(account_id, settings, on_progress)

    if (
        not AUTO_PASSWORD_RELOGIN_ENABLED
        or not allow_relogin
        or result.overall_ok
    ):
        return result, ""

    # 后期恢复自动登录时启用以下分支。
    from app.session_verify import STATUS_INVALID
    from app.sessions.relogin import (
        PASSWORD_RELOGIN_MODES,
        auto_relogin,
        get_login_mode,
        has_login_password,
    )

    if (
        result.skey_status != STATUS_INVALID
        or get_login_mode(account_id, settings) not in PASSWORD_RELOGIN_MODES
        or not has_login_password(account_id, settings)
    ):
        return result, ""

    if cancel is not None:
        cancel.raise_if_cancelled()
    if on_progress:
        on_progress("skey 已失效，正在用保存的密码后台重登…")
    ok, detail = auto_relogin(account_id, settings, cancel)
    if not ok:
        if on_progress:
            on_progress(f"自动重登失败：{detail}")
        return result, f"自动重登失败：{detail}"
    if on_progress:
        on_progress("自动重登成功，正在重新验证…")
    return verify_session(account_id, settings, on_progress), f"已自动重登：{detail}"


# ---- 显式转发：供页面层通过 services.* 访问（mypy strict 要求显式导出）----


def set_credential_value(account_id: int, key: str, value: str, settings: Settings) -> None:
    set_credential(account_id, key, value, settings)


def clear_credential_value(account_id: int, key: str) -> bool:
    return clear_credential(account_id, key)


def list_credential_values(account_id: int, settings: Settings) -> dict[str, str]:
    return list_credentials(account_id, settings)


def query_escort_team_status(account_id: int, settings: Settings) -> EscortTeamStatus:
    return escort_team_service.query_escort_team_status(account_id, settings)


def escort_partner_candidates(
    account_id: int, settings: Settings
) -> list[EscortPartnerCandidate]:
    return escort_team_service.escort_partner_candidates(account_id, settings)


def load_escort_dialog_state(
    account_id: int,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> tuple[EscortTeamStatus, list[EscortPartnerCandidate]]:
    return escort_team_service.load_escort_dialog_state(
        account_id, settings, on_progress=on_progress
    )


def bind_local_escort_team(
    leader_id: int,
    member_id: int,
    settings: Settings,
    *,
    team_code_override: str = "",
    on_progress: Callable[[str], None] | None = None,
) -> str:
    return escort_team_service.bind_local_escort_team(
        leader_id,
        member_id,
        settings,
        team_code_override=team_code_override,
        on_progress=on_progress,
    )


def join_escort_team(
    account_id: int,
    team_code: str,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> str:
    return escort_team_service.join_escort_team(
        account_id, team_code, settings, on_progress=on_progress
    )


def create_escort_team(
    account_id: int,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> EscortTeamCreateResult:
    return escort_team_service.create_escort_team(
        account_id, settings, on_progress=on_progress
    )


def save_account_cookies(name: str, uin: str, cookies: dict[str, str], settings: Settings) -> int:
    aid = upsert_account_with_cookies(name=name, uin=uin, cookies=cookies, settings=settings)
    auto_fill_derived(aid, settings)
    return aid


def save_cookies_to_account(
    account_id: int, uin: str, cookies: dict[str, str], settings: Settings
) -> int:
    aid = save_cookies_for_account(account_id, uin, cookies, settings)
    auto_fill_derived(aid, settings)
    return aid


def save_channel_qr_result(
    account_id: int, channel: str, cookies: dict[str, str], settings: Settings
) -> None:
    """把一次无头扫码结果写入对应渠道，业务规则与有头登录保持一致。"""
    if channel == "qq":
        uin = cookies.get("uin") or cookies.get("p_uin", "")
        if not uin:
            raise ValueError("扫码完成但未获取到 uin，请手动导入")
        save_cookies_for_account(account_id, uin, cookies, settings)
        auto_fill_derived(account_id, settings)
    elif channel == "djc":
        merge_qc_cookies(account_id, cookies, settings, include_skey=True)
        auto_fill_derived(account_id, settings)
    elif channel == "bbs":
        cookie = cookies.get("bbs_cookie", "")
        if not cookie:
            raise ValueError("未获取到论坛登录态")
        set_credential(account_id, "bbs_cookie", cookie, settings)
    elif channel == "xinyue":
        for key, value in cookies.items():
            set_credential(account_id, key, value, settings)
    else:
        raise ValueError(f"不支持的投屏渠道：{channel}")
