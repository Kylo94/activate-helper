"""配置模块测试：默认值、环境变量覆盖、启动前校验与密钥自动生成。"""

from pathlib import Path
from typing import Any

import pytest

from app.config import Settings, validate_for_runtime
from app.core.timeutil import DEFAULT_TIMEZONE
from app.paths import SECRET_KEY_FILENAME, secret_key_path


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def _db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'dnf_helper_local.db'}"


def test_defaults() -> None:
    settings = _settings(secret_key="strong-secret-key")
    assert settings.app_name == "dnf-helper"
    assert settings.debug is False
    assert settings.timezone == DEFAULT_TIMEZONE
    assert "dnf_helper_local.db" in settings.database_url


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DNF_APP_NAME", "custom-name")
    monkeypatch.setenv("DNF_TIMEZONE", "UTC")
    settings = _settings(secret_key="strong-secret-key")
    assert settings.app_name == "custom-name"
    assert settings.timezone == "UTC"


def test_placeholder_secret_rejected() -> None:
    with pytest.raises(RuntimeError, match="DNF_SECRET_KEY"):
        validate_for_runtime(_settings(secret_key="dev-secret-change-me"))


def test_short_secret_rejected() -> None:
    with pytest.raises(RuntimeError, match="DNF_SECRET_KEY"):
        validate_for_runtime(_settings(secret_key="short"))


def test_blank_secret_key_treated_as_missing() -> None:
    assert _settings(secret_key="").secret_key == "missing-secret-key"
    assert _settings(secret_key="   ").secret_key == "missing-secret-key"


def test_strong_secret_accepted() -> None:
    settings = _settings(secret_key="Kx7-vQ2mZ9pL4rT8wY6nB3cD5fG1hJ0s")
    validate_for_runtime(settings)
    assert settings.secret_key == "Kx7-vQ2mZ9pL4rT8wY6nB3cD5fG1hJ0s"


def test_invalid_timezone_rejected() -> None:
    with pytest.raises(ValueError, match="未知时区"):
        validate_for_runtime(_settings(secret_key="strong-secret-key", timezone="Mars/Olympus"))


# ---- 密钥自动生成与持久化（终端用户零配置）----


def test_missing_secret_generated_and_persisted(tmp_path: Path) -> None:
    settings = _settings(database_url=_db_url(tmp_path))
    validate_for_runtime(settings)

    assert settings.secret_key != "missing-secret-key"
    assert len(settings.secret_key) >= 16
    key_file = tmp_path / SECRET_KEY_FILENAME
    assert key_file.is_file()
    assert key_file.read_text(encoding="utf-8").strip() == settings.secret_key


def test_generated_secret_reused_on_next_start(tmp_path: Path) -> None:
    first = _settings(database_url=_db_url(tmp_path))
    validate_for_runtime(first)

    second = _settings(database_url=_db_url(tmp_path))
    validate_for_runtime(second)

    assert second.secret_key == first.secret_key


def test_explicit_secret_takes_priority(tmp_path: Path) -> None:
    explicit = "Kx7-vQ2mZ9pL4rT8wY6nB3cD5fG1hJ0s"
    settings = _settings(secret_key=explicit, database_url=_db_url(tmp_path))
    validate_for_runtime(settings)

    assert settings.secret_key == explicit
    assert not (tmp_path / SECRET_KEY_FILENAME).exists()


def test_invalid_key_file_regenerated(tmp_path: Path) -> None:
    key_file = tmp_path / SECRET_KEY_FILENAME
    key_file.write_text("short", encoding="utf-8")

    settings = _settings(database_url=_db_url(tmp_path))
    validate_for_runtime(settings)

    assert len(settings.secret_key) >= 16
    assert key_file.read_text(encoding="utf-8").strip() == settings.secret_key


def test_secret_key_path_next_to_database(tmp_path: Path) -> None:
    # Docker 用绝对路径 sqlite:////data/xxx.db，密钥必须落 /data 同目录
    assert secret_key_path(f"sqlite:///{tmp_path / 'dnf_helper_local.db'}") == (
        tmp_path / SECRET_KEY_FILENAME
    )
    assert secret_key_path("sqlite:///:memory:").name == SECRET_KEY_FILENAME
