"""Web UI 服务层测试：纯逻辑部分，不依赖浏览器。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.accounts import get_account
from app.config import Settings
from app.db import ensure_schema, init_db
from app.ui import services


def test_mask() -> None:
    assert services.mask("abcdefghij") == "abcd***ij"
    assert services.mask("short") == "***"
    assert services.mask("") == ""


@dataclass
class _FakeRecord:
    status: str
    message: str = ""


def test_status_icon_mapping() -> None:
    assert services._STATUS_ICON["success"] == "✅"
    assert services._STATUS_ICON["failed"] == "❌"
    assert services._STATUS_ICON["running"] == "⏳"


def test_run_event_dataclass() -> None:
    event = services.RunEvent("账号A", "dnf_chronicle", "✅", "success", "领取成功", "1.2s")
    assert event.account == "账号A"
    assert event.status == "success"
    assert event.elapsed == "1.2s"


def test_channel_actions_are_explicit_buttons() -> None:
    """渠道行必须显示可识别的登录/导入动作，而不是只有「…」图标。"""
    expected = {
        "qq": "扫码登录",
        "djc": "QC 登录",
        "bbs": "论坛登录",
        "xinyue": "心悦登录",
        "helper": "扫码登录",
        "wechat": "扫码回填",
        "start": "导入 Token",
    }
    assert services.CHANNEL_ACTION_LABELS == expected
    for key, label in expected.items():
        action_label, icon = services.channel_action(key)
        assert action_label == label
        assert icon
    assert services.channel_action("unknown")[0] == "配置"


def test_cloud_game_inputs_live_in_other_section() -> None:
    """微信/START 入口归「其他」，但仍计入渠道就绪度；COLG Cookie 独立存放。"""
    assert services.COLG_COOKIE_KEY == "colg_cookie"
    assert not services.is_primary_channel("wechat")
    assert not services.is_primary_channel("start")
    assert services.is_primary_channel("qq")
    assert "wechat" in services.LOGIN_CHANNELS
    assert "start" in services.LOGIN_CHANNELS
    assert services.COLG_COOKIE_KEY not in services.LOGIN_CHANNELS


def test_extra_credential_rows_attach_to_expansion_container() -> None:
    """三项扩展凭证必须挂在「其他登录 / 导入方式」容器内，不能落到页面底部。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    start = source.index("def refresh_extra_credentials")
    end = source.index("# ---------- 弹窗：微信游戏圈票据导入", start)
    block = source[start:end]
    row_start = block.index("def render_row")
    row_block = block[row_start : block.index("wechat = statuses.get", row_start)]
    assert "with area:" in row_block
    assert row_block.index("with area:") < row_block.index(
        'with ui.row().classes("w-full items-center'
    )


def test_notify_credential_updated_refreshes_and_notifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """手机端回填后，PC 页面自动刷新并收到提示，无需手动刷新。"""
    from nicegui import ui

    from app.ui import state

    refreshes: list[str] = []
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(state, "notify_account_changed", lambda: refreshes.append("refresh"))
    monkeypatch.setattr(
        ui, "notify", lambda msg, **kwargs: notices.append((msg, kwargs.get("type", "")))
    )

    invoked: list[object] = []
    client = SimpleNamespace(is_deleted=False, safe_invoke=lambda fn: invoked.append(fn))
    monkeypatch.setattr(state.Client, "instances", {"cid": client})
    monkeypatch.setattr(state, "_LISTENERS", {"cid": [lambda: None]})

    state.notify_credential_updated("助手凭证已回填")
    assert refreshes == ["refresh"]
    assert len(invoked) == 1
    invoked[0]()  # type: ignore[operator]
    assert notices == [("助手凭证已回填", "positive")]


def test_qr_session_initial_state() -> None:
    session = services.QrSession(timeout=1)
    image, age = session.get_qr()
    assert image is None
    assert age >= 0
    done, cookies, error = session.get_result()
    assert not done
    assert cookies is None
    assert error == ""


def test_qr_session_stop_marks_done() -> None:
    session = services.QrSession(timeout=1)
    session.stop()
    done, _, _ = session.wait_result(timeout=0.1)
    assert done


def test_main_qr_session_initial_state() -> None:
    session = services.MainQrSession(timeout=1)
    image, age = session.get_qr()
    assert image is None
    assert age >= 0
    done, cookies, error = session.get_result()
    assert not done
    assert cookies is None
    assert error == ""


def test_main_qr_session_stop_marks_done() -> None:
    session = services.MainQrSession(timeout=1)
    session.stop()
    done, _, _ = session.get_result()
    assert done


