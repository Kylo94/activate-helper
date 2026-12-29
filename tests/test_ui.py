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
        "qq": "QQ 官方登录",
        "djc": "QQ 官方登录",
        "bbs": "浏览器登录",
        "xinyue": "浏览器登录",
        "helper": "QQ 官方登录",
        "start": "QQ 官方登录",
    }
    assert services.CHANNEL_ACTION_LABELS == expected
    for key, label in expected.items():
        action_label, icon = services.channel_action(key)
        assert action_label == label
        assert icon
    # 浏览器登录类入口统一图标
    for key in ("bbs", "xinyue"):
        assert services.channel_action(key) == ("浏览器登录", "language")
    assert services.channel_action("unknown")[0] == "配置"


def test_derived_and_cloud_channels_live_in_other_section() -> None:
    """论坛/心悦/START 归「其他」，但仍计入渠道就绪度；Web 端已去掉微信登录。"""
    assert services.COLG_COOKIE_KEY == "colg_cookie"
    for key in ("start", "bbs", "xinyue"):
        assert not services.is_primary_channel(key), f"{key} 应归入其他登录"
    for key in ("qq", "djc", "helper"):
        assert services.is_primary_channel(key), f"{key} 应留在主渠道卡片"
    assert len(services.PRIMARY_QR_CHANNELS) == 3
    assert "wechat" not in services.LOGIN_CHANNELS
    assert "start" in services.LOGIN_CHANNELS
    assert services.COLG_COOKIE_KEY not in services.LOGIN_CHANNELS


def test_extra_credential_rows_attach_to_expansion_container() -> None:
    """三项扩展凭证必须挂在「其他登录 / 导入方式」容器内，不能落到页面底部。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    start = source.index("def refresh_extra_credentials")
    end = source.index("# ---------- 弹窗：START 云游戏 start_token 导入", start)
    block = source[start:end]
    row_start = block.index("def render_row")
    row_block = block[row_start : block.index("start = statuses.get", row_start)]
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


def test_notify_credential_updated_marshals_lan_thread_to_ui_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """局域网回填线程调用通知时必须切回主 UI 循环并补齐请求上下文。"""
    import asyncio
    import threading
    import time

    from nicegui import storage, ui

    from app.ui import state

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    thread_ids: dict[str, int] = {}

    def run_loop() -> None:
        asyncio.set_event_loop(loop)
        thread_ids["loop"] = threading.get_ident()
        ready.set()
        loop.run_forever()

    worker = threading.Thread(target=run_loop, daemon=True)
    worker.start()
    assert ready.wait(2)

    invoked: list[tuple[int, object]] = []

    def fake_safe_invoke(fn: object) -> None:
        invoked.append((threading.get_ident(), storage.request_contextvar.get()))
        fn()  # type: ignore[operator]

    client = SimpleNamespace(
        is_deleted=False, request="req-context", safe_invoke=fake_safe_invoke
    )
    refreshes: list[int] = []
    monkeypatch.setattr(state.Client, "instances", {"cid": client})
    monkeypatch.setattr(state, "_LISTENERS", {"cid": [lambda: None]})
    monkeypatch.setattr(
        state, "notify_account_changed", lambda: refreshes.append(threading.get_ident())
    )
    monkeypatch.setattr(ui, "notify", lambda msg, **kwargs: None)
    state.set_ui_loop(loop)
    try:
        state.notify_credential_updated("助手凭证已回填")
        deadline = time.time() + 2
        while time.time() < deadline and not invoked:
            time.sleep(0.01)
        assert invoked, "跨线程通知未送达主 UI 循环"
        assert refreshes == [thread_ids["loop"]]
        assert invoked[0][0] == thread_ids["loop"]
        assert invoked[0][1] == "req-context"
    finally:
        state.set_ui_loop(None)
        loop.call_soon_threadsafe(loop.stop)
        worker.join(2)
        loop.close()


def test_notify_relay_submitted_dispatches_account_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回填成功事件把账号 id 投递给已订阅的回填弹窗。"""
    from app.ui import state

    received: list[int] = []
    client = SimpleNamespace(is_deleted=False, request=None, safe_invoke=lambda fn: fn())
    monkeypatch.setattr(state.Client, "instances", {"cid": client})
    monkeypatch.setattr(state, "_RELAY_LISTENERS", {"cid": [received.append]})
    state.notify_relay_submitted(7)
    assert received == [7]


