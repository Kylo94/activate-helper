"""登录方式与账密自动重登测试（不触网）。"""

from pathlib import Path

import pytest

from app.accounts import create_account, list_credentials, set_credential
from app.config import Settings
from app.db import ensure_schema, init_db
from app.sessions.relogin import (
    DEFAULT_MODE,
    LOGIN_PASSWORD_KEY,
    auto_relogin,
    clear_login_password,
    get_login_mode,
    has_login_password,
    set_login_mode,
    set_login_password,
)


def _settings() -> Settings:
    return Settings(_env_file=None, secret_key="test-secret-key")


def _account(tmp_path: Path, name: str = "大号") -> int:
    init_db(f"sqlite:///{tmp_path / f'{name}.db'}")
    ensure_schema()
    return create_account(name=name)


def test_login_mode_default_and_roundtrip(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    assert get_login_mode(aid, settings) == DEFAULT_MODE == "hybrid"
    set_login_mode(aid, "auto_login", settings)
    assert get_login_mode(aid, settings) == "auto_login"
    with pytest.raises(ValueError, match="不支持的登录方式"):
        set_login_mode(aid, "invalid", settings)


def test_password_encrypted_and_not_listed(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "super-secret-password", settings)
    assert has_login_password(aid, settings) is True

    # 密码不出现在凭证列表（避免 UI/CLI 误展示）
    assert LOGIN_PASSWORD_KEY not in list_credentials(aid, settings)

    # 强制写入的旧数据也不会被列表带出
    set_credential(aid, LOGIN_PASSWORD_KEY, "fallback-password", settings)
    assert LOGIN_PASSWORD_KEY not in list_credentials(aid, settings)

    clear_login_password(aid, settings)
    assert has_login_password(aid, settings) is False


def test_auto_relogin_requires_auto_login_mode(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    set_login_mode(aid, "by_hand", settings)  # 明确不支持账密重登的模式
    set_login_password(aid, "pwd", settings)
    ok, detail = auto_relogin(aid, settings)
    assert ok is False
    assert "不支持账密重登" in detail


def test_auto_relogin_requires_password(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    set_login_mode(aid, "auto_login", settings)
    ok, detail = auto_relogin(aid, settings)
    assert ok is False
    assert "未保存" in detail


def test_verify_auto_relogs_in_once_and_rechecks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_mode(aid, "auto_login", settings)
    set_login_password(aid, "pwd", settings)

    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    valid = SessionCheckResult("ok", "有效", "ok", "有效")
    calls: list[str] = []

    def fake_verify(account_id: int, settings_arg: Settings, on_progress=None):
        calls.append("verify")
        return invalid if calls.count("verify") == 1 else valid

    def fake_relogin(
        account_id: int, settings_arg: Settings, cancel=None
    ) -> tuple[bool, str]:
        calls.append("relogin")
        return True, "自动重登成功"

    monkeypatch.setattr(services, "verify_session", fake_verify)
    monkeypatch.setattr(relogin_mod, "auto_relogin", fake_relogin)

    result, detail = services.verify_session_with_relogin(aid, settings)
    assert result.skey_status == "ok"
    assert "已自动重登" in detail
    assert calls == ["verify", "relogin", "verify"]


def test_verify_hybrid_relogs_in_by_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hybrid 默认模式在 skey 失效时走后台账密重登并复验。"""
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "pwd", settings)  # 默认 hybrid
    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    valid = SessionCheckResult("ok", "有效", "ok", "有效")
    calls: list[str] = []

    def fake_verify(account_id: int, settings_arg: Settings, on_progress=None):
        calls.append("verify")
        return invalid if calls.count("verify") == 1 else valid

    monkeypatch.setattr(services, "verify_session", fake_verify)
    monkeypatch.setattr(
        relogin_mod,
        "auto_relogin",
        lambda account_id, settings_arg, cancel=None: (
            calls.append("relogin"),
            (True, "账密成功"),
        )[1],
    )

    result, detail = services.verify_session_with_relogin(aid, settings)
    assert result.skey_status == "ok"
    assert "已自动重登" in detail
    assert calls == ["verify", "relogin", "verify"]


def test_verify_hybrid_password_failure_marks_qr_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hybrid 账密失败返回带前缀说明，供 UI 自动弹二维码兜底。"""
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "pwd", settings)
    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    monkeypatch.setattr(
        services,
        "verify_session",
        lambda account_id, settings_arg, on_progress=None: invalid,
    )
    monkeypatch.setattr(
        relogin_mod,
        "auto_relogin",
        lambda account_id, settings_arg, cancel=None: (False, "验证码待处理"),
    )

    result, detail = services.verify_session_with_relogin(aid, settings)
    assert result.skey_status == "invalid"
    assert detail.startswith("自动重登失败：")


def test_verify_does_not_relogin_without_auto_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_mode(aid, "qr_login", settings)  # 显式扫码模式，不触发账密重登
    set_login_password(aid, "pwd", settings)
    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    calls: list[str] = []

    monkeypatch.setattr(
        services,
        "verify_session",
        lambda account_id, settings_arg, on_progress=None: (calls.append("verify"), invalid)[1],
    )
    monkeypatch.setattr(
        relogin_mod,
        "auto_relogin",
        lambda account_id, settings_arg, cancel=None: (calls.append("relogin"), (True, "ok"))[1],
    )

    result, detail = services.verify_session_with_relogin(aid, settings)
    assert result.skey_status == "invalid"
    assert detail == ""
    assert calls == ["verify"]


def test_verify_cancellation_interrupts_auto_relogin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关闭网页触发取消后，验证链路不得继续等待账密浏览器。"""
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.sessions.login_cancel import LoginCancel, LoginCancelled
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "pwd", settings)  # 默认 hybrid
    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    monkeypatch.setattr(
        services,
        "verify_session",
        lambda account_id, settings_arg, on_progress=None: invalid,
    )

    def must_not_relogin(*args, **kwargs):  # pragma: no cover - 取消后不应被调用
        raise AssertionError("取消后不应启动账密重登")

    monkeypatch.setattr(relogin_mod, "auto_relogin", must_not_relogin)
    cancel = LoginCancel()
    cancel.cancel("页面已关闭，登录已取消")
    with pytest.raises(LoginCancelled) as info:
        services.verify_session_with_relogin(aid, settings, cancel=cancel)
    assert "页面已关闭" in info.value.reason


def test_verify_passes_cancel_down_to_auto_relogin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证链路必须把取消器透传给 auto_relogin。"""
    import app.sessions.relogin as relogin_mod
    from app.session_verify import SessionCheckResult
    from app.sessions.login_cancel import LoginCancel
    from app.ui import services

    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "pwd", settings)
    invalid = SessionCheckResult("ok", "有效", "invalid", "已失效")
    monkeypatch.setattr(
        services,
        "verify_session",
        lambda account_id, settings_arg, on_progress=None: invalid,
    )
    seen: list[object] = []

    def fake_relogin(account_id: int, settings_arg: Settings, cancel=None):
        seen.append(cancel)
        return False, "验证码待处理"

    monkeypatch.setattr(relogin_mod, "auto_relogin", fake_relogin)
    cancel = LoginCancel()
    services.verify_session_with_relogin(aid, settings, cancel=cancel)
    assert seen == [cancel]