def test_do_main_qr_login_writes_into_existing_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """主态纯 HTTP 扫码把 uin/skey 写回已有账号，复用既有合并规则。"""
    init_db(f"sqlite:///{tmp_path / 'ui-main-qr.db'}")
    ensure_schema()
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    aid = services.create_empty_account("大号", settings)

    import app.sessions.qq_main_qr as main_qr

    fake_session = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(main_qr, "build_main_session", lambda **_: fake_session)
    monkeypatch.setattr(main_qr, "start_main_qr", lambda _session: SimpleNamespace(png=b"\x89PNG"))
    monkeypatch.setattr(
        main_qr,
        "collect_main_cookies",
        lambda _session, _state, **_: {"uin": "o10001", "skey": "scanned-skey"},
    )
    monkeypatch.chdir(tmp_path)

    assert services.do_main_qr_login("大号", 1.0, settings, aid) == aid
    account = get_account(aid)
    assert account is not None and account.uin == "o10001"


def test_create_empty_account_then_qr_login_writes_into_it(tmp_path: Path, monkeypatch) -> None:
    """UI 服务：先建空账号，再扫码把登录态写回同一账号。"""
    init_db(f"sqlite:///{tmp_path / 'ui-empty-account.db'}")
    ensure_schema()
    settings = Settings(_env_file=None, secret_key="test-secret-key")

    account_id = services.create_empty_account("大号", settings)
    monkeypatch.setattr(
        services,
        "collect_cookies",
        lambda timeout, cancel=None: {"uin": "o10001", "skey": "scanned-skey"},
    )

    assert services.do_qr_login("大号", 1.0, settings, account_id) == account_id
    account = get_account(account_id)
    assert account is not None and account.uin == "o10001"
    assert services.list_accounts() and len(services.list_accounts()) == 1


def test_do_password_login_normal_writes_qq_session(tmp_path: Path, monkeypatch) -> None:
    init_db(f"sqlite:///{tmp_path / 'ui-password-qq.db'}")
    ensure_schema()
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    aid = services.create_empty_account("大号", settings)
    monkeypatch.setattr(
        services,
        "collect_by_password",
        lambda *a, **k: {"uin": "o10001", "skey": "scanned-skey"},
    )

    services.do_password_login(aid, "10001", "pwd", "normal", settings)
    account = get_account(aid)
    assert account is not None and account.uin == "o10001"


def test_do_password_login_xinyue_writes_credentials(tmp_path: Path, monkeypatch) -> None:
    init_db(f"sqlite:///{tmp_path / 'ui-password-xy.db'}")
    ensure_schema()
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    aid = services.create_empty_account("大号", settings)
    monkeypatch.setattr(
        services,
        "collect_by_password",
        lambda *a, **k: {"xy_openid": "oid", "xy_token": "tok"},
    )

    services.do_password_login(aid, "10001", "pwd", "xinyue", settings)
    assert services.list_credential_values(aid, settings) == {
        "xy_openid": "oid",
        "xy_token": "tok",
    }


def test_run_batch_preflight_cached_and_blocks(monkeypatch) -> None:
    """失效账号每账号只探测一次，跳过全部任务且只上报一条 blocked。"""
    from dataclasses import dataclass

    from app.ui import services

    @dataclass
    class _Account:
        id: int
        name: str

    calls: list[int] = []

    def fake_preflight(*, account_id: int, settings) -> str:
        calls.append(account_id)
        return "登录态已失效，请先重新登录" if account_id == 1 else ""

    executed: list[str] = []

    def fake_run(*, account_id: int, activity_code: str, settings, on_step=None) -> _FakeRecord:
        executed.append(f"{account_id}:{activity_code}")
        if on_step:
            on_step("步骤A", "running", "")
            on_step("步骤A", "success", "领取成功")
            on_step("步骤B", "skipped", "已领取过，跳过")
        return _FakeRecord("success")

    monkeypatch.setattr(services, "preflight_session", fake_preflight)
    monkeypatch.setattr(services, "run_activity_for_account", fake_run)
    monkeypatch.setattr(services, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])

    events: list[services.RunEvent] = []
    services.run_batch(
        [(1, "a1"), (1, "a2"), (2, "b1")],
        settings=object(),  # type: ignore[arg-type]
        on_event=events.append,
    )

    assert calls == [1, 2]  # 账号 1 两任务只探测一次
    assert executed == ["2:b1"]  # 失效账号的任务全部跳过
    blocked = [e for e in events if e.status == "blocked"]
    assert len(blocked) == 1  # 只上报一次
    assert "重新登录" in blocked[0].message

    started = [e for e in events if e.kind == "task" and e.status == "running"]
    steps = [e for e in events if e.kind == "step"]
    done = [e for e in events if e.kind == "task" and e.status == "success"]
    assert len(started) == 1  # 任务一开始就上报，不必等完成
    assert [s.step_status for s in steps] == ["running", "success", "skipped"]
    assert all(s.task_id == started[0].task_id for s in steps)
    assert events.index(started[0]) < events.index(steps[0]) < events.index(done[0])