def test_relay_dialog_closes_on_relay_done_event() -> None:
    """扫码回填弹窗必须订阅回填成功事件并自动关闭（无需手动刷新页面）。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    start = source.index("def open_relay_dialog")
    end = source.index("# ---------- 二维码投屏 ----------", start)
    block = source[start:end]
    assert "state.subscribe_relay_done(on_relay_done)" in block
    assert "dlg.close()" in block
    assert "state.unsubscribe_relay_done" in block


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
    session_results: dict[int, object] = {}

    def fake_check(*, account_id: int, settings) -> object:
        calls.append(account_id)
        result = object()
        session_results[account_id] = result
        return result

    def fake_preflight(*, account_id: int, settings, **_kw) -> str:
        return "登录态已失效，请先重新登录" if account_id == 1 else ""

    executed: list[str] = []

    def fake_run(
        *, account_id: int, activity_code: str, settings, on_step=None, session_result=None
    ) -> _FakeRecord:
        # 已探测的登录态结论必须透传给执行层，失效 skey 才能降级到 QC
        assert session_result is session_results[account_id]
        executed.append(f"{account_id}:{activity_code}")
        if on_step:
            on_step("步骤A", "running", "")
            on_step("步骤A", "success", "领取成功")
            on_step("步骤B", "skipped", "已领取过，跳过")
        return _FakeRecord("success")

    monkeypatch.setattr(services, "check_account_session", fake_check)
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
    assert [e.code for e in blocked] == ["a1", "a2"]  # 按活动分别上报拦截
    assert "重新登录" in blocked[0].message

    started = [e for e in events if e.kind == "task" and e.status == "running"]
    steps = [e for e in events if e.kind == "step"]
    done = [e for e in events if e.kind == "task" and e.status == "success"]
    assert len(started) == 1  # 任务一开始就上报，不必等完成
    assert [s.step_status for s in steps] == ["running", "success", "skipped"]
    assert all(s.task_id == started[0].task_id for s in steps)
    assert events.index(started[0]) < events.index(steps[0]) < events.index(done[0])


def test_run_batch_accounts_parallel_within_account_serial(monkeypatch) -> None:
    """不同账号真实并行（Barrier 同步），同一账号内活动严格串行且不并发。"""
    import threading
    import time
    from dataclasses import dataclass

    from app.ui import services

    @dataclass
    class _Account:
        id: int
        name: str

    @dataclass
    class _Record:
        status: str = "success"
        message: str = "领取成功"

    barrier = threading.Barrier(2, timeout=5)  # 两个账号必须同时抵达才算并行
    active_lock = threading.Lock()
    active_per_account: dict[int, int] = {}
    max_per_account: dict[int, int] = {}
    events: list[services.RunEvent] = []
    event_lock = threading.Lock()

    def _append_event(e: services.RunEvent) -> None:
        with event_lock:
            events.append(e)

    def fake_preflight(*, account_id: int, settings, **_kw) -> str:
        return ""

    def fake_run(
        *, account_id: int, activity_code: str, settings, on_step=None, session_result=None
    ) -> _Record:
        # 记录同账号并发峰值：正确实现下恒为 1
        with active_lock:
            active_per_account[account_id] = active_per_account.get(account_id, 0) + 1
            max_per_account[account_id] = max(
                max_per_account.get(account_id, 0), active_per_account[account_id]
            )
        try:
            # 两个账号的首个活动都抵达 Barrier 才放行；若被串行执行则必然超时，
            # 以此证明不同账号确实在同一时刻并行推进。
            if activity_code in ("a1", "b1"):
                barrier.wait()
            time.sleep(0.02)
            if on_step:
                on_step("领取", "success", "领取成功")
            return _Record()
        finally:
            with active_lock:
                active_per_account[account_id] -= 1

    from app.session_verify import STATUS_OK, SessionCheckResult

    monkeypatch.setattr(
        services,
        "check_account_session",
        lambda **_kw: SessionCheckResult(
            qc_status=STATUS_OK, qc_detail="有效",
            skey_status=STATUS_OK, skey_detail="有效",
        ),
    )
    monkeypatch.setattr(services, "preflight_session", fake_preflight)
    monkeypatch.setattr(services, "run_activity_for_account", fake_run)
    monkeypatch.setattr(services, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    monkeypatch.setattr(services, "notify_summary", lambda *a, **k: None)

    services.run_batch(
        [(1, "a1"), (1, "a2"), (2, "b1"), (2, "b2")],
        settings=object(),  # type: ignore[arg-type]
        on_event=lambda e: _append_event(e),
        max_workers=2,
    )

    # 每个账号的并发峰值都是 1 → 账号内串行
    assert max_per_account == {1: 1, 2: 1}
    # 四个任务都有 start 与 done，且步骤归属各自任务
    started = [e for e in events if e.status == "running" and e.kind == "task"]
    done = [e for e in events if e.status == "success" and e.kind == "task"]
    steps = [e for e in events if e.kind == "step"]
    assert len(started) == 4 and len(done) == 4 and len(steps) == 4
    assert {s.task_id for s in steps} == {e.task_id for e in done}


def test_run_batch_stop_is_reported_once(monkeypatch) -> None:
    """并发下中止只上报一条 stopped，其余 worker 安静退出。"""
    import threading
    from dataclasses import dataclass

    from app.ui import services

    @dataclass
    class _Account:
        id: int
        name: str

    @dataclass
    class _Record:
        status: str = "success"
        message: str = ""

    stop = threading.Event()
    stop.set()  # 一开始就要求中止

    from app.session_verify import STATUS_OK, SessionCheckResult

    monkeypatch.setattr(
        services,
        "check_account_session",
        lambda **_kw: SessionCheckResult(
            qc_status=STATUS_OK, qc_detail="有效",
            skey_status=STATUS_OK, skey_detail="有效",
        ),
    )
    monkeypatch.setattr(services, "preflight_session", lambda **k: "")
    monkeypatch.setattr(
        services, "run_activity_for_account", lambda **k: _Record()
    )
    monkeypatch.setattr(services, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    monkeypatch.setattr(services, "notify_summary", lambda *a, **k: None)

    events: list[services.RunEvent] = []
    services.run_batch(
        [(1, "a1"), (2, "b1")],
        settings=object(),  # type: ignore[arg-type]
        on_event=events.append,
        should_stop=stop.is_set,
        max_workers=2,
    )
    stopped = [e for e in events if e.status == "stopped"]
    assert len(stopped) == 1


def test_run_batch_single_worker_keeps_original_order(monkeypatch) -> None:
    """max_workers=1 时保持原有串行顺序，行为与历史版本一致。"""
    from dataclasses import dataclass

    from app.ui import services

    @dataclass
    class _Account:
        id: int
        name: str

    @dataclass
    class _Record:
        status: str = "success"
        message: str = ""

    order: list[str] = []
    from app.session_verify import STATUS_OK, SessionCheckResult

    monkeypatch.setattr(
        services,
        "check_account_session",
        lambda **_kw: SessionCheckResult(
            qc_status=STATUS_OK, qc_detail="有效",
            skey_status=STATUS_OK, skey_detail="有效",
        ),
    )
    monkeypatch.setattr(services, "preflight_session", lambda **k: "")
    monkeypatch.setattr(
        services,
        "run_activity_for_account",
        lambda *, account_id, activity_code, **k: order.append(f"{account_id}:{activity_code}")
        or _Record(),
    )
    monkeypatch.setattr(services, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")])
    monkeypatch.setattr(services, "notify_summary", lambda *a, **k: None)

    services.run_batch(
        [(1, "a1"), (1, "a2"), (2, "b1")],
        settings=object(),  # type: ignore[arg-type]
        on_event=lambda e: None,
        max_workers=1,
    )
    assert order == ["1:a1", "1:a2", "2:b1"]


def test_status_icon_mapping_includes_blocked() -> None:
    from app.ui import services

    assert services._STATUS_ICON["blocked"] == "⚠️"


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
    """活动设置页列表必须包含封装定义的免费活动（现由 definitions/*.json 提供）。"""
    items = services.activity_setting_items()
    by_code = {item.code: item for item in items}
    assert "dnf_bind_phone" in by_code  # definitions/*.json
    assert by_code["dnf_bind_phone"].source == "script"
    assert by_code["dnf_bind_phone"].filename == "dnf_bind_phone.json"
    assert "dnf_chronicle" in by_code  # definitions/*.json
    assert by_code["dnf_chronicle"].source == "script"
    assert by_code["dnf_chronicle"].filename == "dnf_chronicle.json"
    assert by_code["dnf_chronicle"].name


def test_dashboard_settings_button_only_for_activities_with_own_settings() -> None:
    """工作台设置按钮只给「有专属设置弹窗」的活动，按注册表识别。

    回归点：旧实现拿 source==script 当依据，结果编年史/镖局（builtin 专属设置）
    不显示、而普通脚本活动错误地显示了设置。新实现认 ACTIVITY_OWN_SETTINGS，
    与活动来源无关，新增活动只要注册就自动生效。
    """
    from pathlib import Path

    from app.ui.pages import dashboard_page

    registry = services.ACTIVITY_OWN_SETTINGS
    # 镖局保留自定义弹窗；编年史/百宝库改由活动自身 settings_schema 驱动
    assert "xinyue_escort" in registry
    assert services.has_own_settings("xinyue_escort") is True
    assert services.has_own_settings("dnf_chronicle") is True
    assert services.has_own_settings("dnf_bind_phone") is True
    # 一个没有专属设置的普通活动必须为 False
    assert services.has_own_settings("definitely_no_such_activity") is False

    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert src.count("if card.has_settings:") >= 2
    assert "card.has_settings" in src
    assert "card.configurable" not in src


def test_own_setting_registry_drives_activity_page_detail() -> None:
    """活动设置页详情区从注册表读文案，opener 映射与注册表 key 完全对齐。"""
    from pathlib import Path

    from app.ui.pages import activities_page

    registry = services.ACTIVITY_OWN_SETTINGS
    openers = activities_page._OWN_SETTING_OPENERS
    # 注册表里每个活动都必须有 opener，否则会出现「显示设置却没有按钮」
    assert set(registry) == set(openers)
    for spec in registry.values():
        assert spec.label and spec.description and spec.hint
    src = Path(activities_page.__file__).read_text(encoding="utf-8")
    assert "services.activity_settings_spec(code" in src
    assert "_OWN_SETTING_OPENERS.get(code" in src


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
    """三个主码按必扫优先：道聚城、助手、QQ 主态；论坛/心悦派生渠道后置。"""
    order = list(services.LOGIN_CHANNELS)
    assert order[:3] == ["djc", "helper", "qq"]
    assert order.index("helper") < order.index("bbs")
    assert order.index("qq") < order.index("bbs")
    assert order.index("qq") < order.index("xinyue")


def test_primary_qr_channels_without_step_numbers() -> None:
    assert services.PRIMARY_QR_CHANNELS == ("djc", "helper", "qq")
    # 登录渠道卡片不再在标题前加 ①②③ 数字序号
    assert not hasattr(services, "channel_step_no")
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "channel_step_no" not in source
    assert "render_card(\n                        title=st.label," in source


def test_channel_purpose_covers_all_channels() -> None:
    assert set(services.CHANNEL_PURPOSES) == set(services.LOGIN_CHANNELS)
    assert "自动补齐" in services.channel_purpose("bbs")
    assert "自动补齐" in services.channel_purpose("xinyue")
    assert services.channel_purpose("qq")
    assert services.channel_purpose("djc")
    assert services.channel_purpose("helper")


def test_login_guide_covers_scope_and_scan_purposes() -> None:
    """登录说明必须讲清本机处理边界、每个扫码用途，且不误导为完全不写本机。"""
    from app.ui.pages import accounts_page

    intro, sections = accounts_page.login_guide_sections()
    assert "本机" in intro and "不经过作者服务器" in intro
    titles = " ".join(title for title, *_ in sections)
    for key in ("QQ 主态", "道聚城", "助手", "论坛", "心悦", "云游戏"):
        assert key in titles, f"登录说明缺少扫码用途：{key}"
    # 每条都带本机/联网边界说明，避免只讲用途不讲数据处理
    assert all(boundary for _, _, boundary in sections)


def test_accounts_page_has_login_guide_button_without_three_step_bar() -> None:
    """账号页保留登录说明按钮；旧「添加账号→扫三个码」三步引导条已删除。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "登录说明" in source and "open_login_guide_dialog" in source, "登录说明按钮缺失"
    assert "查询绑定角色" in source and 'holder["role_query_btn"]' in source, "角色卡片查询入口缺失"
    # 验证登录态统一到工作台：本页不再有手动验证按钮/回调
    assert "do_check_all" not in source, "旧的合并检查回调应移除"
    assert "async def do_verify" not in source, "手动验证应移出账号页"
    assert "ah-channel-grid" in source, "双列渠道网格缺失"
    # 首次无账号强制添加已取代旧引导：三步引导条/扫三个码提示不再存在
    assert "refresh_guide" not in source
    assert 'holder["guide"]' not in source
    assert "ah-guide-card" not in source
    assert "扫三个码" not in source
    # 高级凭证/原始 key 展示已移除，普通用户不再被技术细节打扰
    assert "高级凭证（原始 key）" not in source


def test_theme_supports_wrapped_badges_channel_grid_and_dots() -> None:
    """主题样式支持徽章换行、双列渠道与登录态圆点；旧三步引导条样式已移除。"""
    from app.ui import theme

    source = Path(theme.__file__).read_text(encoding="utf-8")
    assert ".ah-channel-grid" in source
    assert ".ah-session-dots" in source and ".ah-dot-item" in source and ".ah-dot" in source
    assert ".ah-session-boxes" not in source and ".ah-mini" not in source
    assert ".ah-guide-step" not in source
    assert "grid-auto-rows: minmax(150px, auto)" in source
    assert ".ah-activity-tags" in source and "flex-wrap: wrap" in source


def test_own_setting_openers_all_open_dialog() -> None:
    """专属设置弹窗都必须真正 open()，否则齿轮点了没反应。"""
    from app.ui import (
        activity_settings_dialog,
        escort_settings,
    )

    for mod in (
        escort_settings,
        activity_settings_dialog,
    ):
        source = Path(mod.__file__).read_text(encoding="utf-8")
        assert "dlg.open()" in source, f"{mod.__name__} 的弹窗缺少 open() 调用"


def test_workbench_gear_opens_dialog_without_navigation() -> None:
    """工作台卡片设置齿轮应直接弹专属设置窗，不切到活动设置页。"""
    from app.ui.pages import activities_page, dashboard_page

    # 公共入口存在且能按 code 找到 opener
    assert callable(activities_page.open_own_settings)
    assert set(activities_page._OWN_SETTING_OPENERS) == set(
        services.ACTIVITY_OWN_SETTINGS
    )
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "activities_page.open_own_settings(" in src, "工作台齿轮未直弹设置窗"
    assert "大号优先" in src


def test_parse_record_details_handles_legacy_and_bad_data() -> None:
    assert services._parse_record_details(None) == []
    assert services._parse_record_details("not-json") == []
    assert services._parse_record_details('{"a": 1}') == []
    parsed = services._parse_record_details(
        '[{"label": "查询", "status": "success", "detail": "找到 2 项"}, {"x": 1}]'
    )
    assert parsed == [{"label": "查询", "status": "success", "detail": "找到 2 项"}]


def test_records_page_has_task_detail_actions_without_ai_advice() -> None:
    """运行记录每行可查看任务明细，不再提供 AI 排障入口。"""
    from app.ui.pages import records_page

    src = Path(records_page.__file__).read_text(encoding="utf-8")
    assert 'ui.button(icon="list_alt")' in src
    assert 'js_handler="() => emit(props.row)"' in src
    assert "def _show_detail_dialog" in src
    assert "task_card_html(task, open_details=True)" in src
    assert "auto_awesome" not in src and "AI 排障" not in src
    assert "fetch_record_advice" not in src and "can_show_ai_advice" not in src
    # 标题与筛选栏必须排在表格之前，打开页面就能筛选/清理
    assert src.index('ui.label("🕘 运行记录")') < src.index("table = ui.table(")


def test_check_accounts_health_runs_per_account_and_isolates_failures(monkeypatch) -> None:
    """批量体检跨账号并行、账号内串行；单账号失败不影响其他账号。"""
    import threading
    import time as time_mod

    from app.session_verify import STATUS_INVALID, STATUS_OK
    from app.ui import services

    class _Account:
        def __init__(self, aid: int, name: str) -> None:
            self.id = aid
            self.name = name

    monkeypatch.setattr(
        services,
        "list_accounts",
        lambda: [_Account(1, "A"), _Account(2, "B"), _Account(3, "C")],
    )

    def fake_session(account_id: int, settings) -> object:
        from app.session_verify import SessionCheckResult

        if account_id == 2:
            raise RuntimeError("boom")
        status = STATUS_INVALID if account_id == 3 else STATUS_OK
        return SessionCheckResult(
            qc_status=status, qc_detail="qc", skey_status=status, skey_detail="skey"
        )

    def fake_role(account_id: int, settings) -> object:
        return services.BoundRoleView(True, f"区服-角色{account_id}")

    monkeypatch.setattr(services, "check_account_session", fake_session)
    monkeypatch.setattr(services, "query_bound_dnf_role", fake_role)

    # 并发探针：两个账号的首个调用都在 barrier 上等，证明它们真的并行
    barrier = threading.Barrier(2, timeout=3)
    orig_session = fake_session
    entered: set[int] = set()
    lock = threading.Lock()

    def gated_session(account_id: int, settings) -> object:
        with lock:
            first = account_id not in entered
            entered.add(account_id)
        if first and account_id in (1, 3):
            barrier.wait()
        time_mod.sleep(0.02)
        return orig_session(account_id, settings)

    monkeypatch.setattr(services, "check_account_session", gated_session)

    result = services.check_accounts_health(object(), max_workers=2)  # type: ignore[arg-type]
    assert [h.account_id for h in result] == [1, 2, 3]
    assert result[0].overall_ok and result[0].role is not None
    assert result[1].error and "RuntimeError" in result[1].error
    assert result[1].role is not None  # 检测失败仍继续查角色
    assert not result[2].overall_ok and result[2].needs_attention


def test_check_accounts_health_respects_id_filter(monkeypatch) -> None:
    from app.ui import services

    class _Account:
        def __init__(self, aid: int, name: str) -> None:
            self.id = aid
            self.name = name

    monkeypatch.setattr(
        services, "list_accounts", lambda: [_Account(1, "A"), _Account(2, "B")]
    )
    called: list[int] = []

    def fake(account_id: int, name: str, settings) -> object:
        called.append(account_id)
        from app.session_verify import STATUS_OK, SessionCheckResult

        return services.AccountHealth(
            account_id=account_id,
            name=name,
            session=SessionCheckResult(
                qc_status=STATUS_OK, qc_detail="", skey_status=STATUS_OK, skey_detail=""
            ),
            role=services.BoundRoleView(False, "未绑定角色"),
        )

    monkeypatch.setattr(services, "_check_one_health", fake)
    result = services.check_accounts_health(object(), account_ids=[2], max_workers=2)  # type: ignore[arg-type]
    assert called == [2] and [h.account_id for h in result] == [2]


def test_activity_cards_merged_aggregates_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    """多账号活动卡片按 code 聚合：启用取并集，状态与份数汇总。"""
    from app.ui.services import ActivityCard

    def card(code: str, *, enabled: bool, status: str) -> ActivityCard:
        return ActivityCard(
            code=code, name=code, engine="python", available=True,
            unavailable_reason="", description="", homepage="", window_status="长期有效",
            enabled=enabled, last_status=status, last_message="", last_time="",
        )

    by_account = {
        1: [card("a", enabled=True, status="success"), card("b", enabled=False, status="failed")],
        2: [card("a", enabled=False, status="success"), card("b", enabled=True, status="success")],
    }
    def fake_cards(aid, settings, *, last_records=None):  # type: ignore[no-untyped-def]
        return by_account.get(aid, [])

    monkeypatch.setattr(services, "activity_cards", fake_cards)
    merged = services.activity_cards_merged([1, 2], object())  # type: ignore[arg-type]
    assert [c.code for c in merged] == ["a", "b"]
    a, b = merged
    assert a.enabled is True  # 任一账号启用
    assert a.last_status == "success" and a.run_summary == "成功 2"
    assert b.enabled is True
    assert b.last_status == "failed" and b.run_summary == "成功 1 · 失败 1"


def test_activity_cards_merged_empty() -> None:
    assert services.activity_cards_merged([], object()) == []  # type: ignore[arg-type]


def test_last_records_batch_query_returns_latest_per_account_and_activity() -> None:
    """批量取最新记录：2 条 SQL 覆盖全部 (账号, 活动)，不随账号×活动线性增长。"""
    from sqlalchemy import event

    from app.db import Base, create_session, get_engine, init_db
    from app.models import GameAccount, RunRecord

    init_db("sqlite:///:memory:")
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        a1 = GameAccount(name="A1", uin="o10001")
        a2 = GameAccount(name="A2", uin="o10002")
        db.add_all([a1, a2])
        db.flush()
        db.add_all(
            [
                RunRecord(game_account_id=a1.id, activity_code="a", status="failed"),
                RunRecord(game_account_id=a1.id, activity_code="a", status="success"),
                RunRecord(game_account_id=a1.id, activity_code="b", status="skipped"),
                RunRecord(game_account_id=a2.id, activity_code="a", status="success"),
            ]
        )
        db.commit()

    statements: list[str] = []

    @event.listens_for(get_engine(), "before_cursor_execute")
    def _collect(_conn, _cursor, statement, *_args):  # type: ignore[no-untyped-def]
        statements.append(statement)

    result = services._last_records([a1.id, a2.id], object())  # type: ignore[arg-type]
    assert len(statements) == 2
    assert result[(a1.id, "a")].status == "success"
    assert result[(a1.id, "b")].status == "skipped"
    assert result[(a2.id, "a")].status == "success"
    assert (a2.id, "b") not in result


def test_browser_kernel_ready_detects_and_prompts_to_launcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """内核入口先检测：装了直接放行，没装弹窗提示回启动窗口下载，绝不自动下载。"""
    from app.desktop import browser_manager
    from app.sessions.browser import KERNEL_MISSING_HINT
    from app.ui.pages import accounts_page

    opened: list[str] = []

    class _Elem:
        def __enter__(self) -> _Elem:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def classes(self, *_a: object, **_k: object) -> _Elem:
            return self

        def style(self, *_a: object, **_k: object) -> _Elem:
            return self

        def props(self, *_a: object, **_k: object) -> _Elem:
            return self

        def open(self) -> None:
            opened.append("dialog")

        def close(self) -> None:
            return None

    fake_ui = SimpleNamespace(
        dialog=_Elem,
        card=_Elem,
        label=lambda *_a, **_k: _Elem(),
        icon=lambda *_a, **_k: _Elem(),
        button=lambda *_a, **_k: _Elem(),
    )
    monkeypatch.setattr(accounts_page, "ui", fake_ui)
    monkeypatch.setattr(accounts_page, "root_dialog", _Elem)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: True)
    assert accounts_page.browser_kernel_ready() is True
    assert opened == []

    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: False)
    assert accounts_page.browser_kernel_ready() is False
    assert opened == ["dialog"]
    assert "启动窗口" in KERNEL_MISSING_HINT


def test_kernel_based_login_entries_require_kernel_and_no_wechat_login() -> None:
    """QQ 主态/道聚城备用登录先检测内核；Web 端不再提供微信登录。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert source.count("if not browser_kernel_ready():") >= 4
    for marker in (
        "(*second, do_qr_browser)",
        "(*second, do_djc_browser)",
        "await with_account(services.do_qc_login)",
        "def do_djc_browser",
    ):
        assert marker in source
    # 弹窗内部旧备用按钮已移除，统一到渠道行上的第二个按钮
    for removed in ("备用：浏览器扫码", "备用：网页回填"):
        assert removed not in source
    for removed in (
        "open_wechat_url_dialog",
        "open_wechat_relay_dialog",
        "微信链接回填",
        "微信云游戏票据",
        "微信",
    ):
        assert removed not in source, f"Web 端不应残留微信登录元素：{removed}"


def test_dialog_helpers_do_not_nest_second_dialog() -> None:
    """root_dialog() 已是 dialog 上下文，再写 ui.dialog() 会把弹窗挂错槽导致点击无效。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "with root_dialog(), ui.dialog()" not in source
    assert "with root_dialog() as dlg, ui.card()" in source
    # COLG 扫码登录弹窗与内核提示弹窗都必须使用正确写法
    start = source.index("def open_colg_cookie_dialog")
    block = source[start : start + 4500]
    assert "with root_dialog() as dlg" in block
    assert "with root_dialog(), ui.dialog()" not in block


def test_login_success_auto_refreshes_and_rechecks() -> None:
    """头像/扫码登录成功后要自动刷新并复检，主态立即变绿，无需手动点检测。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    # with_account、浏览器扫码、账密登录成功后统一走收尾
    assert source.count("await refresh_after_login(") >= 3
    start = source.index("async def refresh_after_login")
    block = source[start : start + 1200]
    assert "pending_channels(aid)" in block
    assert "channels=channels" in block
    assert "state.set_selected_account_id(aid)" in block
    assert "verify_session" in block
    assert "apply_verify_result" in block
    # 收尾里未复检前先刷新账号与凭证，让页面立刻有反馈
    for call in (
        "refresh_accounts()",
        "refresh_credentials(trigger_verify=False)",
        "ui.notify(message",
    ):
        assert call in block
    # 浏览器扫码成功后也立即通知徽章/凭证刷新
    qr_start = source.rindex("    async def do_qr_browser()")
    qr_block = source[qr_start : qr_start + 1400]
    assert "await refresh_after_login(" in qr_block


def test_browser_kernel_ready_hints_driver_when_system_browser_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有系统浏览器仅缺驱动时，弹窗要明说是缺驱动并指向「下载浏览器」补驱动。"""
    from app.desktop import browser_manager
    from app.ui.pages import accounts_page

    texts: list[str] = []
    opened: list[str] = []

    class _Elem:
        def __enter__(self) -> _Elem:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def classes(self, *_a: object, **_k: object) -> _Elem:
            return self

        def style(self, *_a: object, **_k: object) -> _Elem:
            return self

        def props(self, *_a: object, **_k: object) -> _Elem:
            return self

        def open(self) -> None:
            opened.append("dialog")

        def close(self) -> None:
            return None

    def _label(text: str = "", *_a: object, **_k: object) -> _Elem:
        texts.append(str(text))
        return _Elem()

    fake_ui = SimpleNamespace(
        dialog=_Elem,
        card=_Elem,
        label=_label,
        icon=lambda *_a, **_k: _Elem(),
        button=lambda *_a, **_k: _Elem(),
    )
    monkeypatch.setattr(accounts_page, "ui", fake_ui)
    monkeypatch.setattr(accounts_page, "root_dialog", _Elem)
    monkeypatch.setattr(browser_manager, "chromium_installed", lambda: False)
    monkeypatch.setattr(browser_manager, "system_browser_label", lambda: "Microsoft Edge")

    assert accounts_page.browser_kernel_ready() is False
    assert opened == ["dialog"]
    joined = "\n".join(texts)
    assert "缺少浏览器驱动" in joined
    assert "Microsoft Edge" in joined
    # 无启动器（源码 / 容器）给 CLI 安装命令，不把用户指向不存在的启动器入口
    assert "browser-kernel --install" in joined
    assert "不需要下载 Chromium" in joined

    # 打包桌面版指向启动器「管理内核」页
    import app.paths as paths_mod

    texts.clear()
    monkeypatch.setattr(paths_mod, "is_frozen", lambda: True)
    assert accounts_page.browser_kernel_ready() is False
    joined_frozen = "\n".join(texts)
    assert "启动窗口" in joined_frozen
    assert "管理内核" in joined_frozen and "安装驱动" in joined_frozen


def test_primary_channels_have_official_and_backup_buttons() -> None:
    """三个主渠道各两个按钮：QQ 官方登录 + 网页/浏览器/扫码回填备用入口。"""
    assert services.PRIMARY_CHANNEL_ACTIONS == {
        "qq": (("QQ 官方登录", "qr_code_2"), ("浏览器登录", "language")),
        "djc": (("QQ 官方登录", "qr_code_2"), ("浏览器登录", "language")),
        "helper": (("QQ 官方登录", "qr_code_2"), ("扫码回填登录", "qr_code_scanner")),
    }
    # 同名动作图标全站一致：三个「QQ 官方登录」同一图标
    assert {v[0][1] for v in services.PRIMARY_CHANNEL_ACTIONS.values()} == {"qr_code_2"}
    assert {v[1][1] for k, v in services.PRIMARY_CHANNEL_ACTIONS.items() if k != "helper"} == {
        "language"
    }
    assert (
        services.HELPER_LOGIN_NOTE
        == "QQ 官方登录会挤掉手机的应用，扫码回填的不会挤掉手机"
    )
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "primary_channel_buttons" in source
    assert "HELPER_LOGIN_NOTE" in source
    # 主渠道不再显示「待配置」技术键名
    assert "待配置" not in source
    # 旧「备用登录方式」整块（助手网页回填/QC导入/QC清除/助手链接/手机自动抓取/写入凭证）已移除
    for removed in (
        "备用登录方式",
        "助手网页回填",
        "QC导入",
        "QC清除",
        "助手链接",
        "手机自动抓取",
        "写入凭证",
        "open_qc_import_dialog",
        "do_qc_clear",
        "open_helper_cdp_dialog",
    ):
        assert removed not in source, f"应移除旧入口：{removed}"


def test_accounts_page_colg_after_helper_and_role_panel_on_right() -> None:
    """COLG 行紧跟助手凭证；道聚城绑定角色紧跟「登录渠道」标题右侧，不底部单开卡片。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    # COLG 与三个主渠道渲染在同一网格里，且在助手凭证之后
    start = source.index("def refresh_credentials")
    end = source.index("def refresh_extra_credentials", start)
    block = source[start:end]
    assert "ah-channel-grid" in block
    assert "COLG 论坛 Cookie" in block
    assert 'holder["colg_area"]' not in source
    assert block.index("if not services.is_primary_channel") < block.index("COLG 论坛 Cookie")
    assert "ah-role-inline" in source
    # 角色区在「登录渠道」标题同一行：紧跟标题，位于右侧操作按钮之前
    layout_start = source.index('_header("登录渠道", "🔑")')
    layout_end = source.index("holder[\"cred_area\"]", layout_start)
    header_block = source[layout_start:layout_end]
    assert 'holder["role_query_btn"]' in header_block
    assert 'holder["role_area"]' in header_block
    assert header_block.index('holder["role_area"]') < header_block.index(
        'holder["verify_btn"]'
    )
    # 页面底部不再单独建「道聚城绑定角色」卡片
    assert "# 卡片 2：道聚城绑定角色" not in source


def test_bound_role_auto_shows_after_djc_login_and_verify() -> None:
    """道聚城登录成功后自动显示绑定角色；手动登录态检测通过时也同步显示。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    # 道聚城扫码成功分支
    djc_start = source.index("def open_djc_qr_dialog")
    djc_block = source[djc_start : djc_start + 2600]
    assert "query_role_silent(aid)" in djc_block
    # 手动检测
    verify_start = source.index("async def manual_verify")
    verify_block = source[verify_start : verify_start + 1800]
    assert "result.qc_status == STATUS_OK" in verify_block
    assert "await query_role_silent(aid)" in verify_block
    # 浏览器/官方登录统一收尾
    login_start = source.index("async def refresh_after_login")
    login_block = source[login_start : login_start + 1300]
    assert "await query_role_silent(aid)" in login_block


def test_login_channel_header_buttons_share_same_style() -> None:
    """「登录渠道」标题行的按钮（自选大区/查询绑定角色/登录态检测/登录说明/登录设置）版式一致。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    start = source.index('_header("登录渠道", "🔑")')
    end = source.index('holder["cred_area"]', start)
    block = source[start:end]
    assert block.count('props("outline size=sm")') == 5
    for label in ("自选大区", "查询绑定角色", "登录态检测", "登录说明", "登录设置"):
        assert label in block


def test_colg_card_matches_primary_channel_card_style() -> None:
    """四张渠道卡片共用同一渲染函数与结构：状态+标题 / 说明 / 底部按钮行。"""
    from app.ui.pages import accounts_page

    source = Path(accounts_page.__file__).read_text(encoding="utf-8")
    start = source.index("def refresh_credentials")
    end = source.index("def refresh_extra_credentials", start)
    block = source[start:end]
    # 统一渲染函数 render_card，主渠道与 COLG 都调用它
    assert "def render_card(" in block
    assert block.count("render_card(") >= 3
    assert "title=\"COLG 论坛 Cookie\"" in block
    assert '"浏览器登录", "language", open_colg_cookie_dialog' in block
    # 卡片内部结构：标题行、说明行、底部等宽按钮行
    assert "ah-channel-head w-full no-wrap" in block
    assert "ah-channel-desc" in block
    assert "ah-channel-actions w-full no-wrap" in block
    assert "ah-channel-action" in block
    assert 'size="18px"' in block
    # 主操作实心、次操作描边；就绪后统一描边
    assert '"unelevated size=sm color=primary"' in block
    assert '"outline size=sm"' in block


def test_channel_cards_use_two_by_two_grid() -> None:
    """四张卡片按 2 列 × 2 行排布，不再横着挤成一行；窄屏退回单列。"""
    from app.ui import theme

    css = Path(theme.__file__).read_text(encoding="utf-8")
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in css
    assert "align-items: stretch" in css
    assert ".ah-channel-card" not in css  # 不额外分叉样式，避免卡片两套外观
    assert ".ah-channel-actions" in css and "margin-top: auto" in css
    assert "@media (max-width: 720px)" in css


def test_brand_name_is_consistent_across_entrypoints() -> None:
    """展示名称统一为「阿拉德小管家」，技术包名/数据目录保持不变。"""
    from app.desktop import launcher
    from app.ui import app as ui_app
    from app.ui.pages import onboarding_page

    sources = [
        Path(ui_app.__file__),
        Path(onboarding_page.__file__),
        Path(launcher.__file__),
        Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py",
        Path(__file__).resolve().parents[1] / "packaging" / "dnf-helper.spec",
    ]
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "阿拉德小管家" in text, path.name
        assert "蚊子腿助手" not in text and "DNF Helper" not in text, path.name
    assert launcher.WINDOW_TITLE == "阿拉德小管家"


def test_create_dialog_uses_dialog_instance_not_context_manager() -> None:
    """新建脚本弹窗必须绑定 ui.dialog 实例，误用上下文管理器会导致 .open() 报错。"""
    from app.ui.pages import activities_page

    src = Path(activities_page.__file__).read_text(encoding="utf-8")
    block = src.split("def show_create_dialog() -> None:", 1)[1]
    assert "with root_dialog() as dialog," in block
    assert "dialog = root_dialog()" not in block
    assert "dialog.open()" in block
