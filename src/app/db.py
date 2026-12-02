"""SQLite 访问层：engine / session 生命周期管理 + schema 初始化。"""

from pathlib import Path

from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

_ENGINE: Engine | None = None
_SESSION_FACTORY: sessionmaker[Session] | None = None


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def _ensure_sqlite_dir(database_url: str) -> None:
    """确保 SQLite 数据库文件所在目录存在（否则 sqlite 报 unable to open）。"""
    if not database_url.startswith("sqlite:///"):
        return
    raw = database_url.removeprefix("sqlite:///")
    if raw == ":memory:":
        return
    Path(raw).parent.mkdir(parents=True, exist_ok=True)


def make_engine(database_url: str, *, debug: bool = False) -> Engine:
    connect_args: dict[str, object] = {}
    pool_kwargs: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if database_url in ("sqlite://", "sqlite:///:memory:"):
            from sqlalchemy.pool import StaticPool

            pool_kwargs["poolclass"] = StaticPool
    _ensure_sqlite_dir(database_url)
    engine = create_engine(
        database_url, echo=debug, connect_args=connect_args, **pool_kwargs
    )
    if database_url.startswith("sqlite"):
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fk(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def init_db(database_url: str, *, debug: bool = False) -> None:
    """初始化全局 engine 与 sessionmaker（CLI 启动时调用一次）。"""
    global _ENGINE, _SESSION_FACTORY
    _ENGINE = make_engine(database_url, debug=debug)
    _SESSION_FACTORY = sessionmaker(bind=_ENGINE, autoflush=False, expire_on_commit=False)


def get_engine() -> Engine:
    if _ENGINE is None:
        raise RuntimeError("init_db() 尚未调用")
    return _ENGINE


def create_session() -> Session:
    """创建一个独立数据库会话（提交/回滚后需关闭）。"""
    if _SESSION_FACTORY is None:
        raise RuntimeError("init_db() 尚未调用")
    return _SESSION_FACTORY()


def ensure_schema() -> None:
    """按当前 ORM 模型建表；本地版不兼容旧库。"""
    from app import models  # noqa: F401  确保模型注册到 Base.metadata

    engine = get_engine()
    tables = set(inspect(engine).get_table_names())
    if "users" in tables or "user_sessions" in tables:
        raise RuntimeError(
            "检测到旧版服务器结构，本地 CLI 版不兼容旧数据库。"
            "请删除旧库或设置 DNF_DATABASE_URL 指向新的本地库。"
        )
    Base.metadata.create_all(engine)
