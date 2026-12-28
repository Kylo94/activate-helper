"""数据库访问层测试（内存 SQLite）。"""

from sqlalchemy import inspect, select

from app.db import Base, create_session, ensure_schema, get_engine, init_db
from app.models import ActivitySetting, GameAccount, LoginSession, RunRecord


def test_local_schema_roundtrip() -> None:
    init_db("sqlite:///:memory:")
    Base.metadata.create_all(get_engine())

    with create_session() as session:
        account = GameAccount(name="大号", uin="o10001")
        session.add(account)
        session.flush()
        session.add(
            LoginSession(
                game_account_id=account.id,
                skey_enc="encrypted",
                cookies_enc="encrypted-cookies",
            )
        )
        session.add(
            ActivitySetting(
                game_account_id=account.id,
                activity_code="fake",
                enabled=True,
            )
        )
        session.add(
            RunRecord(
                game_account_id=account.id,
                activity_code="fake",
                status="success",
            )
        )
        session.commit()

    with create_session() as session:
        account = session.execute(select(GameAccount)).scalar_one()
        assert account.name == "大号"
        assert session.execute(select(LoginSession)).scalar_one().game_account_id == account.id
        assert session.execute(select(ActivitySetting)).scalar_one().enabled is True
        assert session.execute(select(RunRecord)).scalar_one().status == "success"


def test_ensure_schema_adds_details_json_to_legacy_run_records(tmp_path) -> None:
    """旧版数据库的 run_records 没有 details_json，ensure_schema 自动补列。"""
    import sqlite3

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE run_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_account_id INTEGER,
            activity_code VARCHAR(64),
            status VARCHAR(16),
            category VARCHAR(32),
            message TEXT,
            started_at DATETIME,
            finished_at DATETIME
        )
        """
    )
    conn.commit()
    conn.close()
    init_db(f"sqlite:///{db_path}")
    ensure_schema()
    columns = {c["name"] for c in inspect(get_engine()).get_columns("run_records")}
    assert "details_json" in columns
