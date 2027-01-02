"""助手票据静默续期测试（假 HTTP 会话 + 临时 SQLite）。"""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from app.accounts import (
    load_credentials_for_run,
    load_session_cookies,
    merge_cookies,
    set_credential,
)
from app.config import Settings
from app.db import Base, create_session, get_engine, init_db
from app.http.tencent import DNF_HELPER_APPID
from app.models import GameAccount
from app.sessions.helper_renew import renew_helper_tickets
from app.sessions.qq_http_qr import (
    CREDENTIAL_ROLE_ID,
    CREDENTIAL_TOKEN,
    CREDENTIAL_USER_ID,
    HelperTickets,
)
from app.ui.services import do_helper_http_qr_import

SECRET_KEY = "test-secret"
OPENID = "openid-helper"
ACCESS_TOKEN = "oauth-token-helper"


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.content = json.dumps(payload).encode("utf-8")


class _FakeSession:
    def __init__(self, login: dict[str, Any], roles: dict[str, Any] | None = None) -> None:
        self.login = login
        self.roles = roles or {"result": 0, "data": {"roles": []}}
        self.calls: list[str] = []

    def post(
        self,
        url: str,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 20,
    ) -> _FakeResponse:
        self.calls.append(url)
        return _FakeResponse(self.login if "/user/login" in url else self.roles)

    def close(self) -> None:
        pass


@pytest.fixture
def settings(tmp_path: Any) -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SECRET_KEY,
        database_url=f"sqlite:///{tmp_path / 'helper_renew.db'}",
    )


