"""收费活动热更新测试：验签、缓存注册隔离、同步全流程与失败降级。"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import license as license_mod
from app.activities import registry, remote
from app.config import Settings
from app.db import ensure_schema, init_db
from app.models import LicenseRecord
from app.security import encrypt_secret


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


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    db = tmp_path / "test.db"
    init_db(f"sqlite:///{db}")
    ensure_schema()
    cache = tmp_path / "paid_activities"
    monkeypatch.setattr(remote, "cache_dir", lambda settings=None: cache)
    return Settings(
        secret_key="test-secret-key-12345",
        database_url=f"sqlite:///{db}",
        license_server_url="http://license.test",
    )


def _cache(settings: Settings) -> Path:
    return remote.cache_dir(settings)


def _sign(manifest: dict[str, Any], private: Ed25519PrivateKey) -> str:
    canonical = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return _b64url(private.sign(canonical))


def _token(private: Ed25519PrivateKey, qq: str = "123456", mid: str = "machine-abc") -> str:
    now = int(dt.datetime.now(dt.UTC).timestamp())
    payload = {
        "v": 2, "qq": qq, "mid": mid, "tier": "pro",
        "iat": now, "exp": now + 86400, "nonce": "n",
    }
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return f"{_b64url(body)}.{_b64url(private.sign(body))}"


def _grant(settings: Settings, private: Ed25519PrivateKey, *, qq: str = "123456",
           mid: str = "machine-abc") -> None:
    exp = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(days=1)
    from app.db import create_session

    with create_session() as db:
        db.add(LicenseRecord(
            qq=qq, token_enc=encrypt_secret(_token(private, qq, mid), settings.secret_key),
            machine_id=mid, expires_at=exp,
        ))
        db.commit()


def _activity_json(code: str, *, name: str = "收费活动", windows: bool = False) -> str:
    data: dict[str, Any] = {
        "code": code, "name": name, "engine": "ide", "tier": "paid",
        "activity_id": "A", "url": "https://example.com",
        "steps": [{"flow_id": "f", "label": "领取", "expect_done": True}],
    }
    if windows:
        data["time_windows"] = [{
            "start": "2026-01-01 00:00:00", "end": "2026-12-31 23:59:59", "vars": {}
        }]
    return json.dumps(data, ensure_ascii=False)


def test_verify_manifest_signature_ok_and_tamper(keypair) -> None:
    pub, private = keypair
    manifest = {"version": 3, "files": {"a.json": {"sha256": "x"}}}
    signature = _sign(manifest, private)
    license_mod.verify_manifest_signature(manifest, signature, public_key_b64=pub)
    manifest["version"] = 4  # 内容被改、签名不变 → 必须失败
    with pytest.raises(ValueError, match="签名"):
        license_mod.verify_manifest_signature(manifest, signature, public_key_b64=pub)


def test_register_cached_isolated_and_window_bounds(settings: Settings) -> None:
    cache = _cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "paid_one.json").write_text(_activity_json("paid_one", windows=True), encoding="utf-8")
    (cache / "paid_two.json").write_text(_activity_json("paid_two"), encoding="utf-8")

    count = remote.register_cached_activities()
    assert count == 2
    assert registry.paid_codes() == {"paid_one", "paid_two"}
    cls = type(registry.get_activity("paid_one"))
    assert cls.tier == "paid"
    assert cls.start_time == "2026-01-01 00:00:00"
    assert cls.end_time == "2026-12-31 23:59:59"

    # 内置活动（如签到）不受影响；用户编辑 definitions 热重载不误删 paid
    from app.activities.definition_store import reload_activities

    registry.unregister_configured()
    assert "paid_one" in registry.paid_codes()
    try:
        reload_activities()
    except Exception:
        pass
    assert "paid_one" in registry.paid_codes()
    registry.unregister_paid()


def test_register_cached_overrides_builtin_for_fix(settings: Settings) -> None:
    """同 code 的修复包覆盖内置实现；卸载 paid 后还原原活动。"""
    cache = _cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    builtin = next(cls.code for cls in registry.all_activities() if cls.tier == "free")
    original = type(registry.get_activity(builtin))
    (cache / "fix.json").write_text(_activity_json(builtin, name="修复版"), encoding="utf-8")
    try:
        count = remote.register_cached_activities()
        assert count == 1
        assert builtin in registry.paid_codes()
        assert registry.get_activity(builtin).name == "修复版"
        assert type(registry.get_activity(builtin)).tier == "paid"
        registry.unregister_paid()
        assert type(registry.get_activity(builtin)) is original
    finally:
        registry.unregister_paid()


def test_register_cached_exposes_settings_schema(settings: Settings) -> None:
    """服务端 JSON 的 settings_schema 必须挂到活动类上，设置入口才看得到。"""
    cache = _cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    data = json.loads(_activity_json("paid_settings"))
    data["settings_schema"] = [
        {
            "key": "exchange_mode",
            "type": "select",
            "label": "兑换模式",
            "default": "off",
            "options": [
                {"value": "off", "label": "不自动兑换"},
                {"value": "picked", "label": "只兑换勾选的档位"},
            ],
        }
    ]
    data["settings_meta"] = {"label": "鉴宝兑换设置", "hint": "设置兑换档位"}
    (cache / "paid_settings.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    try:
        remote.register_cached_activities()
        cls = type(registry.get_activity("paid_settings"))
        assert len(cls.settings_schema) == 1
        assert cls.settings_meta["label"] == "鉴宝兑换设置"
    finally:
        registry.unregister_paid()


def test_register_cached_loads_python_plugin(settings: Settings) -> None:
    """缓存的 .py 插件动态导入并自行注册；坏插件不影响其他活动。"""
    cache = _cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    plugin = (
        "from app.activities.base import Activity, ActivityResult\n"
        "from app.activities.plugin_api import register_activity\n"
        "@register_activity\n"
        "class TestPlugin(Activity):\n"
        "    code = 'test_plugin'\n"
        "    name = '测试插件'\n"
        "    def run(self, ctx):\n"
        "        return ActivityResult(True, 'ok')\n"
    )
    (cache / "test_plugin.py").write_text(plugin, encoding="utf-8")
    (cache / "broken.py").write_text("this is not python", encoding="utf-8")
    try:
        count = remote.register_cached_activities()
        assert count == 1
        assert "test_plugin" in registry.paid_codes()
        assert registry.get_activity("test_plugin").name == "测试插件"
    finally:
        registry.unregister_paid()


def test_sync_full_flow(settings: Settings, keypair, monkeypatch) -> None:
    pub, private = keypair
    _grant(settings, private)

    content = _activity_json("paid_sync")
    manifest = {
        "version": 1,
        "files": {"paid_sync.json": {
            "sha256": hashlib.sha256(content.encode()).hexdigest(),
            "size": len(content.encode()), "code": "paid_sync",
            "name": "收费活动", "tier": "paid",
        }},
        "changed": True,
    }
    body = {
        "updated": True, "manifest": manifest, "signature": _sign(manifest, private),
        "files": {"paid_sync.json": content}, "qq": "123456",
    }

    class Resp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return body

        text = ""

    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> Resp:
        calls.append(url)
        assert kwargs["headers"]["X-Machine-Id"] == "machine-abc"
        assert kwargs["params"]["version"] == 0
        return Resp()

    monkeypatch.setattr(remote.requests, "get", fake_get)
    try:
        result = remote.sync(settings, "123456", machine_id="machine-abc", public_key_b64=pub)
        assert result.ok is True and result.updated is True and result.files == 1
        assert (cache_file := _cache(settings) / "paid_sync.json").is_file()
        assert json.loads(cache_file.read_text(encoding="utf-8"))["code"] == "paid_sync"
        assert remote.local_version(settings) == 1
        assert "paid_sync" in registry.paid_codes()
        assert calls == ["http://license.test/api/v1/bundle"]
    finally:
        registry.unregister_paid()


def test_sync_reports_progress_and_prunes_stale(
    settings: Settings, keypair, monkeypatch
) -> None:
    """同步阶段有回调反馈；新包不再下发的过期活动从本地缓存清除。"""
    pub, private = keypair
    _grant(settings, private)
    cache = _cache(settings)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "expired.json").write_text(_activity_json("expired"), encoding="utf-8")

    content = _activity_json("fresh")
    manifest = {
        "version": 1,
        "files": {"fresh.json": {
            "sha256": hashlib.sha256(content.encode()).hexdigest(),
            "size": len(content.encode()), "code": "fresh",
            "name": "新活动", "tier": "paid",
        }},
        "excluded": {"expired.json": "已结束（截止 2026-01-05 23:59:59）"},
        "changed": True,
    }
    body = {
        "updated": True, "manifest": manifest, "signature": _sign(manifest, private),
        "files": {"fresh.json": content}, "qq": "123456",
    }

    class Resp:
        status_code = 200
        text = ""

        def json(self) -> dict[str, Any]:
            return body

    monkeypatch.setattr(remote.requests, "get", lambda *a, **k: Resp())
    stages: list[str] = []
    try:
        result = remote.sync(
            settings, "123456", machine_id="machine-abc", public_key_b64=pub,
            on_progress=stages.append,
        )
        assert result.ok and result.updated
        assert result.removed == 1
        assert not (cache / "expired.json").exists()
        assert (cache / "fresh.json").is_file()
        assert "expired" not in registry.paid_codes()
        assert any("授权" in stage for stage in stages)
        assert any("校验" in stage for stage in stages)
        assert any("清理" in stage for stage in stages)
        assert any("注册" in stage for stage in stages)
    finally:
        registry.unregister_paid()


def test_sync_bad_signature_does_not_write(settings: Settings, keypair, monkeypatch) -> None:
    pub, private = keypair
    _grant(settings, private)
    other = Ed25519PrivateKey.generate()
    content = _activity_json("paid_bad")
    manifest = {
        "version": 1,
        "files": {"paid_bad.json": {
            "sha256": hashlib.sha256(content.encode()).hexdigest(), "tier": "paid",
        }},
        "changed": True,
    }

    class Resp:
        status_code = 200
        text = ""

        def json(self) -> dict[str, Any]:
            return {
                "updated": True, "manifest": manifest,
                "signature": _sign(manifest, other),
                "files": {"paid_bad.json": content},
            }

    monkeypatch.setattr(remote.requests, "get", lambda *a, **k: Resp())
    result = remote.sync(settings, "123456", machine_id="machine-abc", public_key_b64=pub)
    assert result.ok is False
    assert "签名" in result.reason
    assert not (_cache(settings) / "paid_bad.json").exists()
    assert remote.local_version(settings) == 0


def test_sync_without_license_short_circuits(settings: Settings) -> None:
    result = remote.sync(settings, "999999", machine_id="machine-abc")
    assert result.ok is False
    assert "未获得拉取授权" in result.reason


def test_sync_on_start_keeps_real_failure_reason(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有 license 但 sync 失败时必须透传真实原因，不能笼统报「未激活本机授权」。

    回归：已激活用户服务端返回「license 已被新激活码替换」，旧逻辑吞掉该原因，
    UI 显示「无激活用户」误导用户以为没激活。
    """
    from app import license as lic_mod

    monkeypatch.setattr(lic_mod, "_server_url", lambda s: "http://license.test")
    monkeypatch.setattr(
        lic_mod,
        "resolve_active_license",
        lambda s, **kw: ("", "tok", SimpleNamespace(valid=True)),
    )
    failure = remote.SyncResult(
        ok=False, reason="服务端拒绝拉取（403）：license 已被新激活码替换"
    )
    monkeypatch.setattr(remote, "sync", lambda *a, **k: failure)
    result = remote.sync_on_start(settings)
    assert result.ok is False
    assert "license 已被新激活码替换" in result.reason
    assert "未激活本机授权" not in result.reason


