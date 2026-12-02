"""扩展凭证框架测试：写入、读取、清除、级联删除与脱敏。"""

from __future__ import annotations

import pytest

from app.accounts import (
    clear_credential,
    delete_account,
    list_credentials,
    set_credential,
    upsert_account_with_cookies,
)
from app.config import Settings
from app.db import create_session, ensure_schema, init_db


@pytest.fixture()
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    db_url = f"sqlite:///{tmp_path / 'creds.db'}"
    settings = Settings(database_url=db_url, secret_key="test-secret-key-0123456789")
    init_db(settings.database_url)
    ensure_schema()
    return settings


def test_credential_roundtrip(settings: Settings) -> None:
    account_id = upsert_account_with_cookies(
        name="测试号", uin="o123456", cookies={"skey": "x"}, settings=settings
    )
    set_credential(account_id, "helper_token", "secret-token", settings)
    set_credential(account_id, "bbs_cookie", "abc=def", settings)

    creds = list_credentials(account_id, settings)
    assert creds["helper_token"] == "secret-token"
    assert creds["bbs_cookie"] == "abc=def"


def test_credential_overwrite(settings: Settings) -> None:
    account_id = upsert_account_with_cookies(
        name="测试号", uin="o123456", cookies={"skey": "x"}, settings=settings
    )
    set_credential(account_id, "helper_token", "old", settings)
    set_credential(account_id, "helper_token", "new", settings)
    assert list_credentials(account_id, settings)["helper_token"] == "new"


def test_credential_clear(settings: Settings) -> None:
    account_id = upsert_account_with_cookies(
        name="测试号", uin="o123456", cookies={"skey": "x"}, settings=settings
    )
    set_credential(account_id, "k", "v", settings)
    assert clear_credential(account_id, "k") is True
    assert clear_credential(account_id, "k") is False
    assert "k" not in list_credentials(account_id, settings)


def test_credential_cascades_on_account_delete(settings: Settings) -> None:
    account_id = upsert_account_with_cookies(
        name="测试号", uin="o123456", cookies={"skey": "x"}, settings=settings
    )
    set_credential(account_id, "k", "v", settings)
    assert delete_account(account_id) is True

    from app.models import ExtraCredential

    with create_session() as db:
        remaining = db.query(ExtraCredential).count()
    assert remaining == 0


def test_set_credential_rejects_missing_account(settings: Settings) -> None:
    with pytest.raises(ValueError, match="不存在"):
        set_credential(999, "k", "v", settings)