def test_status_icon_mapping_includes_blocked() -> None:
    from app.ui import services

    assert services._STATUS_ICON["blocked"] == "🔒"


def test_activity_name_mapping() -> None:
    """活动 code 应翻译成中文名，未知 code 原样兜底。"""
    assert services.activity_name("djc_daily_sign") == "道聚城每日签到"
    assert services.activity_name("dnf_chronicle") == "DNF助手编年史"
    assert services.activity_name("unknown_code") == "unknown_code"
    mapping = services.activity_name_map()
    assert mapping["xiaojiangyou"] == "小酱油周礼包"


def test_run_event_carries_chinese_name() -> None:
    event = services.RunEvent(
        "大号", "djc_daily_sign", "✅", "success", "领取成功", "4.8s", "道聚城每日签到"
    )
    assert event.name == "道聚城每日签到"


def test_query_bound_dnf_role_found(monkeypatch) -> None:
    """UI 服务：查询到绑定角色时返回角色描述和诊断信息。"""
    from app.services.role_binding import DnfRole

    class FakeHttp:
        def close(self) -> None:
            pass

    class FakeCtx:
        http = FakeHttp()
        uin = "o10001"
        skey = "skey"
        device_id = "a" * 64
        openid = "openid"
        access_token = "token"

    class FakeService:
        def __init__(self, ctx, client) -> None:
            pass

        def resolve_role(self, details=None) -> DnfRole:
            if details is not None:
                details.append("道聚城角色查询: ret=0 data=list[1]")
            return DnfRole(
                role_id="12345",
                role_name="测试角色",
                service_id="10",
                service_name="广东一区",
                area_id="1",
                area_name="广东",
            )

    monkeypatch.setattr(services, "build_activity_context", lambda *a, **k: FakeCtx())
    monkeypatch.setattr(services, "RoleBindingService", FakeService)
    monkeypatch.setattr(services, "create_session", lambda: _FakeSession())

    view = services.query_bound_dnf_role(1, object())  # type: ignore[arg-type]
    assert view.found is True
    assert "广东一区-测试角色" in view.text
    assert "12345" in view.text
    assert any("ret=0" in d for d in view.details)


def test_query_bound_dnf_role_no_session(monkeypatch) -> None:
    """UI 服务：账号无登录态时返回可读错误文案。"""

    def raise_error(*a, **k):
        raise RuntimeError("该账号未导入登录态")

    monkeypatch.setattr(services, "build_activity_context", raise_error)
    monkeypatch.setattr(services, "create_session", lambda: _FakeSession())

    view = services.query_bound_dnf_role(1, object())  # type: ignore[arg-type]
    assert view.found is False
    assert "无法查询" in view.text


class _FakeSession:
    def close(self) -> None:
        pass


