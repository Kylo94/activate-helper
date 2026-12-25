"""登录成功后自动补齐派生凭证（论坛静默 / 心悦复用 / START 派生）的服务层测试。"""

from __future__ import annotations

import pytest

from app.accounts import create_account, list_credentials, upsert_account_with_cookies
from app.config import Settings
from app.db import ensure_schema, init_db
from app.ui import services


@pytest.fixture()
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    db_url = f"sqlite:///{tmp_path / 'derived.db'}"
    settings = Settings(database_url=db_url, secret_key="test-secret-key-0123456789")
    init_db(settings.database_url)
    ensure_schema()
    return settings


def test_bbs_silent_writes_cookie_from_skey(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """主态 skey 有效时静默补上 bbs_cookie。"""
    aid = upsert_account_with_cookies(
        name="大号",
        uin="o12345",
        cookies={"skey": "@valid-skey-xyz", "p_skey": "p"},
        settings=settings,
    )
    monkeypatch.setattr(
        services, "collect_bbs_cookie_via_skey",
        lambda cookies, **_: "TQjV_2132_auth=abc; TQjV_2132_saltkey=s",
    )
    assert services.try_bbs_silent(aid, settings) is True
    assert "TQjV_2132_auth=abc" in list_credentials(aid, settings).get("bbs_cookie", "")


def test_bbs_silent_returns_false_when_skey_stale(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """skey 失效、静默拿不到 auth 时返回 False，不写库。"""
    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "@stale-skey-xyz"}, settings=settings
    )
    monkeypatch.setattr(services, "collect_bbs_cookie_via_skey", lambda cookies, **_: "")
    assert services.try_bbs_silent(aid, settings) is False
    assert "bbs_cookie" not in list_credentials(aid, settings)


def test_bbs_silent_swallows_network_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """网络异常不抛出、返回 False，不打断登录主流程。"""

    def boom(cookies, **_):  # type: ignore[no-untyped-def]
        raise OSError("network down")

    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "@valid-skey-xyz"}, settings=settings
    )
    monkeypatch.setattr(services, "collect_bbs_cookie_via_skey", boom)
    assert services.try_bbs_silent(aid, settings) is False


def test_xinyue_reuse_writes_tickets_from_djc(settings: Settings) -> None:
    """道聚城票据有效时复用为 xy_openid / xy_token。"""
    aid = upsert_account_with_cookies(
        name="大号",
        uin="o12345",
        cookies={"openid": "DF700FB66E64", "access_token": "B0826D079B28", "appid": "1101958653"},
        settings=settings,
    )
    assert services.try_xinyue_reuse(aid, settings) is True
    creds = list_credentials(aid, settings)
    assert creds["xy_openid"] == "DF700FB66E64"
    assert creds["xy_token"] == "B0826D079B28"


def test_xinyue_reuse_returns_false_without_djc(settings: Settings) -> None:
    """无道聚城票据时返回 False，不写任何心悦凭证。"""
    aid = create_account(name="大号")
    assert services.try_xinyue_reuse(aid, settings) is False
    assert "xy_openid" not in list_credentials(aid, settings)


def test_auto_fill_derived_runs_all_independently(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """三条链路互不干扰：论坛失败、START 派生失败都不影响心悦复用。"""
    aid = upsert_account_with_cookies(
        name="大号",
        uin="o12345",
        cookies={"openid": "OID", "access_token": "TOK", "appid": "1101958653"},
        settings=settings,
    )
    monkeypatch.setattr(services, "collect_bbs_cookie_via_skey", lambda cookies, **_: "")
    monkeypatch.setattr(services, "try_start_silent", lambda _aid, _settings: False)
    result = services.auto_fill_derived(aid, settings)
    assert result == {"bbs": False, "xinyue": True, "start": False}
    assert list_credentials(aid, settings)["xy_openid"] == "OID"


def test_try_start_silent_skips_without_session_cookie(settings: Settings) -> None:
    """无主态 Cookie 时不做浏览器派生，直接返回 False。"""
    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"openid": "OID"}, settings=settings
    )
    assert services.try_start_silent(aid, settings) is False
    assert "start_token" not in list_credentials(aid, settings)


def test_try_start_silent_writes_token_and_checks_uin(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """主态派生成功时写入 start_token；扫码 uin 与账号不一致则不写。"""
    import app.sessions.start_login as start_login
    from app.sessions.start_login import StartToken

    aid = upsert_account_with_cookies(
        name="大号",
        uin="o12345",
        cookies={"skey": "@valid-skey", "p_skey": "p"},
        settings=settings,
    )
    monkeypatch.setattr(
        start_login, "derive_start_token", lambda _cookies, **_kw: StartToken("TOKEN_OK", "o12345")
    )
    assert services.try_start_silent(aid, settings) is True
    assert list_credentials(aid, settings)["start_token"] == "TOKEN_OK"

    aid2 = upsert_account_with_cookies(
        name="小号",
        uin="o99999",
        cookies={"skey": "@valid-skey", "p_skey": "p"},
        settings=settings,
    )
    assert services.try_start_silent(aid2, settings) is False
    assert "start_token" not in list_credentials(aid2, settings)


def test_auto_fill_derived_triggered_after_djc_import(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """道聚城 HTTP 扫码写库后自动补心悦凭证。"""
    from app.sessions.djc_mobile_qr import DjcTickets

    aid = upsert_account_with_cookies(
        name="大号", uin="o12345", cookies={"skey": "x"}, settings=settings
    )
    tickets = DjcTickets(
        credentials={"openid": "OID2", "access_token": "TOK2"},
        uin="",
        appid="1101958653",
    )
    monkeypatch.setattr(services, "collect_bbs_cookie_via_skey", lambda cookies, **_: "")
    monkeypatch.setattr(services, "try_start_silent", lambda _aid, _settings: False)
    services.do_djc_http_qr_import(aid, tickets, settings)
    creds = list_credentials(aid, settings)
    assert creds["xy_openid"] == "OID2"
    assert creds["xy_token"] == "TOK2"
