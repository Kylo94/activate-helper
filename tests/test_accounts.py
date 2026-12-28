"""本地账号与活动开关服务测试。"""

import json
from pathlib import Path

import pytest

from app.accounts import (
    clear_qc_cookies,
    clear_records,
    create_account,
    delete_account,
    enabled_activity_codes,
    get_account,
    get_djc_skey,
    list_accounts,
    merge_cookies,
    merge_qc_cookies,
    normalize_uin,
    parse_cookie_string,
    save_cookies_for_account,
    set_activity_enabled,
    sync_enabled_activities,
    upsert_account_with_cookies,
)
from app.config import Settings
from app.db import create_session, ensure_schema, init_db
from app.models import LoginSession, RunRecord
from app.security import decrypt_secret


def _settings() -> Settings:
    return Settings(_env_file=None, secret_key="test-secret-key")


def test_parse_cookie_string() -> None:
    assert parse_cookie_string("uin=o1; skey=abc; openid=xyz") == {
        "uin": "o1",
        "skey": "abc",
        "openid": "xyz",
    }


def test_normalize_uin_accepts_empty() -> None:
    assert normalize_uin("") == ""
    assert normalize_uin(" o10001 ") == "o10001"


def test_create_account_without_login_then_scan(tmp_path: Path) -> None:
    """仅名称建号后可扫码补登录态；串号扫码必须拒绝。"""
    init_db(f"sqlite:///{tmp_path / 'empty-account.db'}")
    ensure_schema()
    settings = _settings()

    account_id = create_account(name="大号")
    account = get_account(account_id)
    assert account is not None and account.uin == ""
    with create_session() as db:
        assert db.query(LoginSession).count() == 0

    with pytest.raises(ValueError, match="已存在"):
        create_account(name="大号")

    assert (
        save_cookies_for_account(
            account_id,
            "o10001",
            {"uin": "o10001", "skey": "raw-skey"},
            settings,
        )
        == account_id
    )
    account = get_account(account_id)
    assert account is not None and account.uin == "o10001"
    with create_session() as db:
        row = db.query(LoginSession).one()
        assert decrypt_secret(row.skey_enc, settings.secret_key) == "raw-skey"

    with pytest.raises(ValueError, match="不一致"):
        save_cookies_for_account(
            account_id, "o20002", {"uin": "o20002", "skey": "other"}, settings
        )


def test_merge_qc_cookies_into_empty_account(tmp_path: Path) -> None:
    """空账号导入 QC 时不报串号，并从 cookie 补上 QQ 号。"""
    init_db(f"sqlite:///{tmp_path / 'empty-qc.db'}")
    ensure_schema()
    settings = _settings()
    account_id = create_account(name="小号")

    merge_qc_cookies(
        account_id,
        {"uin": "o30003", "openid": "raw-openid", "access_token": "raw-token"},
        settings,
    )

    account = get_account(account_id)
    assert account is not None and account.uin == "o30003"


def test_qq_scan_keeps_previous_qc_credentials(tmp_path: Path) -> None:
    """先登道聚城再扫 QQ，QC 凭证不能被整包 cookie 覆盖。"""
    init_db(f"sqlite:///{tmp_path / 'order.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "old-skey"},
        settings=settings,
    )
    merge_qc_cookies(
        account_id,
        {"uin": "o10001", "openid": "raw-openid", "access_token": "raw-token"},
        settings,
    )

    save_cookies_for_account(
        account_id,
        "o10001",
        {
            "uin": "o10001",
            "skey": "new-skey",
            "openid": "stale-openid",
            "access_token": "stale-token",
        },
        settings,
    )

    with create_session() as db:
        row = db.query(LoginSession).one()
        assert decrypt_secret(row.skey_enc, settings.secret_key) == "new-skey"
        assert decrypt_secret(row.openid_enc or "", settings.secret_key) == "raw-openid"
        assert decrypt_secret(row.access_token_enc or "", settings.secret_key) == "raw-token"
        cookies = json.loads(decrypt_secret(row.cookies_enc or "", settings.secret_key))
        assert cookies["openid"] == "raw-openid"


def test_upsert_and_delete_account(tmp_path: Path) -> None:
    init_db(f"sqlite:///{tmp_path / 'accounts.db'}")
    ensure_schema()

    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey", "openid": "raw-openid"},
        settings=_settings(),
    )
    assert [account.name for account in list_accounts()] == ["大号"]

    with create_session() as db:
        row = db.query(LoginSession).one()
        assert decrypt_secret(row.skey_enc, "test-secret-key") == "raw-skey"
        assert decrypt_secret(row.cookies_enc or "", "test-secret-key").find("raw-openid") >= 0

    set_activity_enabled(account_id, "dnf_bind_phone", True)
    set_activity_enabled(account_id, "djc_daily_sign", False)
    assert enabled_activity_codes(account_id) == ["dnf_bind_phone"]

    assert delete_account(account_id) is True
    assert list_accounts() == []
    assert delete_account(account_id) is False


def test_clear_records(tmp_path: Path) -> None:
    init_db(f"sqlite:///{tmp_path / 'records.db'}")
    ensure_schema()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey"},
        settings=_settings(),
    )
    with create_session() as db:
        db.add_all(
            [
                RunRecord(game_account_id=account_id, activity_code="a", status="success"),
                RunRecord(game_account_id=account_id, activity_code="b", status="failed"),
            ]
        )
        db.commit()

    with create_session() as db:
        assert len(list(db.query(RunRecord))) == 2

    assert clear_records(account_id) == 2
    assert clear_records() == 0