@pytest.fixture
def account_id(settings: Settings) -> int:
    init_db(settings.database_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        account = GameAccount(name="大号", uin="o903467977")
        db.add(account)
        db.commit()
        aid = account.id
    merge_cookies(
        aid,
        {
            # 道聚城/官网通用 QC 登录态：助手扫码不得覆盖这组字段
            "openid": "djc-openid",
            "access_token": "djc-token",
            "acctype": "qc",
            "appid": "1101958653",
            # 助手扫码专属 OAuth 票据（仅用于静默续期）
            "helper_openid": OPENID,
            "helper_access_token": ACCESS_TOKEN,
            "helper_appid": DNF_HELPER_APPID,
        },
        settings,
    )
    return aid


def test_renew_helper_tickets_updates_credentials(
    settings: Settings, account_id: int
) -> None:
    set_credential(account_id, CREDENTIAL_USER_ID, "old-user", settings)
    set_credential(account_id, CREDENTIAL_TOKEN, "old-token", settings)
    session = _FakeSession(
        login={
            "returnCode": 0,
            "data": {"userId": "new-user-987654", "token": "new-token", "uin": "903467977"},
        },
        roles={
            "result": 0,
            "data": {"roles": [{"roleId": "ROLE-1", "isMainRole": True}]},
        },
    )
    ok, detail, updated = renew_helper_tickets(
        account_id, settings, session=cast("Any", session)
    )
    assert ok, detail
    assert updated[CREDENTIAL_USER_ID] == "new-user-987654"
    assert updated[CREDENTIAL_ROLE_ID] == "ROLE-1"
    creds = load_credentials_for_run(account_id, settings)
    assert creds[CREDENTIAL_TOKEN] == "new-token"
    assert creds[CREDENTIAL_ROLE_ID] == "ROLE-1"
    cookies = load_session_cookies(account_id, settings)
    assert cookies["helper_openid"] == OPENID
    assert cookies["helper_appid"] == DNF_HELPER_APPID
    # 通用 QC 票据保持不变，未被助手 AppID 的票据覆盖
    assert cookies["openid"] == "djc-openid"
    assert cookies["appid"] == "1101958653"


def test_renew_helper_tickets_rejects_wrong_uin(
    settings: Settings, account_id: int
) -> None:
    session = _FakeSession(
        login={
            "returnCode": 0,
            "data": {"userId": "other-user", "token": "other-token", "uin": "123456789"},
        }
    )
    ok, detail, _ = renew_helper_tickets(
        account_id, settings, session=cast("Any", session)
    )
    assert not ok
    assert "不一致" in detail
    assert load_credentials_for_run(account_id, settings).get(CREDENTIAL_TOKEN) is None


def test_renew_helper_tickets_without_oauth(settings: Settings) -> None:
    init_db(settings.database_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        account = GameAccount(name="无票据", uin="o10001")
        db.add(account)
        db.commit()
        aid = account.id
    ok, detail, _ = renew_helper_tickets(aid, settings)
    assert not ok
    assert "未保存助手 QQ Connect 票据" in detail


def test_do_helper_http_qr_import_persists_oauth(
    settings: Settings, account_id: int
) -> None:
    tickets = HelperTickets(
        credentials={
            CREDENTIAL_USER_ID: "new-user",
            CREDENTIAL_TOKEN: "new-token",
            CREDENTIAL_ROLE_ID: "ROLE-9",
        },
        uin="903467977",
        nickname="测试",
        oauth={
            "openid": OPENID,
            "access_token": ACCESS_TOKEN,
            "appid": DNF_HELPER_APPID,
        },
    )
    keys = do_helper_http_qr_import(account_id, tickets, settings)
    assert set(keys) >= {CREDENTIAL_USER_ID, CREDENTIAL_TOKEN}
    cookies = load_session_cookies(account_id, settings)
    assert cookies["helper_openid"] == OPENID
    assert cookies["helper_access_token"] == ACCESS_TOKEN
    assert cookies["helper_appid"] == DNF_HELPER_APPID
    assert cookies["helper_token_expires_at"] == ""
    # 助手扫码不会覆盖道聚城/官网通用 QC 票据
    assert cookies["openid"] == "djc-openid"
    assert cookies["access_token"] == "djc-token"
    assert cookies["appid"] == "1101958653"


def test_do_helper_http_qr_import_persists_token_expiry(
    settings: Settings, account_id: int
) -> None:
    tickets = HelperTickets(
        credentials={
            CREDENTIAL_USER_ID: "new-user",
            CREDENTIAL_TOKEN: "new-token",
            CREDENTIAL_ROLE_ID: "ROLE-9",
        },
        uin="903467977",
        nickname="测试",
        oauth={
            "openid": OPENID,
            "access_token": ACCESS_TOKEN,
            "appid": DNF_HELPER_APPID,
            "expires_at": "4102444800",
        },
    )
    do_helper_http_qr_import(account_id, tickets, settings)
    cookies = load_session_cookies(account_id, settings)
    assert cookies["helper_token_expires_at"] == "4102444800"


def test_renew_helper_tickets_skips_expired_oauth(
    settings: Settings, account_id: int
) -> None:
    """已过期的 QQ Connect 票据直接提示重扫，不再白调一次 /user/login。"""
    merge_cookies(account_id, {"helper_token_expires_at": "1"}, settings)
    session = _FakeSession(login={"returnCode": 0, "data": {}})
    ok, detail, updated = renew_helper_tickets(
        account_id, settings, session=cast("Any", session)
    )
    assert not ok
    assert "过期" in detail
    assert updated == {}
    assert session.calls == []


def test_renew_helper_tickets_missing_data_reports_context(
    settings: Settings, account_id: int
) -> None:
    session = _FakeSession(login={"returnCode": 0, "data": [], "returnMsg": "ok"})
    ok, detail, _ = renew_helper_tickets(
        account_id, settings, session=cast("Any", session)
    )
    assert not ok
    assert "缺少 data" in detail
    assert "returnCode=0" in detail
    assert "data=[]" in detail


def test_session_check_renews_expired_helper_ticket_before_reporting_invalid(
    settings: Settings, account_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """自动检测遇到助手票据过期时先静默续期再报结论，不误报失效。"""
    from app import runner
    from app.accounts import set_credential
    from app.session_verify import (
        STATUS_INVALID,
        STATUS_OK,
        SessionCheckResult,
    )

    set_credential(account_id, CREDENTIAL_USER_ID, "old-user", settings)
    set_credential(account_id, CREDENTIAL_TOKEN, "old-token", settings)
    verify_calls: list[dict[str, Any]] = []

    def fake_verify(**kwargs: Any) -> SessionCheckResult:
        verify_calls.append(
            {
                "user_id": kwargs.get("helper_user_id"),
                "token": kwargs.get("helper_token"),
                "only_channels": kwargs.get("only_channels"),
            }
        )
        if kwargs.get("helper_user_id") == "new-user":
            return SessionCheckResult(
                qc_status=STATUS_OK,
                qc_detail="有效",
                skey_status=STATUS_OK,
                skey_detail="有效",
                helper_status=STATUS_OK,
                helper_detail="登录态有效（查询到 1 个角色）",
            )
        return SessionCheckResult(
            qc_status=STATUS_OK,
            qc_detail="有效",
            skey_status=STATUS_OK,
            skey_detail="有效",
            helper_status=STATUS_INVALID,
            helper_detail="登录态已失效：登录态失效，请重新登录",
        )

    renew_calls: list[int] = []

    def fake_renew(aid: int, cfg: Settings, **_: Any) -> tuple[bool, str, dict[str, str]]:
        renew_calls.append(aid)
        set_credential(aid, CREDENTIAL_USER_ID, "new-user", cfg)
        set_credential(aid, CREDENTIAL_TOKEN, "new-token", cfg)
        return True, "已静默续期助手票据（userId=new-user…）", {
            CREDENTIAL_USER_ID: "new-user",
            CREDENTIAL_TOKEN: "new-token",
        }

    monkeypatch.setattr(runner, "verify_login_session", fake_verify)
    monkeypatch.setattr("app.sessions.helper_renew.renew_helper_tickets", fake_renew)

    result = runner.check_account_session(account_id=account_id, settings=settings)
    assert renew_calls == [account_id]
    assert len(verify_calls) == 2
    assert verify_calls[0]["token"] == "old-token"
    assert verify_calls[1]["token"] == "new-token"
    assert verify_calls[1]["only_channels"] == ("helper",)
    assert result.helper_status == STATUS_OK
    assert "已静默续期" in result.helper_detail


def test_session_check_skips_helper_renew_when_helper_not_selected(
    settings: Settings, account_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """增量复检只查其他渠道时，不触发助手续期。"""
    from app import runner
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    def fake_verify(**_: Any) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_OK,
            qc_detail="有效",
            skey_status=STATUS_OK,
            skey_detail="有效",
            helper_status=STATUS_INVALID,
            helper_detail="登录态已失效：登录态失效，请重新登录",
        )

    renew_calls: list[int] = []

    def fake_renew(aid: int, cfg: Settings, **_: Any) -> tuple[bool, str, dict[str, str]]:
        renew_calls.append(aid)
        return True, "已续期", {}

    monkeypatch.setattr(runner, "verify_login_session", fake_verify)
    monkeypatch.setattr("app.sessions.helper_renew.renew_helper_tickets", fake_renew)

    result = runner.check_account_session(
        account_id=account_id, settings=settings, channels=("qc",)
    )
    assert renew_calls == []
    assert result.helper_status == STATUS_INVALID


def test_session_check_keeps_invalid_when_renew_fails(
    settings: Settings, account_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """静默续期失败时保留原始失效结论。"""
    from app import runner
    from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult

    def fake_verify(**_: Any) -> SessionCheckResult:
        return SessionCheckResult(
            qc_status=STATUS_OK,
            qc_detail="有效",
            skey_status=STATUS_OK,
            skey_detail="有效",
            helper_status=STATUS_INVALID,
            helper_detail="登录态已失效：登录态失效，请重新登录",
        )

    monkeypatch.setattr(runner, "verify_login_session", fake_verify)
    monkeypatch.setattr(
        "app.sessions.helper_renew.renew_helper_tickets",
        lambda *_args, **_kw: (False, "未保存助手 QQ Connect 票据", {}),
    )
    result = runner.check_account_session(account_id=account_id, settings=settings)
    assert result.helper_status == STATUS_INVALID
    assert "登录态已失效" in result.helper_detail
