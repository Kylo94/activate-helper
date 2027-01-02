"""多账号登录态的共享缓存与工作台总览卡片。

一次看全部账号的登录态整体结论，取代原先「只查当前选中账号」的三行卡片。
本模块是登录态结论的**单一数据源**：工作台总览、账号页渠道标记、顶部健康灯
都读写同一份会话缓存，并通过 ``state.notify_session_health_changed()`` 同步刷新。

设计要点：

- 工作台只给结论：每个账号一张紧凑卡片，卡片下方用**圆点**展示登录态：
  未登录/未检测为灰色，检测通过为绿色，登录失效为红色；圆点顺序固定为
  道聚城、助手、主态、云游戏、COLG、DNF 论坛、心悦（必扫 → 按需 → 派生），
  七个圆点始终全部展示，未登录的渠道显示灰点（不再隐藏）。
- 只检测已登录过的渠道（未配置凭证的渠道直接记为「未登录」，不发探测请求）。
- 首次进入自动检测：每次启动服务器后首次打开 WebUI 时自动跑一次全账号检测，
  之后仍可点头部「一键检测」或每行单账号「检测」；进页面显示上次结果。
- 全部账号平铺展示（问题账号前置），不再折叠；明细区 220px 封顶滚动。
- 缓存按账号合并，单账号复检不会冲掉其他账号的结论；凭证指纹变化时旧结论
  自动作废为「待复检」（不计异常），避免账号页重登后工作台还显示过时异常。
- 点某账号「去处理」先把该账号设为选中再跳账号页，避免改错账号。

登录态探测复用 services 层的只读封装，本模块只负责缓存、展示与交互。
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Callable, Collection
from typing import Any

from nicegui import app, run, ui

from app.accounts import (
    list_accounts,
    load_credentials_for_run,
    load_session_cookies,
    order_accounts,
)
from app.config import Settings, get_settings
from app.core.timeutil import now_in_tz
from app.session_verify import (
    LOGIN_STATE_ATTRS,
    LOGIN_STATE_LABELS,
    LOGIN_STATE_ORDER,
    OPTIONAL_LOGIN_STATES,
    STATUS_ABSENT,
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
    relogin_hint,
)
from app.ui import navigation, services, state
from app.ui.async_utils import spawn

_CACHE_KEY = "session_health_overview"
# 进程级标记：本次服务器启动后是否已经自动检测过登录态。
_AUTO_CHECK_STATE = {"done": False}
# 进程级进行中计数：工作台批量检测期间，账号页自动探测不再重复发起。
_CHECK_ACTIVE = {"count": 0}


def claim_auto_check() -> bool:
    """首次进入页面时领取自动检测资格；每次服务器启动只成功领取一次。"""
    if _AUTO_CHECK_STATE["done"]:
        return False
    _AUTO_CHECK_STATE["done"] = True
    return True


def reset_auto_check() -> None:
    """重置自动检测标记（供测试或页面重建使用）。"""
    _AUTO_CHECK_STATE["done"] = False


def check_in_progress() -> bool:
    """是否有批量登录态检测正在进行中。"""
    return _CHECK_ACTIVE["count"] > 0


# 参与登录态判定的凭证键；任一变化都使缓存中的检测结论失效。
_FINGERPRINT_KEYS = (
    "uin",
    "p_uin",
    "skey",
    "p_skey",
    "djc_skey",
    "openid",
    "access_token",
    "helper_userId",
    "helper_token",
    "helper_roleId",
    "xy_openid",
    "xy_token",
    "bbs_cookie",
    "colg_cookie",
    "start_token",
)
# 每个渠道的凭证指纹键：只有该渠道凭证变化才让它自己的旧结论作废，
# 避免新增/重登一个渠道时把同账号其他渠道一起打成「待验证」。
_CHANNEL_FINGERPRINT_KEYS: dict[str, tuple[str, ...]] = {
    "skey": ("uin", "p_uin", "skey", "p_skey"),
    "qc": ("openid", "access_token", "djc_skey", "djc_p_skey"),
    "helper": ("helper_userId", "helper_token", "helper_roleId"),
    "xinyue": ("xy_openid", "xy_token"),
    "colg": ("colg_cookie",),
    "bbs": ("bbs_cookie",),
    "start": ("start_token",),
}
_DETAIL_MAX_HEIGHT = "220px"
_IDLE_HINT = "点「一键检测」查看已登录渠道的登录态（只读，不改会话）"
_CHANNELS = (
    ("qc", "道聚城", "qc_status", "qc_detail"),
    ("helper", "助手", "helper_status", "helper_detail"),
    ("skey", "QQ 主态（可选）", "skey_status", "skey_detail"),
)
_STATUS_TEXT = {
    STATUS_OK: "✅ 有效",
    STATUS_INVALID: "❌ 失效",
    STATUS_UNKNOWN: "⚪ 未检测",
    STATUS_ABSENT: "⚪ 未登录",
}
# 矩阵单元格里去掉 emoji，避免六列挤在一起
_CELL_TEXT = {
    STATUS_OK: "有效",
    STATUS_INVALID: "失效",
    STATUS_UNKNOWN: "未检测",
    STATUS_ABSENT: "未登录",
}
_STATUS_CLASS = {
    STATUS_OK: "text-positive",
    STATUS_INVALID: "text-negative",
    STATUS_UNKNOWN: "ah-muted",
}


def status_dot_class(css_class: str) -> str:
    """整体健康度颜色类 → 状态点样式（正常实绿、异常实红、未知灰点）。"""
    return {"text-positive": "is-ok", "text-negative": "is-bad"}.get(css_class, "")


def badge_pill_class(css_class: str) -> str:
    """整体健康度颜色类 → 徽章底色类（未知状态用默认灰底）。"""
    return {
        "text-positive": "ah-badge-positive",
        "text-negative": "ah-badge-negative",
    }.get(css_class, "")
_TITLES = {key: title for key, title, *_ in _CHANNELS}
_CSS_COLS = "1.2fr .7fr .7fr .7fr 1.3fr .8fr"


def channel_rows(result: SessionCheckResult) -> list[tuple[str, str, str, str]]:
    """返回三行展示数据：(简称, 状态文案, 颜色类, 详情)。保留供复用与测试。"""
    rows: list[tuple[str, str, str, str]] = []
    for key, _title, status_attr, detail_attr in _CHANNELS:
        status = str(getattr(result, status_attr))
        rows.append(
            (
                key,
                _STATUS_TEXT.get(status, _STATUS_TEXT[STATUS_UNKNOWN]),
                _STATUS_CLASS.get(status, _STATUS_CLASS[STATUS_UNKNOWN]),
                str(getattr(result, detail_attr) or ""),
            )
        )
    return rows


def summary_text(result: SessionCheckResult) -> str:
    """单账号一句话总结，失效时不重复各路详情。保留供复用与测试。"""
    if result.overall_ok:
        return "✅ 已登录登录态均有效"
    return "⚠ 有渠道失效，去账号页处理"


def split_healths(
    healths: list[services.AccountHealth],
) -> tuple[list[services.AccountHealth], list[services.AccountHealth]]:
    """按「待处理优先」拆分：问题账号在前，正常账号折叠收纳。"""
    attention = [h for h in healths if h.needs_attention]
    normal = [h for h in healths if not h.needs_attention]
    return attention, normal


def health_status(health: services.AccountHealth) -> str:
    """统一判定口径：invalid > ok > unknown（QQ 主态为可选，不计入失效）。

    工作台、账号页与顶部健康灯共用这一口径，避免「工作台正常、账号页未验证」
    或「凭证已变却仍显示旧结论」这类互相打架的显示。QQ 主态只在「小酱油周礼包」
    强制需要，主态失效不再算待处理/异常。
    """
    if health.stale or health.error or health.session is None:
        return STATUS_UNKNOWN
    required = [
        health.session.status_for(key)
        for key in LOGIN_STATE_ORDER
        if key != "skey"
    ]
    if STATUS_INVALID in required:
        return STATUS_INVALID
    if STATUS_OK in health.session.statuses():
        return STATUS_OK
    return STATUS_UNKNOWN


def overview_summary(healths: list[services.AccountHealth]) -> str:
    """汇总条文案：账号总数 + 正常/待处理/待复检/未验证数量，不重复各路细节。"""
    if not healths:
        return "未配置账号"
    attention = sum(1 for h in healths if h.needs_attention)
    stale = sum(1 for h in healths if h.stale)
    unverified = sum(
        1
        for h in healths
        if not h.stale and not h.needs_attention and health_status(h) == STATUS_UNKNOWN
    )
    normal = len(healths) - attention - stale - unverified
    if attention == 0 and stale == 0 and unverified == 0:
        return f"{len(healths)} 个账号 · 全部正常"
    parts = [f"{normal} 正常"] if normal else []
    if attention:
        parts.append(f"{attention} 待处理")
    if stale:
        parts.append(f"{stale} 待复检")
    if unverified:
        parts.append(f"{unverified} 未验证")
    return f"{len(healths)} 个账号 · " + " · ".join(parts)


def _merged_credentials(account_id: int, settings: Settings) -> dict[str, str]:
    """读取账号的合并凭证视图；读取失败返回空字典（不做缓存失效）。"""
    try:
        creds = load_session_cookies(account_id, settings)
        creds.update(load_credentials_for_run(account_id, settings))
    except Exception:  # noqa: BLE001 - 指纹只用于缓存失效，读取失败不做失效
        return {}
    return creds


def credential_fingerprint(account_id: int, settings: Settings | None = None) -> str:
    """当前登录凭证的内容指纹；任一凭证变化都会改变结果。

    只返回摘要，绝不把凭证明文写进 ``app.storage.user``。读取失败时返回空串，
    调用方据此跳过失效判定，避免数据库瞬断误伤缓存。
    """
    settings = settings or get_settings()
    creds = _merged_credentials(account_id, settings)
    if not creds:
        return ""
    payload = "\x1f".join(f"{key}={creds[key]}" for key in _FINGERPRINT_KEYS if creds.get(key))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def channel_fingerprints(
    account_id: int, settings: Settings | None = None
) -> dict[str, str]:
    """逐渠道凭证指纹：只有某渠道凭证变化才使该渠道旧结论失效。

    只写摘要、绝不落凭证明文；读取失败返回空字典，调用方据此跳过失效判定。
    """
    settings = settings or get_settings()
    creds = _merged_credentials(account_id, settings)
    if not creds:
        return {}
    return {
        key: hashlib.sha256(
            "\x1f".join(f"{name}={creds[name]}" for name in keys if creds.get(name)).encode(
                "utf-8"
            )
        ).hexdigest()[:16]
        for key, keys in _CHANNEL_FINGERPRINT_KEYS.items()
    }


def stale_channels(
    account_id: int, settings: Settings | None = None
) -> list[str] | None:
    """按渠道指纹找出凭证已变化、需要增量复检的渠道。

    返回 ``None`` 表示缓存是旧格式，需要全量复检；返回空列表表示没有渠道
    凭证变化（含账号没有任何已配置凭证、无可探测渠道的情况）。
    """
    saved = _cache_channel_fingerprints(_raw_cache()).get(str(account_id))
    if not isinstance(saved, dict):
        return None
    current = channel_fingerprints(account_id, settings)
    if not current:
        # 账号没有任何已配置凭证（或凭证读取失败）：没有可探测渠道，不算凭证变化。
        # 返回 [] 而不是 None，避免新增空账号后每次刷新都被当成「需全量复检」，
        # 反复触发探测与页面重建（表现为按钮悬停提示不停闪烁）。
        return []
    return [key for key in LOGIN_STATE_ORDER if saved.get(key) != current.get(key)]


def health_to_dict(health: services.AccountHealth) -> dict[str, Any]:
    """把单账号结果序列化为可存 app.storage.user 的字典。"""
    data: dict[str, Any] = {
        "account_id": health.account_id,
        "name": health.name,
        "error": health.error,
        "stale": health.stale,
    }
    if health.session is not None:
        session_data: dict[str, Any] = {}
        for key, (status_attr, detail_attr) in LOGIN_STATE_ATTRS.items():
            session_data[status_attr] = health.session.status_for(key)
            session_data[detail_attr] = health.session.detail_for(key)
        data["session"] = session_data
    if health.role is not None:
        data["role"] = {
            "found": health.role.found,
            "text": health.role.text,
            "details": list(health.role.details),
        }
    return data


def health_from_dict(data: dict[str, Any]) -> services.AccountHealth | None:
    """反序列化缓存；结构异常时返回 None 由调用方忽略。"""
    try:
        account_id = int(data["account_id"])
        name = str(data["name"])
    except (KeyError, TypeError, ValueError):
        return None
    health = services.AccountHealth(
        account_id=account_id,
        name=name,
        error=str(data.get("error") or ""),
        stale=bool(data.get("stale", False)),
    )
    raw_session = data.get("session")
    if isinstance(raw_session, dict):
        try:
            session = SessionCheckResult(
                qc_status=str(raw_session["qc_status"]),
                qc_detail=str(raw_session.get("qc_detail") or ""),
                skey_status=str(raw_session["skey_status"]),
                skey_detail=str(raw_session.get("skey_detail") or ""),
                helper_status=str(raw_session.get("helper_status", STATUS_UNKNOWN)),
                helper_detail=str(raw_session.get("helper_detail") or "未检测"),
            )
            # 旧缓存没有其他渠道字段：按「未登录」处理，避免把未登录渠道画成灰点
            for key in OPTIONAL_LOGIN_STATES:
                status_attr, detail_attr = LOGIN_STATE_ATTRS[key]
                if f"{status_attr}" in raw_session:
                    setattr(session, status_attr, str(raw_session[status_attr]))
                    setattr(session, detail_attr, str(raw_session.get(detail_attr) or ""))
                else:
                    setattr(session, status_attr, STATUS_ABSENT)
                    setattr(session, detail_attr, "未登录")
            health.session = session
        except (KeyError, TypeError, ValueError):
            health.session = None
    raw_role = data.get("role")
    if isinstance(raw_role, dict):
        health.role = services.BoundRoleView(
            found=bool(raw_role.get("found")),
            text=str(raw_role.get("text") or ""),
            details=[str(x) for x in (raw_role.get("details") or [])],
        )
    return health


def _raw_cache() -> dict[str, Any]:
    raw = app.storage.user.get(_CACHE_KEY)
    return raw if isinstance(raw, dict) else {}


def _cache_fingerprints(raw: dict[str, Any]) -> dict[str, str]:
    fps = raw.get("fingerprints")
    if not isinstance(fps, dict):
        return {}
    return {str(k): str(v) for k, v in fps.items()}


def _cache_channel_fingerprints(raw: dict[str, Any]) -> dict[str, Any]:
    fps = raw.get("channel_fingerprints")
    return fps if isinstance(fps, dict) else {}


def _mark_channel_unknown(health: services.AccountHealth, key: str, detail: str) -> None:
    """仅把单个渠道结论作废为「待验证」，其他渠道沿用旧结论。"""
    if health.session is None:
        return
    status_attr, detail_attr = LOGIN_STATE_ATTRS[key]
    setattr(health.session, status_attr, STATUS_UNKNOWN)
    setattr(health.session, detail_attr, detail)


def load_cached_healths(
    settings: Settings | None = None,
) -> tuple[list[services.AccountHealth], str]:
    """读取共享缓存，返回 (结果, 检测时间文案)。

    自动校正过时情况：已删除的账号剔除；按渠道指纹比对，只把凭证变化的渠道
    标为「待验证」，其余渠道沿用旧结论（不整账号作废，避免新增一个登录态就让
    全部渠道一起闪「待验证」）。旧格式缓存回退到账号级指纹判定。
    """
    raw = _raw_cache()
    items = raw.get("items")
    if not isinstance(items, list):
        return [], ""
    accounts = {a.id: a.name for a in list_accounts()}
    fps = _cache_fingerprints(raw)
    channel_fps = _cache_channel_fingerprints(raw)
    healths: list[services.AccountHealth] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        health = health_from_dict(item)
        if health is None or health.account_id not in accounts:
            continue
        health.name = accounts[health.account_id]
        saved_channels = channel_fps.get(str(health.account_id))
        saved_map: dict[str, Any] = (
            saved_channels if isinstance(saved_channels, dict) else {}
        )
        current_channels = (
            channel_fingerprints(health.account_id, settings)
            if saved_map and health.session is not None
            else {}
        )
        if current_channels:
            for key in LOGIN_STATE_ORDER:
                if saved_map.get(key) != current_channels.get(key):
                    _mark_channel_unknown(health, key, "凭证已更新，待验证")
            health.error = ""
            health.stale = False
        else:
            fingerprint = credential_fingerprint(health.account_id, settings)
            if fingerprint and fps.get(str(health.account_id)) != fingerprint:
                health.session = None
                health.role = None
                health.error = ""
                health.stale = True
        healths.append(health)
    return healths, str(raw.get("checked_at") or "")


def save_cached_healths(
    healths: list[services.AccountHealth],
    checked_at: str,
    settings: Settings | None = None,
) -> None:
    """把本轮结果写入会话缓存，并记录每个账号的凭证指纹（账号级 + 逐渠道）。"""
    settings = settings or get_settings()
    app.storage.user[_CACHE_KEY] = {
        "checked_at": checked_at,
        "items": [health_to_dict(h) for h in healths],
        "fingerprints": {
            str(h.account_id): credential_fingerprint(h.account_id, settings) for h in healths
        },
        "channel_fingerprints": {
            str(h.account_id): channel_fingerprints(h.account_id, settings) for h in healths
        },
    }


def merge_cached_healths(
    healths: list[services.AccountHealth],
    checked_at: str | None = None,
    settings: Settings | None = None,
    *,
    channels: Collection[str] | None = None,
) -> list[services.AccountHealth]:
    """按账号合并检测结果：只更新本次涉及的账号，保留其他账号上次结论。

    ``channels`` 非空时进一步按渠道合并：只覆盖本次复检的渠道，其余渠道沿用
    缓存中的已验证结论，避免新增/重登一个渠道把同账号全部渠道打成待验证。
    """
    settings = settings or get_settings()
    raw = _raw_cache()
    items = raw.get("items")
    previous = (
        [health_from_dict(i) for i in items if isinstance(i, dict)]
        if isinstance(items, list)
        else []
    )
    by_id = {h.account_id: h for h in previous if h is not None}
    fps = _cache_fingerprints(raw)
    channel_fps = _cache_channel_fingerprints(raw)
    for health in healths:
        health.stale = False
        previous_health = by_id.get(health.account_id)
        saved_channels = channel_fps.get(str(health.account_id))
        saved_map: dict[str, Any] = (
            saved_channels if isinstance(saved_channels, dict) else {}
        )
        selected_channels: Collection[str] = channels or ()
        previous_session = (
            previous_health.session if previous_health is not None else None
        )
        incremental = (
            bool(selected_channels)
            and bool(saved_map)
            and previous_session is not None
            and health.session is not None
        )
        if incremental and previous_session is not None and health.session is not None:
            session = dataclasses.replace(previous_session)
            for key in selected_channels:
                status_attr, detail_attr = LOGIN_STATE_ATTRS[key]
                setattr(session, status_attr, getattr(health.session, status_attr))
                setattr(session, detail_attr, getattr(health.session, detail_attr))
            health.session = session
        # 账号页单账号复检只更新会话结论，保留总览检测时查到的绑定角色
        if health.role is None and previous_health is not None:
            health.role = previous_health.role
        by_id[health.account_id] = health
        current_channels = channel_fingerprints(health.account_id, settings)
        if incremental and current_channels:
            merged_channels = dict(saved_map)
            for key in selected_channels:
                merged_channels[key] = current_channels.get(key, "")
            channel_fps[str(health.account_id)] = merged_channels
        else:
            channel_fps[str(health.account_id)] = current_channels
        fps[str(health.account_id)] = credential_fingerprint(health.account_id, settings)
    valid_ids = {a.id for a in list_accounts()}
    final = [by_id[aid] for aid in sorted(by_id) if aid in valid_ids]
    app.storage.user[_CACHE_KEY] = {
        "checked_at": checked_at
        or now_in_tz(settings.timezone).strftime("%m-%d %H:%M:%S"),
        "items": [health_to_dict(h) for h in final],
        "fingerprints": {str(h.account_id): fps.get(str(h.account_id), "") for h in final},
        "channel_fingerprints": {
            str(h.account_id): channel_fps.get(str(h.account_id), {}) for h in final
        },
    }
    return final


def invalidate_cached_healths(
    account_ids: list[int], settings: Settings | None = None
) -> None:
    """凭证变更后把受影响账号的旧结论作废为「待复检」，不误报异常。"""
    raw = _raw_cache()
    items = raw.get("items")
    if not isinstance(items, list):
        return
    del settings  # 保留统一签名，供调用方无分支传入
    wanted = set(account_ids)
    changed = False
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            aid = int(item["account_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if aid in wanted:
            item["session"] = None
            item["role"] = None
            item["error"] = ""
            item["stale"] = True
            changed = True
    if changed:
        raw["items"] = items
        app.storage.user[_CACHE_KEY] = raw


def cached_session_for(
    account_id: int, settings: Settings | None = None
) -> SessionCheckResult | None:
    """账号页取当前账号的共享检测结果；已作废/未检测返回 None。"""
    healths, _ = load_cached_healths(settings)
    return next((h.session for h in healths if h.account_id == account_id), None)


def status_cell(health: services.AccountHealth, key: str) -> tuple[str, str, str]:
    """返回某账号某渠道的 (文案, 颜色类, 悬停详情)。"""
    if health.error:
        return "失败", _STATUS_CLASS[STATUS_UNKNOWN], health.error
    if health.session is None:
        return _CELL_TEXT[STATUS_UNKNOWN], _STATUS_CLASS[STATUS_UNKNOWN], ""
    status = health.session.status_for(key)
    detail = health.session.detail_for(key)
    return (
        _CELL_TEXT.get(status, _CELL_TEXT[STATUS_UNKNOWN]),
        _STATUS_CLASS.get(status, _STATUS_CLASS[STATUS_UNKNOWN]),
        detail,
    )


_DOT_STATE = {
    STATUS_OK: "is-ok",
    STATUS_INVALID: "is-bad",
    STATUS_ABSENT: "is-off",
    STATUS_UNKNOWN: "is-off",
}
_DOT_STATUS_TEXT = {
    "is-ok": "检测通过",
    "is-bad": "登录失效",
    "is-off": "未登录/未检测",
    "is-optional": "可选（失效不影响领取）",
}


def channel_dots(
    health: services.AccountHealth,
) -> list[tuple[str, str, str, str]]:
    """工作台账号卡片下方的圆点：(key, 标签, 状态样式类, 悬停详情)。

    顺序固定：道聚城、助手、主态、云游戏、COLG、DNF 论坛、心悦（必扫 → 按需 →
    派生）；七个渠道始终全部展示（未登录/未检测显示灰点），状态随账号情况变化：
    灰=未登录/未检测、绿=检测通过、红=登录失效。
    """
    if health.stale:
        detail = "凭证已变更，旧结论已作废，点「检测」重新探测"
        return [
            (key, LOGIN_STATE_LABELS[key], "is-off", detail) for key in LOGIN_STATE_ORDER
        ]
    if health.error:
        return [
            (key, LOGIN_STATE_LABELS[key], "is-off", health.error)
            for key in LOGIN_STATE_ORDER
        ]
    if health.session is None:
        return [
            (key, LOGIN_STATE_LABELS[key], "is-off", "尚未检测")
            for key in LOGIN_STATE_ORDER
        ]
    dots: list[tuple[str, str, str, str]] = []
    for key in LOGIN_STATE_ORDER:
        status = health.session.status_for(key)
        if key == "skey":
            # QQ 主态是可选登录态：失效/未登录都用中性灰点提示，不标红也不催重登
            if status == STATUS_INVALID:
                dots.append(
                    (
                        key,
                        LOGIN_STATE_LABELS[key],
                        "is-optional",
                        "主态已失效：可选，仅小酱油周礼包必须 QQ 主态，其他活动用道聚城态/助手态",
                    )
                )
                continue
            if status == STATUS_ABSENT:
                dots.append(
                    (
                        key,
                        LOGIN_STATE_LABELS[key],
                        "is-off",
                        "未登录（可选，仅小酱油周礼包需要 QQ 主态）",
                    )
                )
                continue
        if status == STATUS_ABSENT:
            detail = health.session.detail_for(key) or "未登录（未配置凭证）"
            dots.append((key, LOGIN_STATE_LABELS[key], "is-off", detail))
            continue
        detail = health.session.detail_for(key)
        if status == STATUS_UNKNOWN and not detail:
            detail = "已配置凭证但暂无法判定"
        dots.append(
            (
                key,
                LOGIN_STATE_LABELS[key],
                _DOT_STATE.get(status, "is-off"),
                detail or "未检测",
            )
        )
    return dots


def dot_tooltip(label: str, state: str, detail: str) -> str:
    """圆点悬停说明：渠道名 + 状态 + 具体结论。"""
    return f"{label} · {_DOT_STATUS_TEXT.get(state, '未检测')}｜{detail}"


def role_cell(health: services.AccountHealth) -> tuple[str, str, str]:
    """返回绑定角色格的 (文案, 颜色类, 悬停详情)。"""
    if health.role is None:
        return "未查询", _STATUS_CLASS[STATUS_UNKNOWN], ""
    details = "\n".join(health.role.details)
    if health.role.found:
        return health.role.text, "text-positive", details
    return health.role.text, _STATUS_CLASS[STATUS_UNKNOWN], details


def overall_badge(health: services.AccountHealth) -> tuple[str, str]:
    """工作台单账号整体登录态徽标：(文案, 颜色类)。

    工作台只展示整体结论，具体哪路失效交给账号页。待复检与未检测均不算健康，
    也不报异常。
    """
    if health.stale:
        return "待复检", _STATUS_CLASS[STATUS_UNKNOWN]
    if health.error:
        return "检测失败", _STATUS_CLASS[STATUS_UNKNOWN]
    status = health_status(health)
    if status == STATUS_UNKNOWN:
        return ("未检测" if health.session is None else "未验证"), _STATUS_CLASS[STATUS_UNKNOWN]
    return ("正常" if status == STATUS_OK else "待处理"), _STATUS_CLASS[status]


def overview_healths(
    accounts: list[Any], healths: list[services.AccountHealth]
) -> list[services.AccountHealth]:
    """按当前账号列表组装总览行：缓存里还没有结论的账号按「未检测」占位。

    首次启动或新浏览器会话时共享缓存为空，若只按缓存渲染，就会把已配置
    的账号误显示成「还没有账号 / 去添加账号」。账号是否存在以数据库为准，
    缓存只负责填充检测结论。
    """
    by_id = {h.account_id: h for h in healths}
    rows: list[services.AccountHealth] = []
    for account in accounts:
        health = by_id.get(account.id)
        if health is None:
            health = services.AccountHealth(account_id=account.id, name=account.name)
        rows.append(health)
    return rows


def render(
    settings: Settings,
    *,
    account_selected: Callable[[int], bool] | None = None,
    on_account_toggle: Callable[[int, bool], None] | None = None,
    actions: Callable[[], None] | None = None,
    on_checking_change: Callable[[bool], None] | None = None,
) -> None:
    """在工作台当前位置渲染「操作区」面板（每个 client 独立持有控件）。

    ``account_selected`` / ``on_account_toggle``：账号卡片内的执行勾选；
    ``actions``：面板底部动作区（全选/全不选/终止/开始领取）；
    ``on_checking_change``：检测开始/结束回调，供工作台禁用「开始领取」。
    """
    holder: dict[str, Any] = {}
    checking = {"active": False}
    # 正在检测登录态的账号 id：对应卡片加高斯模糊 + loading 遮罩
    checking_ids: set[int] = set()
    generation = {"value": 0}
    account_checks: dict[int, ui.checkbox] = {}
    syncing_accounts = {"active": False}

    def notify_checking(active: bool) -> None:
        if on_checking_change is not None:
            try:
                on_checking_change(active)
            except Exception:  # noqa: BLE001 - 回调异常不影响检测流程
                pass

    def sync_account_checks() -> None:
        """外部改了执行账号范围时同步卡片内勾选框。"""
        if account_selected is None:
            return
        syncing_accounts["active"] = True
        try:
            for aid, chk in account_checks.items():
                desired = bool(account_selected(aid))
                if bool(chk.value) != desired:
                    chk.set_value(desired)
        finally:
            syncing_accounts["active"] = False

    def summary_line(healths: list[services.AccountHealth]) -> str:
        if healths and all(
            h.session is None and not h.error and not h.stale for h in healths
        ):
            return _IDLE_HINT
        return overview_summary(healths)

    def set_summary(healths: list[services.AccountHealth]) -> None:
        label = holder.get("summary")
        if not isinstance(label, ui.label):
            return
        label.text = summary_line(healths)
        has_problem = any(h.needs_attention for h in healths)
        has_uncertain = any(
            h.stale or health_status(h) == STATUS_UNKNOWN for h in healths
        )
        css = (
            "text-negative" if has_problem
            else "ah-muted" if has_uncertain
            else "text-positive"
        )
        label.classes(
            add=css,
            remove="ah-muted text-positive text-negative",
        )

    def one_row(health: services.AccountHealth) -> None:
        # 紧凑卡片：名称 + 操作，下方按账号情况用圆点展示登录态
        hint = ""
        if health.stale:
            hint = "凭证已变更，旧结论已作废，点「检测」重新探测"
        elif health.session and not health.session.overall_ok:
            hint = relogin_hint(health.session)
        is_checking = health.account_id in checking_ids
        tile_cls = "ah-session-tile" + (" is-bad" if health.needs_attention else "")
        if is_checking:
            tile_cls += " is-checking"
        with ui.element("div").classes(tile_cls):
            with ui.element("div").classes("ah-session-tile-head"):
                if account_selected is not None and on_account_toggle is not None:
                    def on_pick(e: Any, aid: int = health.account_id) -> None:
                        if syncing_accounts["active"]:
                            return
                        if on_account_toggle is not None:
                            on_account_toggle(aid, bool(e.value))

                    account_checks[health.account_id] = ui.checkbox(
                        "",
                        value=bool(account_selected(health.account_id)),
                        on_change=on_pick,
                    ).props("dense").tooltip("勾选后「开始领取」会执行该账号")
                ui.label(health.name).classes("ah-session-name").tooltip(
                    hint or "点击「检测」重新探测该账号登录态"
                )
                ui.label(f"#{health.account_id}").classes("ah-session-id")
                with ui.element("div").classes("ah-session-tile-actions"):
                    ui.button(
                        icon="refresh",
                        on_click=lambda h=health: do_one(h),
                    ).classes("ah-btn").props("flat dense round size=sm").tooltip(
                        "只检测这个账号的登录态（只读）"
                    )
                    if health.needs_attention:
                        ui.button(
                            "去处理", icon="login", on_click=lambda h=health: go_fix(h),
                        ).classes("ah-btn").props("flat dense size=sm color=primary no-caps")
            with ui.element("div").classes("ah-session-dots"):
                for _key, label, state, detail in channel_dots(health):
                    with (
                        ui.element("div")
                        .classes(f"ah-dot-item {state}".strip())
                        .tooltip(dot_tooltip(label, state, detail))
                    ):
                        ui.element("span").classes("ah-dot")
                        ui.label(label).classes("ah-dot-label")
            if is_checking:
                # 遮罩放在卡片内部，本身不参与模糊，保证 loading 动画清晰可见
                with ui.element("div").classes("ah-session-loading"):
                    ui.element("span").classes("ah-session-spinner")
                    ui.label("检测中…").classes("ah-session-loading-text")

    def go_fix(health: services.AccountHealth) -> None:
        # 先切到账号页再设为选中，避免切换账号触发的整页刷新打断跳转
        navigation.go("accounts")
        state.set_selected_account_id(health.account_id)

    def render_rows(healths: list[services.AccountHealth], checked_at: str) -> None:
        # 以当前账号列表为准补齐行（首次启动缓存为空也要列出账号，见 overview_healths）
        visible = overview_healths(list_accounts(), healths)
        # 严格按账号页拖拽保存的顺序展示同一批账号（不再按问题前置打乱）
        ordered = order_accounts(visible, key=lambda h: h.account_id)
        detail = holder.get("detail")
        # detail 是常用的 div 容器（ui.element），不能用 ui.column 判定，否则
        # 检测完成后不刷新行与汇总，界面会一直停在「正在检测…」。
        if detail is None or not hasattr(detail, "clear"):
            return
        account_checks.clear()
        detail.clear()
        with detail:
            with ui.column().style(
                f"max-height:{_DETAIL_MAX_HEIGHT}; overflow-y:auto; width:100%"
            ).classes("gap-0"):
                if ordered:
                    with ui.element("div").classes("ah-session-grid"):
                        for health in ordered:
                            one_row(health)
                else:
                    with ui.element("div").classes("ah-session-empty"):
                        ui.icon("person_add", size="22px").classes("ah-muted")
                        ui.label("还没有账号，先到「账号」页添加并完成扫码").classes(
                            "text-caption ah-muted"
                        )
                        ui.button(
                            "去添加账号",
                            icon="arrow_forward",
                            on_click=lambda: navigation.go("accounts"),
                        ).classes("ah-btn").props("flat dense size=sm color=primary")
        set_summary(visible)
        footer = holder.get("footer")
        if isinstance(footer, ui.label):
            footer.text = (
                f"上次检测 {checked_at} · 只读探测（助手票据过期自动静默续期）"
                if checked_at
                else "尚未检测 · 只读探测（助手票据过期自动静默续期）"
            )

    def refresh_from_cache() -> None:
        healths, checked_at = load_cached_healths(settings)
        render_rows(healths, checked_at)

    def do_one(health: services.AccountHealth) -> None:
        """行内「检测」：只重测这一个账号，结果合并进共享缓存。"""
        # 重绘会 clear 重建发起点击的卡片；锚到外层 detail 容器，避免任务
        # 结束时的 ui.notify 仍引用已删除的卡片 slot 而抛 RuntimeError。
        spawn(do_check(account_ids=[health.account_id]), anchor=holder.get("detail"))

    async def do_check(
        *, all_accounts: bool = False, account_ids: list[int] | None = None
    ) -> None:
        if checking["active"]:
            ui.notify("正在检测中，请稍候", type="warning")
            return
        checking["active"] = True
        _CHECK_ACTIVE["count"] += 1
        notify_checking(True)
        current_generation = generation["value"]
        # 本次要检测的账号：未指定则为全部账号，对应卡片先进入模糊 + loading 状态
        target_ids = (
            {a.id for a in list_accounts()} if account_ids is None else set(account_ids)
        )
        checking_ids.update(target_ids)
        btn = holder.get("check_all_btn")
        if isinstance(btn, ui.button):
            btn.props("loading")
        # 先按缓存结果重绘卡片（保留旧结论），为目标卡片加上模糊与 loading 遮罩
        refresh_from_cache()
        label = holder.get("summary")
        if isinstance(label, ui.label):
            label.text = "⏳ 正在检测…"
            label.classes(add="ah-muted", remove="text-positive text-negative")
        try:
            healths = await run.io_bound(
                services.check_accounts_health, settings, account_ids=account_ids
            )
            checked_at = now_in_tz(settings.timezone).strftime("%m-%d %H:%M:%S")
            # 结果一律写回共享缓存并通知其他页面，避免账号切换等操作导致在途结果被丢弃
            merged = merge_cached_healths(healths, checked_at, settings)
            checking_ids.difference_update(target_ids)
            if current_generation == generation["value"]:
                render_rows(merged, checked_at)
            else:
                # 代次已变化：仍刷新一次以撤掉 loading 遮罩
                refresh_from_cache()
            attention = sum(1 for h in merged if h.needs_attention)
            # 同步顶部健康灯与已打开的账号页，避免两处结论不一致
            state.notify_session_health_changed()
            ui.notify(
                f"检测完成：{len(merged)} 个账号，{attention} 个待处理",
                type="warning" if attention else "positive",
            )
        except Exception as exc:  # noqa: BLE001 - 检测失败只影响这张卡片
            checking_ids.difference_update(target_ids)
            refresh_from_cache()
            if current_generation == generation["value"]:
                label = holder.get("summary")
                if isinstance(label, ui.label):
                    label.text = f"检测失败：{type(exc).__name__}"
                    label.classes(add="text-negative", remove="ah-muted text-positive")
        finally:
            checking["active"] = False
            _CHECK_ACTIVE["count"] = max(0, _CHECK_ACTIVE["count"] - 1)
            checking_ids.difference_update(target_ids)
            if isinstance(btn, ui.button):
                btn.props(remove="loading")
            notify_checking(False)

    def reset(*_: object) -> None:
        # 多账号结果不随选中账号切换而失效，只递增代次丢弃在途请求
        generation["value"] += 1

    with ui.card().classes("ah-card ah-session-panel w-full q-mb-md"):
        with ui.element("div").classes("ah-session-head"):
            with ui.element("div").classes("ah-session-icon"):
                ui.icon("shield", size="20px")
            with ui.column().classes("ah-session-meta gap-0"):
                ui.label("操作区").classes("ah-session-title")
                holder["summary"] = ui.label(_IDLE_HINT).classes(
                    "ah-session-summary text-caption ah-muted"
                )
            with ui.element("div").classes("ah-session-actions"):
                holder["check_all_btn"] = ui.button(
                    "一键检测",
                    icon="fact_check",
                    on_click=lambda: do_check(all_accounts=True),
                ).classes("ah-btn").props("color=primary size=sm").tooltip(
                    "检测全部账号已登录渠道的登录态（未登录的不探测）；结果同步到账号页与顶部状态灯"
                )
        holder["detail"] = ui.element("div").classes("w-full")
        holder["actions"] = ui.element("div").classes("w-full")
        if actions is not None:
            with holder["actions"]:
                actions()
        holder["footer"] = ui.label("").classes("ah-session-foot")

    refresh_from_cache()
    state.subscribe(reset)
    state.subscribe(sync_account_checks)
    state.subscribe_session_health(refresh_from_cache)
    # 每次启动服务器后首次进入 WebUI：自动检测一次全部账号的登录态，无需手动点按钮
    if list_accounts() and claim_auto_check():
        ui.timer(0.3, lambda: spawn(do_check(all_accounts=True)), once=True)
