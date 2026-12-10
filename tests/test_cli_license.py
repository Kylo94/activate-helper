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
