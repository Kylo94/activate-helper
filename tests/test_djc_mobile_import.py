"""道聚城纯 HTTP 扫码的服务层接入测试。"""

from __future__ import annotations

import pytest

from app.accounts import (
    create_account,
    get_djc_skey,
    load_session_cookies,
    upsert_account_with_cookies,
)
from app.config import Settings
from app.db import ensure_schema, init_db
from app.sessions.djc_mobile_qr import DjcTickets
from app.ui.services import do_djc_http_qr_import


@pytest.fixture()
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    db_url = f"sqlite:///{tmp_path / 'djc-qr.db'}"
    settings = Settings(database_url=db_url, secret_key="test-secret-key-0123456789")
    init_db(settings.database_url)
    ensure_schema()
    return settings


def _tickets(uin: str = "") -> DjcTickets:
    return DjcTickets(
        credentials={"openid": "DF700FB66E64", "access_token": "B0826D079B28"},
        uin=uin,
        appid="1101958653",
    )


def test_do_djc_http_qr_import_preserves_djc_skey(settings: Settings) -> None:
    """移动端 OAuth 不种道域 skey，不能覆盖浏览器扫码时存下的那份。"""
    aid = upsert_account_with_cookies(
        name="大号",
        uin="o12345",
        cookies={"skey": "qq-skey", "p_skey": "qq-p-skey", "djc_skey": "daoju-skey"},
        settings=settings,
    )

    keys = do_djc_http_qr_import(aid, _tickets(), settings)
    assert keys == ["access_token", "openid"]
    cookies = load_session_cookies(aid, settings)
    assert cookies["openid"] == "DF700FB66E64"
    assert cookies["access_token"] == "B0826D079B28"
    assert cookies["skey"] == "qq-skey"
    assert get_djc_skey(aid, settings) == "daoju-skey"


def test_do_djc_http_qr_import_accepts_padded_uin(settings: Settings) -> None:
    aid = upsert_account_with_cookies(
        name="大号", uin="o0903467977", cookies={"skey": "x"}, settings=settings
    )
    keys = do_djc_http_qr_import(aid, _tickets(uin="903467977"), settings)
    assert "openid" in keys


def test_do_djc_http_qr_import_rejects_wrong_account(settings: Settings) -> None:
    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "x"}, settings=settings
    )
    with pytest.raises(ValueError, match="不一致"):
        do_djc_http_qr_import(aid, _tickets(uin="o99999"), settings)
    assert load_session_cookies(aid, settings).get("openid") is None


def test_do_djc_http_qr_import_rejects_missing_account(settings: Settings) -> None:
    with pytest.raises(ValueError, match="不存在"):
        do_djc_http_qr_import(99999, _tickets(), settings)


def test_do_djc_http_qr_import_rejects_bad_payload(settings: Settings) -> None:
    aid = create_account(name="大号")
    with pytest.raises(ValueError, match="格式错误"):
        do_djc_http_qr_import(aid, {"openid": "x"}, settings)
