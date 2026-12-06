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
    assert get_login_mode(aid, settings) == DEFAULT_MODE == "qr_login"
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
    set_credential(aid, LOGIN_PASSWORD_KEY, "legacy-password", settings)
    assert LOGIN_PASSWORD_KEY not in list_credentials(aid, settings)

    clear_login_password(aid, settings)
    assert has_login_password(aid, settings) is False


def test_auto_relogin_requires_auto_login_mode(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    set_login_password(aid, "pwd", settings)
    ok, detail = auto_relogin(aid, settings)
    assert ok is False
    assert "非 auto_login" in detail


def test_auto_relogin_requires_password(tmp_path: Path) -> None:
    aid = _account(tmp_path)
    settings = _settings()
    set_login_mode(aid, "auto_login", settings)
    ok, detail = auto_relogin(aid, settings)
    assert ok is False
    assert "未保存 QQ 密码" in detail
