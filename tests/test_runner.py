"""执行引擎（runner）测试：通过替换注册表中的活动实现，隔离网络。"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import select

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import _REGISTRY
from app.config import Settings
from app.db import Base, create_session, get_engine, init_db
from app.models import GameAccount, LoginSession, RunRecord
from app.runner import RunnerError, preflight_session, run_activity_for_account
from app.security import encrypt_secret

SECRET_KEY = "test-secret"
CODE_OK = "fake_ok"
CODE_SHORT_CIRCUIT = "fake_short_circuit"
CODE_BUSINESS_FAIL = "fake_business_fail"
CODE_CRASH = "fake_crash"
CODE_BOOM = "fake_boom"
CODE_ENDED = "fake_ended"
CODE_FUTURE = "fake_future"


class _EndedActivity(Activity):
    code = CODE_ENDED
    name = "已结束活动"
    start_time = "2020-01-01 00:00:00"
    end_time = "2020-12-31 23:59:59"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        raise AssertionError("窗口外活动不应执行")


class _FutureActivity(Activity):
    code = CODE_FUTURE
    name = "未开始活动"
    start_time = "2099-01-01 00:00:00"
    end_time = "2099-12-31 23:59:59"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        raise AssertionError("窗口外活动不应执行")


class _OkActivity(Activity):
    code = CODE_OK
    name = "成功活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        return ActivityResult(True, "执行完成", details=["步骤一", "步骤二"])


class _ShortCircuitActivity(Activity):
    code = CODE_SHORT_CIRCUIT
    name = "条件不足活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        return ActivityResult(False, "缺少登录态", category=ErrorKind.NOT_ELIGIBLE.value)


class _BusinessFailActivity(Activity):
    code = CODE_BUSINESS_FAIL
    name = "业务失败活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        raise ActivityError(
            "接口返回失败", kind=ErrorKind.RISK_CONTROL, details=["已完成步骤"]
        )


class _CrashActivity(Activity):
    code = CODE_CRASH
    name = "崩溃活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        raise RuntimeError("boom")


class _BoomHttp:
    def close(self) -> None:
        raise RuntimeError("close failed")


class _BoomActivity(Activity):
    code = CODE_BOOM
    name = "收尾异常活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        ctx.http = _BoomHttp()  # type: ignore[assignment]
        return ActivityResult(True, "先成功，再让 close 失败")


_FAKES: list[type[Activity]] = [
    _EndedActivity,
    _FutureActivity,
    _OkActivity,
    _ShortCircuitActivity,
    _BusinessFailActivity,
    _CrashActivity,
    _BoomActivity,
]


@pytest.fixture()
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'runner.db'}"


@pytest.fixture()
def seeded(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    init_db(db_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        account = GameAccount(name="大号", uin="o10001")
        db.add(account)
        db.flush()
        db.add(
            LoginSession(
                game_account_id=account.id,
                skey_enc=encrypt_secret("@skey123", SECRET_KEY),
                openid_enc=encrypt_secret("openid-1", SECRET_KEY),
                access_token_enc=encrypt_secret("token-1", SECRET_KEY),
            )
        )
        db.commit()
        account_id = account.id

    for fake in _FAKES:
        monkeypatch.setitem(_REGISTRY, fake.code, fake)
    yield account_id


def _settings(secret_key: str = SECRET_KEY) -> Settings:
    return Settings(_env_file=None, secret_key=secret_key)


def _run(account_id: int, code: str) -> RunRecord:
    return run_activity_for_account(
        account_id=account_id,
        activity_code=code,
        settings=_settings(),
    )


def _records() -> list[RunRecord]:
    with create_session() as db:
        return list(db.execute(select(RunRecord).order_by(RunRecord.id)).scalars())


def test_unknown_account_raises(seeded: int) -> None:
    with pytest.raises(RunnerError, match="账号不存在"):
        _run(999, CODE_OK)


def test_missing_login_session_raises(db_url: str) -> None:
    init_db(db_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        db.add(GameAccount(name="小号", uin="o20002"))
        db.commit()
        account_id = db.execute(select(GameAccount)).scalar_one().id

    with pytest.raises(RunnerError, match="未导入登录态"):
        _run(account_id, CODE_OK)
    assert _records() == []


def test_unknown_activity_raises(seeded: int) -> None:
    with pytest.raises(RunnerError, match="未知活动"):
        _run(seeded, "not_registered")
    assert _records() == []


def test_window_outside_raises(seeded: int) -> None:
    with pytest.raises(RunnerError, match="已结束"):
        _run(seeded, CODE_ENDED)
    with pytest.raises(RunnerError, match="未开始"):
        _run(seeded, CODE_FUTURE)
    assert _records() == []


def test_decrypt_failure_raises(seeded: int) -> None:
    with pytest.raises(RunnerError, match="解密失败"):
        run_activity_for_account(
            account_id=seeded,
            activity_code=CODE_OK,
            settings=_settings("another-key"),
        )
    assert _records() == []


def test_success_record(seeded: int) -> None:
    record = _run(seeded, CODE_OK)
    assert record.status == "success"
    assert record.category == ""
    assert record.message == "执行完成｜步骤一；步骤二"
    assert record.finished_at is not None
    assert record.details_json is not None
    fallback_steps = json.loads(record.details_json)
    assert [s["detail"] for s in fallback_steps] == ["步骤一", "步骤二"]
    assert len(_records()) == 1


def test_record_persists_terminal_step_details(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """运行记录保存步骤明细：running 中间态不落库，终态按顺序保留。"""

    class _StepActivity(Activity):
        code = "fake_steps"
        name = "步骤活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            ctx.on_step("查询状态", "running", "")
            ctx.on_step("查询状态", "success", "找到 2 项")
            ctx.on_step("领取奖励", "skipped", "今日已领")
            return ActivityResult(True, "处理完成", details=["找到 2 项", "今日已领"])

    monkeypatch.setitem(_REGISTRY, _StepActivity.code, _StepActivity)
    record = _run(seeded, _StepActivity.code)
    assert record.status == "success"
    assert record.details_json is not None
    steps = json.loads(record.details_json)
    assert steps == [
        {"label": "查询状态", "status": "success", "detail": "找到 2 项"},
        {"label": "领取奖励", "status": "skipped", "detail": "今日已领"},
    ]


def test_running_record_releases_write_lock_during_activity(
    seeded: int, db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """活动执行期间不能持有 SQLite 写事务，否则并行账号写库会 database is locked。"""
    import sqlite3

    db_path = db_url.removeprefix("sqlite:///")
    probe: dict[str, object] = {"acquired": False}

    class _LockProbeActivity(Activity):
        code = "fake_lock_probe"
        name = "锁探测活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            conn = sqlite3.connect(db_path, timeout=0.2)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.rollback()
                probe["acquired"] = True
            finally:
                conn.close()
            return ActivityResult(True, "执行完成")

    monkeypatch.setitem(_REGISTRY, _LockProbeActivity.code, _LockProbeActivity)
    record = _run(seeded, _LockProbeActivity.code)
    assert probe["acquired"] is True
    assert record.status == "success"


def test_short_circuit_result_is_skipped(seeded: int) -> None:
    """条件未满足（NOT_ELIGIBLE）属于可预期跳过，不再算失败。"""
    record = _run(seeded, CODE_SHORT_CIRCUIT)
    assert record.status == "skipped"
    assert record.category == ErrorKind.NOT_ELIGIBLE.value
    assert record.message == "缺少登录态"


def test_explicit_skip_result_is_skipped(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """活动用 ActivityResult.skip() 显式声明跳过时，落库为 skipped。"""

    class _SkipActivity(Activity):
        code = "fake_skip"
        name = "跳过活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            return ActivityResult.skip("已领取过，跳过", details=["无奖励"])

    monkeypatch.setitem(_REGISTRY, _SkipActivity.code, _SkipActivity)
    record = _run(seeded, _SkipActivity.code)
    assert record.status == "skipped"
    assert record.category == ""
    assert record.message == "已领取过，跳过｜无奖励"


def test_already_done_error_is_skipped(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ALREADY_DONE 异常属于可预期跳过。"""

    class _DoneActivity(Activity):
        code = "fake_done"
        name = "已达成活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            raise ActivityError("今日已达上限", kind=ErrorKind.ALREADY_DONE)

    monkeypatch.setitem(_REGISTRY, _DoneActivity.code, _DoneActivity)
    record = _run(seeded, _DoneActivity.code)
    assert record.status == "skipped"
    assert record.category == ErrorKind.ALREADY_DONE.value