def test_is_archived_disabled_and_expired(monkeypatch) -> None:
    """归档判定：手动禁用 / 不可用 / 时间窗全部结束。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    settings = Settings(_env_file=None, secret_key="k", timezone="Asia/Shanghai")
    monkeypatch.setattr(
        services,
        "now_in_tz",
        lambda _: datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    assert services._is_archived({"disabled": True}, True, settings) is True
    assert services._is_archived({"unavailable_reason": "下线"}, True, settings) is True
    assert services._is_archived({}, False, settings) is True

    expired = {"time_windows": [{"start": "2026-01-01T00:00:00", "end": "2026-11-01T00:00:00"}]}
    assert services._is_archived(expired, True, settings) is True

    active = {"time_windows": [{"start": "2026-01-01T00:00:00", "end": "2026-12-31T00:00:00"}]}
    assert services._is_archived(active, True, settings) is False
    assert services._is_archived({}, True, settings) is False


def test_is_archived_paid_activity_without_local_config(monkeypatch) -> None:
    """收费活动不在 definitions/*.json，过期判定必须按显式 code 读类属性。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    settings = Settings(_env_file=None, secret_key="k", timezone="Asia/Shanghai")
    monkeypatch.setattr(
        services,
        "now_in_tz",
        lambda _: datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    class ExpiredPaid:
        start_time = "2026-01-01 00:00:00"
        end_time = "2026-11-01 00:00:00"

        @classmethod
        def window_status(cls, timezone: str = "Asia/Shanghai") -> str:
            return "已结束"

    monkeypatch.setattr(
        "app.activities.registry.get_activity", lambda code: ExpiredPaid()
    )
    assert services._is_archived({}, True, settings, code="paid_expired") is True


def test_activity_setting_items_include_builtin_activities() -> None:
    """活动设置页列表必须同时含 JSON 脚本活动与 Python 固定活动。"""
    items = services.activity_setting_items()
    by_code = {item.code: item for item in items}
    assert "dnf_bind_phone" in by_code  # definitions/*.json
    assert by_code["dnf_bind_phone"].source == "script"
    assert by_code["dnf_bind_phone"].filename == "dnf_bind_phone.json"
    assert "dnf_chronicle" in by_code  # builtin Python 适配器
    assert by_code["dnf_chronicle"].source == "builtin"
    assert by_code["dnf_chronicle"].filename == ""
    assert by_code["dnf_chronicle"].name


def test_activity_setting_items_cover_all_registered_activities() -> None:
    from app.activities.registry import all_activities

    codes = {item.code for item in services.activity_setting_items()}
    assert codes == {cls.code for cls in all_activities()}


def test_activity_setting_item_group_is_exclusive() -> None:
    """三组互斥：禁用优先，其次固定活动，最后脚本活动。"""
    from app.ui.services import ActivitySettingItem, group_setting_items

    def item(code: str, source: str, archived: bool) -> ActivitySettingItem:
        return ActivitySettingItem(
            code=code,
            name=code,
            description="",
            engine="http",
            source=source,
            filename=f"{code}.json" if source == "script" else "",
            available=not archived,
            unavailable_reason="已禁用" if archived else "",
            archived=archived,
        )

    items = [
        item("fixed", "builtin", False),
        item("fixed_off", "builtin", True),
        item("script", "script", False),
        item("script_off", "script", True),
    ]
    assert {i.code: i.group for i in items} == {
        "fixed": "builtin",
        "fixed_off": "disabled",
        "script": "script",
        "script_off": "disabled",
    }
    grouped = group_setting_items(items)
    assert [g[0] for g in grouped] == ["script", "builtin", "disabled"]
    assert [g[3] for g in grouped] == [True, False, False]
    assert [i.code for i in grouped[0][4]] == ["script"]
    assert [i.code for i in grouped[1][4]] == ["fixed"]
    assert [i.code for i in grouped[2][4]] == ["fixed_off", "script_off"]
    assert sorted(i.code for g in grouped for i in g[4]) == [
        "fixed",
        "fixed_off",
        "script",
        "script_off",
    ]


def test_login_channel_order_primary_qr_first() -> None:
    """三个主码（QQ/道聚城/助手）排在前，论坛/心悦派生渠道后置。"""
    order = list(services.LOGIN_CHANNELS)
    assert order[:3] == ["qq", "djc", "helper"]
    assert order.index("helper") < order.index("bbs")
    assert order.index("helper") < order.index("xinyue")


def test_primary_qr_channels_and_step_numbers() -> None:
    assert services.PRIMARY_QR_CHANNELS == ("qq", "djc", "helper")
    assert services.channel_step_no("qq") == "①"
    assert services.channel_step_no("djc") == "②"
    assert services.channel_step_no("helper") == "③"
    assert services.channel_step_no("bbs") == ""
    assert services.channel_step_no("xinyue") == ""


def test_channel_purpose_covers_all_channels() -> None:
    assert set(services.CHANNEL_PURPOSES) == set(services.LOGIN_CHANNELS)
    assert "自动补齐" in services.channel_purpose("bbs")
    assert "自动补齐" in services.channel_purpose("xinyue")
    assert services.channel_purpose("qq")
    assert services.channel_purpose("djc")
    assert services.channel_purpose("helper")


def test_accounts_page_has_guide_and_merged_check_button() -> None:
    """账号页必须有顶部三步引导条 + 前置的合并检查按钮，且底部卡片不再有重复入口。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert 'holder["guide"]' in source, "顶部引导条缺失"
    assert "验证登录态 + 查询角色" in source, "合并检查按钮缺失"
    assert "do_check_all" in source, "合并检查回调缺失"
    assert "refresh_guide()" in source, "引导状态刷新缺失"
    assert "ah-channel-grid" in source, "双列渠道网格缺失"


def test_theme_supports_wrapped_badges_and_channel_grid() -> None:
    """主题样式必须支持徽章换行、双列渠道与引导条，否则元素会被裁切。"""
    from app.ui import theme

    source = Path(theme.__file__).read_text(encoding="utf-8")
    assert ".ah-channel-grid" in source
    assert ".ah-guide-step" in source
    assert "grid-auto-rows: minmax(150px, auto)" in source
    assert ".ah-activity-tags" in source and "flex-wrap: wrap" in source
