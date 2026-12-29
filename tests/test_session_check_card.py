"""工作台顶部登录态检测卡片的轻量测试（不依赖浏览器）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.session_verify import (
    STATUS_ABSENT,
    STATUS_INVALID,
    STATUS_OK,
    STATUS_UNKNOWN,
    SessionCheckResult,
)
from app.ui import app as ui_app
from app.ui import services, session_check_card, state
from app.ui.pages import accounts_page, dashboard_page


def _result(
    qc: str = STATUS_OK, skey: str = STATUS_OK, helper: str = STATUS_OK
) -> SessionCheckResult:
    return SessionCheckResult(
        qc_status=qc,
        qc_detail="道聚城详情",
        skey_status=skey,
        skey_detail="skey 详情",
        helper_status=helper,
        helper_detail="助手详情",
    )


def test_channel_rows_are_short_and_independently_colored() -> None:
    rows = session_check_card.channel_rows(
        _result(qc=STATUS_INVALID, skey=STATUS_OK, helper=STATUS_UNKNOWN)
    )
    assert [row[0] for row in rows] == ["qc", "helper", "skey"]
    assert [row[1] for row in rows] == ["❌ 失效", "⚪ 未检测", "✅ 有效"]
    assert [row[2] for row in rows] == ["text-negative", "ah-muted", "text-positive"]
    assert [row[3] for row in rows] == ["道聚城详情", "助手详情", "skey 详情"]


def test_summary_text_does_not_repeat_channel_details() -> None:
    assert session_check_card.summary_text(_result()) == "✅ 已登录登录态均有效"
    failed = session_check_card.summary_text(_result(helper=STATUS_INVALID))
    assert "失效" in failed
    assert "助手详情" not in failed
    assert len(failed) < 30


def test_workbench_renders_check_card_with_actions_inside() -> None:
    """操作区整合账号勾选与动作栏，不再单独有「执行账号」一栏。"""
    source = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "session_check_card.render(" in source
    assert "actions=render_actions" in source
    assert "on_account_toggle=on_run_check" in source
    assert "on_checking_change=on_checking_change" in source
    assert "执行账号" not in source


def _health(
    account_id: int,
    *,
    qc: str = STATUS_OK,
    skey: str = STATUS_OK,
    helper: str = STATUS_OK,
    role_found: bool = True,
    error: str = "",
):
    from app.ui import services

    h = services.AccountHealth(account_id=account_id, name=f"账号{account_id}", error=error)
    if not error:
        h.session = _result(qc=qc, skey=skey, helper=helper)
    h.role = services.BoundRoleView(role_found, "江苏一区-剑魂" if role_found else "未绑定角色")
    return h


def test_overview_summary_counts_problems() -> None:
    assert session_check_card.overview_summary([]) == "未配置账号"
    ok = session_check_card.overview_summary([_health(1), _health(2)])
    assert "2 个账号" in ok and "全部正常" in ok
    # QQ 主态为可选登录态，失效不算待处理；只有检测失败才进待处理
    mixed = session_check_card.overview_summary(
        [_health(1), _health(2, skey=STATUS_INVALID), _health(3, error="检测失败")]
    )
    assert "3 个账号" in mixed and "2 正常" in mixed and "1 待处理" in mixed


def test_overview_rows_include_accounts_without_cache() -> None:
    """首次启动/缓存为空时，总览仍按账号列表展示（占位未检测），不显示「去添加账号」。"""
    accounts = [_Account(1, "账号1"), _Account(2, "账号2")]
    rows = session_check_card.overview_healths(accounts, [])
    assert [(r.account_id, r.name, r.session) for r in rows] == [
        (1, "账号1", None),
        (2, "账号2", None),
    ]
    cached = _health(2, skey=STATUS_INVALID)
    merged = session_check_card.overview_healths(accounts, [cached])
    assert merged[1] is cached
    assert merged[0].session is None and merged[0].name == "账号1"
    assert session_check_card.overview_healths([], []) == []


def test_split_healths_puts_problems_first() -> None:
    attention, normal = session_check_card.split_healths(
        [_health(1), _health(2, qc=STATUS_INVALID), _health(3, error="失败")]
    )
    assert [h.account_id for h in attention] == [2, 3]
    assert [h.account_id for h in normal] == [1]


def test_cache_roundtrip_preserves_session_and_role() -> None:
    h = _health(7, qc=STATUS_INVALID, role_found=False)
    restored = session_check_card.health_from_dict(session_check_card.health_to_dict(h))
    assert restored is not None
    assert restored.account_id == 7 and restored.name == "账号7"
    assert restored.session is not None
    assert restored.session.qc_status == STATUS_INVALID
    assert restored.role is not None and not restored.role.found
    assert session_check_card.health_from_dict({"broken": 1}) is None


def test_status_and_role_cells_are_short_with_tooltips() -> None:
    h = _health(1, skey=STATUS_INVALID)
    text, css, detail = session_check_card.status_cell(h, "skey")
    assert text == "失效" and css == "text-negative" and "skey 详情" in detail
    rtext, rcss, rdetail = session_check_card.role_cell(h)
    assert rtext == "江苏一区-剑魂" and rcss == "text-positive"
    failed = session_check_card.role_cell(_health(2, role_found=False))
    assert failed[0] == "未绑定角色" and failed[1] == "ah-muted"


def test_overall_badge_reflects_health_without_channel_details() -> None:
    """工作台徽标只给整体结论，不暴露具体哪路失效。"""
    assert session_check_card.overall_badge(_health(1)) == ("正常", "text-positive")
    assert session_check_card.overall_badge(_health(2, skey=STATUS_INVALID)) == (
        "正常", "text-positive"
    )
    assert session_check_card.overall_badge(_health(5, qc=STATUS_INVALID)) == (
        "待处理", "text-negative"
    )
    assert session_check_card.overall_badge(
        services.AccountHealth(account_id=3, name="账号3")
    ) == ("未检测", "ah-muted")
    assert session_check_card.overall_badge(
        services.AccountHealth(account_id=4, name="账号4", error="检测失败")
    ) == ("检测失败", "ah-muted")


def test_card_flat_rows_no_fold_and_keeps_check_buttons() -> None:
    """工作台不再折叠正常账号，也不展示三路明细；检测入口保留。"""
    source = Path(session_check_card.__file__).read_text(encoding="utf-8")
    assert "一键检测" in source
    assert "检测运行账号" not in source and "check_one_btn" not in source
    assert "_DETAIL_MAX_HEIGHT = \"220px\"" in source
    assert "overflow-y:auto" in source
    assert "state.set_selected_account_id(health.account_id)" in source
    # 全部平铺，不再有「其余 N 个正常账号」折叠区
    assert "其余 {len(normal)} 个正常账号" not in source
    assert "ui.expansion" not in source
    # 行内单账号检测 + 圆点展示（不再使用方框，七个圆点始终全部展示）
    assert "def do_one" in source
    assert "on_click=lambda h=health: do_one(h)" in source
    assert "channel_dots(health)" in source
    assert 'anchor=holder.get("detail")' in source
    assert "ah-session-dots" in source
    assert "ah-session-boxes" not in source and "ah-mini" not in source
    assert "channel_boxes" not in source
    # 账号顺序跟随账号页拖拽保存的顺序
    assert "order_accounts(visible, key=lambda h: h.account_id)" in source
    # 旧的点状+徽标布局已移除
    assert "ah-session-hint" not in source
    # 检测完成后的刷新不能因容器类型判定（div vs ui.column）被跳过而卡在「正在检测…」
    assert "isinstance(detail, ui.column)" not in source
    assert 'if detail is None or not hasattr(detail, "clear"):' in source
    assert 'holder["detail"] = ui.element("div")' in source
    # 检测完成后的刷新不能因容器类型判定（div vs ui.column）被跳过而卡在「正在检测…」
    assert "isinstance(detail, ui.column)" not in source
    assert 'if detail is None or not hasattr(detail, "clear"):' in source
    assert 'holder["detail"] = ui.element("div")' in source


# ---- 工作台 / 账号页 / 顶部灯协同回归 ----


@dataclass
class _Account:
    id: int
    name: str


class _FakeUserStorage(dict[str, Any]):
    pass


@pytest.fixture
def cache_env(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_FakeUserStorage, dict[int, dict[str, str]]]:
    """隔离共享缓存与凭证读取，不触网、不建数据库。"""
    user_storage = _FakeUserStorage()
    fake_app = SimpleNamespace(storage=SimpleNamespace(user=user_storage))
    monkeypatch.setattr(session_check_card, "app", fake_app)
    monkeypatch.setattr(
        session_check_card,
        "list_accounts",
        lambda: [_Account(1, "账号1"), _Account(2, "账号2")],
    )
    creds: dict[int, dict[str, str]] = {
        1: {"uin": "10001", "skey": "skey-1"},
        2: {"uin": "10002", "skey": "skey-2"},
    }
    monkeypatch.setattr(
        session_check_card,
        "load_session_cookies",
        lambda aid, settings: dict(creds.get(aid, {})),
    )
    monkeypatch.setattr(
        session_check_card, "load_credentials_for_run", lambda aid, settings: {}
    )
    monkeypatch.setattr(
        session_check_card,
        "get_settings",
        lambda: SimpleNamespace(timezone="Asia/Shanghai"),
    )
    return user_storage, creds


def test_health_status_uses_one_shared_priority() -> None:
    assert session_check_card.health_status(_health(1)) == STATUS_OK
    assert session_check_card.health_status(_health(2, skey=STATUS_INVALID)) == STATUS_OK
    assert (
        session_check_card.health_status(_health(2, qc=STATUS_INVALID))
        == STATUS_INVALID
    )
    # 未导入任何凭证时三路全 unknown，不得当成「已验证」
    unknown = _health(3)
    unknown.session = _result(qc=STATUS_UNKNOWN, skey=STATUS_UNKNOWN, helper=STATUS_UNKNOWN)
    assert session_check_card.health_status(unknown) == STATUS_UNKNOWN
    stale = _health(4)
    stale.stale = True
    assert session_check_card.health_status(stale) == STATUS_UNKNOWN
    assert session_check_card.health_status(
        services.AccountHealth(account_id=5, name="账号5", error="检测失败")
    ) == STATUS_UNKNOWN


def test_overall_badge_distinguishes_unverified_and_stale() -> None:
    unknown = _health(3)
    unknown.session = _result(qc=STATUS_UNKNOWN, skey=STATUS_UNKNOWN, helper=STATUS_UNKNOWN)
    assert session_check_card.overall_badge(unknown) == ("未验证", "ah-muted")
    stale = _health(4)
    stale.stale = True
    assert session_check_card.overall_badge(stale) == ("待复检", "ah-muted")
    assert session_check_card.overview_summary([_health(1), stale]) == (
        "2 个账号 · 1 正常 · 1 待复检"
    )


def test_merge_cached_healths_keeps_other_accounts(cache_env: Any) -> None:
    """行内检测只更新目标账号，不能把其他账号从总览里冲掉。"""
    first = _health(1)
    second = _health(2, skey=STATUS_INVALID)
    session_check_card.merge_cached_healths([first, second], "12-23 10:00:00")
    session_check_card.merge_cached_healths([_health(2)], "12-23 10:01:00")
    healths, checked_at = session_check_card.load_cached_healths()
    assert checked_at == "12-23 10:01:00"
    assert [h.account_id for h in healths] == [1, 2]
    assert session_check_card.health_status(healths[0]) == STATUS_OK
    assert session_check_card.health_status(healths[1]) == STATUS_OK


def test_credential_change_invalidates_only_affected_channel(cache_env: Any) -> None:
    """重登某个渠道后只有该渠道变「待验证」，其余渠道沿用旧结论不闪待验证。"""
    _, creds = cache_env
    session_check_card.merge_cached_healths(
        [_health(1), _health(2, skey=STATUS_INVALID)], "12-23 10:00:00"
    )
    creds[2] = {"uin": "10002", "skey": "skey-2-refreshed"}
    healths, _ = session_check_card.load_cached_healths()
    by_id = {h.account_id: h for h in healths}
    assert by_id[1].stale is False
    assert session_check_card.health_status(by_id[1]) == STATUS_OK
    assert by_id[2].stale is False
    assert by_id[2].session is not None
    assert by_id[2].session.skey_status == STATUS_UNKNOWN
    assert by_id[2].session.qc_status == STATUS_OK
    assert by_id[2].session.qc_detail == "道聚城详情"
    assert by_id[2].needs_attention is False
    assert session_check_card.stale_channels(2) == ["skey"]
    assert session_check_card.health_status(by_id[2]) == STATUS_OK
    assert session_check_card.health_to_dict(by_id[2])["stale"] is False


def test_merge_cached_healths_incremental_keeps_other_channels(cache_env: Any) -> None:
    """按渠道合并只覆盖本次复检结论，并同步更新该渠道指纹。"""
    session_check_card.merge_cached_healths([_health(1)], "12-23 10:00:00")
    creds = cache_env[1]
    creds[1] = {"uin": "10001", "skey": "skey-1-refreshed"}
    assert session_check_card.stale_channels(1) == ["skey"]
    fresh = _health(1, skey=STATUS_OK)
    fresh.session = _result(qc=STATUS_INVALID, skey=STATUS_OK)
    session_check_card.merge_cached_healths([fresh], channels=["skey"])
    healths, _ = session_check_card.load_cached_healths()
    assert healths[0].session is not None
    assert healths[0].session.skey_status == STATUS_OK
    assert healths[0].session.qc_status == STATUS_OK  # 沿用旧结论
    assert session_check_card.stale_channels(1) == []


def test_stale_channels_empty_credentials_needs_no_reverify(cache_env: Any) -> None:
    """空账号（无任何凭证）不能被判定为「需全量复检」，否则会反复触发探测死循环。"""
    _, creds = cache_env
    creds[2] = {}
    session_check_card.merge_cached_healths([_health(2)], "12-23 10:00:00")
    assert session_check_card.stale_channels(2) == []
    # 旧格式缓存（无逐渠道指纹）仍要求一次全量复检
    storage = cache_env[0]
    storage["session_health_overview"].pop("channel_fingerprints", None)
    assert session_check_card.stale_channels(2) is None


def test_invalidate_cached_healths_marks_stale(cache_env: Any) -> None:
    session_check_card.merge_cached_healths([_health(1), _health(2)], "12-23 10:00:00")
    session_check_card.invalidate_cached_healths([2])
    healths, _ = session_check_card.load_cached_healths()
    by_id = {h.account_id: h for h in healths}
    assert by_id[1].stale is False
    assert by_id[2].stale is True
    assert by_id[2].session is None


def test_accounts_summary_matches_shared_verdict() -> None:
    assert accounts_page.verification_summary(None, 7, 7).endswith("登录态未验证")
    unknown_only = _result(
        qc=STATUS_UNKNOWN, skey=STATUS_UNKNOWN, helper=STATUS_UNKNOWN
    )
    assert accounts_page.verification_summary(unknown_only, 7, 7).endswith("登录态未验证")
    assert accounts_page.verification_summary(_result(), 7, 7).endswith("登录态已验证")
    assert "登录态失效" not in accounts_page.verification_summary(
        _result(skey=STATUS_INVALID), 7, 7
    )
    assert accounts_page.verification_summary(
        _result(skey=STATUS_INVALID), 7, 7
    ).endswith("登录态已验证")
    assert "道聚城" in accounts_page.verification_summary(
        _result(qc=STATUS_INVALID), 7, 7
    )
    unknown = _health(3)
    unknown.session = unknown_only
    assert session_check_card.overview_summary([unknown]) == "1 个账号 · 1 未验证"


def test_workbench_accounts_and_header_share_health_channel() -> None:
    """两页与顶部灯都订阅登录态专用通道，账号页不再维护局部结论。"""
    card_src = Path(session_check_card.__file__).read_text(encoding="utf-8")
    accounts_src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    header_src = Path(ui_app.__file__).read_text(encoding="utf-8")
    state_src = Path(state.__file__).read_text(encoding="utf-8")
    assert "state.subscribe_session_health" in card_src
    assert "state.subscribe_session_health" in accounts_src
    assert "state.subscribe_session_health" not in header_src
    assert "账号健康" not in header_src
    assert "notify_session_health_changed" in card_src
    assert "notify_session_health_changed" in accounts_src
    assert "verify_state" not in accounts_src
    assert "def subscribe_session_health" in state_src


def test_channel_dots_order_states_and_all_seven() -> None:
    """工作台圆点：顺序固定、灰/绿/红三态，七个圆点始终全部展示。"""
    dots = session_check_card.channel_dots(_health(1, qc=STATUS_INVALID))
    assert [d[0] for d in dots] == [
        "qc", "helper", "skey", "start", "colg", "bbs", "xinyue",
    ]
    assert [d[1] for d in dots] == [
        "道聚城", "助手", "主态(可选)", "云游戏", "COLG", "DNF 论坛", "心悦",
    ]
    assert [d[2] for d in dots] == [
        "is-bad", "is-ok", "is-ok", "is-off", "is-off", "is-off", "is-off",
    ]

    # 已登录过的渠道按探测结果着色；未登录的 COLG 仍占一个灰点
    session = _result()
    session.bbs_status = STATUS_OK
    session.bbs_detail = "论坛已登录"
    session.start_status = STATUS_INVALID
    session.start_detail = "Token 失效"
    session.xinyue_status = STATUS_OK
    session.xinyue_detail = "心悦有效"
    health = _health(2)
    health.session = session
    dots = session_check_card.channel_dots(health)
    assert [d[0] for d in dots] == [
        "qc", "helper", "skey", "start", "colg", "bbs", "xinyue",
    ]
    assert [d[2] for d in dots] == [
        "is-ok", "is-ok", "is-ok", "is-bad", "is-off", "is-ok", "is-ok",
    ]
    assert "检测通过" in session_check_card.dot_tooltip("论坛", "is-ok", "论坛已登录")
    assert "登录失效" in session_check_card.dot_tooltip("云游戏", "is-bad", "Token 失效")

    stale = _health(3)
    stale.stale = True
    stale.session = None
    stale_dots = session_check_card.channel_dots(stale)
    assert len(stale_dots) == 7
    assert {d[2] for d in stale_dots} == {"is-off"}
    failed = services.AccountHealth(account_id=4, name="账号4", error="超时")
    failed_dots = session_check_card.channel_dots(failed)
    assert len(failed_dots) == 7
    assert {d[2] for d in failed_dots} == {"is-off"}


def test_dot_states_map_to_gray_green_red() -> None:
    """未登录/未检测=灰、检测通过=绿、登录失效=红；未登录渠道显示灰点而非隐藏。"""
    session = _result(qc=STATUS_UNKNOWN)
    session.bbs_status = STATUS_ABSENT
    health = _health(5)
    health.session = session
    dots = {d[0]: d[2] for d in session_check_card.channel_dots(health)}
    assert dots["skey"] == "is-ok"
    assert dots["qc"] == "is-off"

    # QQ 主态失效：中性灰点 + 可选说明，不标红、不催重登
    bad_skey = _health(6, skey=STATUS_INVALID)
    bad_dots = {d[0]: d for d in session_check_card.channel_dots(bad_skey)}
    assert bad_dots["skey"][1] == "主态(可选)"
    assert bad_dots["skey"][2] == "is-optional"
    assert "小酱油" in bad_dots["skey"][3]
    assert "可选" in session_check_card.dot_tooltip(
        bad_dots["skey"][1], bad_dots["skey"][2], bad_dots["skey"][3]
    )
    assert dots["bbs"] == "is-off"
    assert dots["colg"] == "is-off"


def test_cache_roundtrip_keeps_optional_channel_states() -> None:
    """缓存序列化保留七个渠道的状态，刷新后圆点不丢。"""
    health = _health(1)
    health.session.bbs_status = STATUS_OK
    health.session.bbs_detail = "论坛已登录"
    health.session.colg_status = STATUS_INVALID
    health.session.colg_detail = "COLG 失效"
    health.session.start_status = STATUS_UNKNOWN
    health.session.start_detail = "云游戏无法判定"
    restored = session_check_card.health_from_dict(
        session_check_card.health_to_dict(health)
    )
    assert restored is not None and restored.session is not None
    assert restored.session.status_for("bbs") == STATUS_OK
    assert restored.session.status_for("colg") == STATUS_INVALID
    assert restored.session.status_for("start") == STATUS_UNKNOWN
    dots = session_check_card.channel_dots(restored)
    assert [d[0] for d in dots] == [
        "qc", "helper", "skey", "start", "colg", "bbs", "xinyue",
    ]
    assert {d[0]: d[2] for d in dots}["colg"] == "is-bad"


def test_old_cache_without_optional_fields_shows_gray_optional_dots() -> None:
    """旧版本缓存没有可选渠道字段时按未登录处理，七个圆点仍齐全且未登录为灰。"""
    health = _health(1)
    raw = session_check_card.health_to_dict(health)
    session_raw = raw["session"]
    assert isinstance(session_raw, dict)
    for key in ("xinyue", "colg", "bbs", "start"):
        session_raw.pop(f"{key}_status", None)
        session_raw.pop(f"{key}_detail", None)
    restored = session_check_card.health_from_dict(raw)
    assert restored is not None and restored.session is not None
    dots = session_check_card.channel_dots(restored)
    assert [d[0] for d in dots] == [
        "qc", "helper", "skey", "start", "colg", "bbs", "xinyue",
    ]
    assert {d[0]: d[2] for d in dots}["colg"] == "is-off"


def test_auto_check_is_claimed_once_per_server_process() -> None:
    """每次启动服务器后首次进入 WebUI 只自动检测一次。"""
    session_check_card.reset_auto_check()
    try:
        assert session_check_card.claim_auto_check() is True
        assert session_check_card.claim_auto_check() is False
        session_check_card.reset_auto_check()
        assert session_check_card.claim_auto_check() is True
    finally:
        session_check_card.reset_auto_check()


def test_auto_check_triggers_on_first_render_and_tracks_in_progress() -> None:
    source = Path(session_check_card.__file__).read_text(encoding="utf-8")
    assert "if list_accounts() and claim_auto_check():" in source
    assert "ui.timer(0.3, lambda: spawn(do_check(all_accounts=True)), once=True)" in source
    assert "def check_in_progress() -> bool:" in source
    assert "_CHECK_ACTIVE[\"count\"] += 1" in source


def test_checking_cards_get_blur_and_loading_overlay() -> None:
    """检测登录态时目标账号卡片加高斯模糊与 loading 动画，结束后恢复。"""
    from app.ui import theme

    source = Path(session_check_card.__file__).read_text(encoding="utf-8")
    assert "checking_ids.update(target_ids)" in source
    assert 'tile_cls += " is-checking"' in source
    assert "ah-session-loading" in source
    assert "ah-session-spinner" in source
    assert "checking_ids.difference_update(target_ids)" in source
    theme_src = Path(theme.__file__).read_text(encoding="utf-8")
    assert ".ah-session-tile.is-checking" in theme_src
    assert "filter: blur(" in theme_src
    assert "ah-session-spin" in theme_src


def test_merge_cached_healths_keeps_previous_role(cache_env: Any) -> None:
    """账号页单账号复检不带角色时，保留总览检测查到的绑定角色。"""
    original = _health(1)
    session_check_card.merge_cached_healths([original], "12-23 10:00:00")
    session = _result()
    updated = services.AccountHealth(account_id=1, name="账号1", session=session)
    merged = session_check_card.merge_cached_healths([updated], "12-23 10:01:00")
    target = next(h for h in merged if h.account_id == 1)
    assert target.role is not None and target.role.found is True
    assert target.session is session


def test_all_absent_account_badge_says_not_logged_in() -> None:
    health = services.AccountHealth(
        account_id=9,
        name="新账号",
        session=SessionCheckResult(
            qc_status=STATUS_UNKNOWN,
            qc_detail="未导入 QC 登录态（openid/access_token）",
            skey_status=STATUS_UNKNOWN,
            skey_detail="未导入 uin/skey",
            helper_status=STATUS_UNKNOWN,
            helper_detail="未导入助手登录态（userId/token）",
        ),
    )
    assert session_check_card.overall_badge(health) == ("未验证", "ah-muted")
    dots = session_check_card.channel_dots(health)
    assert len(dots) == 7
    assert {d[2] for d in dots} == {"is-off"}