def test_activity_error_maps_kind_and_details(seeded: int) -> None:
    record = _run(seeded, CODE_BUSINESS_FAIL)
    assert record.status == "failed"
    assert record.category == ErrorKind.RISK_CONTROL.value
    assert record.message == "接口返回失败｜已完成步骤"


def test_unexpected_exception_is_internal(seeded: int) -> None:
    record = _run(seeded, CODE_CRASH)
    assert record.status == "failed"
    assert record.category == ErrorKind.INTERNAL.value
    assert "RuntimeError: boom" in (record.message or "")


def test_close_failure_does_not_break_record(seeded: int) -> None:
    record = _run(seeded, CODE_BOOM)
    assert record.status == "success"
    assert len(_records()) == 1


def test_message_is_truncated(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    long_detail = "x" * 5000

    class _LongActivity(Activity):
        code = "fake_long"
        name = "超长详情活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            return ActivityResult(True, "完成", details=[long_detail])

    monkeypatch.setitem(_REGISTRY, _LongActivity.code, _LongActivity)
    record = _run(seeded, _LongActivity.code)
    assert record.message is not None
    assert len(record.message) < 2100
    assert record.message.endswith("…")


def test_device_id_generated_and_stable(seeded: int) -> None:
    _run(seeded, CODE_OK)
    with create_session() as db:
        first = db.execute(select(LoginSession)).scalar_one().device_id
    assert first

    _run(seeded, CODE_OK)
    with create_session() as db:
        assert db.execute(select(LoginSession)).scalar_one().device_id == first


# ---- 执行前登录态预检 ----


def test_preflight_passes_when_session_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.session_verify import STATUS_OK, SessionCheckResult

    def _fake_check(*, account_id: int, settings: Settings) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_OK,
            qc_detail="有效",
            skey_status=STATUS_OK,
            skey_detail="有效",
        )

    monkeypatch.setattr("app.runner.check_account_session", _fake_check)
    assert preflight_session(account_id=1, settings=_settings()) == ""


