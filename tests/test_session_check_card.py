"""工作台顶部登录态检测卡片的轻量测试（不依赖浏览器）。"""

from __future__ import annotations

from pathlib import Path

from app.session_verify import STATUS_INVALID, STATUS_OK, STATUS_UNKNOWN, SessionCheckResult
from app.ui import services, session_check_card
from app.ui.pages import dashboard_page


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
    assert [row[0] for row in rows] == ["skey", "qc", "helper"]
    assert [row[1] for row in rows] == ["✅ 有效", "❌ 失效", "⚪ 未检测"]
    assert [row[2] for row in rows] == ["text-positive", "text-negative", "ah-muted"]
    assert [row[3] for row in rows] == ["skey 详情", "道聚城详情", "助手详情"]


def test_summary_text_does_not_repeat_channel_details() -> None:
    assert session_check_card.summary_text(_result()) == "✅ 三路均有效"
    failed = session_check_card.summary_text(_result(helper=STATUS_INVALID))
    assert "失效" in failed
    assert "助手详情" not in failed
    assert len(failed) < 30


def test_workbench_renders_check_card_above_action_bar() -> None:
    source = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    card_pos = source.index("session_check_card.render(settings)")
    action_pos = source.index("# 操作栏置顶")
    assert card_pos < action_pos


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
    mixed = session_check_card.overview_summary(
        [_health(1), _health(2, skey=STATUS_INVALID), _health(3, error="检测失败")]
    )
    assert "3 个账号" in mixed and "1 正常" in mixed and "2 待处理" in mixed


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
    assert "检测运行账号" in source and "一键检测全部" in source
    assert "_DETAIL_MAX_HEIGHT = \"220px\"" in source
    assert "overflow-y:auto" in source
    assert "state.set_selected_account_id(health.account_id)" in source
    # 全部平铺，不再有「其余 N 个正常账号」折叠区
    assert "其余 {len(normal)} 个正常账号" not in source
    assert "ui.expansion" not in source
    # 行内单账号检测 + 整体徽标
    assert "def do_one" in source
    assert "on_click=lambda h=health: do_one(h)" in source
    assert "overall_badge(health)" in source
