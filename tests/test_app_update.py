"""客户端热更新测试：覆盖层验签加载、落盘安装、版本/定义覆盖与安全校验。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app_update_boot as boot
from app import app_update
from app import license as license_mod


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


def _sign(manifest: dict[str, Any], private: Ed25519PrivateKey) -> str:
    canonical = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return _b64url(private.sign(canonical))


_CLIENT_VERSION = "99.0.0"


def _manifest(
    files: dict[str, str],
    *,
    version: int = 1,
    bootstrap: int = 1,
    client_version: str = _CLIENT_VERSION,
) -> dict[str, Any]:
    return {
        "schema": 1,
        "bootstrap": bootstrap,
        "version": version,
        "client_version": client_version,
        "files": {
            rel: {
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "size": len(text.encode("utf-8")),
            }
            for rel, text in files.items()
        },
    }


def _payload(
    files: dict[str, str],
    private: Ed25519PrivateKey,
    *,
    version: int = 1,
    bootstrap: int = 1,
    client_version: str = _CLIENT_VERSION,
) -> dict[str, Any]:
    manifest = _manifest(
        files, version=version, bootstrap=bootstrap, client_version=client_version
    )
    return {
        "updated": True,
        "manifest": manifest,
        "signature": _sign(manifest, private),
        "files": files,
    }


def _write_overlay(
    base: Path,
    files: dict[str, str],
    private: Ed25519PrivateKey,
    *,
    version: int = 1,
    bootstrap: int = 1,
    client_version: str = _CLIENT_VERSION,
) -> None:
    root = base / f"v{version}"
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    manifest = _manifest(
        files, version=version, bootstrap=bootstrap, client_version=client_version
    )
    (base / "active.json").write_text(
        json.dumps(
            {
                "version": version,
                "client_version": client_version,
                "dir": f"v{version}",
                "manifest": manifest,
                "signature": _sign(manifest, private),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_verify_signature_falls_back_to_pure_ed25519_without_cryptography(
    monkeypatch: pytest.MonkeyPatch, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    """Windows 缺 cryptography.hazmat.bindings._rust 时仍能用纯标准库验签。"""
    pub, private = keypair
    manifest = _manifest({"app/__init__.py": "x = 1\n"})
    signature = _sign(manifest, private)
    real_import = __import__

    def block_cryptography(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "cryptography" or name.startswith("cryptography."):
            raise ImportError("No module named cryptography.hazmat.bindings._rust")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", block_cryptography)
    boot.verify_signature(manifest, signature, public_key_b64=pub)
    tampered = dict(manifest, version=999)
    with pytest.raises(ValueError, match="签名无效"):
        boot.verify_signature(tampered, signature, public_key_b64=pub)


def test_boot_public_key_matches_license() -> None:
    assert boot.DEFAULT_PUBLIC_KEY_B64 == license_mod.DEFAULT_PUBLIC_KEY_B64
    assert boot.BUNDLE_SCHEMA == 1


def test_overlay_boot_loads_verified_code_and_falls_back_on_tamper(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    pub, private = keypair
    base = tmp_path / "app_update"
    files = {
        "app/__init__.py": "MARK = 'overlay'\n",
        "app/probe.py": "def value() -> str:\n    return 'from-overlay'\n",
    }
    _write_overlay(base, files, private)

    root = boot.install_overlay(base_dir=base, public_key_b64=pub)
    assert root == (base / "v1").resolve()

    # 篡改文件 → 校验失败，拒绝安装且不设置环境变量
    (root / "app" / "probe.py").write_text("hacked = True\n", encoding="utf-8")
    assert boot.find_verified_overlay(public_key_b64=pub) is None
    for key in (
        "DNF_APP_OVERLAY_ROOT",
        "DNF_APP_OVERLAY_VERSION",
        "DNF_APP_OVERLAY_CLIENT_VERSION",
    ):
        os.environ.pop(key, None)
    assert boot.install_overlay(base_dir=base, public_key_b64=pub) is None


def test_overlay_boot_rejects_incompatible_bootstrap_and_bad_paths(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    pub, private = keypair
    base = tmp_path / "app_update"
    files = {"app/__init__.py": "MARK = 1\n"}
    _write_overlay(base, files, private, bootstrap=2)
    assert boot.install_overlay(base_dir=base, public_key_b64=pub) is None

    manifest = _manifest({"app/__init__.py": "x", "../evil.py": "bad"})
    assert (
        boot.verify_overlay_dir(
            base / "v1", manifest, _sign(manifest, private), public_key_b64=pub
        )
        is False
    )
    assert boot.valid_rel_path("../evil.py") is False
    assert boot.valid_rel_path("app/../x.py") is False
    assert boot.valid_rel_path("app/x.exe") is False
    assert boot.valid_rel_path("app/cli.py") is True


def test_overlay_finder_prefers_overlay_package(tmp_path: Path) -> None:
    root = tmp_path / "overlay"
    pkg = root / "demo_pkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("SOURCE = 'overlay'\n", encoding="utf-8")
    (pkg / "sub" / "mod.py").write_text("VALUE = 42\n", encoding="utf-8")

    boot.install_finder(root, package="demo_pkg")
    try:
        import demo_pkg  # type: ignore[import-not-found]
        from demo_pkg.sub import mod  # type: ignore[import-not-found]

        assert demo_pkg.SOURCE == "overlay"
        assert mod.VALUE == 42
        assert Path(str(demo_pkg.__file__)).resolve() == (pkg / "__init__.py").resolve()
    finally:
        if boot._installed_finder is not None:
            try:
                sys.meta_path.remove(boot._installed_finder)
            except ValueError:
                pass
            boot._installed_finder = None
        for name in list(sys.modules):
            if name == "demo_pkg" or name.startswith("demo_pkg."):
                sys.modules.pop(name, None)


def test_apply_payload_installs_atomically_and_is_idempotent_on_version(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey], monkeypatch: pytest.MonkeyPatch
) -> None:
    pub, private = keypair
    base = tmp_path / "app_update"
    monkeypatch.setattr(app_update, "overlay_base_dir", lambda: base)
    files = {
        "app/__init__.py": "__version__ = '2.16.1'\n",
        "app/feature.py": "ANSWER = 42\n",
        "app/activities/definitions/demo.json": '{"code":"demo"}',
    }
    result = app_update.apply_payload(
        _payload(files, private, version=1), base_dir=base, public_key_b64=pub
    )
    assert result.ok and result.updated
    assert result.version == 1 and result.files == 3
    assert result.client_version == _CLIENT_VERSION
    assert (base / "v1" / "app" / "feature.py").read_text(encoding="utf-8") == "ANSWER = 42\n"
    active = json.loads((base / "active.json").read_text(encoding="utf-8"))
    assert active["version"] == 1 and active["dir"] == "v1"
    assert app_update.local_info()["version"] == 1

    # 相同版本再次应用必须拒绝（避免重复下载/回退）
    again = app_update.apply_payload(
        _payload(files, private, version=1), base_dir=base, public_key_b64=pub
    )
    assert again.ok is False and "版本" in again.reason


def test_apply_payload_rejects_tamper_unsafe_path_and_bootstrap(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    pub, private = keypair
    base = tmp_path / "app_update"
    files = {"app/__init__.py": "MARK = 1\n"}
    payload = _payload(files, private, version=1)
    payload["files"]["app/__init__.py"] = "MARK = 2\n"
    bad_hash = app_update.apply_payload(payload, base_dir=base, public_key_b64=pub)
    assert bad_hash.ok is False and "校验失败" in bad_hash.reason
    assert not (base / "active.json").exists()

    bad_path_files = {"app/__init__.py": "x", "../evil.py": "bad"}
    bad_path = app_update.apply_payload(
        _payload(bad_path_files, private, version=1), base_dir=base, public_key_b64=pub
    )
    assert bad_path.ok is False and "非法文件路径" in bad_path.reason

    future = app_update.apply_payload(
        _payload(files, private, version=1, bootstrap=2),
        base_dir=base,
        public_key_b64=pub,
    )
    assert future.ok is False and "GitHub 打包" in future.reason

    # 签名被篡改
    payload = _payload(files, private, version=1)
    payload["signature"] = "AAAA"
    bad_sig = app_update.apply_payload(payload, base_dir=base, public_key_b64=pub)
    assert bad_sig.ok is False


def test_overlay_definitions_and_version_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import paths
    from app.core import constants

    root = tmp_path / "overlay"
    defs = root / "app" / "activities" / "definitions"
    defs.mkdir(parents=True)
    (root / "app" / "pyproject.toml").write_text(
        '[project]\nversion = "2.16.9"\n', encoding="utf-8"
    )
    monkeypatch.setenv("DNF_APP_OVERLAY_ROOT", str(root))
    assert paths.app_overlay_root() == root
    assert paths.default_definitions_dir() == defs
    assert constants._detect_version() == "2.16.9"


def test_boot_supported_detects_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delitem(sys.modules, "boot_main", raising=False)
    monkeypatch.setattr(sys, "argv", ["/usr/bin/python3", "pytest"])
    assert app_update.boot_supported() is False

    monkeypatch.setattr(sys, "argv", ["/x/src/boot_main.py"])
    assert app_update.boot_supported() is True

    monkeypatch.setattr(sys, "argv", ["pytest"])
    monkeypatch.setitem(sys.modules, "boot_main", object())
    assert app_update.boot_supported() is True

    monkeypatch.delitem(sys.modules, "boot_main", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert app_update.boot_supported() is True


def test_entrypoint_installs_overlay_before_importing_app() -> None:
    source = Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py"
    text = source.read_text(encoding="utf-8")
    assert "install_overlay()" in text
    assert text.index("install_overlay()") < text.index("from app.cli import main")


def test_launcher_has_client_hot_update_entry() -> None:
    """客户端热更新与重启统一放在启动器，无需授权。"""
    import inspect

    from app.desktop import launcher

    source = inspect.getsource(launcher.Launcher._build_widgets)
    assert "客户端热更新" in source
    assert "对所有用户免费，无需授权" in source
    assert "检查更新" in source
    assert "立即更新" in source
    assert "重启客户端" in source


def test_boot_main_installs_overlay_before_importing_app() -> None:
    source = Path(__file__).resolve().parents[1] / "src" / "boot_main.py"
    text = source.read_text(encoding="utf-8")
    assert "install_overlay()" in text
    assert text.index("install_overlay()") < text.index("from app.cli import main")


def test_dockerfile_uses_boot_entry_and_persistent_overlay_dir() -> None:
    text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "boot_main" in text
    assert "DNF_APP_UPDATE_DIR=/data/app_update" in text


def test_client_update_is_free_without_license(monkeypatch: pytest.MonkeyPatch) -> None:
    """客户端热更新免费开放：不校验 license、不带鉴权请求头。"""
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    monkeypatch.setattr(app_update, "local_version", lambda: 0)
    seen: dict[str, Any] = {}

    def fake_get(url: str, **kwargs: Any) -> Any:
        seen["url"] = url
        seen["headers"] = kwargs.get("headers")
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"updated": False, "version": 1},
            text="",
        )

    monkeypatch.setattr(app_update.requests, "get", fake_get)
    assert app_update.check_update(settings).available is False
    assert app_update.sync(settings).ok is True
    assert seen["url"] == "https://example.test/api/v1/client-bundle"
    assert seen["headers"] is None


def test_check_update_returns_full_multiline_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """检查更新同时返回单行摘要与完整多行更新内容，供弹窗展示。"""
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    monkeypatch.setattr(app_update, "local_version", lambda: 0)
    monkeypatch.setattr(app_update, "APP_VERSION", "6.0.15")
    monkeypatch.setattr(
        app_update.requests,
        "get",
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "updated": True,
                "manifest": {"version": 45, "client_version": "6.0.15"},
                "notes": "- **新增** 更新弹窗\n- 修复抽奖跳过提示",
            },
            text="",
        ),
    )
    check = app_update.check_update(settings)
    assert check.available is True
    assert check.version == 45
    assert check.notes_full == "• 新增 更新弹窗\n• 修复抽奖跳过提示"
    assert "\n" not in check.notes


def test_fetch_history_normalizes_and_sorts_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """更新历史接口：按版本倒序、字段规范化，非法条目过滤。"""
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    seen: dict[str, Any] = {}

    def fake_get(url: str, **kwargs: Any) -> Any:
        seen["url"] = url
        seen["params"] = kwargs.get("params")
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "items": [
                    {"version": 50, "client_version": "6.1.4", "notes": "旧", "files": 130},
                    {"version": 52, "client_version": "6.1.6", "notes": "新",
                     "notes_full": "- 完整说明", "files": 132,
                     "published_at": "2026-12-27T22:00:00"},
                    {"version": 0, "notes": "坏"},
                    "not-a-dict",
                ]
            },
        )

    monkeypatch.setattr(app_update.requests, "get", fake_get)
    result = app_update.fetch_history(settings, timeout=3.0, limit=20)
    assert result.ok is True
    assert [item["version"] for item in result.entries] == [52, 50]
    assert result.entries[0]["client_version"] == "6.1.6"
    assert result.entries[0]["notes_full"] == "- 完整说明"
    assert result.entries[0]["files"] == 132
    assert result.entries[0]["published_at"] == "2026-12-27T22:00:00"
    assert seen["url"] == "https://example.test/api/v1/client-bundle/history"
    assert seen["params"] == {"limit": 20}


def test_fetch_history_reports_errors_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    monkeypatch.setattr(
        app_update.requests,
        "get",
        lambda *_a, **_kw: SimpleNamespace(status_code=404, json=lambda: {}),
    )
    missing = app_update.fetch_history(settings)
    assert missing.ok is False
    assert "不支持" in missing.reason and missing.entries == []

    def boom(*_a: Any, **_kw: Any) -> Any:
        raise app_update.requests.RequestException("timeout")

    monkeypatch.setattr(app_update.requests, "get", boom)
    failed = app_update.fetch_history(settings)
    assert failed.ok is False
    assert "连接授权服务器失败" in failed.reason

    def unauthorized(*_a: Any, **_kw: Any) -> Any:
        return SimpleNamespace(status_code=500, json=lambda: {})

    monkeypatch.setattr(app_update.requests, "get", unauthorized)
    assert "500" in app_update.fetch_history(settings).reason


def test_local_info_includes_notes_for_history_dialog(
    tmp_path: Path,
    keypair: tuple[str, Ed25519PrivateKey],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本机已安装热更新的说明随 local_info 返回，供更新历史补齐当前版本。"""
    pub, private = keypair
    base = tmp_path / "app_update"
    files = {"app/__init__.py": "VALUE = 1\n"}
    _write_overlay(base, files, private, version=3, client_version=_CLIENT_VERSION)
    active = json.loads((base / "active.json").read_text(encoding="utf-8"))
    active["manifest"]["notes"] = "短摘要"
    active["manifest"]["notes_full"] = "- 完整说明"
    active["synced_at"] = "2026-12-27T22:00:00"
    (base / "active.json").write_text(json.dumps(active), encoding="utf-8")
    monkeypatch.setattr(app_update, "overlay_base_dir", lambda: base)
    monkeypatch.setattr(app_update, "APP_VERSION", _CLIENT_VERSION)
    info = app_update.local_info()
    assert info["version"] == 3
    assert info["notes"] == "短摘要"
    assert info["notes_full"] == "- 完整说明"
    assert info["synced_at"] == "2026-12-27T22:00:00"


