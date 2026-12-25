"""客户端 license 模块测试：离线验签、加密存储、过期/错配拒绝。"""

from __future__ import annotations

import base64
import datetime as dt
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.config import Settings
from app.db import create_session, ensure_schema, init_db
from app.license import (
    LicenseStatus,
    activate,
    delete_license,
    license_status,
    load_license,
    save_license,
    verify_token_local,
)
from app.models import LicenseRecord
from app.security import decrypt_secret


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture
def keypair() -> tuple[str, Ed25519PrivateKey]:
    private = Ed25519PrivateKey.generate()
    der = private.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return _b64url(der), private


def _token(private: Ed25519PrivateKey, payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return f"{_b64url(body)}.{_b64url(private.sign(body))}"


@pytest.fixture
def settings(tmp_path) -> Settings:
    db = tmp_path / "test.db"
    init_db(f"sqlite:///{db}")
    ensure_schema()
    return Settings(secret_key="test-secret-key-12345", database_url=f"sqlite:///{db}")


def _payload(qq: str = "123456", mid: str = "machine-abc", days: int = 30) -> dict:
    now = int(dt.datetime.now(dt.UTC).timestamp())
    return {
        "v": 2, "qq": qq, "mid": mid, "tier": "pro",
        "iat": now, "exp": now + days * 86400, "nonce": "abc123",
    }


def test_verify_token_local_ok(keypair) -> None:
    pub, private = keypair
    payload = verify_token_local(_token(private, _payload()), qq="123456",
                                  machine_id="machine-abc", public_key_b64=pub)
    assert payload["tier"] == "pro"


def test_verify_token_rejects_wrong_qq_mid(keypair) -> None:
    pub, private = keypair
    token = _token(private, _payload())
    with pytest.raises(ValueError, match="QQ"):
        verify_token_local(token, qq="999999", machine_id="machine-abc", public_key_b64=pub)
    with pytest.raises(ValueError, match="机器码"):
        verify_token_local(token, qq="123456", machine_id="other", public_key_b64=pub)


def test_verify_token_rejects_expired_and_bad_sig(keypair) -> None:
    pub, private = keypair
    expired = _payload()
    expired["exp"] = int(dt.datetime.now(dt.UTC).timestamp()) - 10
    with pytest.raises(ValueError, match="过期"):
        verify_token_local(_token(private, expired), qq="123456",
                           machine_id="machine-abc", public_key_b64=pub)
    other = Ed25519PrivateKey.generate()
    with pytest.raises(ValueError, match="签名"):
        verify_token_local(_token(other, _payload()), qq="123456",
                           machine_id="machine-abc", public_key_b64=pub)


def test_save_and_load_encrypted(settings, keypair) -> None:
    pub, private = keypair
    token = _token(private, _payload())
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=30)
    save_license("123456", token, "machine-abc", exp, settings)

    row = load_license("123456", settings)
    assert row is not None
    assert row.token_enc != token  # 落库是密文
    assert decrypt_secret(row.token_enc, settings.secret_key) == token

    status = license_status("123456", settings, public_key_b64=pub)
    assert status.valid is True
    assert status.days_left >= 29


def test_remaining_text_short_durations() -> None:
    """1 天激活码不应显示「0 天」，按小时/分钟自适应展示。"""
    now = dt.datetime.now(dt.UTC)

    def status(hours: float) -> LicenseStatus:
        exp = (now + dt.timedelta(hours=hours)).isoformat()
        return LicenseStatus(valid=True, expires_at=exp)

    assert "小时" in status(23.5).remaining_text
    assert "天" in status(26).remaining_text
    assert "分" in status(0.5).remaining_text
    assert "天" not in status(23.5).remaining_text
    assert status(-1).remaining_text == "已到期"
    assert LicenseStatus(valid=True).remaining_text == "已到期"


def test_license_status_reasons(settings, keypair) -> None:
    pub, private = keypair
    assert license_status("nobody", settings).reason == "未激活"

    # 错机器码 → 无效但给出明确原因
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=1)
    save_license("123456", _token(private, _payload()), "machine-abc", exp, settings)
    bad = license_status("123456", settings, machine_id="wrong", public_key_b64=pub)
    assert bad.valid is False
    assert "机器码" in bad.reason

    delete_license("123456")
    assert load_license("123456", settings) is None


