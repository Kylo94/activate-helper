"""配置模块测试：默认值、环境变量覆盖、启动前校验。"""

from typing import Any

import pytest

from app.config import Settings, validate_for_runtime
from app.core.timeutil import DEFAULT_TIMEZONE


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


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
    with pytest.raises(RuntimeError, match="DNF_SECRET_KEY"):
        validate_for_runtime(_settings(secret_key="   "))


def test_strong_secret_accepted() -> None:
    validate_for_runtime(_settings(secret_key="Kx7-vQ2mZ9pL4rT8wY6nB3cD5fG1hJ0s"))


def test_invalid_timezone_rejected() -> None:
    with pytest.raises(ValueError, match="未知时区"):
        validate_for_runtime(_settings(secret_key="strong-secret-key", timezone="Mars/Olympus"))