def test_merge_cookies_preserves_existing_skey(tmp_path: Path) -> None:
    init_db(f"sqlite:///{tmp_path / 'merge.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey"},
        settings=settings,
    )

    merge_cookies(
        account_id,
        {"openid": "raw-openid", "access_token": "raw-token"},
        settings,
    )

    with create_session() as db:
        row = db.query(LoginSession).one()
        merged = json.loads(decrypt_secret(row.cookies_enc or "", settings.secret_key))
        assert decrypt_secret(row.skey_enc, settings.secret_key) == "raw-skey"
        assert merged["skey"] == "raw-skey"
        assert merged["openid"] == "raw-openid"
        assert merged["access_token"] == "raw-token"


def test_merge_qc_cookies_rejects_wrong_qq(tmp_path: Path) -> None:
    init_db(f"sqlite:///{tmp_path / 'qc-mismatch.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey"},
        settings=settings,
    )

    with pytest.raises(ValueError, match="不一致"):
        merge_qc_cookies(
            account_id,
            {
                "uin": "o20002",
                "p_uin": "o20002",
                "openid": "other-openid",
                "access_token": "other-token",
            },
            settings,
        )


def test_qc_skey_does_not_overwrite_qq_skey(tmp_path: Path) -> None:
    """道域 skey 单独存为 djc_skey，QQ 域 skey 不被覆盖；p_tk 用道域那份。"""
    init_db(f"sqlite:///{tmp_path / 'dual-skey.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "qq-domain-skey"},
        settings=settings,
    )

    merge_qc_cookies(
        account_id,
        {
            "uin": "o10001",
            "skey": "daoju-domain-skey",
            "p_skey": "daoju-pskey",
            "openid": "raw-openid",
            "access_token": "raw-token",
        },
        settings,
        include_skey=True,
    )

    with create_session() as db:
        row = db.query(LoginSession).one()
        assert decrypt_secret(row.skey_enc, settings.secret_key) == "qq-domain-skey"
        cookies = json.loads(decrypt_secret(row.cookies_enc or "", settings.secret_key))
        assert cookies["djc_skey"] == "daoju-domain-skey"
        assert cookies["djc_p_skey"] == "daoju-pskey"

    assert get_djc_skey(account_id, settings) == "daoju-domain-skey"


def test_get_djc_skey_falls_back_to_skey_cookie(tmp_path: Path) -> None:
    """老数据只有 skey 时，p_tk 派生回退到 skey。"""
    init_db(f"sqlite:///{tmp_path / 'fallback-skey.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "fallback-skey"},
        settings=settings,
    )
    assert get_djc_skey(account_id, settings) == "fallback-skey"


def test_clear_qc_cookies_keeps_skey(tmp_path: Path) -> None:
    init_db(f"sqlite:///{tmp_path / 'qc-clear.db'}")
    ensure_schema()
    settings = _settings()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey"},
        settings=settings,
    )
    merge_qc_cookies(
        account_id,
        {"uin": "o10001", "openid": "raw-openid", "access_token": "raw-token"},
        settings,
    )
    clear_qc_cookies(account_id, settings)

    with create_session() as db:
        row = (
            db.query(LoginSession)
            .filter(LoginSession.game_account_id == account_id)
            .one()
        )
        assert row.openid_enc is None
        assert decrypt_secret(row.skey_enc, settings.secret_key) == "raw-skey"


def test_activity_extra_roundtrip(tmp_path: Path) -> None:
    """活动额外参数可读写，且不影响启用状态。"""
    from app.accounts import get_activity_extra, set_activity_extra

    init_db(f"sqlite:///{tmp_path / 'extra.db'}")
    ensure_schema()
    aid = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "s"},
        settings=_settings(),
    )
    set_activity_enabled(aid, "dnf_bind_phone", True)

    assert get_activity_extra(aid, "dnf_bind_phone") == {}
    set_activity_extra(aid, "dnf_bind_phone", {"goods_id": "753", "count": 2})
    assert get_activity_extra(aid, "dnf_bind_phone") == {"goods_id": "753", "count": 2}
    # 额外参数更新不应改动启用状态
    assert enabled_activity_codes(aid) == ["dnf_bind_phone"]


def test_sync_enabled_activities_aligns_all_accounts(tmp_path: Path) -> None:
    """工作台共享勾选同步到数据库后，所有账号与 CLI/定时任务看到同一份启用清单。"""
    init_db(f"sqlite:///{tmp_path / 'sync-enabled.db'}")
    ensure_schema()
    first = create_account(name="甲")
    second = create_account(name="乙")
    set_activity_enabled(first, "dnf_bind_phone", True)
    set_activity_enabled(second, "djc_daily_sign", True)

    sync_enabled_activities(["dnf_bind_phone", "djc_daily_sign"])
    assert set(enabled_activity_codes(first)) == {"dnf_bind_phone", "djc_daily_sign"}
    assert set(enabled_activity_codes(second)) == {"dnf_bind_phone", "djc_daily_sign"}

    sync_enabled_activities(["djc_daily_sign"])
    assert enabled_activity_codes(first) == ["djc_daily_sign"]
    assert enabled_activity_codes(second) == ["djc_daily_sign"]

    sync_enabled_activities([])
    assert enabled_activity_codes(first) == []
    assert enabled_activity_codes(second) == []