def test_preflight_blocks_when_session_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runner import preflight_session
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    def _fake_check(*, account_id: int, settings: Settings) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_INVALID,
            qc_detail="登录态已失效",
            skey_status=STATUS_OK,
            skey_detail="有效",
        )

    monkeypatch.setattr("app.runner.check_account_session", _fake_check)
    reason = preflight_session(account_id=1, settings=_settings())
    assert reason
    assert "登录态已失效" in reason
    assert "道聚城态" in reason
    assert "qc-login" in reason


def test_preflight_default_ignores_optional_skey_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """默认预检不因可选的 QQ 主态失效拦截（主态仅小酱油周礼包必须）。"""
    from app.runner import preflight_session
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="登录态已失效：请先登录",
    )
    monkeypatch.setattr("app.runner.check_account_session", lambda **_kw: result)
    assert preflight_session(account_id=1, settings=_settings()) == ""


def test_preflight_passes_when_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """未导入 QC 或网络异常（unknown）不拦截，避免误杀纯凭证活动。"""
    from app.runner import preflight_session
    from app.session_verify import STATUS_OK, STATUS_UNKNOWN, SessionCheckResult

    def _fake_check(*, account_id: int, settings: Settings) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_UNKNOWN,
            qc_detail="未导入",
            skey_status=STATUS_OK,
            skey_detail="有效",
        )

    monkeypatch.setattr("app.runner.check_account_session", _fake_check)
    assert preflight_session(account_id=1, settings=_settings()) == ""


def test_preflight_does_not_block_on_helper_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    """助手失效只进检测报告，不连带拦掉不依赖助手的活动。"""
    from app.runner import preflight_session
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    def _fake_check(*, account_id: int, settings: Settings) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_OK,
            qc_detail="有效",
            skey_status=STATUS_OK,
            skey_detail="有效",
            helper_status=STATUS_INVALID,
            helper_detail="登录态失效，请重新登录",
        )

    monkeypatch.setattr("app.runner.check_account_session", _fake_check)
    assert preflight_session(account_id=1, settings=_settings()) == ""


def test_preflight_reports_check_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runner import preflight_session
    from app.session_verify import SessionCheckResult

    def _fake_check(*, account_id: int, settings: Settings) -> SessionCheckResult:
        raise RunnerError("该账号未导入登录态")

    monkeypatch.setattr("app.runner.check_account_session", _fake_check)
    reason = preflight_session(account_id=1, settings=_settings())
    assert "登录态检查失败" in reason


def test_device_id_persists_across_contexts(seeded: int) -> None:
    """UI 调试构建 ctx 后 commit，device_id 应稳定复用而非每次新生成。"""
    from app.accounts import get_activity_extra, set_activity_extra
    from app.runner import build_activity_context

    set_activity_extra(seeded, CODE_OK, {"goods_id": "753"})
    assert get_activity_extra(seeded, CODE_OK) == {"goods_id": "753"}

    with create_session() as db:
        ctx1 = build_activity_context(db, seeded, _settings(), activity_code=CODE_OK)
        db.commit()
        first = ctx1.device_id
        extra1 = ctx1.credentials.get("activity_extra.goods_id")
        ctx1.close()

    with create_session() as db:
        ctx2 = build_activity_context(db, seeded, _settings(), activity_code=CODE_OK)
        db.commit()
        assert ctx2.device_id == first
        assert ctx2.credentials.get("activity_extra.goods_id") == extra1 == "753"
        ctx2.close()