def test_apply_payload_prunes_old_versions_numerically(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    """v8/v9/v21 并存时安装 v22，应按数字而非字符串删掉 v8/v9，保留 v21/v22。"""
    public, private = keypair
    for ver in (8, 9, 21):
        folder = tmp_path / f"v{ver}"
        folder.mkdir()
        (folder / "app").mkdir()
        (folder / "app" / "__init__.py").write_text("old", encoding="utf-8")
    active = _payload({"app/__init__.py": "old"}, private, version=21)
    (tmp_path / "active.json").write_text(
        json.dumps(
            {
                **active,
                "dir": "v21",
                "synced_at": "2026-12-25T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    payload = _payload({"app/__init__.py": "new"}, private, version=22)
    result = app_update.apply_payload(
        payload, base_dir=tmp_path, public_key_b64=public
    )
    assert result.ok is True and result.updated is True
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == ["v21", "v22"]
    assert result.notes == ""


def test_full_upgrade_required_version_baseline() -> None:
    """低于 v4.0.0 的内置客户端无法靠热更新自愈，必须整包升级。"""
    assert app_update.full_upgrade_required("3.0.0") is True
    assert app_update.full_upgrade_required("3.6.3") is True
    assert app_update.full_upgrade_required("4.0.0") is False
    assert app_update.full_upgrade_required("4.2.1") is False
    assert app_update.full_upgrade_required("unknown") is True


def test_apply_payload_incompatible_bootstrap_explains_full_rebuild(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    """引导器协议不兼容时明确提示需要重新 GitHub 打包下载整包。"""
    public, private = keypair
    payload = _payload({"app/__init__.py": "x"}, private, bootstrap=2)
    result = app_update.apply_payload(payload, base_dir=tmp_path, public_key_b64=public)
    assert result.ok is False
    assert "GitHub 打包" in result.reason
    assert "新客户端整包" in result.reason


def test_check_update_marks_full_upgrade_for_old_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧客户端未激活时检查更新也要说清需整包，而不是静默显示已是最新。"""
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    monkeypatch.setattr(app_update, "local_version", lambda: 0)
    monkeypatch.setattr(app_update, "APP_VERSION", "3.0.0")
    monkeypatch.setattr(
        app_update.requests,
        "get",
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            json=lambda: {"updated": False, "version": 29},
            text="",
        ),
    )
    check = app_update.check_update(settings)
    assert check.available is False
    assert check.full_upgrade is True
    assert "GitHub 打包" in check.reason
    assert "v4.0.0" in check.reason


def test_apply_payload_rejects_older_client_bundle(
    tmp_path: Path, keypair: tuple[str, Ed25519PrivateKey]
) -> None:
    """服务端残留的 3.x 热更新包（序号再大）也不能把 5.x 客户端降级。"""
    pub, private = keypair
    base = tmp_path / "app_update"
    payload = _payload(
        {"app/__init__.py": "OLD = 1\n"},
        private,
        version=5,
        client_version="3.6.3",
    )
    result = app_update.apply_payload(payload, base_dir=base, public_key_b64=pub)
    assert result.ok is True and result.updated is False
    assert "低于当前客户端" in result.reason
    assert not (base / "active.json").exists()


def test_check_update_ignores_older_server_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """服务端返回低于当前客户端的热更新包时，不提示可更新。"""
    settings = SimpleNamespace(http_timeout=5.0)
    monkeypatch.setattr(license_mod, "_server_url", lambda _s: "https://example.test")
    monkeypatch.setattr(app_update, "local_version", lambda: 0)
    monkeypatch.setattr(app_update, "APP_VERSION", "5.0.0")
    manifest = {
        "schema": 1,
        "bootstrap": 1,
        "version": 99,
        "client_version": "3.6.3",
        "files": {},
    }
    monkeypatch.setattr(
        app_update.requests,
        "get",
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            json=lambda: {"updated": True, "manifest": manifest, "notes": "old"},
            text="",
        ),
    )
    check = app_update.check_update(settings)
    assert check.available is False
    assert "低于当前客户端" in check.reason
    assert check.version == 99


def test_local_info_ignores_older_installed_overlay(
    tmp_path: Path,
    keypair: tuple[str, Ed25519PrivateKey],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已落盘的旧客户端覆盖包不再算作生效版本，避免状态显示被降级。"""
    pub, private = keypair
    base = tmp_path / "app_update"
    _write_overlay(
        base,
        {"app/__init__.py": "OLD = 1\n"},
        private,
        version=8,
        client_version="3.6.3",
    )
    monkeypatch.setattr(app_update, "overlay_base_dir", lambda: base)
    monkeypatch.setattr(app_update, "APP_VERSION", "5.0.0")
    info = app_update.local_info()
    assert info["version"] == 0
    assert info["client_version"] == ""
    assert app_update.local_version() == 0


def test_overlay_boot_skips_older_client_bundle(
    tmp_path: Path,
    keypair: tuple[str, Ed25519PrivateKey],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """启动引导器校验时拒绝旧客户端热更新包，防止 5.x 启动后被覆盖回 3.x。"""
    pub, private = keypair
    base = tmp_path / "app_update"
    files = {"app/__init__.py": "OLD = 1\n"}
    _write_overlay(
        base, files, private, version=5, client_version="3.6.3"
    )
    monkeypatch.setattr(boot, "bundled_app_version", lambda: "5.0.0")
    for key in (
        "DNF_APP_OVERLAY_ROOT",
        "DNF_APP_OVERLAY_VERSION",
        "DNF_APP_OVERLAY_CLIENT_VERSION",
    ):
        monkeypatch.delenv(key, raising=False)
    assert boot.install_overlay(base_dir=base, public_key_b64=pub) is None
    assert "DNF_APP_OVERLAY_ROOT" not in os.environ

    manifest = _manifest(files, version=5, client_version="3.6.3")
    assert (
        boot.verify_overlay_dir(
            base / "v5", manifest, _sign(manifest, private), public_key_b64=pub
        )
        is False
    )
    assert boot._version_key("5.0") == boot._version_key("5.0.0")
    assert boot._version_key("5.0.1") > boot._version_key("5.0")


def test_bundled_app_version_reads_pyproject() -> None:
    version = boot.bundled_app_version()
    assert version
    assert version[0].isdigit()
