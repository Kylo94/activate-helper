"""Web UI 鉴权与会话密钥分离测试。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request

from app.ui import web_auth


def _request(path: str, *, cookie: str | None = None) -> Request:
    headers = [(b"cookie", f"{web_auth._COOKIE_NAME}={cookie}".encode())] if cookie else []
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "raw_path": path.encode(),
            "headers": headers,
            "query_string": b"",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("192.168.1.20", 1234),
        }
    )


def test_session_secret_differs_from_fernet_key() -> None:
    from app import security

    secret = "a-long-test-secret-key-for-derivation"
    assert web_auth.session_secret(secret) != security._derive_fernet_key(secret).decode()
    assert web_auth.session_secret(secret) == web_auth.session_secret(secret)
    assert web_auth.session_secret(secret) != web_auth.session_secret(secret + "-other")


def test_auth_cookie_signature_and_expiry() -> None:
    secret = web_auth.session_secret("main-secret")
    cookie = web_auth.make_auth_cookie(secret, ttl=60, now=1000.0)
    assert web_auth.verify_auth_cookie(secret, cookie, now=1059.0) is True
    assert web_auth.verify_auth_cookie(secret, cookie, now=1061.0) is False
    assert web_auth.verify_auth_cookie("other-secret", cookie, now=1000.0) is False
    assert web_auth.verify_auth_cookie(secret, "bad-cookie", now=1000.0) is False
    assert web_auth.verify_auth_cookie(secret, None, now=1000.0) is False


def test_resolve_password_persists_generated_value(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'data' / 'local.db'}"
    settings = SimpleNamespace(database_url=db_url, web_auth_password="")
    password, explicit = web_auth.resolve_password(settings)
    assert explicit is False and len(password) >= 16
    again, _ = web_auth.resolve_password(settings)
    assert again == password
    assert (tmp_path / "data" / "web_auth.json").is_file()

    explicit_settings = SimpleNamespace(database_url=db_url, web_auth_password="my-pass")
    assert web_auth.resolve_password(explicit_settings) == ("my-pass", True)


def test_authorize_protects_non_public_paths() -> None:
    secret = web_auth.session_secret("master-key")
    denied = web_auth.authorize(_request("/"), secret=secret)
    assert denied is not None and denied.status_code == 401
    assert "访问口令" in denied.body.decode("utf-8")

    api_denied = web_auth.authorize(_request("/api/private"), secret=secret)
    assert api_denied is not None and api_denied.status_code == 401
    assert "detail" in api_denied.body.decode("utf-8")

    for path in ("/health", "/auth/login", "/share-relay", "/_nicegui/assets/app.js"):
        assert web_auth.authorize(_request(path), secret=secret) is None

    cookie = web_auth.make_auth_cookie(secret)
    assert web_auth.authorize(_request("/", cookie=cookie), secret=secret) is None
    assert web_auth.authorize(_request("/", cookie=cookie + "x"), secret=secret) is not None
    assert web_auth.authorize(_request("/"), secret=secret, required=False) is None


def test_login_response_issues_and_rejects_cookie() -> None:
    secret = web_auth.session_secret("master-key")
    bad = web_auth.login_response(supplied="wrong", password="right", secret=secret)
    assert bad.status_code == 401 and "口令错误" in bad.body.decode("utf-8")

    ok = web_auth.login_response(supplied="right", password="right", secret=secret)
    assert ok.status_code == 303
    set_cookie = ok.headers.get("set-cookie", "")
    assert web_auth._COOKIE_NAME in set_cookie and "httponly" in set_cookie.lower()
    cookie_value = set_cookie.split(web_auth._COOKIE_NAME + "=", 1)[1].split(";", 1)[0]
    assert web_auth.verify_auth_cookie(secret, cookie_value) is True


def test_install_auth_middleware_registers_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nicegui import app as nicegui_app

    db_url = f"sqlite:///{tmp_path / 'data' / 'local.db'}"
    monkeypatch.setattr(web_auth, "resolve_password", lambda _s: ("correct-horse", True))
    for attr in ("dnf_web_auth_installed", "dnf_web_auth_required"):
        if hasattr(nicegui_app.state, attr):
            delattr(nicegui_app.state, attr)
    middleware_before = len(nicegui_app.user_middleware)

    settings = SimpleNamespace(secret_key="master-key", database_url=db_url)
    secret = web_auth.install_auth_middleware(settings, "0.0.0.0")
    assert secret == web_auth.session_secret("master-key")
    assert nicegui_app.state.dnf_web_auth_required is True
    assert len(nicegui_app.user_middleware) == middleware_before + 1
    assert web_auth.install_auth_middleware(settings, "0.0.0.0") == secret
    assert len(nicegui_app.user_middleware) == middleware_before + 1

    for attr in ("dnf_web_auth_installed", "dnf_web_auth_required"):
        if hasattr(nicegui_app.state, attr):
            delattr(nicegui_app.state, attr)
    monkeypatch.setattr(web_auth, "resolve_password", lambda _s: ("", False))
    web_auth.install_auth_middleware(settings, "127.0.0.1")
    assert nicegui_app.state.dnf_web_auth_required is False