def test_preflight_per_activity_does_not_block_skey_independent_activities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """skey 失效时只拦依赖 skey 的活动，道聚城/论坛/心悦/助手活动继续可跑。"""
    from app.runner import preflight_session
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="登录态已失效：请先登录",
        helper_status=STATUS_OK,
        helper_detail="有效",
    )
    monkeypatch.setattr(
        "app.runner.check_account_session", lambda **_kw: result
    )
    settings = _settings()
    assert preflight_session(
        account_id=1, settings=settings, activity_code="xiaojiangyou", result=result
    )
    for code in (
        "dnf_bind_phone",
        "dnf_recall_guide",
        "dnf_luodiye",
        "dnf_dengxianlu",
        "djc_daily_sign",
        "dnf_bbs_signin",
        "dnf_chronicle",
        "xinyue_battle_ground",
        "xinyue_escort",
        "dnf_netbar_privilege",
        "dnf_sword_campaign",
        "xinyue_shangguang_cup",
        "dnf_cover_challenge",
        "start_dnf_cloud_welfare",
    ):
        assert (
            preflight_session(
                account_id=1, settings=settings, activity_code=code, result=result
            )
            == ""
        ), code


def test_preflight_per_activity_blocks_helper_when_helper_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """助手失效只拦助手活动，不影响道聚城/论坛/心悦活动。"""
    from app.runner import preflight_session
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    result = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_OK,
        skey_detail="有效",
        helper_status=STATUS_INVALID,
        helper_detail="登录态失效，请重新登录",
    )
    monkeypatch.setattr("app.runner.check_account_session", lambda **_kw: result)
    settings = _settings()
    assert preflight_session(
        account_id=1, settings=settings, activity_code="dnf_chronicle", result=result
    )
    assert (
        preflight_session(
            account_id=1, settings=settings, activity_code="djc_daily_sign", result=result
        )
        == ""
    )


def test_build_activity_context_clears_invalid_skey_for_qc_fallback(seeded: int) -> None:
    """已知 skey 失效时不再传给认证层，让 skey|qc 活动走 QC 托管而不是报 101。"""
    from app.runner import build_activity_context
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    invalid = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="登录态已失效",
    )
    with create_session() as db:
        ctx = build_activity_context(db, seeded, _settings(), session_result=invalid)
        assert ctx.skey == ""
        assert ctx.openid == "openid-1"
        assert ctx.access_token == "token-1"
        ctx.close()

    ok = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_OK,
        skey_detail="有效",
    )
    with create_session() as db:
        ctx = build_activity_context(db, seeded, _settings(), session_result=ok)
        assert ctx.skey == "@skey123"
        ctx.close()


def test_run_activity_for_account_forwards_session_result(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.activities.base import Activity, ActivityContext, ActivityResult
    from app.runner import run_activity_for_account
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    seen: list[str] = []

    class _CaptureActivity(Activity):
        code = "fake_capture_skey"
        name = "捕获 skey"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            seen.append(ctx.skey)
            return ActivityResult(True, "ok")

    monkeypatch.setitem(_REGISTRY, _CaptureActivity.code, _CaptureActivity)
    invalid = SessionCheckResult(
        qc_status=STATUS_OK,
        qc_detail="有效",
        skey_status=STATUS_INVALID,
        skey_detail="登录态已失效",
    )
    record = run_activity_for_account(
        account_id=seeded,
        activity_code=_CaptureActivity.code,
        settings=_settings(),
        session_result=invalid,
    )
    assert record.status == "success"
    assert seen == [""]


def test_result_status_maps_login_invalid_to_blocked() -> None:
    """结果状态：登录失效→警告(blocked)，条件不满足→跳过，业务失败→失败。"""
    from app.runner import _result_status

    assert _result_status(ActivityResult(True, "ok")) == "success"
    assert _result_status(ActivityResult(True, "ok", skipped=True)) == "skipped"
    assert (
        _result_status(
            ActivityResult(False, "条件不足", category=ErrorKind.NOT_ELIGIBLE.value)
        )
        == "skipped"
    )
    assert (
        _result_status(
            ActivityResult(False, "登录失效", category=ErrorKind.LOGIN_INVALID.value)
        )
        == "blocked"
    )
    assert (
        _result_status(ActivityResult(False, "失败", category=ErrorKind.SERVER.value))
        == "failed"
    )


def test_login_invalid_activity_error_is_warning_not_failure(
    seeded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """执行中遇到登录态失效 → 警告(blocked)，不再记成红色失败。"""

    class _LoginExpiredActivity(Activity):
        code = "fake_login_expired"
        name = "登录失效活动"

        def run(self, ctx: ActivityContext) -> ActivityResult:
            raise ActivityError(
                "登录态失效", kind=ErrorKind.LOGIN_INVALID, details=["查询状态"]
            )

    monkeypatch.setitem(_REGISTRY, _LoginExpiredActivity.code, _LoginExpiredActivity)
    record = _run(seeded, _LoginExpiredActivity.code)
    assert record.status == "blocked"
    assert record.category == "login_invalid"
