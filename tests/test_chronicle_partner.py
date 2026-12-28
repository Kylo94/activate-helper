"""编年史本地双账号搭档互绑测试。"""

from __future__ import annotations

from pathlib import Path

from app.accounts import list_credentials, set_credential, upsert_account_with_cookies
from app.config import Settings
from app.db import ensure_schema, init_db
from app.services import chronicle_partner


def _setup(tmp_path: Path) -> tuple[Settings, list[int]]:
    settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-123",
        database_url=f"sqlite:///{tmp_path / 'partners.db'}",
    )
    init_db(settings.database_url)
    ensure_schema()
    ids = [
        upsert_account_with_cookies(
            name=name,
            uin=f"o{10001 + index}",
            cookies={"uin": f"o{10001 + index}", "skey": "raw-skey"},
            settings=settings,
        )
        for index, name in enumerate(("大号", "小号", "备用"))
    ]
    set_credential(ids[0], "helper_userId", "uid-A", settings)
    set_credential(ids[1], "helper_userId", "uid-B", settings)
    return settings, ids


def test_bind_local_partners_preview_and_apply(tmp_path: Path) -> None:
    settings, ids = _setup(tmp_path)
    assert chronicle_partner.suggest_partner_pairs(settings) == [(ids[0], ids[1])]
    pairs, written = chronicle_partner.bind_local_partners(settings, apply=False)
    assert pairs == [(ids[0], ids[1])]
    assert written == 0
    assert "activity_extra.partner_user_id" not in list_credentials(ids[0], settings)

    pairs, written = chronicle_partner.bind_local_partners(settings, apply=True)
    assert pairs == [(ids[0], ids[1])]
    assert written == 2
    assert (
        list_credentials(ids[0], settings)["activity_extra.partner_user_id"] == "uid-B"
    )
    assert (
        list_credentials(ids[1], settings)["activity_extra.partner_user_id"] == "uid-A"
    )
    assert "activity_extra.partner_user_id" not in list_credentials(ids[2], settings)

    status = {
        item.account_id: item
        for item in chronicle_partner.chronicle_partner_status(settings)
    }
    assert status[ids[0]].partner_account_id == ids[1]
    assert status[ids[1]].partner_account_id == ids[0]
    assert status[ids[2]].partner_user_id == ""

    # 重复互绑幂等
    assert chronicle_partner.bind_local_partners(settings, apply=True)[1] == 0


def test_cli_chronicle_partners(tmp_path: Path, capsys, monkeypatch) -> None:  # noqa: ANN001
    from app import cli

    settings, ids = _setup(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["chronicle-partners"]) == 0
    out = capsys.readouterr().out
    assert f"#{ids[0]}" in out and "加 --apply 写入" in out
    assert cli.main(["chronicle-partners", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "已写入 2 条" in out
