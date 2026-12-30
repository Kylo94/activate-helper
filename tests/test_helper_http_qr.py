"""助手凭证 HTTP 扫码的服务层接入测试。"""

from __future__ import annotations

import pytest

from app.accounts import (
    create_account,
    get_account,
    list_credentials,
    upsert_account_with_cookies,
)
from app.config import Settings
from app.db import ensure_schema, init_db
from app.sessions.qq_http_qr import HelperTickets
from app.ui.services import do_helper_http_qr_import


@pytest.fixture()
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    db_url = f"sqlite:///{tmp_path / 'helper-qr.db'}"
    settings = Settings(database_url=db_url, secret_key="test-secret-key-0123456789")
    init_db(settings.database_url)
    ensure_schema()
    return settings


def _tickets(uin: str = "o12345") -> HelperTickets:
    return HelperTickets(
        credentials={
            "helper_userId": "443716527",
            "helper_token": "live-token",
            "helper_roleId": "unique-role-9",
        },
        uin=uin,
        nickname="nick",
    )


def test_do_helper_http_qr_import_writes_trio(settings: Settings) -> None:
    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "x"}, settings=settings
    )

    keys = do_helper_http_qr_import(aid, _tickets(), settings)
    assert keys == ["helper_roleId", "helper_token", "helper_userId"]
    creds = list_credentials(aid, settings)
    assert creds["helper_userId"] == "443716527"
    assert creds["helper_token"] == "live-token"
    assert creds["helper_roleId"] == "unique-role-9"


def test_do_helper_http_qr_import_rejects_wrong_account(settings: Settings) -> None:
    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "x"}, settings=settings
    )

    with pytest.raises(ValueError, match="不一致"):
        do_helper_http_qr_import(aid, _tickets(uin="o99999"), settings)
    assert list_credentials(aid, settings).get("helper_userId") is None


def test_do_helper_http_qr_import_rejects_missing_account(settings: Settings) -> None:
    with pytest.raises(ValueError, match="不存在"):
        do_helper_http_qr_import(99999, _tickets(), settings)


def test_do_helper_http_qr_import_rejects_bad_payload(settings: Settings) -> None:
    aid = create_account(name="大号")
    with pytest.raises(ValueError, match="格式错误"):
        do_helper_http_qr_import(aid, {"helper_token": "x"}, settings)


def test_do_helper_http_qr_import_accepts_padded_cookie_uin(settings: Settings) -> None:
    """账号 uin 为 o0 前缀的 cookie 形式时，不应误判串号。"""
    aid = upsert_account_with_cookies(
        name="大号", uin="o0903467977", cookies={"skey": "x"}, settings=settings
    )
    keys = do_helper_http_qr_import(aid, _tickets(uin="903467977"), settings)
    assert "helper_token" in keys


def test_do_helper_http_qr_import_fills_empty_account_uin(settings: Settings) -> None:
    """仅按名称创建的账号扫码后补上 QQ 号。"""
    aid = create_account(name="仅助手登录")
    account = get_account(aid)
    assert account is not None and not account.uin
    do_helper_http_qr_import(aid, _tickets(uin="o903467977"), settings)
    account = get_account(aid)
    assert account is not None and account.uin == "o903467977"


def test_do_helper_http_qr_import_keeps_existing_account_uin(settings: Settings) -> None:
    """已有 QQ 号的账号不被扫码返回的另一种写法覆盖。"""
    aid = upsert_account_with_cookies(
        name="大号", uin="o0903467977", cookies={"skey": "x"}, settings=settings
    )
    do_helper_http_qr_import(aid, _tickets(uin="903467977"), settings)
    account = get_account(aid)
    assert account is not None and account.uin == "o0903467977"
