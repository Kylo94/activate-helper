"""数据库访问层测试（内存 SQLite）。"""

from sqlalchemy import select

from app.db import Base, create_session, get_engine, init_db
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