def test_license_is_per_qq(settings, keypair) -> None:
    pub, private = keypair
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=1)
    save_license("111", _token(private, _payload(qq="111", mid="m1")), "m1", exp, settings)
    save_license("222", _token(private, _payload(qq="222", mid="m2")), "m2", exp, settings)
    assert license_status("111", settings, public_key_b64=pub).valid is True
    assert license_status("222", settings, public_key_b64=pub).valid is True
    with create_session() as db:
        assert db.query(LicenseRecord).count() == 2


def test_activate_without_server_url(settings) -> None:
    # 默认值已写死为本机开发地址；显式留空仍应关闭功能（降级逻辑保留）
    no_url = settings.model_copy(update={"license_server_url": ""})
    result = activate("DH-XXXX", "123456", no_url, machine_id="m1")
    assert result.valid is False
    assert "未配置授权服务器" in result.reason


def test_machine_license_has_empty_qq_key(settings, keypair) -> None:
    """机器码授权保存在 qq="" 键下，token 的 qq 也为空串，无需 QQ。"""
    pub, private = keypair
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=1)
    token = _token(private, _payload(qq="", mid="m1"))
    save_license("", token, "m1", exp, settings)
    row = load_license("", settings)
    assert row is not None and row.machine_id == "m1"
    status = license_status("", settings, machine_id="m1", public_key_b64=pub)
    assert status.valid is True
    # 空 QQ 的 token 不匹配非空 QQ 请求
    with pytest.raises(ValueError, match="QQ"):
        verify_token_local(token, qq="123456", machine_id="m1", public_key_b64=pub)
    with create_session() as db:
        assert db.query(LicenseRecord).count() == 1


def test_resolve_active_license_prefers_machine_then_legacy(
    settings, keypair, monkeypatch
) -> None:
    """优先用机器级授权，兼容旧版按账号 QQ 保存的授权。"""
    import app.license as lic_mod

    pub, private = keypair
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=1)
    monkeypatch.setattr(lic_mod, "DEFAULT_PUBLIC_KEY_B64", pub)
    monkeypatch.setattr(lic_mod, "get_machine_id", lambda: "m1")
    monkeypatch.setattr(lic_mod, "candidate_license_keys", lambda: ["", "123456"])
    assert lic_mod.resolve_active_license(settings) is None

    save_license(
        "123456", _token(private, _payload(qq="123456", mid="m1")), "m1", exp, settings
    )
    active = lic_mod.resolve_active_license(settings)
    assert active is not None and active[0] == "123456"

    save_license("", _token(private, _payload(qq="", mid="m1")), "m1", exp, settings)
    active = lic_mod.resolve_active_license(settings)
    assert active is not None and active[0] == ""
    assert active[2].valid is True


def test_activate_machine_only_posts_empty_qq(settings, keypair, monkeypatch) -> None:
    """客户端 activate(qq="") 提交空 QQ + 机器码，返回的 token 也可离线验签。"""
    import app.license as lic_mod

    pub, private = keypair
    token = _token(private, _payload(qq="", mid="m1"))
    captured: dict[str, object] = {}

    class Resp:
        status_code = 200

        def json(self) -> dict:
            return {"license": token}

    def fake_post(url: str, *, json: dict, timeout: float) -> Resp:
        captured.update(json)
        return Resp()

    monkeypatch.setattr(lic_mod, "DEFAULT_PUBLIC_KEY_B64", pub)
    monkeypatch.setattr(lic_mod.requests, "post", fake_post)
    with_server = settings.model_copy(update={"license_server_url": "http://license.test"})
    result = lic_mod.activate("DH-MACHINE", "", with_server, machine_id="m1")
    assert result.valid is True
    assert captured == {"code": "DH-MACHINE", "qq": "", "machine_id": "m1"}
    row = load_license("", with_server)
    assert row is not None and row.machine_id == "m1"