def test_sync_on_start_no_license_reports_unactivated(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """确实没有有效授权时，报「未激活本机授权」。"""
    from app import license as lic_mod

    monkeypatch.setattr(lic_mod, "_server_url", lambda s: "http://license.test")
    monkeypatch.setattr(lic_mod, "resolve_active_license", lambda s, **kw: None)
    result = remote.sync_on_start(settings)
    assert result.ok is False
    assert "未激活本机授权" in result.reason


def test_check_update_readonly_detects_new_version(
    settings: Settings, keypair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只读检查：云端有新版本时报告 available，不下载、不写盘、不注册。"""
    pub, private = keypair
    _grant(settings, private)
    from app import accounts as accounts_mod
    from app import license as lic_mod

    class FakeAccount:
        uin = "o0123456"

    monkeypatch.setattr(accounts_mod, "list_accounts", lambda: [FakeAccount()])
    monkeypatch.setattr(lic_mod, "_server_url", lambda s: "http://license.test")
    # 默认公钥是内置的；测试里用 monkeypatch 让离线验签改用测试公钥
    monkeypatch.setattr(lic_mod, "DEFAULT_PUBLIC_KEY_B64", pub)
    monkeypatch.setattr(lic_mod, "get_machine_id", lambda: "machine-abc")
    monkeypatch.setattr(remote, "get_machine_id", lambda: "machine-abc")

    calls: list[dict[str, Any]] = []

    class Resp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {"updated": True, "manifest": {"version": 7}}

    def fake_get(url: str, **kwargs: Any) -> Resp:
        calls.append(kwargs)
        return Resp()

    monkeypatch.setattr(remote.requests, "get", fake_get)
    result = remote.check_update(settings)
    assert result.available is True
    assert result.version == 7
    assert result.local_version == 0
    assert calls and calls[0]["params"]["version"] == 0
    # 只读：不写缓存、不注册活动
    assert not (_cache(settings) / "anything.json").exists()
    assert not registry.paid_codes()


def test_check_update_no_license_is_silent(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无 license / 未配置服务器时静默返回，不打扰免费用户。"""
    from app import license as lic_mod

    monkeypatch.setattr(lic_mod, "resolve_active_license", lambda s, **kw: None)
    monkeypatch.setattr(lic_mod, "_server_url", lambda s: "http://license.test")
    result = remote.check_update(settings)
    assert result.available is False
    assert result.reason == "未激活本机授权"
