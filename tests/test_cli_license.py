"""CLI 授权命令测试：未配置服务器时友好失败、状态查询。"""

from __future__ import annotations

from app.cli import main
from app.config import get_settings


def test_license_status_empty(tmp_path, monkeypatch) -> None:
    from app.db import init_db

    db = tmp_path / "cli.db"
    init_db(f"sqlite:///{db}")
    monkeypatch.setenv("DNF_DATABASE_URL", f"sqlite:///{db}")
    get_settings.cache_clear()
    assert main(["license-status"]) == 0


def test_license_activate_without_url(tmp_path, monkeypatch, capsys) -> None:
    from app.accounts import upsert_account_with_cookies
    from app.config import Settings
    from app.db import ensure_schema, init_db

    db = tmp_path / "cli2.db"
    url = f"sqlite:///{db}"
    init_db(url)
    ensure_schema()
    monkeypatch.setenv("DNF_DATABASE_URL", url)
    # 默认值已写死为本机开发地址；显式设空模拟"未配置"降级场景
    monkeypatch.setenv("DNF_LICENSE_SERVER_URL", "")
    get_settings.cache_clear()
    upsert_account_with_cookies(
        name="测试号", uin="o123456", cookies={"skey": "x"}, settings=Settings(database_url=url)
    )
    assert main(["license-activate", "--account", "1", "--code", "DH-TEST"]) == 1
    assert "未配置授权服务器" in capsys.readouterr().out
    # 无需 --account：直接按机器码激活
    assert main(["license-activate", "--code", "DH-TEST"]) == 1
    assert "未配置授权服务器" in capsys.readouterr().out


def test_license_activate_uses_machine_key_without_qq(
    tmp_path, monkeypatch, capsys
) -> None:  # type: ignore[no-untyped-def]
    """CLI 激活只提交激活码 + 机器码，不要求账号/本地 QQ。"""
    from app import license as license_mod
    from app.cli import main
    from app.config import Settings
    from app.db import init_db

    db = tmp_path / "cli3.db"
    url = f"sqlite:///{db}"
    init_db(url)
    monkeypatch.setenv("DNF_DATABASE_URL", url)
    get_settings.cache_clear()
    captured: dict[str, object] = {}

    def fake_activate(code: str, qq: str, settings: Settings, *, machine_id: str, **_kw: object):
        captured.update(code=code, qq=qq, machine_id=machine_id)
        return license_mod.LicenseStatus(
            valid=True, qq=qq, tier="pro", expires_at="2027-01-01T00:00:00+00:00"
        )

    monkeypatch.setattr(license_mod, "activate", fake_activate)
    monkeypatch.setattr("app.machine_id.get_machine_id", lambda: "MACHINE-1")
    assert main(["license-activate", "--code", "DH-MACHINE"]) == 0
    assert captured == {
        "code": "DH-MACHINE",
        "qq": license_mod.MACHINE_LICENSE_KEY,
        "machine_id": "MACHINE-1",
    }
    out = capsys.readouterr().out
    assert "激活成功" in out and "本机授权" in out

